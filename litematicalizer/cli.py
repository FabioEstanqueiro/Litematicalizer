"""Command line interface: ``litematicalizer model.glb -s 64``."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .convert import ConvertOptions, convert
from .litematic import DEFAULT_DATA_VERSION
from .palette import find_minecraft_jars, load_palette


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="litematicalizer",
        description="Convert a 3D model (OBJ, GLB/GLTF, STL, PLY, OFF, 3MF, DAE...) into a Litematica schematic.",
    )
    p.add_argument("input", nargs="?", help="3D model file, or a folder / .zip containing one")
    p.add_argument("-t", "--textures", action="append", default=[], metavar="FOLDER",
                   help="extra folder to search for texture images (repeatable)")
    p.add_argument("-o", "--output", help="output .litematic (default: next to the input)")
    p.add_argument("-s", "--size", type=int, default=64, help="size in blocks along --axis (default 64)")
    p.add_argument("--axis", default="max", choices=["max", "x", "y", "z"],
                   help="which dimension --size sets: longest side (default) or x/y(height)/z")
    p.add_argument("--up", default="y", choices=["y", "z", "x", "-y", "-z", "-x"],
                   help="the model's up axis (STL/3D-print files are usually z)")
    p.add_argument("--fill", default="none",
                   help="interior: none (hollow shell), match (nearest surface colour), or a block id like stone")
    p.add_argument("--palette", default="auto",
                   help="auto (your installed Minecraft), builtin, or a client .jar / resource pack / palette .json")
    p.add_argument("--allow-gravity", action="store_true", help="allow sand, gravel and concrete powder")
    p.add_argument("--no-unstable", action="store_true",
                   help="skip blocks that change over time (unwaxed copper, live coral, dirt, sponge...)")
    p.add_argument("--include", action="append", default=[], metavar="REGEX", help="only use block ids matching")
    p.add_argument("--exclude", action="append", default=[], metavar="REGEX", help="never use block ids matching")
    p.add_argument("--only", nargs="+", default=[], metavar="BLOCK", help="use exactly these blocks")
    p.add_argument("--smooth", action="store_true", help="smooth edges with slabs and stairs (= --shapes slab stairs)")
    p.add_argument("--shapes", nargs="+", default=[], choices=["slab", "stairs", "wall", "shelf", "trapdoor", "fence", "button"],
                   help="non-full blocks to use for smoother edges")
    p.add_argument("--samples", type=float, default=2.0, help="surface samples per block edge (default 2)")
    p.add_argument("--name", help="schematic name (default: input file name)")
    p.add_argument("--author", default="Litematicalizer")
    p.add_argument("--data-version", type=int, default=None,
                   help="Minecraft data version written to the file (default: read from the game jar, "
                        f"else {DEFAULT_DATA_VERSION})")
    p.add_argument("--no-preview", action="store_true", help="don't write the .preview.png")
    p.add_argument("--list-blocks", action="store_true", help="print the palette that would be used and exit")
    p.add_argument("--find-minecraft", action="store_true", help="show detected Minecraft installs and exit")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.find_minecraft:
        jars = find_minecraft_jars()
        print("\n".join(str(j) for j in jars) if jars else "No vanilla Minecraft install found.")
        return 0
    opts = ConvertOptions(
        size=args.size, axis=args.axis, up=args.up, fill=args.fill, palette=args.palette,
        allow_gravity=args.allow_gravity, allow_unstable=not args.no_unstable,
        include=args.include, exclude=args.exclude, only=args.only,
        samples_per_block=args.samples, texture_dirs=args.textures,
        shapes=sorted(set(args.shapes) | ({"slab", "stairs"} if args.smooth else set())), name=args.name, author=args.author,
        data_version=args.data_version, preview=not args.no_preview,
    )
    if args.list_blocks:
        pal = load_palette(opts.palette).filter(opts.allow_gravity, opts.allow_unstable,
                                                opts.include, opts.exclude, opts.only, opts.shapes)
        for b in pal.blocks:
            print(f"{b.id:45s} {b.shape:7s} #{b.rgb[0]:02x}{b.rgb[1]:02x}{b.rgb[2]:02x}")
        print(f"{len(pal)} blocks from {pal.source}")
        return 0
    if not args.input:
        build_parser().print_usage()
        return 2
    res = convert(args.input, args.output, opts)
    print("Top blocks:")
    for bid, n in list(res.block_counts.items())[:10]:
        print(f"  {n:7d}  {bid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
