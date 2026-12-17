<p align="center"><img src="docs/logo.png" alt="Litematicalizer logo" width="128"></p>

# Litematicalizer

Litematicalizer turns any 3D model into a [Litematica](https://www.curseforge.com/minecraft/mc-mods/litematica) schematic built from real Minecraft blocks. It samples the model's colours and textures, picks the closest-coloured block for every voxel, and can smooth the surface with slabs, stairs, shelves, trapdoors, fences and buttons. You then load the `.litematic` in Minecraft with Litematica and build it block by block, or paste it in creative.

Everything runs on your own computer. Nothing is uploaded.

**[⬇ Download the latest version](https://github.com/FabioEstanqueiro/Litematicalizer/releases/latest)** · Windows 10/11 installer, no admin rights needed.

**Contents:** [Install](#install) · [Using the app](#using-the-app) · [Getting it into Minecraft](#getting-it-into-minecraft) · [Troubleshooting](#troubleshooting) · [Run from source](#run-from-source) · [Build the exe and installer](#build-the-exe-and-the-installer) · [Command line](#command-line) · [How it works](#how-it-works-details)

## Install

**Windows (recommended):** download `Litematicalizer-Setup-<version>.exe` from the [latest release](https://github.com/FabioEstanqueiro/Litematicalizer/releases/latest) (under **Assets**).

1. Double-click the installer. It doesn't need admin rights.
2. Windows may say the app is from an unknown publisher, because it isn't code-signed. Click **More info**, then **Run anyway**.
3. Pick whether you want a desktop icon, then click **Install**. Litematicalizer is added to the Start menu.
4. To remove it later, use **Settings → Apps → Installed apps → Litematicalizer → Uninstall**.

All versions are on the [Releases page](https://github.com/FabioEstanqueiro/Litematicalizer/releases). You can also build the installer yourself with `build-installer.bat` (see [below](#build-the-exe-and-the-installer)), or run the app from source.

**What you need:**

| | |
| --- | --- |
| Windows 10 or 11 | The app window uses Microsoft Edge WebView2, which Windows already includes. Without it, the app opens in your browser instead. |
| Minecraft Java Edition (optional) | Used for exact block colours and textures. Without it, a built-in block list is used. |
| [Blender](https://www.blender.org/download/) (optional) | Only needed to open `.blend`, `.fbx`, `.usd`, `.abc` and `.x3d` files. |
| [Litematica](https://www.curseforge.com/minecraft/mc-mods/litematica) mod | To use the schematic in game (needs Fabric or NeoForge). |

## Using the app

1. **Open a model.** Drag a 3D file onto the left side of the window, or click to browse. You can drop a single file, the model's **whole folder**, or the **.zip** you downloaded. Supported: `.glb`, `.gltf`, `.obj` (+ `.mtl`), `.stl`, `.ply`, `.off`, `.3mf`, `.dae`, and through Blender `.blend`, `.fbx`, `.usd`, `.abc`, `.x3d`.
2. **Check the two previews.** Left is the original model, right is the block version, drawn with real block textures. The cameras are linked, so drag either one to look around.
3. **Set the size.** Size is the length of the longest side in blocks (or pick an axis, for example the height). Bigger models keep more detail but need more blocks.
4. **Fix the orientation** if the model lies on its side: change **Up axis** (most GLB/OBJ files use Y, 3D-printing files usually use Z).
5. **Choose the shapes.** Slabs, stairs, shelves, trapdoors, fences and buttons smooth curves and keep small details. Walls are off by default. Turn any of them off for a simpler build.
6. **Choose the fill.** Hollow (cheapest), filled with matching colours, or filled with one block.
7. **Pick the blocks.** The **Blocks used** list shows each block, how many you need and how many stacks of 64. Hover a block and click the **×** on its picture to never use it again; the model re-converts straight away. You can also type block names or patterns in the never-use box, or allow falling blocks such as sand.
8. **Use "Show layers up to"** to slice the preview by height, handy while building layer by layer.
9. **Save the schematic.** Click **Download .litematic**, or save it straight into a Minecraft or CurseForge instance's `schematics` folder.

Every change re-converts automatically.

**Missing textures?** Downloaded models often point to textures on the artist's computer. Litematicalizer searches the model's folder, subfolders and the .zip for them by name. If parts still come out grey or white, a yellow box appears: click **Add textures folder**, or drop the texture images onto the window.

## Getting it into Minecraft

1. Install [Litematica](https://www.curseforge.com/minecraft/mc-mods/litematica) and its required library, MaLiLib.
2. Put the `.litematic` file in `.minecraft\schematics\` (or `<instance>\schematics\` for CurseForge, Prism and similar launchers). The app can save there directly.
3. In game, press **M** to open the Litematica menu, choose **Load Schematics**, pick the file and click **Load Schematic**.
4. Move the ghost build into place (**Placement settings**), then build it. Litematica's **Material List** shows what you still need, and the app's block list shows the same counts.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Windows blocks the installer or the app | Click **More info → Run anyway**. The app isn't code-signed. |
| The model has no colours or textures | Drop the whole folder or .zip instead of a single file, or use **Add textures folder**. |
| `.blend` / `.fbx` files don't open | Install Blender. Litematicalizer finds it in `C:\Program Files\Blender Foundation`, on PATH, or via the `BLENDER` environment variable. |
| The model lies on its side | Change **Up axis**. |
| The first conversion takes a while | The block list is read from your Minecraft install once, then cached in `%USERPROFILE%\.litematicalizer\`. |
| Something else goes wrong | Look in `%USERPROFILE%\.litematicalizer\app.log` and include it when reporting the problem. |
| The exe shows an old icon | That's Windows' icon cache. Restart Explorer or sign out and back in. |

## Run from source

Needs Python 3.10 or newer.

**Easiest (Windows):** double-click `run-gui.bat`. The first time, it finds Python (or offers to install Python 3.12 with winget), creates `.venv` and installs the app. The app then opens in your browser at `http://127.0.0.1:8765`. Keep the console window open while you use it; close it to quit.

**By hand (any OS):**

```bash
git clone https://github.com/FabioEstanqueiro/Litematicalizer.git
cd Litematicalizer
python -m venv .venv
.venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -e .              # add [formats] for .dae, [desktop] for the native window
litematicalizer-app           # the app with 3D previews
litematicalizer model.glb -s 96   # or the command line
```

**Tests:**

```bash
pip install -e .[dev]
pytest
```

## Build the exe and the installer

These scripts are for Windows. Each creates its own `.venv-build` and installs what it needs.

- **`build-exe.bat`** builds `Litematicalizer.exe` in the repository folder (about 70 MB, a few minutes the first time). It's a standalone desktop app with its own window and no console, and runs without Python. You can copy it anywhere. It starts a few seconds slower than `run-gui.bat` because it unpacks itself first.
- **`build-installer.bat`** builds the exe, then packs it into `installer\Litematicalizer-Setup-<version>.exe` with [Inno Setup](https://jrsoftware.org/isinfo.php). If Inno Setup is missing, it installs it for your user with winget. It takes about 1.5 minutes. Share that one file.

The version comes from `pyproject.toml` and `litematicalizer/__init__.py`; bump both before building a release. The build files are in `packaging/` (`litematicalizer.spec` for PyInstaller, `installer.iss` for Inno Setup, the app entry point and the icons). Build outputs (`.venv-build/`, `Litematicalizer.exe`, `installer/`) are ignored by git.

## Command line

```
litematicalizer INPUT [-o OUT.litematic] [-t TEXTURE_FOLDER] [-s SIZE] [--axis max|x|y|z] [--up y|z|x|-y|-z|-x]
               [--fill none|match|BLOCK] [--palette auto|builtin|PATH]
               [--allow-gravity] [--no-unstable] [--include REGEX] [--exclude REGEX] [--only BLOCK ...]
               [--smooth] [--shapes slab stairs shelf trapdoor fence button wall] [--samples N] [--name NAME] [--author NAME] [--data-version N] [--no-preview]
litematicalizer --list-blocks       # show the palette that would be used
litematicalizer --find-minecraft    # show detected installs
```

| Option | Meaning |
| --- | --- |
| `-s, --size` | Size in blocks of the longest side (or of `--axis`; `--axis y` sets the height). |
| `--up` | The model's up axis. Most GLB/OBJ files are `y`; STL and 3D-printing files are usually `z`. |
| `INPUT` | A model file, or a folder / .zip containing one (the best model file inside is picked). |
| `-t, --textures` | Extra folder to search for texture images (repeatable). |
| `--smooth` / `--shapes` | Use slabs and stairs (`--smooth`), plus shelves, trapdoors, fences, buttons and walls if listed, to smooth the surface and keep small details. |
| `--fill` | `none` = hollow shell (default, cheapest to build), `match` = fill the inside with the nearest surface colour, or any block id such as `stone`. |
| `--exclude` / `--include` | Regex on block ids, e.g. `--exclude "_ore$" --exclude glazed`. |
| `--only` | Restrict to a hand-picked list, e.g. `--only white_wool black_wool red_wool`. |
| `--data-version` | Game data version written into the file. Default: read from the Minecraft jar, else 4790 (same as the example aqueduct schematic). |

## How it works (details)

1. **Load** the model with [trimesh](https://trimesh.org): GLB/GLTF, OBJ (+MTL and textures), STL, PLY, OFF, 3MF, DAE (with `pip install -e .[formats]`). **.blend, .fbx, .usd, .abc, .x3d** are converted automatically through your installed Blender (found in `C:\Program Files\Blender Foundation`, on PATH, or via the `BLENDER` environment variable). Only image textures plugged into a material's Base Color survive; procedural Blender materials come through as their base colour.
2. **Voxelize**: every triangle is sampled on a lattice at most half a block apart, so no block the surface passes through is missed. Colour comes from the texture (UVs), vertex colours, face colours or the material colour, and is averaged per block in linear light. Transparent texture pixels (alpha < 50%) are treated as holes.
3. **Pick blocks**: each block colour is matched to the nearest block in CIELAB colour space.
4. **Write** a Litematica v7 schematic (one region) plus a `.preview.png` with front, side and top views.

## Textures in other folders

Downloaded models often point at textures that aren't where the model says: a path from the artist's computer (`C:\Users\artist\...\wood.tga`), a `../textures/` folder, or no link at all. Litematicalizer looks for them itself:

- **By file name** in the model's folder and all its subfolders, in folders next to it called `textures`, `Textures`, `tex`, `maps`, `images`, `materials` ..., and in any folder you add. A different extension also counts (`wood.tga` finds `wood.png`).
- **If a material has no texture linked at all**, a single obvious colour map (`*_BaseColor`, `*_Albedo`, `*_Diffuse`, or one named after the material) is used. Normal, roughness, metal and preview images are ignored.
- **.blend / .fbx** files get the same treatment through Blender's "Find Missing Files".

In the app, drop the whole downloaded folder or .zip. If parts still have no texture, a yellow box appears: click **Add textures folder** (or drop the images onto the window). On the command line: `litematicalizer model.obj -t path\to\textures`, or pass the folder or .zip as the input.

## Smoothing and details: slabs, stairs, shelves, trapdoors, fences, buttons and walls

Turn on **Slabs** / **Stairs** (on by default in the app) or pass `--smooth` (`--shapes slab stairs wall` for walls too). The model is then voxelized at half-block detail, so each block is 2 x 2 x 2 sub-cells, and every block's filled sub-cells are compared with the shapes Minecraft can make: full block, top/bottom slab, stairs in every direction (straight, inner and outer corners, upside down) and wall posts. The closest shape wins, and stairs get the right `facing`, `half` and `shape` in the schematic.

- Slabs and stairs smooth slopes and curved tops/bottoms.
- **Shelves** (on by default in the app, `--shapes shelf`) act as vertical slabs: a thin panel against the inside half of a block, open towards the outside, on upright surfaces. They only come in wood colours, so where no shelf is within a small colour difference of the best full block, the full block is used instead. Each shelf gets an (empty) block entity, like Litematica saves them.
- **Trapdoors** (`--shapes trapdoor`) are used for thin, free-standing sheets: a plate or fin with nothing on either side of it. Flat ones become closed trapdoors (top or bottom), upright ones open trapdoors against the right side. Against a body, slabs and shelves are still used.
- **Fences** (`--shapes fence`) and walls are only used for free-standing thin poles (antennas, masts, posts) at least two blocks tall with nothing beside them, so they don't stick out as spikes on the edges of round shapes. They connect to their neighbours. Fences are thinner, so they win over walls when both are on.
- **Buttons** (`--shapes button`) mark small bumps: a bump of a quarter block on a flat stretch of a full block's surface. They sit on the floor, ceiling or wall of the block they belong to.
- Shelves, trapdoors, fences and buttons only come in a few colours (mostly wood, plus copper and iron trapdoors and stone buttons). Where none is close to the wanted colour, the shape is replaced by what the block would otherwise be (a slab, a full block, or nothing for buttons).
- Colours are matched within each shape family, so a slope uses the best-coloured stairs that exist (wool, concrete, terracotta, stone, wood... in 26.3).
- Surface blocks never become air unless a full block is behind them, so thin shells (visors, open meshes) don't get holes.

## Block palette: "all available blocks"

By default (`--palette auto`) the app finds your installed Minecraft (`%APPDATA%\.minecraft\versions\...` or CurseForge's `curseforge\minecraft\Install\versions\...`, newest release) and reads every block in it that is a **full, opaque, untinted cube** (about 335 in 26.3: wool, concrete, terracotta, glazed terracotta, planks, logs, stone variants, ores, copper, coral, froglights, ...), plus every opaque **slab, stairs and wall** (about 100 / 97 / 32), the 13 wooden **shelves**, 22 **trapdoors**, 13 **fences** and 15 **buttons**. Results are cached in `~/.litematicalizer/`.

You can also point `--palette` at a specific client `.jar`, a resource pack `.zip`/folder (to match a texture pack), or a palette `.json`. If no game is found, the bundled `data/blocks.json` (average colours from 26.3, no game assets) is used.

Left out on purpose: transparent blocks (glass, leaves, ice), biome-tinted blocks (grass, leaves), other non-cubes (panes, plants, doors), and blocks that are dangerous or have block entities (TNT, spawners, infested stone, furnaces, command blocks, pistons, ...).

Falling blocks (sand, gravel, concrete powder) are off unless you pass `--allow-gravity`. `--no-unstable` also drops blocks that change by themselves (unwaxed copper, live coral, dirt, sponge, snow).

## Credits

The 3D previews use [three.js](https://threejs.org) (MIT licence, included in `litematicalizer/web/static/vendor`). Models are read with [trimesh](https://trimesh.org) and schematics written with [nbtlib](https://github.com/vberlier/nbtlib). Minecraft block textures and colours are read from your own game files at runtime; none are included in this repository. Not affiliated with Mojang or Microsoft.
