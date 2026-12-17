import json
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image

from litematicalizer.convert import ConvertOptions, convert
from litematicalizer.litematic import (pack_block_states, read_litematic, unpack_block_states,
                                      write_litematic)
from litematicalizer.palette import Palette, extract_palette
from litematicalizer.voxelize import load_meshes, voxelize

DATA = Path(__file__).parent / "data"


@pytest.mark.parametrize("bits", [2, 3, 5, 7, 9, 13])
def test_pack_roundtrip(bits):
    rng = np.random.default_rng(bits)
    vals = rng.integers(0, 1 << bits, size=1001)
    longs = pack_block_states(vals, bits)
    assert len(longs) == (1001 * bits + 63) // 64
    assert np.array_equal(unpack_block_states(longs, bits, 1001), vals)


def test_reads_example_schematic():
    blocks, palette, root = read_litematic(DATA / "Aqueduct section.litematic")
    assert blocks.shape == (41, 32, 7)
    assert palette[0][0] == "minecraft:air"
    assert int((blocks > 0).sum()) == int(root["Metadata"]["TotalBlocks"])


def test_write_then_read(tmp_path):
    blocks = np.zeros((5, 4, 3), dtype=np.int32)
    blocks[1, 2, 0] = 1
    blocks[4, 3, 2] = 2
    pal = [("minecraft:air", {}), ("minecraft:stone", {}), ("minecraft:oak_log", {"axis": "y"})]
    out = write_litematic(tmp_path / "t.litematic", blocks, pal, name="t")
    got, gpal, root = read_litematic(out)
    assert np.array_equal(got, blocks)
    assert gpal == pal
    assert int(root["Version"]) == 7


def _make_assets(root: Path):
    mc = root / "assets" / "minecraft"
    for d in ("blockstates", "models/block", "textures/block"):
        (mc / d).mkdir(parents=True)
    (mc / "models/block/block.json").write_text("{}")
    faces = {f: {"texture": f"#{f}"} for f in ("down", "up", "north", "south", "east", "west")}
    (mc / "models/block/cube.json").write_text(json.dumps(
        {"parent": "block/block", "elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": faces}]}))
    (mc / "models/block/cube_all.json").write_text(json.dumps(
        {"parent": "block/cube", "textures": {f: "#all" for f in faces}}))
    for name, rgba in {"red_thing": (200, 0, 0, 255), "glassy": (0, 0, 200, 100),
                       "tnt": (255, 0, 0, 255)}.items():
        Image.new("RGBA", (16, 16), rgba).save(mc / f"textures/block/{name}.png")
        (mc / f"models/block/{name}.json").write_text(json.dumps(
            {"parent": "minecraft:block/cube_all", "textures": {"all": f"minecraft:block/{name}"}}))
        (mc / f"blockstates/{name}.json").write_text(json.dumps(
            {"variants": {"": {"model": f"minecraft:block/{name}"}}}))
    return root


def test_extract_palette_skips_transparent_and_denied(tmp_path):
    pal = extract_palette(_make_assets(tmp_path))
    assert [b.id for b in pal.blocks] == ["minecraft:red_thing"]
    assert pal.blocks[0].rgb == (200, 0, 0)


def test_builtin_palette_matches_obvious_colours():
    pal = Palette.builtin().filter(allow_gravity=False)
    names = [pal.blocks[i].id for i in pal.match(np.array([[255, 255, 255], [20, 20, 22]]))]
    assert "white" in names[0] or "snow" in names[0] or "quartz" in names[0]
    assert "black" in names[1] or "coal" in names[1] or "obsidian" in names[1]
    assert not any(b.gravity for b in pal.blocks)


def test_voxelize_coloured_box(tmp_path):
    box = trimesh.creation.box(extents=(2, 1, 1))
    box.visual.face_colors = [255, 0, 0, 255]
    path = tmp_path / "box.ply"
    box.export(path)
    grid = voxelize(load_meshes(str(path)), size=10, log=lambda *_: None)
    assert grid.shape == (10, 5, 5)
    # Hollow shell: every outer cell set, centre empty.
    assert grid.occupied[0].all() and grid.occupied[-1].all()
    assert not grid.occupied[5, 2, 2]
    assert tuple(grid.colors[0, 0, 0]) == (255, 0, 0)


def test_up_axis_z(tmp_path):
    tall = trimesh.creation.box(extents=(1, 1, 4))  # tall along z, like an STL
    path = tmp_path / "tall.stl"
    tall.export(path)
    grid = voxelize(load_meshes(str(path)), size=8, up="z", log=lambda *_: None)
    assert grid.shape == (2, 8, 2)


def test_textured_obj_end_to_end(tmp_path):
    tex = np.zeros((8, 8, 3), dtype=np.uint8)
    tex[:, :4] = (53, 57, 157)  # left half blue
    tex[:, 4:] = (248, 197, 39)  # right half yellow
    img = Image.fromarray(tex)
    verts = np.array([[0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0]], float)
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    m = trimesh.Trimesh(verts, faces, visual=trimesh.visual.TextureVisuals(
        uv=uv, material=trimesh.visual.material.PBRMaterial(baseColorTexture=img)), process=False)
    path = tmp_path / "quad.glb"
    m.export(path)
    res = convert(path, tmp_path / "quad.litematic",
                  ConvertOptions(size=8, palette="builtin", preview=True), log=lambda *_: None)
    blocks, pal, _ = read_litematic(res.output)
    assert blocks.shape[0] == 8 and blocks.shape[1] == 8
    left = pal[blocks[1, 4, 0]][0]
    right = pal[blocks[6, 4, 0]][0]
    assert "blue" in left or "lapis" in left
    assert "yellow" in right or "gold" in right
    assert res.preview.is_file()


def test_fill_modes(tmp_path):
    box = trimesh.creation.box(extents=(1, 1, 1))
    box.visual.face_colors = [240, 240, 240, 255]
    path = tmp_path / "cube.ply"
    box.export(path)
    hollow = convert(path, tmp_path / "h.litematic", ConvertOptions(size=8, palette="builtin", preview=False),
                     log=lambda *_: None)
    solid = convert(path, tmp_path / "s.litematic",
                    ConvertOptions(size=8, palette="builtin", fill="stone", preview=False), log=lambda *_: None)
    assert hollow.total_blocks == 8 ** 3 - 6 ** 3
    assert solid.total_blocks == 8 ** 3
    assert solid.block_counts["minecraft:stone"] == 6 ** 3


def test_texture_entries_as_objects():
    # Minecraft 26.x writes some textures as {"sprite": ..., "force_translucent": ...}.
    from litematicalizer.palette import _resolve_texture

    textures = {"all": {"sprite": "minecraft:block/stone"}, "up": "#all",
                "glass": {"sprite": "minecraft:block/glass", "force_translucent": True}, "down": "#glass"}
    assert _resolve_texture(textures, "#up") == "minecraft:block/stone"
    assert _resolve_texture(textures, "#down") is None


def test_visible_voxels_hides_interior():
    from litematicalizer.web.server import visible_voxels

    blocks = np.ones((5, 5, 5), dtype=np.int32)
    vis = visible_voxels(blocks)
    assert vis.sum() == 5 ** 3 - 3 ** 3
    assert not vis[2, 2, 2]


def test_blend_without_blender_gives_clear_error(tmp_path, monkeypatch):
    import litematicalizer.blender as blender

    monkeypatch.setattr(blender, "find_blender", lambda: None)
    f = tmp_path / "thing.blend"
    f.write_bytes(b"BLENDER")
    with pytest.raises(blender.BlenderNotFound, match="Blender"):
        load_meshes(str(f))


def test_shape_candidates_and_classify():
    from litematicalizer.shapes import candidate_shapes, classify

    shapes = candidate_shapes({"slab", "stairs"})
    bottom = np.zeros((2, 2, 2), bool)
    bottom[:, 0, :] = True
    top_east = bottom.copy()
    top_east[1, 1, :] = True  # bottom layer + east half of the top layer
    picks = [shapes[i] for i in classify(np.array([bottom.ravel(), top_east.ravel()]), shapes)]
    assert picks[0].kind == "slab" and dict(picks[0].props)["type"] == "bottom"
    assert picks[1].kind == "stairs"
    assert dict(picks[1].props) == {"facing": "east", "half": "bottom", "shape": "straight", "waterlogged": "false"}
    # A vertical surface (top == bottom) never gets a slab/stairs notch.
    vertical = np.zeros((2, 2, 2), bool)
    vertical[1, :, :] = True
    assert shapes[classify(vertical.reshape(1, 8), shapes)[0]].kind in ("full", "air")


def test_ramp_becomes_stairs_facing_up_the_slope(tmp_path):
    # A wedge rising towards +x (east): its slope should be built from east-facing stairs.
    pts = [(x, y, z) for x, y in [(0, 0), (8, 0), (8, 8)] for z in (0, 4)]
    ramp = trimesh.convex.convex_hull(np.array(pts, float))  # x/y triangle, 4 deep along z
    ramp.visual.face_colors = [140, 140, 140, 255]
    path = tmp_path / "ramp.ply"
    ramp.export(path)
    res = convert(path, tmp_path / "ramp.litematic",
                  ConvertOptions(size=8, palette="builtin", shapes=["slab", "stairs"], preview=False),
                  log=lambda *_: None)
    _, pal, _ = read_litematic(res.output)
    stairs = [p for bid, p in pal if bid.endswith("_stairs")]
    assert stairs, "expected stairs on the slope"
    facings = {(p["facing"], p["half"]) for p in stairs if p["shape"] == "straight"}
    assert ("east", "bottom") in facings
    assert all(f == "east" for f, _ in facings)


def test_builtin_palette_has_shapes():
    pal = Palette.builtin()
    assert {"full", "slab", "stairs", "wall"} <= pal.shapes()
    assert pal.filter().shapes() == {"full"}


def _textured_obj_pack(root: Path, link: str | None):
    """models/quad.obj + mtl, texture in a sibling Textures/ folder."""
    (root / "models").mkdir(parents=True)
    (root / "Textures").mkdir()
    tex = np.zeros((8, 8, 3), dtype=np.uint8)
    tex[:, :4] = (53, 57, 157)
    tex[:, 4:] = (248, 197, 39)
    Image.fromarray(tex).save(root / "Textures" / "Quad_BaseColor.png")
    Image.fromarray(np.full((8, 8, 3), 128, np.uint8)).save(root / "Textures" / "Quad_Normal.png")
    (root / "models" / "quad.obj").write_text(
        "mtllib quad.mtl\nv 0 0 0\nv 4 0 0\nv 4 4 0\nv 0 4 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
        "usemtl Quad\nf 1/1 2/2 3/3\nf 1/1 3/3 4/4\n")
    mtl = "newmtl Quad\nKd 1 1 1\n" + (f"map_Kd {link}\n" if link else "")
    (root / "models" / "quad.mtl").write_text(mtl)
    return root / "models" / "quad.obj"


def _colours(path, tmp_path, **kw):
    res = convert(path, tmp_path / "out.litematic", ConvertOptions(size=8, palette="builtin", preview=False, **kw),
                  log=lambda *_: None)
    return set(res.block_counts)


@pytest.mark.parametrize("link", [
    r"C:\Users\artist\Desktop\proj\Quad_BaseColor.tga",  # someone else's absolute path, other extension
    "../Textures/Quad_BaseColor.png",  # relative path outside the model's folder
    None,  # no texture linked at all: guessed from the file name
])
def test_finds_textures_in_other_folders(tmp_path, link):
    obj = _textured_obj_pack(tmp_path / "pack", link)
    used = _colours(obj, tmp_path)
    assert any("blue" in b for b in used) and any("yellow" in b for b in used)


def test_zip_and_folder_inputs(tmp_path):
    import zipfile

    _textured_obj_pack(tmp_path / "pack", "Quad_BaseColor.png")
    zpath = tmp_path / "pack.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for f in (tmp_path / "pack").rglob("*"):
            zf.write(f, f.relative_to(tmp_path / "pack"))
    for source in (zpath, tmp_path / "pack"):
        used = _colours(source, tmp_path)
        assert any("blue" in b for b in used)


def test_extra_texture_folder(tmp_path):
    obj = _textured_obj_pack(tmp_path / "pack", "wood_albedo.png")
    elsewhere = tmp_path / "somewhere_else"
    elsewhere.mkdir()
    img = np.zeros((8, 8, 3), np.uint8)
    img[:] = (160, 39, 34)
    Image.fromarray(img).save(elsewhere / "wood_albedo.png")
    assert any("red" in b for b in _colours(obj, tmp_path, texture_dirs=[str(elsewhere)]))


def test_finds_renamed_textures(tmp_path):
    # The .fbx/.obj asks for GUNDAM.png, but the download renamed it with a prefix.
    from litematicalizer.textures import FileIndex

    tex = tmp_path / "textures"
    tex.mkdir()
    for n in ("変換_～_GUNDAM.png", "変換_～_GUNDAM-N.png", "変換_～_GUNDAM-AO.png"):
        Image.new("RGB", (2, 2)).save(tex / n)
    idx = FileIndex([(tmp_path, 3)])
    assert idx.find(r"C:\Users\Public\x\textures\GUNDAM.png").name == "変換_～_GUNDAM.png"
    assert idx.find("GUNDAM-N.png").name == "変換_～_GUNDAM-N.png"
    # Nothing linked: the one image that isn't a normal/AO/... map is the colour map.
    assert idx.guess_base_color("").name == "変換_～_GUNDAM.png"


def test_shelf_shapes_face_outwards():
    from litematicalizer.shapes import block_boxes, candidate_shapes, classify

    shapes = candidate_shapes({"slab", "stairs", "shelf"})
    west_half = np.zeros((2, 2, 2), bool)
    west_half[0, :, :] = True  # filled on the west side, open to the east
    s = shapes[classify(west_half.reshape(1, 8), shapes)[0]]
    assert s.kind == "shelf" and dict(s.props)["facing"] == "east"
    assert block_boxes("shelf", {"facing": "east"})[0][:3] == [0, 0, 0]  # panel against the west side
    # Shelves never replace slabs on horizontal surfaces.
    bottom = np.zeros((2, 2, 2), bool)
    bottom[:, 0, :] = True
    assert shapes[classify(bottom.reshape(1, 8), shapes)[0]].kind == "slab"


def test_shelves_written_with_block_entities(tmp_path):
    # A thin wooden-coloured wall half a block thick -> shelves, each with a block entity.
    wall = trimesh.creation.box(extents=(6, 6, 0.5))
    wall.apply_translation([3, 3, 0.25])
    wall.visual.face_colors = [149, 120, 70, 255]  # oak-ish
    path = tmp_path / "panel.ply"
    wall.export(path)
    res = convert(path, tmp_path / "panel.litematic",
                  ConvertOptions(size=6, palette="builtin", shapes=["shelf"], preview=False), log=lambda *_: None)
    blocks, pal, root = read_litematic(res.output)
    shelf_ids = {i for i, (bid, _) in enumerate(pal) if bid.endswith("_shelf")}
    assert shelf_ids, "expected shelves"
    te = next(iter(root["Regions"].values()))["TileEntities"]
    assert len(te) == int(np.isin(blocks, list(shelf_ids)).sum())
    assert all(str(t["id"]) == "minecraft:shelf" for t in te)


def _shape_counts(res):
    blocks, pal, _ = read_litematic(res.output)
    out = {}
    for i in blocks.ravel():
        if i:
            key = (str(pal[i][0]), tuple(sorted((str(k), str(v)) for k, v in pal[i][1].items())))
            out[key] = out.get(key, 0) + 1
    return out


def _run(tmp_path, mesh, name, size, shapes, color):
    mesh.visual.face_colors = color
    path = tmp_path / f"{name}.ply"
    mesh.export(path)
    return convert(path, tmp_path / f"{name}.litematic",
                   ConvertOptions(size=size, palette="builtin", shapes=shapes, preview=False), log=lambda *_: None)


def test_thin_sheets_become_trapdoors(tmp_path):
    oak = [149, 120, 70, 255]
    plate = trimesh.creation.box(extents=(8, 0.4, 8))
    plate.apply_translation([4, 0.2, 4])
    counts = _shape_counts(_run(tmp_path, plate, "plate", 8, ["slab", "stairs", "trapdoor"], oak))
    assert all(bid.endswith("_trapdoor") and ("open", "false") in props for bid, props in counts)
    fin = trimesh.creation.box(extents=(6, 6, 0.4))  # upright, against the north side of its blocks
    fin.apply_translation([3, 3, 0.2])
    counts = _shape_counts(_run(tmp_path, fin, "fin", 6, ["slab", "stairs", "shelf", "trapdoor"], oak))
    assert all(bid.endswith("_trapdoor") and ("open", "true") in props and ("facing", "south") in props
               for bid, props in counts)


def test_thin_poles_become_fences(tmp_path):
    pole = trimesh.creation.box(extents=(0.4, 6, 0.4))
    pole.apply_translation([0.2, 3, 0.2])
    counts = _shape_counts(_run(tmp_path, pole, "pole", 6, ["fence"], [149, 120, 70, 255]))
    assert sum(counts.values()) == 6 and all(bid.endswith("_fence") for bid, _ in counts)


def test_small_bumps_become_buttons(tmp_path):
    grey = [126, 126, 126, 255]
    cube = trimesh.creation.box(extents=(4, 3.9, 4))
    cube.apply_translation([2, 1.95, 2])
    bump = trimesh.creation.box(extents=(0.3, 0.5, 0.3))
    bump.apply_translation([1.75, 4.15, 1.75])
    counts = _shape_counts(_run(tmp_path, trimesh.util.concatenate([cube, bump]), "top", 4.4, ["slab", "button"], grey))
    buttons = {k: v for k, v in counts.items() if k[0].endswith("_button")}
    assert list(buttons.values()) == [1] and ("face", "floor") in next(iter(buttons))[1]
    cube = trimesh.creation.box(extents=(3.9, 4, 4))
    cube.apply_translation([1.95, 2, 2])
    bump = trimesh.creation.box(extents=(0.5, 0.3, 0.3))
    bump.apply_translation([4.15, 2.75, 2.75])
    counts = _shape_counts(_run(tmp_path, trimesh.util.concatenate([cube, bump]), "side", 4.4, ["slab", "button"], grey))
    (bid, props), = [k for k in counts if k[0].endswith("_button")]
    assert ("face", "wall") in props and ("facing", "east") in props


def test_detail_block_boxes():
    from litematicalizer.shapes import block_boxes

    assert block_boxes("trapdoor", {"half": "top", "open": "false"}) == [[0, 13 / 16, 0, 1, 1, 1]]
    assert block_boxes("trapdoor", {"facing": "south", "open": "true"})[0][2] == 0  # panel on the north side
    assert len(block_boxes("fence", {"north": "true", "east": "false", "south": "true", "west": "false"})) == 5
    assert block_boxes("button", {"face": "wall", "facing": "east"})[0][0] == 0  # sits on the block to the west


def test_texture_names_with_spaces_and_other_extension(tmp_path):
    from litematicalizer.textures import FileIndex

    (tmp_path / "textures").mkdir()
    (tmp_path / "textures" / "old_leaf_C.jpeg").write_bytes(b"x")
    (tmp_path / "textures" / "old_leaf_N.jpeg").write_bytes(b"x")
    idx = FileIndex([(tmp_path, 3)])
    found = idx.find("/Volumes/ARQUIVOS/sketchfab/images/old leaf C.JPG")
    assert found is not None and found.name == "old_leaf_C.jpeg"


def test_obj_without_mtl_in_nested_zip_finds_texture(tmp_path):
    # Like many downloads: source/model.zip (an .obj with no .mtl) + textures/whatever.png
    import zipfile

    from PIL import Image

    from litematicalizer.voxelize import load_meshes

    obj = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nmtllib gone.mtl\nusemtl None\nf 1/1 2/2 3/3 4/4\n"
    inner = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("ship.obj", obj)
    Image.new("RGB", (16, 16), (200, 30, 30)).save(tmp_path / "Untitled.001.png")
    outer = tmp_path / "pack.zip"
    with zipfile.ZipFile(outer, "w") as z:
        z.write(inner, "source/ship.zip")
        z.write(tmp_path / "Untitled.001.png", "textures/Untitled.001.png")
    logs = []
    meshes = load_meshes(str(outer), log=logs.append)
    assert any("Untitled.001.png" in m for m in logs)
    img = meshes[0].visual.material.baseColorTexture
    assert img.size == (16, 16)
