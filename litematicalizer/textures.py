"""Finding a model's files: textures in other folders, zips and folders as input.

Downloaded models often keep their textures somewhere other than where the
model file says (a ``textures/`` folder next to it, a path from the artist's
own computer, a different file extension...). Everything here is about
finding those files anyway.
"""

from __future__ import annotations

import hashlib
import os
import re
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from trimesh.resolvers import FilePathResolver

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".dds", ".psd", ".gif")
MODEL_PRIORITY = [".gltf", ".glb", ".blend", ".fbx", ".obj", ".dae", ".3mf", ".usdz", ".usd", ".usdc",
                  ".usda", ".abc", ".x3d", ".wrl", ".stl", ".ply", ".off"]
TEXTURE_DIR_NAMES = re.compile(r"^(textures?|tex|texture_?maps?|maps|images?|materials?|source|sourceimages)$", re.I)
BASE_COLOR_HINTS = ("basecolor", "base_color", "albedo", "diffuse", "diff", "color", "col", "_d", "_bc", "_c")
NOT_COLOR_HINTS = ("normal", "_n.", "_nrm", "rough", "metal", "_m.", "_r.", "ao", "occlusion", "height", "disp",
                   "bump", "spec", "gloss", "emiss", "_e.", "opacity", "alpha", "mask", "orm", "arm",
                   "preview", "thumb", "render", "screenshot", "icon", "cover")
MAX_FILES = 20000


def _norm(stem: str) -> str:
    """Name with case, spaces, dashes and dots evened out: 'old leaf C' == 'old_leaf_c'."""
    return re.sub(r"[\s\-_.]+", "_", stem.lower()).strip("_")


def _iter_files(root: Path, depth: int):
    root = Path(root)
    if not root.is_dir():
        return
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        d = len(Path(dirpath).parts) - base_depth
        if d >= depth:
            dirnames[:] = []
        dirnames[:] = [n for n in dirnames if not n.startswith(".")]
        for f in filenames:
            yield Path(dirpath) / f


def default_search_dirs(model_path: str | Path) -> list[tuple[Path, int]]:
    """(folder, depth) pairs to look in: the model's folder (and its subfolders), plus
    texture-looking folders next to it."""
    model_dir = Path(model_path).resolve().parent
    dirs = [(model_dir, 4)]
    parent = model_dir.parent
    if parent != model_dir and parent.is_dir():
        try:
            for d in parent.iterdir():
                if d.is_dir() and d != model_dir and TEXTURE_DIR_NAMES.match(d.name):
                    dirs.append((d, 3))
        except OSError:
            pass
    return dirs


class FileIndex:
    """All files under some folders, looked up by file name (case-insensitive)."""

    def __init__(self, dirs: list[tuple[Path, int]]):
        self.by_name: dict[str, list[Path]] = {}
        self.by_stem: dict[str, list[Path]] = {}
        self.by_norm: dict[str, list[Path]] = {}
        count = 0
        for root, depth in dirs:
            for f in _iter_files(root, depth):
                self.by_name.setdefault(f.name.lower(), []).append(f)
                self.by_stem.setdefault(f.stem.lower(), []).append(f)
                self.by_norm.setdefault(_norm(f.stem), []).append(f)
                count += 1
                if count > MAX_FILES:
                    return

    def find(self, reference: str) -> Path | None:
        """Best match for a file name as written in a model (any path style)."""
        name = reference.strip().strip('"').replace("%20", " ")
        # Works for 'C:\\Users\\artist\\tex\\wood.png', '../textures/wood.png', 'wood.png' ...
        base = PureWindowsPath(name).name if "\\" in name else PurePosixPath(name).name
        hits = self.by_name.get(base.lower())
        if hits:
            return hits[0]
        stem = Path(base).stem.lower()
        for f in self.by_stem.get(stem, []):
            if f.suffix.lower() in IMAGE_EXTS:
                return f  # same name, different image format (e.g. .tga -> .png)
        for f in self.by_norm.get(_norm(stem), []):
            if f.suffix.lower() in IMAGE_EXTS:
                return f  # spaces became underscores, e.g. "old leaf C.JPG" -> old_leaf_C.jpeg
        if stem:
            # Renamed on export/download with something in front, e.g. GUNDAM.png ->
            # "変換_～_GUNDAM.png" or "model_GUNDAM.png".
            pat = re.compile(r"(^|[^a-z0-9])" + re.escape(_norm(stem)) + "$")
            hits = [p for s2, ps in self.by_norm.items() if pat.search(s2)
                    for p in ps if p.suffix.lower() in IMAGE_EXTS]
            if hits:
                return min(hits, key=lambda p: len(p.name))
        return None

    def images(self) -> list[Path]:
        return [p for ps in self.by_name.values() for p in ps if p.suffix.lower() in IMAGE_EXTS]

    def guess_base_color(self, material_name: str = "") -> Path | None:
        """A colour texture for a material that lost its texture link, if one is obvious."""
        cands = []
        for p in self.images():
            n = re.sub(r"[-\s]", "_", p.name.lower())  # GUNDAM-N.png -> gundam_n.png
            if any(h in n for h in NOT_COLOR_HINTS):
                continue
            score = 0
            if any(h in n for h in BASE_COLOR_HINTS):
                score += 2
            words = [w for w in re.split(r"[^a-z0-9]+", material_name.lower()) if len(w) > 2]
            score += sum(3 for w in words if w in n)
            cands.append((score, -len(n), p))
        if len(cands) == 1:
            return cands[0][2]  # the only image that isn't a normal/roughness/... map
        cands = [c for c in cands if c[0] >= 2]  # must look like a colour map or match the name
        if not cands:
            return None
        cands.sort(reverse=True)
        if len(cands) > 1 and cands[0][0] == cands[1][0]:
            return None  # several equally likely images: don't guess
        return cands[0][2]


class SearchResolver(FilePathResolver):
    """trimesh resolver that falls back to searching folders by file name."""

    def __init__(self, source: str, index: FileIndex, log=print):
        super().__init__(source)
        self.index = index
        self.log = log

    def get(self, name: str) -> bytes:
        try:
            return super().get(name)
        except Exception:
            found = self.index.find(name)
            if found is None:
                raise
            self.log(f"Found {Path(found).name} for '{name}'")
            return found.read_bytes()


# --------------------------------------------------------------------------
# Inputs that aren't a single model file
# --------------------------------------------------------------------------

def pick_model(folder: Path) -> Path | None:
    files = [f for f in _iter_files(folder, 6) if f.suffix.lower() in MODEL_PRIORITY]
    if not files:
        return None
    # Prefer the best format, then the shallowest and biggest file.
    files.sort(key=lambda f: (MODEL_PRIORITY.index(f.suffix.lower()), len(f.relative_to(folder).parts),
                              -f.stat().st_size))
    return files[0]


def safe_extract(zip_path: Path, dest: Path) -> None:
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if dest not in target.parents and target != dest:
                continue  # skip entries that would escape the folder
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            if target.suffix.lower() == ".zip":  # textures zipped inside the zip
                try:
                    safe_extract(target, target.with_suffix(""))
                except zipfile.BadZipFile:
                    pass


def has_texture_image(material) -> bool:
    """Whether a trimesh material has a real colour texture (not trimesh's 2x2 stand-in
    for an OBJ whose .mtl file is missing)."""
    if material is None:
        return False
    for attr in ("image", "baseColorTexture"):
        img = getattr(material, attr, None)
        if img is not None and min(getattr(img, "size", (0, 0))) > 4:
            return True
    return False


def prepare_input(path: str | Path, work_dir: Path, log=print, roots: list | None = None) -> Path:
    """Turn a model file, a folder or a .zip into the model file to load. The folder
    everything came from is added to ``roots`` (textures may be anywhere in it)."""
    path = Path(path)
    if path.is_dir():
        if roots is not None:
            roots.append(path)
        model = pick_model(path)
        if model is None:
            raise ValueError(f"no 3D model file found in {path}")
        log(f"Using {model.relative_to(path)}")
        return model
    if path.suffix.lower() == ".zip":
        stat = path.stat()
        key = hashlib.sha1(f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:12]
        dest = work_dir / f"{path.stem}_{key}"
        if not dest.is_dir():
            log(f"Unpacking {path.name} ...")
            safe_extract(path, dest)
        return prepare_input(dest, work_dir, log, roots)
    return path
