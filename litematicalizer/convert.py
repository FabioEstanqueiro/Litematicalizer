"""End-to-end conversion: model file -> .litematic."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .litematic import DEFAULT_DATA_VERSION, write_litematic
from .palette import Palette, linear_to_srgb, load_palette, srgb_to_lab, srgb_to_linear
from .shapes import NEIGHBOUR, OPPOSITE, block_boxes, candidate_shapes, classify, wall_connections

SHAPE_KINDS = ("slab", "stairs", "wall", "shelf", "trapdoor", "fence")  # placed via the sub-cell patterns
DETAIL_KINDS = ("shelf", "trapdoor", "fence")  # few colours: only used when the colour is close
from .voxelize import VoxelGrid, fill_interior, load_meshes, nearest_surface_colors, voxelize


@dataclass
class ConvertOptions:
    size: int = 64
    axis: str = "max"  # which dimension `size` applies to: max, x, y, z
    up: str = "y"  # model's up axis: y, z, x, -y, -z, -x
    fill: str = "none"  # none | match | <block id>
    palette: str = "auto"  # auto | builtin | path to .jar / folder / palette .json
    allow_gravity: bool = False
    allow_unstable: bool = True
    include: list[str] = field(default_factory=list)  # regexes; keep only matching ids
    exclude: list[str] = field(default_factory=list)  # regexes; drop matching ids
    only: list[str] = field(default_factory=list)  # exact ids
    samples_per_block: float = 2.0
    shapes: list[str] = field(default_factory=list)  # extra shapes: slab, stairs, wall, shelf, trapdoor, fence, button
    # Shelves, trapdoors, fences and buttons only come in a few colours. Use one only if its
    # colour is within this much (CIELAB) of the best full block's.
    detail_tolerance: float = 12.0
    texture_dirs: list[str] = field(default_factory=list)  # extra folders to search for textures
    name: str | None = None
    author: str = "Litematicalizer"
    data_version: int | None = None  # None: from the Minecraft jar, else DEFAULT_DATA_VERSION
    preview: bool = True


@dataclass
class ConvertResult:
    output: Path
    size: tuple[int, int, int]
    total_blocks: int
    block_counts: dict[str, int]
    preview: Path | None = None
    blocks: np.ndarray | None = None  # [x, y, z] indices into `entries`
    entries: list | None = None  # litematic palette: (id, properties)
    palette: Palette | None = None  # the filtered block palette that was used
    boxes: dict | None = None  # entry index -> preview boxes, for non-full shapes


def _id(block_id: str) -> str:
    return block_id if ":" in block_id else f"minecraft:{block_id}"


def build_blocks(grid, pal: Palette, opts: ConvertOptions, log=print):
    """Return ([x,y,z] palette indices, litematic palette list, sRGB colours used)."""
    shape = grid.shape
    out = np.zeros(shape, dtype=np.int32)  # 0 = air
    entries: list[tuple[str, dict]] = [("minecraft:air", {})]
    lookup: dict[tuple, int] = {}

    def index_of(block_id: str, props: dict) -> int:
        key = (block_id, tuple(sorted(props.items())))
        if key not in lookup:
            lookup[key] = len(entries)
            entries.append((block_id, props))
        return lookup[key]

    shell = grid.occupied
    colors = {"shell": grid.colors[shell]}
    interior = None
    if opts.fill != "none":
        interior = fill_interior(grid)
        log(f"Interior: {int(interior.sum())} blocks")

    # Match shell colours to blocks.
    choice = pal.match(colors["shell"])
    pal_to_entry = np.array(
        [index_of(b.id, b.properties) for b in pal.blocks], dtype=np.int32
    ) if len(pal) else np.zeros(0, np.int32)
    out[shell] = pal_to_entry[choice]

    if interior is not None and interior.any():
        if opts.fill == "match":
            inner = nearest_surface_colors(grid, interior)
            out[interior] = pal_to_entry[pal.match(inner)]
        else:
            out[interior] = index_of(_id(opts.fill), {})

    # Drop palette entries that ended up unused and compact indices.
    used = np.unique(out)
    remap = np.zeros(len(entries), dtype=np.int32)
    remap[used] = np.arange(len(used))
    if used[0] != 0:  # keep air at index 0 even if the box is full
        used = np.concatenate([[0], used])
        remap[used] = np.arange(len(used))
    out = remap[out]
    entries = [entries[i] for i in used]
    rgb_of = {b.id: b.rgb for b in pal.blocks}
    return out, entries, rgb_of


def build_shaped_blocks(grid2: VoxelGrid, pal: Palette, opts: ConvertOptions, log=print):
    """Like :func:`build_blocks`, from a grid at twice the resolution, using slabs/stairs/walls."""
    from scipy import ndimage

    kinds_enabled = [k for k in opts.shapes if k in pal.shapes()]
    shapes = candidate_shapes(kinds_enabled)

    # Solid occupancy at sub-block resolution (closed meshes get their inside filled).
    hits = grid2.occupied
    solid2 = ndimage.binary_fill_holes(hits)
    pad = [(0, (-n) % 2) for n in solid2.shape]
    solid2 = np.pad(solid2, pad)
    hits = np.pad(hits, pad)
    lin = np.pad(srgb_to_linear(grid2.colors) * grid2.occupied[..., None], pad + [(0, 0)])
    bx, by, bz = (n // 2 for n in solid2.shape)

    def blocks_of(a):  # (2X, 2Y, 2Z, ...) -> (X, Y, Z, 2, 2, 2, ...)
        a = a.reshape(bx, 2, by, 2, bz, 2, *a.shape[3:])
        return np.moveaxis(a, (1, 3, 5), (3, 4, 5))

    patterns = blocks_of(solid2).reshape(bx, by, bz, 8)
    choice = classify(patterns.reshape(-1, 8), shapes).reshape(bx, by, bz)
    kind_names = np.array([s.kind for s in shapes])
    kinds = kind_names[choice]
    # A wall or fence post only makes sense as part of a free-standing pole: keep posts
    # that have another post directly above or below and nothing but air or posts beside
    # them (on the edge of a round body they would just stick out as spikes). The rest
    # become air.
    walls = (kinds == "wall") | (kinds == "fence")
    if walls.any():
        lone = walls & ~(np.pad(walls, ((0, 0), (0, 1), (0, 0)))[:, 1:] | np.pad(walls, ((0, 0), (1, 0), (0, 0)))[:, :-1])
        pf = np.pad(~np.isin(kinds, ("air", "wall", "fence")), 1)
        beside = np.zeros_like(walls)
        for ax in (0, 2):
            for sh in (-1, 1):
                beside |= np.roll(pf, sh, axis=ax)[1:-1, 1:-1, 1:-1]
        lone |= walls & beside
        air_idx = next(i for i, sh in enumerate(shapes) if sh.kind == "air")
        choice[lone] = air_idx
        kinds = kind_names[choice]

    # Don't punch holes: a block the surface passes through may only turn into air when
    # a full block next to it backs it up (the edge of a solid body). Thin shells (open
    # meshes, visors, leaves...) keep their blocks, using the closest non-air shape.
    nhit = blocks_of(hits).reshape(bx, by, bz, 8).sum(-1)
    full_now = kinds == "full"
    p_full = np.pad(full_now, 1)
    backed = np.zeros_like(full_now)
    for ax in range(3):
        for sh in (-1, 1):
            backed |= np.roll(p_full, sh, axis=ax)[1:-1, 1:-1, 1:-1]
    promote = (kinds == "air") & (nhit > 0) & ~backed
    if promote.any():
        # (not posts: the pole filter above already decided where those go)
        solid_shapes = [i for i, sh in enumerate(shapes) if sh.kind not in ("air", "wall", "fence")]
        sub = classify(patterns[promote], [shapes[i] for i in solid_shapes])
        choice[promote] = np.array(solid_shapes)[sub]
        kinds = kind_names[choice]

    # Free-standing thin sheets (nothing on either side of the panel) become trapdoors:
    # 3 pixels thick instead of a half block.
    if "trapdoor" in kinds_enabled:
        trap_of = {sh.mask: i for i, sh in enumerate(shapes) if sh.kind == "trapdoor"}
        sheet = np.isin(kinds, ("slab", "shelf", "trapdoor"))
        air = np.pad(kinds == "air", 1, constant_values=True)
        xs, ys, zs = np.nonzero(sheet)
        for x, y, z in zip(xs, ys, zs):
            sh = shapes[choice[x, y, z]]
            props = dict(sh.props)
            if sh.kind == "slab" or props.get("open") == "false":
                axis = (0, 1, 0)
            else:
                axis = tuple(abs(v) for v in NEIGHBOUR[props["facing"]])
            ax, ay, az = axis
            if air[x + 1 + ax, y + 1 + ay, z + 1 + az] and air[x + 1 - ax, y + 1 - ay, z + 1 - az]:
                choice[x, y, z] = trap_of[sh.mask]
        kinds = kind_names[choice]

    csum = blocks_of(lin).reshape(bx, by, bz, 8, 3).sum(3)
    colors = np.zeros((bx, by, bz, 3), dtype=np.uint8)
    has = nhit > 0
    colors[has] = linear_to_srgb(csum[has] / nhit[has][:, None]).astype(np.uint8)
    occupied = kinds != "air"
    if (occupied & ~has).any():  # blocks with no samples of their own: nearest coloured block
        _, inds = ndimage.distance_transform_edt(~has, return_indices=True)
        miss = occupied & ~has
        colors[miss] = colors[tuple(i[miss] for i in inds)]

    # Hollow out: full blocks whose six neighbours are all full are "inside".
    full = kinds == "full"
    p = np.pad(full, 1)
    inside = full.copy()
    for ax in range(3):
        for sh in (-1, 1):
            inside &= np.roll(p, sh, axis=ax)[1:-1, 1:-1, 1:-1]

    # Shelves, trapdoors and fences only come in a few (mostly wood) colours. Where none
    # is close to the wanted colour, the shape it would have been without them looks
    # better than a thin part in the wrong colour.
    lab = srgb_to_lab(np.array([b.rgb for b in pal.blocks], dtype=np.float64))
    fallback = [i for i, sh in enumerate(shapes) if sh.kind not in DETAIL_KINDS + ("air",)]
    for kind in DETAIL_KINDS:
        sel = (kinds == kind) & ~inside
        if not sel.any():
            continue
        target = srgb_to_lab(colors[sel].astype(np.float64))
        d_kind = np.linalg.norm(target - lab[pal.match(colors[sel], shape=kind)], axis=1)
        d_full = np.linalg.norm(target - lab[pal.match(colors[sel], shape="full")], axis=1)
        bad = d_kind > d_full + opts.detail_tolerance
        if bad.any():
            xs, ys, zs = np.nonzero(sel)
            xs, ys, zs = xs[bad], ys[bad], zs[bad]
            sub = classify(patterns[xs, ys, zs], [shapes[i] for i in fallback])
            choice[xs, ys, zs] = np.array(fallback)[sub]
            kinds = kind_names[choice]
        log(f"{kind.capitalize()}: {int((~bad).sum())} used, {int(bad.sum())} swapped (no block in a close enough colour)")

    # Buttons: a bump of a single sub-cell on a flat stretch of a full block's surface
    # (air all around it), so they show real details rather than noise on curved surfaces.
    buttons: dict[tuple, dict] = {}
    if "button" in opts.shapes and "button" in pal.shapes():
        full = kinds == "full"
        pf = np.pad(full, 1)
        pa = np.pad(kinds == "air", 1, constant_values=True)
        count = patterns.sum(-1)
        cand = (kinds == "air") & (count == 1) & (nhit > 0)
        cells = patterns.reshape(bx, by, bz, 2, 2, 2)
        for x, y, z in zip(*np.nonzero(cand)):
            dx, dy, dz = (int(v[0]) for v in np.nonzero(cells[x, y, z]))
            at = lambda ox, oy, oz: pf[x + 1 + ox, y + 1 + oy, z + 1 + oz]  # noqa: E731
            if dy == 0 and at(0, -1, 0):
                props = {"face": "floor", "facing": "north"}
            else:
                wall = None
                for side, (ox, oy, oz) in NEIGHBOUR.items():
                    touches = (ox == -1 and dx == 0) or (ox == 1 and dx == 1) or (oz == -1 and dz == 0) or (oz == 1 and dz == 1)
                    if touches and at(ox, oy, oz):
                        wall = OPPOSITE[side]  # points away from the block it sits on
                        break
                if wall:
                    props = {"face": "wall", "facing": wall}
                elif dy == 1 and at(0, 1, 0):
                    props = {"face": "ceiling", "facing": "north"}
                else:
                    continue
            if props["face"] == "wall":
                ox, _, oz = NEIGHBOUR[props["facing"]]
                around = [(0, 1, 0), (0, -1, 0), (abs(oz), 0, abs(ox)), (-abs(oz), 0, -abs(ox))]
            else:
                around = [(1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1)]
            if not all(pa[x + 1 + ox, y + 1 + oy, z + 1 + oz] for ox, oy, oz in around):
                continue
            buttons[(x, y, z)] = {**props, "powered": "false"}
        if buttons:
            pos = tuple(np.array(list(buttons)).T)
            target = srgb_to_lab(colors[pos].astype(np.float64))
            d_b = np.linalg.norm(target - lab[pal.match(colors[pos], shape="button")], axis=1)
            d_f = np.linalg.norm(target - lab[pal.match(colors[pos], shape="full")], axis=1)
            for key, ok in zip(list(buttons), d_b <= d_f + opts.detail_tolerance):
                if not ok:
                    del buttons[key]

    log(f"Shapes: " + ", ".join(f"{int((kinds == k).sum())} {k}" for k in ("full",) + SHAPE_KINDS
                                 if (kinds == k).any()) + (f", {len(buttons)} button" if buttons else ""))

    entries: list[tuple[str, dict]] = [("minecraft:air", {})]
    lookup: dict[tuple, int] = {}
    boxes: dict[int, list] = {}

    def index_of(block_id, props, kind="full"):
        key = (block_id, tuple(sorted(props.items())))
        if key not in lookup:
            lookup[key] = len(entries)
            entries.append((block_id, dict(props)))
            if kind != "full":
                boxes[lookup[key]] = block_boxes(kind, props)
        return lookup[key]

    out = np.zeros((bx, by, bz), dtype=np.int32)
    surface = occupied & ~inside
    conns, posts = {}, {}
    for kind in ("wall", "fence"):
        sel = kinds == kind
        if sel.any():
            conns[kind] = wall_connections(kinds, sel, kind)
            posts[kind] = {tuple(p): i for i, p in enumerate(zip(*np.nonzero(sel)))}

    for kind in ("full",) + SHAPE_KINDS:
        sel = surface & (kinds == kind)
        if not sel.any():
            continue
        pick = pal.match(colors[sel], shape=kind)
        xs, ys, zs = np.nonzero(sel)
        cand = choice[sel]
        for x, y, z, bi, ci in zip(xs, ys, zs, pick, cand):
            props = dict(shapes[ci].props)
            if kind == "wall":
                k = posts["wall"][(x, y, z)]
                props = {d: ("low" if conns["wall"][d][k] else "none") for d in ("north", "east", "south", "west")}
                props.update({"up": "true", "waterlogged": "false"})
            elif kind == "fence":
                k = posts["fence"][(x, y, z)]
                props = {d: ("true" if conns["fence"][d][k] else "false") for d in ("north", "east", "south", "west")}
                props["waterlogged"] = "false"
            out[x, y, z] = index_of(pal.blocks[bi].id, props, kind)
    if buttons:
        keys = list(buttons)
        pick = pal.match(colors[tuple(np.array(keys).T)], shape="button")
        for (x, y, z), bi in zip(keys, pick):
            out[x, y, z] = index_of(pal.blocks[bi].id, buttons[(x, y, z)], "button")

    if inside.any() and opts.fill != "none":
        if opts.fill == "match":
            pick = pal.match(colors[inside], shape="full")
            out[inside] = [index_of(pal.blocks[i].id, {}) for i in pick]
        else:
            out[inside] = index_of(_id(opts.fill), {})
    rgb_of = {b.id: b.rgb for b in pal.blocks}
    return out, entries, rgb_of, boxes


def block_entities(blocks: np.ndarray, entries) -> list[dict]:
    """Block entity records for blocks that need one (shelves), like Litematica writes them."""
    out = []
    for idx, (block_id, _) in enumerate(entries):
        if not block_id.endswith("_shelf"):
            continue
        for x, y, z in zip(*np.nonzero(blocks == idx)):
            out.append({"id": "minecraft:shelf", "x": int(x), "y": int(y), "z": int(z)})
    return out


def render_preview(blocks: np.ndarray, entries, rgb_of: dict, path: Path, scale: int = 6) -> Path:
    """Save front, side and top views of the result as one PNG."""
    from PIL import Image

    colors = np.array([rgb_of.get(e[0], (128, 128, 128)) for e in entries], dtype=np.float64)
    sx, sy, sz = blocks.shape

    def view(arr, axis_depth):
        # arr is [u, v, depth]; take the first non-air along depth, shade by depth.
        mask = arr > 0
        any_hit = mask.any(axis=2)
        first = np.argmax(mask, axis=2)
        idx = np.take_along_axis(arr, first[..., None], axis=2)[..., 0]
        shade = 1.0 - 0.45 * (first / max(1, arr.shape[2] - 1))
        img = colors[idx] * shade[..., None]
        img[~any_hit] = (30, 30, 36)
        return img

    # Each view is [horizontal, vertical(up), depth] before flipping to an image.
    front = view(blocks[:, :, ::-1], sz)[:, ::-1].transpose(1, 0, 2)  # camera at +z
    side = view(np.transpose(blocks, (2, 1, 0))[::-1, :, ::-1], sx)[:, ::-1].transpose(1, 0, 2)  # camera at +x
    top = view(np.transpose(blocks, (0, 2, 1))[:, :, ::-1], sy).transpose(1, 0, 2)  # camera above
    gap = 4
    h = max(front.shape[0], side.shape[0], top.shape[0])
    w = front.shape[1] + side.shape[1] + top.shape[1] + 2 * gap
    canvas = np.full((h, w, 3), 18.0)
    x = 0
    for im in (front, side, top):
        canvas[: im.shape[0], x : x + im.shape[1]] = im
        x += im.shape[1] + gap
    img = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8))
    img = img.resize((w * scale, h * scale), Image.NEAREST)
    img.save(path)
    return path


def convert(input_path: str | Path, output_path: str | Path | None = None,
            opts: ConvertOptions | None = None, log=print, meshes=None,
            base_palette: Palette | None = None) -> ConvertResult:
    """Convert a model file. ``meshes`` / ``base_palette`` skip reloading when already loaded."""
    opts = opts or ConvertOptions()
    input_path = Path(input_path)
    if output_path is None:
        output_path = (input_path / input_path.name if input_path.is_dir() else input_path).with_suffix(".litematic")
    output_path = Path(output_path)
    name = opts.name or input_path.stem

    pal = (base_palette or load_palette(opts.palette, log=log)).filter(
        allow_gravity=opts.allow_gravity,
        allow_unstable=opts.allow_unstable,
        include=opts.include,
        exclude=opts.exclude,
        only=opts.only,
        shapes=opts.shapes,
    )
    log(f"Palette: {len(pal)} blocks ({pal.source})")

    if meshes is None:
        log(f"Loading {input_path.name} ...")
        meshes = load_meshes(str(input_path), log=log, texture_dirs=opts.texture_dirs)
    boxes = None
    if any(k in pal.shapes() for k in opts.shapes if k != "full"):
        grid = voxelize(meshes, size=opts.size * 2, axis=opts.axis, up=opts.up,
                        samples_per_block=opts.samples_per_block, log=log)
        blocks, entries, rgb_of, boxes = build_shaped_blocks(grid, pal, opts, log=log)
    else:
        grid = voxelize(meshes, size=opts.size, axis=opts.axis, up=opts.up,
                        samples_per_block=opts.samples_per_block, log=log)
        blocks, entries, rgb_of = build_blocks(grid, pal, opts, log=log)

    data_version = opts.data_version or pal.data_version or DEFAULT_DATA_VERSION
    write_litematic(output_path, blocks, entries, name=name, author=opts.author,
                    data_version=data_version, tile_entities=block_entities(blocks, entries))
    counts: dict[str, int] = {}
    vals, cnt = np.unique(blocks[blocks > 0], return_counts=True)
    for v, c in zip(vals, cnt):
        counts[entries[v][0]] = counts.get(entries[v][0], 0) + int(c)
    counts = dict(sorted(counts.items(), key=lambda t: -t[1]))
    preview = None
    if opts.preview:
        preview = render_preview(blocks, entries, rgb_of, output_path.with_suffix(".preview.png"))
    total = int((blocks > 0).sum())
    log(f"Wrote {output_path} ({total} blocks, {len(entries) - 1} block types)")
    return ConvertResult(output_path, tuple(blocks.shape), total, counts, preview, blocks, entries, pal, boxes)
