"""Use an installed Blender to turn .blend / .fbx (and friends) into .glb."""

from __future__ import annotations

import glob
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from .palette import CACHE_DIR

BLENDER_FORMATS = {".blend", ".fbx", ".x3d", ".wrl", ".abc", ".usd", ".usda", ".usdc", ".usdz"}

_SCRIPT = r'''
import os, re, sys, bpy
args = sys.argv[sys.argv.index("--") + 1:]
src, out, search = args[0], args[1], args[2:]
ext = src.lower().rsplit(".", 1)[-1]
if ext != "blend":
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext == "fbx":
        bpy.ops.import_scene.fbx(filepath=src)
    elif ext in ("x3d", "wrl"):
        bpy.ops.import_scene.x3d(filepath=src)
    elif ext == "abc":
        bpy.ops.wm.alembic_import(filepath=src)
    else:
        bpy.ops.wm.usd_import(filepath=src)

# ---- relink textures that aren't where the file says (same rules as textures.py)
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".dds", ".psd", ".gif")
files = []
for root in search:
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath[len(root):].count(os.sep) >= 4:
            dirnames[:] = []
        files += [os.path.join(dirpath, f) for f in filenames if f.lower().endswith(IMAGE_EXTS)]

def find(ref):
    base = re.split(r"[\\/]", ref)[-1]
    stem = os.path.splitext(base)[0].lower()
    if not stem:
        return None
    norm = lambda s: re.sub(r"[\s\-_.]+", "_", s).strip("_")
    by = lambda test: [f for f in files if test(os.path.basename(f).lower(), os.path.splitext(os.path.basename(f))[0].lower())]
    for hits in (by(lambda n, s: n == base.lower()),
                 by(lambda n, s: s == stem),
                 by(lambda n, s: norm(s) == norm(stem)),
                 by(lambda n, s: re.search(r"(^|[^a-z0-9])" + re.escape(norm(stem)) + "$", norm(s)) is not None)):
        if hits:
            return sorted(hits, key=len)[0]
    return None

for img in bpy.data.images:
    if img.source not in ("FILE", "SEQUENCE") or img.packed_file is not None:
        continue
    path = bpy.path.abspath(img.filepath) if img.filepath else ""
    if path and os.path.exists(path):
        continue
    found = find(img.filepath or img.name)
    if found:
        print("LITEMATICALIZER_RELINK", (img.filepath or img.name), "=>", os.path.basename(found))
        img.filepath = found
        try:
            img.reload()
        except Exception:
            pass
    else:
        print("LITEMATICALIZER_MISSING", img.filepath or img.name)
# ---- materials whose colour texture was never linked (only normal/roughness/... maps are):
# find the colour map of the same texture set, e.g. Wall_of_bricks_Normal.png ->
# Wall_of_bricks_BaseColor.png, and link it.
MAP_WORDS = r"(normal|nrm|nor|metallic|metalness|metal|roughness|rough|ao|ambient_?occlusion|occlusion|height|" \
            r"displacement|disp|bump|specular|spec|gloss|glossiness|emissive|emission|opacity|alpha|orm|arm|mask|[nmr])"
COLOR_WORDS = ("basecolor", "base_color", "albedo", "diffuse", "diff", "color", "colour", "col", "bc", "d", "c")

def colour_map_for(image_path):
    stem = os.path.splitext(os.path.basename(image_path))[0]
    m = re.match(r"^(.*?)[\s_\-.]*" + MAP_WORDS + r"$", stem, re.I)
    if not m or not m.group(1):
        return None
    prefix = re.sub(r"[\s\-_.]+", "_", m.group(1).lower()).strip("_")
    by_norm = {re.sub(r"[\s\-_.]+", "_", os.path.splitext(os.path.basename(f))[0].lower()).strip("_"): f for f in files}
    for word in COLOR_WORDS:
        hit = by_norm.get(prefix + "_" + word) or by_norm.get(prefix + word)
        if hit:
            return hit
    return None

def image_node_behind(socket):
    node = socket.links[0].from_node if socket.is_linked else None
    for _ in range(6):
        if node is None or node.type == "TEX_IMAGE":
            return node
        linked = [i for i in node.inputs if i.is_linked]
        node = linked[0].links[0].from_node if linked else None
    return None

for mat in bpy.data.materials:
    if not mat.use_nodes or not mat.node_tree:
        continue
    for bsdf in [n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"]:
        base = bsdf.inputs.get("Base Color")
        if base is None or base.is_linked:
            continue
        others = [image_node_behind(i) for i in bsdf.inputs if i.is_linked]
        others = [n for n in others if n is not None and n.image is not None]
        found = None
        for node in others:
            found = colour_map_for(bpy.path.abspath(node.image.filepath) or node.image.name)
            if found:
                break
        if not found:
            continue
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(found, check_existing=True)
        if others[0].inputs["Vector"].is_linked:  # same UV map / mapping as the other maps
            mat.node_tree.links.new(others[0].inputs["Vector"].links[0].from_socket, tex.inputs["Vector"])
        mat.node_tree.links.new(tex.outputs["Color"], base)
        print("LITEMATICALIZER_BASECOLOR", mat.name, "=>", os.path.basename(found))

try:
    bpy.ops.file.unpack_all(method="USE_LOCAL")
except Exception:
    pass
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_apply=True,
                          use_visible=True)
'''


class BlenderNotFound(RuntimeError):
    pass


def find_blender() -> str | None:
    env = os.environ.get("BLENDER")
    if env and Path(env).is_file():
        return env
    found = shutil.which("blender")
    if found:
        return found
    patterns = [
        r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
        r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Blender Foundation\Blender*\blender.exe"),
        "/Applications/Blender.app/Contents/MacOS/Blender",
        "/usr/bin/blender", "/snap/bin/blender",
    ]
    hits = []
    for pat in patterns:
        hits += glob.glob(pat)
    # Newest version folder last when sorted; prefer it.
    return sorted(hits)[-1] if hits else None


def convert_with_blender(path: str | Path, log=print, search_dirs=()) -> Path:
    """Export ``path`` to a cached .glb with Blender and return the .glb path."""
    path = Path(path)
    blender = find_blender()
    if not blender:
        raise BlenderNotFound(
            f"{path.suffix} files need Blender to read them, and Blender wasn't found. "
            "Install Blender (blender.org), set the BLENDER environment variable to blender.exe, "
            "or export the model as .glb from Blender (File > Export > glTF 2.0) and open that."
        )
    stat = path.stat()
    key = hashlib.sha1(f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{list(search_dirs)}|{_SCRIPT}".encode()).hexdigest()[:16]
    out_dir = CACHE_DIR / "blender"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{path.stem}_{key}.glb"
    if out.is_file():
        return out
    script = out_dir / "export_glb.py"
    script.write_text(_SCRIPT)
    log(f"Converting {path.name} with Blender ...")
    proc = subprocess.run(
        [blender, "--background", str(path) if path.suffix.lower() == ".blend" else "--factory-startup",
         "--python", str(script), "--", str(path), str(out), *[str(d) for d in search_dirs]],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for line in (proc.stdout or "").splitlines():
        if line.startswith("LITEMATICALIZER_RELINK "):
            log("Found texture: " + line.split(" ", 1)[1])
        elif line.startswith("LITEMATICALIZER_BASECOLOR "):
            mat, _, img = line.split(" ", 1)[1].rpartition(" => ")
            log(f"Material '{mat}' had no colour texture linked; using {img}")
        elif line.startswith("LITEMATICALIZER_MISSING "):
            log("Texture not found: " + line.split(" ", 1)[1])
    if proc.returncode != 0 or not out.is_file():
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
        raise RuntimeError(f"Blender could not export {path.name}:\n{tail}")
    return out
