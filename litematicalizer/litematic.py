"""Writer for Litematica .litematic files (schematic format version 7)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Sequence

import numpy as np
from nbtlib import File
from nbtlib.tag import Byte, Compound, Int, IntArray, List, Long, LongArray, String

# Data version written by default. Matches the example schematic this project
# was built against; override with --data-version for other game versions.
DEFAULT_DATA_VERSION = 4790
LITEMATIC_VERSION = 7
LITEMATIC_SUBVERSION = 1

BlockState = tuple[str, dict[str, str]]


def pack_block_states(indices: np.ndarray, bits: int) -> np.ndarray:
    """Pack palette indices the way Litematica's LitematicaBitArray does.

    Values are stored back to back as little-endian bit fields and may span
    two longs (unlike vanilla chunk storage since 1.16).
    """
    flat = np.ascontiguousarray(indices, dtype=np.uint64).ravel()
    n = flat.size
    n_longs = (n * bits + 63) // 64
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    # (n, bits) matrix of the low `bits` bits of each value, LSB first.
    shifts = np.arange(bits, dtype=np.uint64)
    bit_matrix = ((flat[:, None] >> shifts) & np.uint64(1)).astype(np.uint8)
    stream = bit_matrix.ravel()
    padded = np.zeros(n_longs * 64, dtype=np.uint8)
    padded[: stream.size] = stream
    packed = np.packbits(padded, bitorder="little")  # bytes, LSB-first
    return packed.view("<u8").astype(np.uint64).view(np.int64)


def unpack_block_states(longs: Sequence[int], bits: int, count: int) -> np.ndarray:
    """Inverse of :func:`pack_block_states` (used for tests and inspection)."""
    raw = np.asarray(longs, dtype=np.int64).view(np.uint64).astype("<u8")
    stream = np.unpackbits(raw.view(np.uint8), bitorder="little")[: count * bits]
    weights = (np.uint64(1) << np.arange(bits, dtype=np.uint64))
    return (stream.reshape(count, bits).astype(np.uint64) * weights).sum(axis=1)


def write_litematic(
    path: str | Path,
    blocks: np.ndarray,
    palette: Sequence[BlockState],
    name: str = "Litematicalizerd",
    author: str = "Litematicalizer",
    description: str = "",
    data_version: int = DEFAULT_DATA_VERSION,
    region_name: str | None = None,
    tile_entities: Sequence[dict] = (),
) -> Path:
    """Write a single-region schematic.

    ``blocks`` is an int array indexed [x, y, z]; values index into
    ``palette``. ``palette[0]`` must be ``minecraft:air``.
    """
    if palette[0][0] != "minecraft:air":
        raise ValueError("palette[0] must be minecraft:air")
    blocks = np.asarray(blocks)
    sx, sy, sz = (int(v) for v in blocks.shape)
    # Litematica index order: x fastest, then z, then y.
    ordered = np.transpose(blocks, (1, 2, 0))  # -> [y, z, x]
    bits = max(2, int(len(palette) - 1).bit_length())
    longs = pack_block_states(ordered, bits)

    nbt_palette = List[Compound]()
    for block_id, props in palette:
        entry = Compound({"Name": String(block_id)})
        if props:
            entry["Properties"] = Compound({k: String(str(v)) for k, v in props.items()})
        nbt_palette.append(entry)

    total_blocks = int(np.count_nonzero(blocks))
    now = int(time.time() * 1000)
    size = Compound({"x": Int(sx), "y": Int(sy), "z": Int(sz)})
    region = Compound(
        {
            "Position": Compound({"x": Int(0), "y": Int(0), "z": Int(0)}),
            "Size": size,
            "BlockStatePalette": nbt_palette,
            "BlockStates": LongArray(longs.tolist()),
            "TileEntities": List[Compound]([_tile_entity(te) for te in tile_entities]),
            "Entities": List[Compound](),
            "PendingBlockTicks": List[Compound](),
            "PendingFluidTicks": List[Compound](),
        }
    )
    root = File(
        {
            "MinecraftDataVersion": Int(data_version),
            "Version": Int(LITEMATIC_VERSION),
            "SubVersion": Int(LITEMATIC_SUBVERSION),
            "Metadata": Compound(
                {
                    "Name": String(name),
                    "Author": String(author),
                    "Description": String(description),
                    "RegionCount": Int(1),
                    "TotalBlocks": Int(total_blocks),
                    "TotalVolume": Int(sx * sy * sz),
                    "EnclosingSize": Compound({"x": Int(sx), "y": Int(sy), "z": Int(sz)}),
                    "TimeCreated": Long(now),
                    "TimeModified": Long(now),
                }
            ),
            "Regions": Compound({region_name or name: region}),
        },
        gzipped=True,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    root.save(path)
    return path


def _tile_entity(te: dict) -> Compound:
    """Block entity NBT. Shelves get the same (empty) fields Litematica saves for them."""
    tag = Compound({"id": String(te["id"]), "x": Int(te["x"]), "y": Int(te["y"]), "z": Int(te["z"])})
    if te["id"] == "minecraft:shelf":
        tag["Items"] = List[Compound]()
        tag["align_items_to_bottom"] = Byte(0)
        tag["components"] = Compound()
    return tag


def read_litematic(path: str | Path) -> tuple[np.ndarray, list[BlockState], dict]:
    """Read the first region of a schematic into ([x,y,z] indices, palette, root)."""
    import nbtlib

    root = nbtlib.load(path)
    region = next(iter(root["Regions"].values()))
    size = region["Size"]
    sx, sy, sz = (abs(int(size[k])) for k in ("x", "y", "z"))
    palette = [
        (str(p["Name"]), {str(k): str(v) for k, v in p.get("Properties", {}).items()})
        for p in region["BlockStatePalette"]
    ]
    bits = max(2, (len(palette) - 1).bit_length())
    flat = unpack_block_states([int(v) for v in region["BlockStates"]], bits, sx * sy * sz)
    blocks = flat.reshape(sy, sz, sx).transpose(2, 0, 1).astype(np.int32)
    return blocks, palette, root
