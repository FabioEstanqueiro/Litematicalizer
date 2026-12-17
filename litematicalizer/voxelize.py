"""Load a 3D model and turn it into coloured voxels."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh
from PIL import Image

Image.MAX_IMAGE_PIXELS = 400_000_000  # big but real textures (e.g. 10000 x 10000) are fine

from .palette import linear_to_srgb, srgb_to_linear
from .textures import has_texture_image

DEFAULT_COLOR = np.array([200, 200, 200, 255], dtype=np.float64)


@dataclass
class VoxelGrid:
    occupied: np.ndarray  # bool [x, y, z]
    colors: np.ndarray  # uint8 [x, y, z, 3] (sRGB), meaningful where occupied

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(self.occupied.shape)


def load_meshes(path: str, log=print, texture_dirs=None) -> list[trimesh.Trimesh]:
    """Load a model as a flat list of meshes (world space).

    ``path`` may also be a folder or a .zip holding the model. Textures that are
    not where the model says are searched for in its folder, sibling
    ``textures``-like folders and ``texture_dirs``. .blend / .fbx and other formats
    trimesh can't read go through Blender.
    """
    from pathlib import Path

    from .blender import BLENDER_FORMATS, convert_with_blender
    from .palette import CACHE_DIR
    from .textures import FileIndex, SearchResolver, default_search_dirs, prepare_input

    roots: list = []
    path = prepare_input(path, CACHE_DIR / "unpacked", log=log, roots=roots)
    dirs = default_search_dirs(path) + [(Path(d), 6) for d in [*roots, *(texture_dirs or [])]]
    index = FileIndex(dirs)
    if path.suffix.lower() in BLENDER_FORMATS:
        path = convert_with_blender(path, log=log, search_dirs=[str(d) for d, _ in dirs])
        loaded = trimesh.load(str(path), force="scene", process=False)
    else:
        loaded = trimesh.load(str(path), force="scene", process=False,
                              resolver=SearchResolver(str(path), index, log=log))
    meshes = [g for g in loaded.dump() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
    if not meshes:
        raise ValueError(f"no triangle meshes found in {path}")
    _attach_lost_textures(meshes, index, log)
    return meshes


def _other_maps(mat) -> bool:
    return any(getattr(mat, a, None) is not None
               for a in ("normalTexture", "metallicRoughnessTexture", "occlusionTexture", "emissiveTexture"))


def _attach_lost_textures(meshes, index, log) -> None:
    """Give UV-mapped meshes without a texture image an obvious colour texture, if there is one."""
    for m in meshes:
        vis = m.visual
        uv = getattr(vis, "uv", None)
        if getattr(vis, "kind", None) != "texture" and uv is None:
            continue
        if uv is None or len(uv) != len(m.vertices):
            continue
        mat = getattr(vis, "material", None)
        if has_texture_image(mat):
            continue
        if getattr(mat, "baseColorFactor", None) is not None and not _other_maps(mat):
            continue  # a deliberately plain-coloured material
        name = getattr(mat, "name", "") or m.metadata.get("name", "") or ""
        guess = index.guess_base_color(str(name))
        if guess is None:
            continue
        try:
            img = Image.open(guess)
            img.load()
        except Exception:
            continue
        log(f"Material '{name or 'unnamed'}' had no texture linked; using {guess.name}")
        m.visual = trimesh.visual.TextureVisuals(
            uv=uv, material=trimesh.visual.material.PBRMaterial(baseColorTexture=img))


UP_ROTATIONS = {
    # Rotate the model so its up axis becomes +Y (Minecraft's up).
    "y": np.eye(4),
    "z": trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]),
    "x": trimesh.transformations.rotation_matrix(np.pi / 2, [0, 0, 1]),
    "-y": trimesh.transformations.rotation_matrix(np.pi, [1, 0, 0]),
    "-z": trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]),
    "-x": trimesh.transformations.rotation_matrix(-np.pi / 2, [0, 0, 1]),
}


# --------------------------------------------------------------------------
# Colour lookup on the surface
# --------------------------------------------------------------------------

def _texture_array(material) -> tuple[np.ndarray | None, np.ndarray]:
    """(RGBA float image or None, RGBA base colour factor 0..255)."""
    image = None
    factor = DEFAULT_COLOR.copy()
    if material is None:
        return None, factor
    if isinstance(material, trimesh.visual.material.PBRMaterial):
        image = material.baseColorTexture
        if material.baseColorFactor is not None:
            factor = np.asarray(material.baseColorFactor, dtype=np.float64)
            if factor.max() <= 1.0:
                factor = factor * 255.0
        elif image is not None:
            factor = np.array([255.0] * 4)
    else:
        image = getattr(material, "image", None)
        diffuse = getattr(material, "diffuse", None)
        if image is not None:
            factor = np.array([255.0] * 4)
        elif diffuse is not None:
            factor = np.asarray(diffuse, dtype=np.float64)
    if factor.size == 3:
        factor = np.append(factor, 255.0)
    if image is not None:
        image = _image_pixels(material, image)
    return image, factor


MAX_TEXTURE_SIZE = 4096  # bigger textures are scaled down: more detail than any block can show


def _image_pixels(material, image) -> np.ndarray:
    """The texture as an RGBA uint8 array, made once per material (not per batch of
    samples) and scaled down if it is huge (some models ship 10000 x 10000 textures)."""
    cached = getattr(material, "_litematicalizer_pixels", None)
    if cached is not None and cached[0] is image:
        return cached[1]
    img = image if isinstance(image, Image.Image) else Image.fromarray(np.asarray(image))
    if max(img.size) > MAX_TEXTURE_SIZE:
        img = img.copy()
        img.thumbnail((MAX_TEXTURE_SIZE, MAX_TEXTURE_SIZE), Image.Resampling.BOX)
    pixels = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    try:
        material._litematicalizer_pixels = (image, pixels)
    except AttributeError:
        pass
    return pixels


def surface_colors(mesh: trimesh.Trimesh, face_idx: np.ndarray, bary: np.ndarray) -> np.ndarray:
    """RGBA (0..255) of the mesh surface at the given barycentric points."""
    n = len(face_idx)
    visual = mesh.visual
    kind = getattr(visual, "kind", None)
    faces = mesh.faces[face_idx]

    if kind == "texture":
        image, factor = _texture_array(getattr(visual, "material", None))
        uv = getattr(visual, "uv", None)
        if image is not None and uv is not None and len(uv) == len(mesh.vertices):
            uvs = (uv[faces] * bary[:, :, None]).sum(axis=1)
            h, w = image.shape[:2]
            u = np.mod(uvs[:, 0], 1.0)
            v = np.mod(uvs[:, 1], 1.0)
            px = np.clip((u * w).astype(np.int64), 0, w - 1)
            py = np.clip(((1.0 - v) * h).astype(np.int64), 0, h - 1)
            return image[py, px].astype(np.float64) * (factor / 255.0)
        return np.tile(factor, (n, 1))

    if kind == "vertex":
        vc = np.asarray(visual.vertex_colors, dtype=np.float64)
        return (vc[faces] * bary[:, :, None]).sum(axis=1)

    if kind == "face":
        return np.asarray(visual.face_colors, dtype=np.float64)[face_idx]

    return np.tile(DEFAULT_COLOR, (n, 1))


# --------------------------------------------------------------------------
# Voxelisation
# --------------------------------------------------------------------------

def _model_bounds(meshes, transform) -> np.ndarray:
    pts = np.vstack([trimesh.transform_points(m.vertices, transform) for m in meshes])
    return np.array([pts.min(axis=0), pts.max(axis=0)])


def voxelize(
    meshes: list[trimesh.Trimesh],
    size: int = 64,
    axis: str = "max",
    up: str = "y",
    samples_per_block: float = 2.0,
    alpha_cutoff: float = 0.5,
    log=print,
) -> VoxelGrid:
    """Voxelise the surface of the meshes.

    ``size`` is the length in blocks of the model along ``axis`` ('max' for
    the longest side, or 'x'/'y'/'z' after the up-axis rotation).
    """
    rot = UP_ROTATIONS[up]
    lo, hi = _model_bounds(meshes, rot)
    extent = hi - lo
    ref = extent.max() if axis == "max" else extent["xyz".index(axis)]
    if ref <= 0:
        raise ValueError("model has zero size along the chosen axis")
    scale = size / ref
    # Model space -> block space; centre a half block in so faces lying exactly
    # on the bounds don't straddle two layers.
    to_grid = trimesh.transformations.scale_matrix(scale) @ trimesh.transformations.translation_matrix(-lo) @ rot
    dims = np.maximum(1, np.ceil(extent * scale - 1e-6).astype(int))
    nvox = int(np.prod(dims))
    log(f"Sampling grid: {dims[0]} x {dims[1]} x {dims[2]} cells (x, y, z)")

    sums = np.zeros((nvox, 3), dtype=np.float64)
    weights = np.zeros(nvox, dtype=np.float64)
    max_edge = 1.0 / samples_per_block
    lut = srgb_to_linear(np.arange(256))

    def accumulate(mesh, pts, face_idx, bary):
        rgba = surface_colors(mesh, face_idx, bary)
        keep = rgba[:, 3] >= alpha_cutoff * 255.0
        if not keep.all():
            pts, rgba = pts[keep], rgba[keep]
        if not len(pts):
            return
        cell = np.clip(np.floor(pts).astype(np.int64), 0, dims - 1)
        lin = (cell[:, 0] * dims[1] + cell[:, 1]) * dims[2] + cell[:, 2]
        lin_rgb = lut[np.clip(np.rint(rgba[:, :3]), 0, 255).astype(np.int64)]
        for c in range(3):
            sums[:, c] += np.bincount(lin, weights=lin_rgb[:, c], minlength=nvox)
        weights[:] += np.bincount(lin, minlength=nvox)

    for mi, mesh in enumerate(meshes):
        tris = trimesh.transform_points(mesh.vertices, to_grid)[mesh.faces]
        # Sample each triangle on a regular barycentric lattice fine enough that
        # neighbouring samples are at most `max_edge` apart: no voxel the
        # surface passes through is skipped, however big or thin the triangle.
        edges = np.linalg.norm(tris - np.roll(tris, 1, axis=1), axis=2).max(axis=1)
        steps = np.maximum(1, np.ceil(edges / max_edge)).astype(np.int64)
        for n in np.unique(steps):
            faces_n = np.nonzero(steps == n)[0]
            i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
            sel = i + j <= n
            a, b = i[sel] / n, j[sel] / n
            pattern = np.stack([1.0 - a - b, a, b], axis=1)  # (k, 3)
            k = len(pattern)
            per_chunk = max(1, 2_000_000 // k)
            for s0 in range(0, len(faces_n), per_chunk):
                fidx = faces_n[s0:s0 + per_chunk]
                pts = np.einsum("kj,tjd->tkd", pattern, tris[fidx]).reshape(-1, 3)
                accumulate(mesh, pts, np.repeat(fidx, k), np.tile(pattern, (len(fidx), 1)))
        log(f"Sampled mesh {mi + 1}/{len(meshes)} ({len(mesh.faces)} triangles)")

    hits = weights > 0
    colors = np.zeros((nvox, 3), dtype=np.uint8)
    w = weights[hits][:, None]
    colors[hits] = linear_to_srgb(sums[hits] / w).astype(np.uint8)
    return VoxelGrid(hits.reshape(tuple(dims)), colors.reshape(tuple(dims) + (3,)))


def fill_interior(grid: VoxelGrid) -> np.ndarray:
    """Mask of empty voxels fully enclosed by the shell."""
    from scipy import ndimage

    solid = ndimage.binary_fill_holes(grid.occupied)
    return solid & ~grid.occupied


def nearest_surface_colors(grid: VoxelGrid, mask: np.ndarray) -> np.ndarray:
    """Colour of the closest shell voxel, for each voxel in ``mask``."""
    from scipy import ndimage

    _, inds = ndimage.distance_transform_edt(~grid.occupied, return_indices=True)
    ix, iy, iz = (i[mask] for i in inds)
    return grid.colors[ix, iy, iz]
