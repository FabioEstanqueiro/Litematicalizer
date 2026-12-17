"""Smoothing with slabs, stairs, walls, shelves, trapdoors, fences and buttons.

The model is voxelised at twice the resolution, so every block is split into
2 x 2 x 2 sub-cells. Each block's pattern of filled sub-cells is compared with
the shapes Minecraft can make in one block space (full block, top/bottom slab,
every stair orientation and corner, a wall or fence post, a shelf or open
trapdoor panel) and the closest one wins. Thin sheets then become trapdoors and
single sub-cell bumps on a surface become buttons (see convert.py).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Sub-cell arrays are indexed [dx, dy, dz] with dx: west->east, dy: down->up, dz: north->south.
DIRS = ("north", "east", "south", "west")
LEFT = {"east": "north", "north": "west", "west": "south", "south": "east"}
RIGHT = {v: k for k, v in LEFT.items()}
OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}
NEIGHBOUR = {"north": (0, 0, -1), "south": (0, 0, 1), "east": (1, 0, 0), "west": (-1, 0, 0)}

# Order used to break ties: prefer simpler shapes.
PRIORITY = {"full": 0, "slab": 1, "stairs": 2, "shelf": 3, "air": 4, "fence": 5, "wall": 6, "trapdoor": 7}
TRAPDOOR_PROPS = (("powered", "false"), ("waterlogged", "false"))


@dataclass(frozen=True)
class Shape:
    kind: str  # full | slab | stairs | wall | shelf | fence | trapdoor | air
    props: tuple  # block state properties as sorted (key, value) pairs
    mask: tuple  # 8 bools, flattened [dx, dy, dz] sub-cells

    def mask_array(self) -> np.ndarray:
        return np.array(self.mask, dtype=bool).reshape(2, 2, 2)


def _half(direction: str) -> np.ndarray:
    """2x2 [dx, dz] mask of the horizontal half facing ``direction``."""
    m = np.zeros((2, 2), dtype=bool)
    if direction == "east":
        m[1, :] = True
    elif direction == "west":
        m[0, :] = True
    elif direction == "south":
        m[:, 1] = True
    else:
        m[:, 0] = True
    return m


def _mask(bottom: np.ndarray, top: np.ndarray) -> tuple:
    a = np.zeros((2, 2, 2), dtype=bool)
    a[:, 0, :] = bottom
    a[:, 1, :] = top
    return tuple(bool(v) for v in a.ravel())


def candidate_shapes(kinds) -> list[Shape]:
    kinds = set(kinds) | {"full", "air"}
    full2, empty2 = np.ones((2, 2), bool), np.zeros((2, 2), bool)
    out = [Shape("full", (), _mask(full2, full2)), Shape("air", (), _mask(empty2, empty2))]
    if "slab" in kinds:
        out.append(Shape("slab", (("type", "bottom"), ("waterlogged", "false")), _mask(full2, empty2)))
        out.append(Shape("slab", (("type", "top"), ("waterlogged", "false")), _mask(empty2, full2)))
    if "stairs" in kinds:
        for facing in DIRS:
            f, l, r = _half(facing), _half(LEFT[facing]), _half(RIGHT[facing])
            partials = {
                "straight": f,
                "outer_left": f & l,
                "outer_right": f & r,
                "inner_left": f | l,
                "inner_right": f | r,
            }
            for shape, part in partials.items():
                for half in ("bottom", "top"):
                    mask = _mask(full2, part) if half == "bottom" else _mask(part, full2)
                    props = (("facing", facing), ("half", half), ("shape", shape), ("waterlogged", "false"))
                    out.append(Shape("stairs", props, mask))
    if "shelf" in kinds:
        # A shelf is a thin vertical panel against the back of the block, open towards
        # `facing`: the closest Minecraft gets to a vertical slab.
        for facing in DIRS:
            back = _half(OPPOSITE[facing])
            props = (("facing", facing), ("powered", "false"), ("side_chain", "unconnected"),
                     ("waterlogged", "false"))
            out.append(Shape("shelf", props, _mask(back, back)))
    if "trapdoor" in kinds:
        # Closed trapdoors are thin floor/ceiling plates, open ones thin upright panels
        # against the side opposite `facing`. They share their patterns with slabs and
        # shelves; convert.py turns those into trapdoors where the sheet is free-standing.
        out.append(Shape("trapdoor", (("facing", "north"), ("half", "bottom"), ("open", "false")) + TRAPDOOR_PROPS,
                         _mask(full2, empty2)))
        out.append(Shape("trapdoor", (("facing", "north"), ("half", "top"), ("open", "false")) + TRAPDOOR_PROPS,
                         _mask(empty2, full2)))
        for facing in DIRS:
            back = _half(OPPOSITE[facing])
            props = (("facing", facing), ("half", "bottom"), ("open", "true")) + TRAPDOOR_PROPS
            out.append(Shape("trapdoor", props, _mask(back, back)))
    for kind in ("fence", "wall"):
        if kind in kinds:
            for dx in (0, 1):
                for dz in (0, 1):
                    col = np.zeros((2, 2), bool)
                    col[dx, dz] = True
                    out.append(Shape(kind, (), _mask(col, col)))
    # Drop exact duplicates (e.g. outer_left facing east == outer_right facing north).
    seen, unique = set(), []
    for s in out:
        key = (s.kind, s.mask)
        if key not in seen:
            seen.add(key)
            unique.append(s)
    return unique


def classify(patterns: np.ndarray, shapes: list[Shape]) -> np.ndarray:
    """Index into ``shapes`` of the closest shape for each (N, 8) bool pattern."""
    masks = np.array([s.mask for s in shapes], dtype=np.int16)  # (M, 8)
    p = patterns.astype(np.int16)
    # Hamming distance = |p| + |m| - 2 p.m
    dist = (p.sum(1)[:, None] + masks.sum(1)[None, :] - 2 * (p @ masks.T)).astype(np.float64)
    dist += np.array([PRIORITY[s.kind] * 0.01 for s in shapes])[None, :]
    # Slabs and stairs only change things vertically. If the top and bottom halves of a
    # block are the same (a vertical surface), they can't help: they would just cut
    # notches into walls. Only full/air/wall/shelf are allowed there. Shelves, the other
    # way round, only make sense on vertical surfaces.
    cells = patterns.reshape(-1, 2, 2, 2)  # [n, dx, dy, dz]
    vertical = (cells[:, :, 0, :] == cells[:, :, 1, :]).all(axis=(1, 2))
    horizontal_only = np.array([s.kind in ("slab", "stairs") or _closed_trapdoor(s) for s in shapes])
    dist[np.ix_(vertical, horizontal_only)] = np.inf
    upright = np.array([s.kind == "shelf" or (s.kind == "trapdoor" and not _closed_trapdoor(s)) for s in shapes])
    dist[np.ix_(~vertical, upright)] = np.inf
    return np.argmin(dist, axis=1)


def _closed_trapdoor(s: Shape) -> bool:
    return s.kind == "trapdoor" and ("open", "false") in s.props


def _turn(boxes, facing: str):
    """Rotate boxes drawn facing north to ``facing`` (clockwise seen from above)."""
    turns = {"north": 0, "east": 1, "south": 2, "west": 3}.get(facing, 0)
    out = []
    for x0, y0, z0, x1, y1, z1 in boxes:
        for _ in range(turns):  # (x, z) -> (1 - z, x)
            x0, z0, x1, z1 = 1 - z1, x0, 1 - z0, x1
        out.append([x0, y0, z0, x1, y1, z1])
    return out


def block_boxes(kind: str, props: dict) -> list[list[float]]:
    """Boxes [x0, y0, z0, x1, y1, z1] in block space (0..1), for the 3D preview."""
    if kind == "slab":
        return [[0, 0.5, 0, 1, 1, 1]] if props.get("type") == "top" else [[0, 0, 0, 1, 0.5, 1]]
    if kind == "stairs":
        for s in candidate_shapes({"stairs"}):
            if s.kind == "stairs" and dict(s.props) == {**props, "waterlogged": "false"}:
                a = s.mask_array()
                return [[dx / 2, dy / 2, dz / 2, dx / 2 + 0.5, dy / 2 + 0.5, dz / 2 + 0.5]
                        for dx, dy, dz in zip(*np.nonzero(a))]
    if kind == "shelf":
        # Facing north: back panel at the south side, with a lip at the top and bottom.
        north = [[0, 0, 13 / 16, 1, 1, 1], [0, 0, 11 / 16, 1, 4 / 16, 13 / 16], [0, 12 / 16, 11 / 16, 1, 1, 13 / 16]]
        return _turn(north, props.get("facing", "north"))
    if kind == "trapdoor":
        if props.get("open") == "true":
            return _turn([[0, 0, 13 / 16, 1, 1, 1]], props.get("facing", "north"))
        return [[0, 13 / 16, 0, 1, 1, 1]] if props.get("half") == "top" else [[0, 0, 0, 1, 3 / 16, 1]]
    if kind == "fence":
        boxes = [[6 / 16, 0, 6 / 16, 10 / 16, 1, 10 / 16]]
        for d in DIRS:
            if props.get(d) == "true":
                boxes += _turn([[7 / 16, 12 / 16, 0, 9 / 16, 15 / 16, 6 / 16],
                                [7 / 16, 6 / 16, 0, 9 / 16, 9 / 16, 6 / 16]], d)
        return boxes
    if kind == "button":
        face, facing = props.get("face", "floor"), props.get("facing", "north")
        if face == "wall":  # on the north face of the block to the south, pointing north
            return _turn([[5 / 16, 6 / 16, 14 / 16, 11 / 16, 10 / 16, 1]], facing)
        y0, y1 = (0, 2 / 16) if face == "floor" else (14 / 16, 1)
        box = [[5 / 16, y0, 6 / 16, 11 / 16, y1, 10 / 16]]
        return _turn(box, "east") if facing in ("east", "west") else box
    if kind == "wall":
        boxes = [[0.25, 0, 0.25, 0.75, 1, 0.75]]
        arms = {"north": [0.3125, 0, 0, 0.6875, 0.875, 0.5], "south": [0.3125, 0, 0.5, 0.6875, 0.875, 1],
                "west": [0, 0, 0.3125, 0.5, 0.875, 0.6875], "east": [0.5, 0, 0.3125, 1, 0.875, 0.6875]}
        boxes += [arms[d] for d in DIRS if props.get(d, "none") != "none"]
        return boxes
    return [[0, 0, 0, 1, 1, 1]]


def wall_connections(kinds: np.ndarray, walls: np.ndarray, kind: str = "wall") -> dict[str, np.ndarray]:
    """For each wall (or fence) voxel, whether it connects north/east/south/west
    (to its own kind or full blocks)."""
    solid = (kinds == kind) | (kinds == "full")
    out = {}
    xs, ys, zs = np.nonzero(walls)
    shape = np.array(kinds.shape)
    for d, (ox, oy, oz) in NEIGHBOUR.items():
        nx, ny, nz = xs + ox, ys + oy, zs + oz
        inside = (nx >= 0) & (nx < shape[0]) & (nz >= 0) & (nz < shape[2])
        conn = np.zeros(len(xs), dtype=bool)
        conn[inside] = solid[nx[inside], ny[inside], nz[inside]]
        out[d] = conn
    return out
