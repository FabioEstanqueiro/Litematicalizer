"""Block palettes: which blocks may be used and what colour each one is.

Colours come from one of two places:

* the Minecraft client .jar installed on your computer (exact, any version,
  picks up every full, opaque cube block automatically), or
* the bundled table in ``data/blocks.json`` (average colours only, no game
  assets are shipped).
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np

DATA_DIR = Path(__file__).parent / "data"
BUILTIN_PALETTE = DATA_DIR / "blocks.json"
PALETTE_FORMAT = 6  # bump when extraction changes so old caches are ignored
CACHE_DIR = Path(os.environ.get("LITEMATICALIZER_CACHE", Path.home() / ".litematicalizer"))

# Blocks that are full cubes but should never be placed by a converter:
# block entities, technical blocks, mob spawners, silverfish blocks, explosives.
DENY_PATTERNS = [
    r"command_block$", r"^structure_", r"^jigsaw$", r"^barrier$", r"^light$",
    r"spawner$", r"^vault$", r"^infested_", r"^tnt$", r"^test_", r"^crafter$",
    r"^(blast_)?furnace$", r"^smoker$", r"^dispenser$", r"^dropper$", r"^observer$",
    r"^barrel$", r"^jukebox$", r"^beehive$", r"^bee_nest$", r"^chiseled_bookshelf$",
    r"^suspicious_", r"^creaking_heart$", r"^respawn_anchor$", r"^budding_amethyst$",
    r"^reinforced_deepslate$", r"^bedrock$", r"^sculk_catalyst$", r"^sculk_shrieker$",
    r"^(waxed_)?(exposed_|weathered_|oxidized_)?copper_bulb$", r"^redstone_lamp$",
    r"^target$", r"^trial_", r"^decorated_pot$", r"^lodestone$", r"^frosted_ice$",
    r"^dried_ghast$", r"^(sticky_)?piston$",
]
GRAVITY_PATTERNS = [r"^sand$", r"^red_sand$", r"^gravel$", r"concrete_powder$", r"^suspicious_"]
# Blocks that change on their own over time (grass spreads, copper oxidises,
# coral dies out of water). They still work, but you can exclude them.
UNSTABLE_PATTERNS = [
    r"^(exposed_|weathered_)?(cut_|chiseled_)?copper(_block)?$",
    r"^(exposed_|weathered_)?cut_copper_(slab|stairs)$", r"^(brain|bubble|fire|horn|tube)_coral_block$",
    r"^dirt$", r"^sponge$", r"^wet_sponge$", r"^snow_block$",
    r"^(exposed_|weathered_)?copper_trapdoor$",
]


def _matches(name: str, patterns: Iterable[str]) -> bool:
    short = name.split(":", 1)[-1]
    return any(re.search(p, short) for p in patterns)


@dataclass
class Block:
    id: str
    rgb: tuple[int, int, int]
    properties: dict[str, str] = field(default_factory=dict)
    top: tuple[int, int, int] | None = None
    side: tuple[int, int, int] | None = None
    bottom: tuple[int, int, int] | None = None
    textures: dict[str, str] = field(default_factory=dict)  # top/side/bottom -> texture ref
    model: list | None = None  # game model elements (for the 3D preview of detailed blocks)
    shape: str = "full"  # full | slab | stairs | wall | shelf

    @property
    def gravity(self) -> bool:
        return _matches(self.id, GRAVITY_PATTERNS)

    @property
    def unstable(self) -> bool:
        return _matches(self.id, UNSTABLE_PATTERNS)

    def to_json(self) -> dict:
        d = {"id": self.id, "rgb": list(self.rgb)}
        if self.properties:
            d["properties"] = self.properties
        for k in ("top", "side", "bottom"):
            v = getattr(self, k)
            if v is not None and tuple(v) != tuple(self.rgb):
                d[k] = list(v)
        if self.textures:
            d["textures"] = self.textures
        if self.shape != "full":
            d["shape"] = self.shape
        if self.model:
            d["model"] = self.model
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Block":
        return cls(
            id=d["id"],
            rgb=tuple(d["rgb"]),
            properties=dict(d.get("properties", {})),
            top=tuple(d["top"]) if "top" in d else None,
            side=tuple(d["side"]) if "side" in d else None,
            bottom=tuple(d["bottom"]) if "bottom" in d else None,
            textures=dict(d.get("textures", {})),
            shape=d.get("shape", "full"),
            model=d.get("model"),
        )


# --------------------------------------------------------------------------
# Colour maths
# --------------------------------------------------------------------------

def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float64) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, 1.0)
    out = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)
    return np.clip(np.round(out * 255.0), 0, 255)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    lin = srgb_to_linear(rgb)
    m = np.array(
        [[0.4124564, 0.3575761, 0.1804375],
         [0.2126729, 0.7151522, 0.0721750],
         [0.0193339, 0.1191920, 0.9503041]]
    )
    xyz = lin @ m.T
    xyz = xyz / np.array([0.95047, 1.0, 1.08883])
    eps, kappa = 216 / 24389, 24389 / 27
    f = np.where(xyz > eps, np.cbrt(xyz), (kappa * xyz + 16) / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


# --------------------------------------------------------------------------
# Palette
# --------------------------------------------------------------------------

class Palette:
    def __init__(self, blocks: list[Block], source: str = "", data_version: int | None = None):
        if not blocks:
            raise ValueError("palette is empty")
        self.blocks = blocks
        self.source = source  # where the colours came from (jar, folder, json)
        self.data_version = data_version  # the game's DataVersion, when known
        self._lab = srgb_to_lab(np.array([b.rgb for b in blocks], dtype=np.float64))
        self._tree = None

    def __len__(self) -> int:
        return len(self.blocks)

    def filter(
        self,
        allow_gravity: bool = True,
        allow_unstable: bool = True,
        include: Iterable[str] = (),
        exclude: Iterable[str] = (),
        only: Iterable[str] | None = None,
        shapes: Iterable[str] = ("full",),
    ) -> "Palette":
        only = [o if ":" in o else f"minecraft:{o}" for o in (only or [])]
        include, exclude = list(include), list(exclude)
        shapes = set(shapes) | {"full"}
        out = []
        for b in self.blocks:
            if b.shape not in shapes:
                continue
            if only and b.id not in only:
                continue
            if not allow_gravity and b.gravity:
                continue
            if not allow_unstable and b.unstable:
                continue
            if include and not any(re.search(p, b.id) for p in include):
                continue
            if exclude and any(re.search(p, b.id) for p in exclude):
                continue
            out.append(b)
        if not out:
            raise ValueError("no blocks left in the palette after filtering")
        return Palette(out, self.source, self.data_version)

    def shapes(self) -> set[str]:
        return {b.shape for b in self.blocks}

    def match(self, rgb: np.ndarray, shape: str = "full") -> np.ndarray:
        """Index (into ``self.blocks``) of the closest block of ``shape`` for each colour (CIELAB)."""
        from scipy.spatial import cKDTree

        if self._tree is None:
            self._tree = {}
        if shape not in self._tree:
            idx = np.array([i for i, b in enumerate(self.blocks) if b.shape == shape], dtype=np.int64)
            if not len(idx):
                raise ValueError(f"no {shape} blocks in the palette")
            self._tree[shape] = (cKDTree(self._lab[idx]), idx)
        tree, members = self._tree[shape]
        rgb = np.asarray(rgb, dtype=np.float64).reshape(-1, 3)
        if rgb.size == 0:
            return np.zeros(0, dtype=np.int64)
        # Quantise first: many voxels share colours, so look up unique ones.
        q = np.clip(np.round(rgb), 0, 255).astype(np.int64)
        keys = (q[:, 0] << 16) | (q[:, 1] << 8) | q[:, 2]
        uniq, inv = np.unique(keys, return_inverse=True)
        urgb = np.stack([(uniq >> 16) & 255, (uniq >> 8) & 255, uniq & 255], axis=1)
        _, idx = tree.query(srgb_to_lab(urgb))
        return members[np.asarray(idx)][inv]

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps({"source": self.source, "data_version": self.data_version,
                        "blocks": [b.to_json() for b in self.blocks]}, indent=1)
        )

    @classmethod
    def load(cls, path: str | Path) -> "Palette":
        data = json.loads(Path(path).read_text())
        return cls([Block.from_json(d) for d in data["blocks"]], data.get("source", str(path)),
                   data.get("data_version"))

    @classmethod
    def builtin(cls) -> "Palette":
        return cls.load(BUILTIN_PALETTE)


# --------------------------------------------------------------------------
# Extraction from the game's own assets
# --------------------------------------------------------------------------

class _AssetSource:
    """Reads assets/minecraft/... from a client .jar, a resource pack zip or a folder."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._zip = zipfile.ZipFile(self.path) if self.path.is_file() else None
        if self._zip is None:
            root = self.path
            if (root / "assets").is_dir():
                root = root / "assets"
            self._root = root
        self._names = None

    def read(self, rel: str) -> bytes | None:
        if self._zip is not None:
            try:
                return self._zip.read(f"assets/{rel}")
            except KeyError:
                return None
        p = self._root / rel
        return p.read_bytes() if p.is_file() else None

    def data_version(self) -> int | None:
        """The game's DataVersion from version.json (client jars only)."""
        raw = self._zip.read("version.json") if self._zip and "version.json" in self._zip.namelist() else None
        if raw is None:
            return None
        try:
            wv = json.loads(raw).get("world_version")
            return int(wv) if wv is not None else None
        except (ValueError, TypeError):
            return None

    def list_blockstates(self) -> list[str]:
        if self._zip is not None:
            pre = "assets/minecraft/blockstates/"
            return sorted(n[len(pre):-5] for n in self._zip.namelist()
                          if n.startswith(pre) and n.endswith(".json"))
        d = self._root / "minecraft" / "blockstates"
        return sorted(p.stem for p in d.glob("*.json"))


def _norm(ref: str) -> tuple[str, str]:
    ns, _, path = ref.partition(":") if ":" in ref else ("minecraft", "", ref)
    return ns, path


def _json(src: _AssetSource, rel: str):
    raw = src.read(rel)
    return None if raw is None else json.loads(raw)


def _resolve_model(src: _AssetSource, ref: str, cache: dict) -> dict | None:
    """Return {'textures': merged, 'elements': [...] } following parents."""
    if ref in cache:
        return cache[ref]
    ns, path = _norm(ref)
    if path.startswith("builtin/"):
        cache[ref] = None
        return None
    model = _json(src, f"{ns}/models/{path}.json")
    if model is None:
        cache[ref] = None
        return None
    parent = _resolve_model(src, model["parent"], cache) if "parent" in model else None
    textures = dict(parent["textures"]) if parent else {}
    textures.update(model.get("textures", {}))
    elements = model.get("elements", parent["elements"] if parent else None)
    out = {"textures": textures, "elements": elements}
    cache[ref] = out
    return out


def _texture_ref(value) -> tuple[str | None, bool]:
    """Texture entries are strings, or (since 26.x) {"sprite": ..., "force_translucent": ...}."""
    if isinstance(value, dict):
        return value.get("sprite"), bool(value.get("force_translucent", False))
    if isinstance(value, str):
        return value, False
    return None, False


def _resolve_texture(textures: dict, ref) -> str | None:
    """Follow '#name' references to a texture path; None if missing or translucent."""
    ref, translucent = _texture_ref(ref)
    seen = 0
    while ref is not None and ref.startswith("#"):
        ref, translucent = _texture_ref(textures.get(ref[1:]))
        seen += 1
        if seen > 16:
            return None
    return None if translucent else ref


def _is_full_cube(elements) -> bool:
    if not elements or len(elements) != 1:
        return False
    e = elements[0]
    if list(e.get("from", [])) != [0, 0, 0] or list(e.get("to", [])) != [16, 16, 16]:
        return False
    faces = e.get("faces", {})
    if set(faces) != {"down", "up", "north", "south", "east", "west"}:
        return False
    return not any("tintindex" in f for f in faces.values())


def _texture_color(src: _AssetSource, ref: str, cache: dict):
    """Mean linear-light colour of an opaque texture, or None if it has transparency."""
    if ref in cache:
        return cache[ref]
    from PIL import Image

    ns, path = _norm(ref)
    raw = src.read(f"{ns}/textures/{path}.png")
    result = None
    if raw is not None:
        img = np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA"))
        h, w = img.shape[:2]
        if h > w:  # animated strip: use the first frame
            img = img[:w]
        if img[..., 3].min() == 255:
            result = srgb_to_linear(img[..., :3].reshape(-1, 3)).mean(axis=0)
    cache[ref] = result
    return result


def _pick_variant(variants: dict) -> tuple[str, dict]:
    keys = list(variants)
    for pref in ("", "axis=y"):
        if pref in variants:
            return pref, variants[pref]
    return keys[0], variants[keys[0]]


def extract_palette(asset_path: str | Path, namespace: str = "minecraft", log=lambda *_: None) -> Palette:
    """Build a palette of every full, opaque, untinted cube block in the assets."""
    src = _AssetSource(asset_path)
    model_cache: dict = {}
    tex_cache: dict = {}
    blocks: list[Block] = []
    for name in src.list_blockstates():
        block_id = f"{namespace}:{name}"
        if _matches(block_id, DENY_PATTERNS):
            continue
        try:
            block = _extract_block(src, namespace, name, model_cache, tex_cache)
        except Exception as exc:  # unknown format quirks: skip the block, keep going
            log(f"Skipped {block_id}: {exc}")
            continue
        if block is not None:
            blocks.append(block)
    return Palette(blocks, source=str(asset_path), data_version=src.data_version())


# Default states used for the colour of each shaped block family.
_SHAPE_VARIANTS = {
    "slab": "type=bottom",
    "stairs": "facing=east,half=bottom,shape=straight",
    "trapdoor": "facing=north,half=bottom,open=false",
    "button": "face=floor,facing=north,powered=false",
}


def _shaped_model_ref(state: dict, name: str) -> tuple[str, str] | None:
    """(shape, model ref) for slabs, stairs, walls, shelves, trapdoors, fences and buttons."""
    variants = state.get("variants", {})
    for shape, key in _SHAPE_VARIANTS.items():
        if name.endswith(f"_{shape}") and key in variants:
            v = variants[key]
            return shape, (v[0] if isinstance(v, list) else v)["model"]
    if name.endswith("_shelf") and "multipart" in state:
        for part in state["multipart"]:
            if part.get("when") == {"facing": "north"}:
                apply = part["apply"]
                return "shelf", (apply[0] if isinstance(apply, list) else apply)["model"]
    if name.endswith("_fence") and "multipart" in state:
        for part in state["multipart"]:
            if "when" not in part:  # the centre post
                apply = part["apply"]
                return "fence", (apply[0] if isinstance(apply, list) else apply)["model"]
    if name.endswith("_wall") and "multipart" in state:
        for part in state["multipart"]:
            if part.get("when") == {"up": "true"}:
                apply = part["apply"]
                return "wall", (apply[0] if isinstance(apply, list) else apply)["model"]
    return None


def _texture_color_cutout(src: _AssetSource, ref: str):
    """Mean colour of the visible (non-transparent) pixels of a texture."""
    from PIL import Image

    ns, path = _norm(ref)
    raw = src.read(f"{ns}/textures/{path}.png")
    if raw is None:
        return None
    img = np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA"))
    if img.shape[0] > img.shape[1]:
        img = img[: img.shape[1]]
    px = img[img[..., 3] > 127][:, :3]
    return srgb_to_linear(px).mean(axis=0) if len(px) else None


def _when_matches(cond: dict, state: dict) -> bool:
    if "AND" in cond:
        return all(_when_matches(c, state) for c in cond["AND"])
    if "OR" in cond:
        return any(_when_matches(c, state) for c in cond["OR"])
    return all(state.get(k) in str(v).split("|") for k, v in cond.items())


def _multipart_elements(src, blockstate: dict, state: dict, model_cache) -> list:
    """Model elements (textures resolved) of a multipart block in ``state``, unrotated parts only."""
    out = []
    for part in blockstate.get("multipart", []):
        if "when" in part and not _when_matches(part["when"], state):
            continue
        apply = part["apply"][0] if isinstance(part["apply"], list) else part["apply"]
        if apply.get("x") or apply.get("y"):
            continue
        model = _resolve_model(src, apply["model"], model_cache)
        for el in (model or {}).get("elements") or []:
            faces = {}
            for face, spec in el.get("faces", {}).items():
                tex = _resolve_texture(model["textures"], spec.get("texture"))
                if tex:
                    faces[face] = {"uv": spec.get("uv"), "texture": tex}
            out.append({"from": el["from"], "to": el["to"], "faces": faces})
    return out


def _extract_shaped(src, block_id, shape, model_ref, model_cache, tex_cache, blockstate=None):
    """Colour of a slab / stairs / wall / shelf: average of all its (opaque, untinted) faces."""
    model = _resolve_model(src, model_ref, model_cache)
    if model is None or not model["elements"]:
        return None
    if shape == "shelf":
        # Shelf textures are a cut-out sheet (with see-through gaps): use their visible pixels.
        tex = _resolve_texture(model["textures"], "#all")
        col = _texture_color_cutout(src, tex) if tex else None
        if col is None:
            return None
        c = tuple(int(v) for v in linear_to_srgb(col))
        # The shelf texture is a sheet of parts, so the preview draws the real model.
        elements = _multipart_elements(src, blockstate or {}, {
            "facing": "north", "powered": "false", "side_chain": "unconnected", "waterlogged": "false"}, model_cache)
        return Block(block_id, c, {}, c, c, c, shape="shelf", model=elements or None)
    if shape == "trapdoor":
        # Trapdoor textures often have holes (oak, iron...): use their visible pixels.
        tex = _resolve_texture(model["textures"], "#texture")
        col = _texture_color_cutout(src, tex) if tex else None
        if col is None:
            return None
        c = tuple(int(v) for v in linear_to_srgb(col))
        return Block(block_id, c, {}, c, c, c, textures={"top": tex, "side": tex, "bottom": tex}, shape=shape)
    by_dir: dict[str, list] = {"up": [], "down": [], "side": []}
    texs: dict[str, str] = {}
    for el in model["elements"]:
        for face, spec in el.get("faces", {}).items():
            if "tintindex" in spec:
                return None
            tex = _resolve_texture(model["textures"], spec.get("texture"))
            col = _texture_color(src, tex, tex_cache) if tex else None
            if col is None:
                return None
            key = face if face in ("up", "down") else "side"
            by_dir[key].append(col)
            texs.setdefault(key, tex)
    if not by_dir["side"]:
        return None
    to8 = lambda c: tuple(int(v) for v in linear_to_srgb(c))  # noqa: E731
    allc = by_dir["up"] + by_dir["down"] + by_dir["side"]
    top = np.mean(by_dir["up"] or by_dir["side"], axis=0)
    bottom = np.mean(by_dir["down"] or by_dir["side"], axis=0)
    return Block(block_id, to8(np.mean(allc, axis=0)), {}, to8(top), to8(np.mean(by_dir["side"], axis=0)),
                 to8(bottom), textures={"top": texs.get("up", texs["side"]), "side": texs["side"],
                                        "bottom": texs.get("down", texs["side"])}, shape=shape)


def _extract_block(src, namespace, name, model_cache, tex_cache):
    block_id = f"{namespace}:{name}"
    state = _json(src, f"{namespace}/blockstates/{name}.json")
    if not state:
        return None
    shaped = _shaped_model_ref(state, name)
    if shaped is not None:
        return _extract_shaped(src, block_id, shaped[0], shaped[1], model_cache, tex_cache, state)
    if "variants" not in state:
        return None
    key, variant = _pick_variant(state["variants"])
    if isinstance(variant, list):
        variant = variant[0]
    model = _resolve_model(src, variant["model"], model_cache)
    if model is None or not _is_full_cube(model["elements"]):
        return None
    faces = model["elements"][0]["faces"]
    cols, texs = {}, {}
    for face, spec in faces.items():
        tex = _resolve_texture(model["textures"], spec.get("texture"))
        col = _texture_color(src, tex, tex_cache) if tex else None
        if col is None:
            return None  # missing, translucent or see-through texture
        cols[face], texs[face] = col, tex
    props = dict(kv.split("=", 1) for kv in key.split(",") if "=" in kv)
    side = np.mean([cols[f] for f in ("north", "south", "east", "west")], axis=0)
    mean = np.mean(list(cols.values()), axis=0)
    to8 = lambda c: tuple(int(v) for v in linear_to_srgb(c))  # noqa: E731
    return Block(block_id, to8(mean), props, to8(cols["up"]), to8(side), to8(cols["down"]),
                 textures={"top": texs["up"], "side": texs["north"], "bottom": texs["down"]})


# --------------------------------------------------------------------------
# Finding the installed game
# --------------------------------------------------------------------------

def _version_key(name: str):
    return [int(p) if p.isdigit() else -1 for p in re.split(r"[.\-_ ]", name)]


def find_minecraft_jars() -> list[Path]:
    """Vanilla client jars found in the usual launcher folders, newest first."""
    home = Path.home()
    roots = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / ".minecraft" / "versions")
    roots += [
        home / "AppData" / "Roaming" / ".minecraft" / "versions",
        home / "Library" / "Application Support" / "minecraft" / "versions",
        home / ".minecraft" / "versions",
        home / "curseforge" / "minecraft" / "Install" / "versions",
        home / ".var" / "app" / "com.mojang.Minecraft" / ".minecraft" / "versions",
    ]
    found = {}
    for root in roots:
        if not root.is_dir():
            continue
        for d in root.iterdir():
            jar = d / f"{d.name}.jar"
            # Only plain release versions like 1.21.4 (skip snapshots/modloaders).
            if jar.is_file() and re.fullmatch(r"\d+\.\d+(\.\d+)?", d.name):
                found.setdefault(d.name, jar)
    return [found[k] for k in sorted(found, key=_version_key, reverse=True)]


def load_palette(source: str | None = "auto", log=print) -> Palette:
    """``source``: 'auto', 'builtin', a .jar / resource-pack zip / folder, or a palette .json."""
    if source in (None, "", "builtin"):
        return Palette.builtin()
    if source == "auto":
        jars = find_minecraft_jars()
        if not jars:
            log("No Minecraft install found; using the bundled block colours.")
            return Palette.builtin()
        source = str(jars[0])
    p = Path(source)
    if p.suffix.lower() == ".json":
        return Palette.load(p)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    stat = p.stat()
    cache = CACHE_DIR / f"palette_v{PALETTE_FORMAT}_{p.stem}_{int(stat.st_mtime)}.json"
    if cache.is_file():
        return Palette.load(cache)
    log(f"Reading block textures from {p} ...")
    pal = extract_palette(p, log=log)
    try:
        pal.save(cache)
    except OSError:
        pass
    log(f"Found {len(pal)} usable blocks.")
    return pal


def read_texture(asset_path: str | Path, ref: str) -> bytes | None:
    """PNG bytes of a texture (first animation frame) from a jar / pack / folder."""
    from PIL import Image

    ns, path = _norm(ref)
    raw = _asset_source(asset_path).read(f"{ns}/textures/{path}.png")
    if raw is None:
        return None
    img = Image.open(io.BytesIO(raw)).convert("RGBA")
    if img.height > img.width:
        img = img.crop((0, 0, img.width, img.width))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


_SOURCES: dict[str, _AssetSource] = {}


def _asset_source(path) -> _AssetSource:
    key = str(path)
    if key not in _SOURCES:
        _SOURCES[key] = _AssetSource(path)
    return _SOURCES[key]
