"""Local web app: 3D previews of the model and its block version.

Runs a small HTTP server on 127.0.0.1 and opens it in your browser. Nothing
leaves your computer.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import socket
import tempfile
import threading
import traceback
import uuid
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

from .. import __version__
from ..blender import BLENDER_FORMATS, find_blender
from ..convert import ConvertOptions, convert
from ..palette import Palette, find_minecraft_jars, load_palette, read_texture
from ..textures import has_texture_image, pick_model, safe_extract
from ..voxelize import load_meshes

STATIC = Path(__file__).parent / "static"
MODEL_FORMATS = [".glb", ".gltf", ".obj", ".stl", ".ply", ".off", ".3mf", ".dae"] + sorted(BLENDER_FORMATS) + [".zip"]
WORK = Path(tempfile.gettempdir()) / "litematicalizer-web"


# --------------------------------------------------------------------------
# Background jobs (loading and converting can take a while)
# --------------------------------------------------------------------------

class Job:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self.log: list[str] = []
        self.status = "running"
        self.result = None
        self.error = None

    def run(self, fn):
        def target():
            try:
                self.result = fn(self.log.append)
                self.status = "done"
            except Exception as exc:  # reported to the page
                self.log.append(traceback.format_exc())
                self.error = str(exc)
                self.status = "error"

        threading.Thread(target=target, daemon=True).start()
        return self


class Session:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self.dir = WORK / self.id
        self.files = self.dir / "files"  # everything the user uploaded, folders kept
        self.out = self.dir / "out"  # previews and results
        self.files.mkdir(parents=True, exist_ok=True)
        self.out.mkdir(parents=True, exist_ok=True)
        self.main: Path | None = None
        self.meshes = None
        self.preview_glb: Path | None = None
        self.result = None
        self.voxels: bytes | None = None
        self.lock = threading.Lock()


class AppState:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self.jobs: dict[str, Job] = {}
        self.palettes: dict[str, Palette] = {}
        self.palette_lock = threading.Lock()

    def palette(self, source: str, log) -> Palette:
        with self.palette_lock:
            if source not in self.palettes:
                self.palettes[source] = load_palette(source, log=log)
            return self.palettes[source]

    def job(self, fn) -> Job:
        job = Job()
        self.jobs[job.id] = job
        return job.run(fn)


STATE = AppState()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def exclude_pattern(entry: str) -> str:
    """A "Never use" entry: '=oak_planks' is exactly that block, anything else a part of the name."""
    entry = entry.strip()
    if entry.startswith("="):
        name = entry[1:].strip().removeprefix("minecraft:")
        return f"^minecraft:{re.escape(name)}$"
    return entry

def find_schematic_folders() -> list[dict]:
    """Litematica 'schematics' folders: vanilla launcher and CurseForge instances."""
    home = Path.home()
    out = []
    appdata = os.environ.get("APPDATA")
    roots = [Path(appdata) / ".minecraft"] if appdata else []
    roots += [home / ".minecraft", home / "Library" / "Application Support" / "minecraft"]
    for r in roots:
        if r.is_dir() and not any(o["path"] == str(r / "schematics") for o in out):
            out.append({"name": "Minecraft launcher", "path": str(r / "schematics")})
    inst_root = home / "curseforge" / "minecraft" / "Instances"
    if inst_root.is_dir():
        for inst in sorted(inst_root.iterdir()):
            mods = inst / "mods"
            if mods.is_dir() and any("litematica" in m.name.lower() for m in mods.iterdir()):
                out.append({"name": f"CurseForge: {inst.name}", "path": str(inst / "schematics")})
    return out


def visible_voxels(blocks: np.ndarray, partial: set[int] | None = None) -> np.ndarray:
    """Mask of non-air voxels that can be seen: next to air, a partial block, or the edge.

    ``partial`` holds palette indices of slabs/stairs/walls (they never hide neighbours).
    """
    solid = blocks > 0
    opaque = solid.copy()
    if partial:
        opaque &= ~np.isin(blocks, list(partial))
    padded = np.pad(opaque, 1, constant_values=False)
    covered = np.ones_like(solid)
    for axis in range(3):
        for shift in (-1, 1):
            covered &= np.roll(padded, shift, axis=axis)[1:-1, 1:-1, 1:-1]
    return solid & ~covered


def voxel_payload(result, palette_source: str | None) -> dict:
    blocks = result.blocks
    boxes = result.boxes or {}
    vis = visible_voxels(blocks, set(boxes))
    by_id = {b.id: b for b in result.palette.blocks}
    groups = []
    xs, ys, zs = np.nonzero(vis)
    vals = blocks[xs, ys, zs]
    order = np.argsort(vals, kind="stable")
    xs, ys, zs, vals = xs[order], ys[order], zs[order], vals[order]
    uniq, starts = np.unique(vals, return_index=True)
    ends = list(starts[1:]) + [len(vals)]
    for v, a, b in zip(uniq, starts, ends):
        block_id, props = result.entries[v]
        block = by_id.get(block_id)
        pos = np.stack([xs[a:b], ys[a:b], zs[a:b]], axis=1).astype(np.uint16)
        groups.append({
            "id": block_id,
            "properties": props,
            "rgb": list(block.rgb) if block else [128, 128, 128],
            "top": list(block.top or block.rgb) if block else None,
            "bottom": list(block.bottom or block.rgb) if block else None,
            "textures": block.textures if block and palette_source else {},
            "boxes": boxes.get(int(v)),
            "model": block.model if block and block.model and palette_source else None,
            "turns": {"north": 0, "east": 1, "south": 2, "west": 3}.get(props.get("facing", "north"), 0),
            "positions": base64.b64encode(pos.tobytes()).decode(),
            "count": int(b - a),
        })
    return {"size": list(blocks.shape), "groups": groups}


def palette_asset_source(source: str) -> str | None:
    p = Path(source)
    if p.suffix.lower() in (".jar", ".zip") and p.is_file():
        return str(p)
    if p.is_dir():
        return str(p)
    return None


def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    return re.sub(r"[^\w.\- ()]", "_", name) or "model"


def safe_relpath(name: str) -> Path:
    """An uploaded file's path inside the session, keeping its folders but nothing unsafe."""
    # Keep names as they are (Japanese, "～", brackets...) so texture links still match;
    # only drop characters Windows can't store and anything that climbs out of the folder.
    parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p).strip() for p in name.replace("\\", "/").split("/")]
    parts = [p for p in parts if p and p not in (".", "..")]
    return Path(*parts) if parts else Path("model")


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = f"Litematicalizer/{__version__}"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # ---- responses
    def send_json(self, obj, status=200):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_bytes(self, data: bytes, ctype: str, extra: dict | None = None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def fail(self, msg, status=400):
        self.send_json({"error": msg}, status)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def session(self, sid) -> Session | None:
        return STATE.sessions.get(sid or "")

    # ---- routing
    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path in ("/", "/index.html"):
            return self.static("index.html")
        if path.startswith("/static/"):
            return self.static(unquote(path[len("/static/"):]))
        if path == "/api/info":
            jars = [str(j) for j in find_minecraft_jars()]
            return self.send_json({
                "version": __version__,
                "jars": jars,
                "blender": find_blender(),
                "formats": MODEL_FORMATS,
                "blender_formats": sorted(BLENDER_FORMATS),
                "schematic_folders": find_schematic_folders(),
            })
        if path == "/api/job":
            job = STATE.jobs.get(q.get("id", ""))
            if not job:
                return self.fail("unknown job", 404)
            since = int(q.get("since", 0))
            return self.send_json({"status": job.status, "log": job.log[since:], "next": len(job.log),
                                   "result": job.result if job.status == "done" else None,
                                   "error": job.error})
        if path == "/api/model.glb":
            s = self.session(q.get("session"))
            if not s or not s.preview_glb:
                return self.fail("no model", 404)
            return self.send_bytes(s.preview_glb.read_bytes(), "model/gltf-binary")
        if path == "/api/voxels":
            s = self.session(q.get("session"))
            if not s or s.voxels is None:
                return self.fail("no result", 404)
            return self.send_bytes(s.voxels, "application/json")
        if path == "/api/download":
            s = self.session(q.get("session"))
            if not s or not s.result:
                return self.fail("no result", 404)
            out = s.result.output
            return self.send_bytes(out.read_bytes(), "application/octet-stream",
                                   {"Content-Disposition": f'attachment; filename="{out.name}"'})
        if path == "/api/texture":
            src, ref = q.get("source", ""), q.get("ref", "")
            if not src or not ref or not palette_asset_source(src):
                return self.fail("bad texture request", 404)
            data = read_texture(src, ref)
            if data is None:
                return self.fail("texture not found", 404)
            return self.send_bytes(data, "image/png", {"Cache-Control": "max-age=86400"})
        return self.fail("not found", 404)

    def do_POST(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path == "/api/session":
            s = Session()
            STATE.sessions[s.id] = s
            return self.send_json({"session": s.id})
        if path == "/api/upload":
            s = self.session(q.get("session"))
            if not s:
                return self.fail("unknown session", 404)
            rel = safe_relpath(q.get("name", "model"))
            n = int(self.headers.get("Content-Length") or 0)
            dest = s.files / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "wb") as f:
                remaining = n
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if dest.suffix.lower() == ".zip":  # unpack downloads right away
                try:
                    safe_extract(dest, dest.with_suffix(""))
                    dest.unlink()
                except zipfile.BadZipFile:
                    return self.fail(f"{rel.name} is not a valid zip file", 400)
            return self.send_json({"ok": True, "name": rel.as_posix()})
        if path == "/api/load":
            body = self.body_json()
            s = self.session(body.get("session"))
            if not s:
                return self.fail("unknown session", 404)
            main = s.files / safe_relpath(body.get("main") or "")
            if not body.get("main") or not main.is_file():
                main = pick_model(s.files)  # e.g. a zip or folder: find the model inside
            if main is None:
                return self.fail("No 3D model file found in what you uploaded "
                                 f"({', '.join(MODEL_FORMATS)}).", 400)
            return self.send_json({"job": STATE.job(lambda log: self.load_model(s, main, log)).id})
        if path == "/api/convert":
            body = self.body_json()
            s = self.session(body.get("session"))
            if not s or s.meshes is None:
                return self.fail("load a model first", 400)
            return self.send_json({"job": STATE.job(lambda log: self.run_convert(s, body.get("options", {}), log)).id})
        if path == "/api/save":
            body = self.body_json()
            s = self.session(body.get("session"))
            if not s or not s.result:
                return self.fail("nothing to save", 400)
            allowed = {f["path"] for f in find_schematic_folders()}
            folder = body.get("folder", "")
            if folder not in allowed:
                return self.fail("unknown folder", 400)
            Path(folder).mkdir(parents=True, exist_ok=True)
            dest = Path(folder) / s.result.output.name
            shutil.copyfile(s.result.output, dest)
            return self.send_json({"saved": str(dest)})
        return self.fail("not found", 404)

    def static(self, rel):
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self.fail("not found", 404)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            ctype = "text/javascript"
        self.send_bytes(target.read_bytes(), ctype, {"Cache-Control": "no-cache"})

    # ---- jobs
    @staticmethod
    def load_model(s: Session, main: Path, log):
        import trimesh

        with s.lock:
            log(f"Loading {main.relative_to(s.files).as_posix()} ...")
            meshes = load_meshes(str(main), log=log, texture_dirs=[str(s.files)])
            scene = trimesh.Scene()
            for i, m in enumerate(meshes):
                scene.add_geometry(m, node_name=f"mesh{i}")
            s.preview_glb = s.out / "preview.glb"
            s.preview_glb.write_bytes(scene.export(file_type="glb"))
            s.meshes, s.main, s.result, s.voxels = meshes, main, None, None
            tris = sum(len(m.faces) for m in meshes)
            lo, hi = scene.bounds
            log(f"Loaded {len(meshes)} mesh(es), {tris:,} triangles")
            missing = sum(1 for m in meshes if _missing_texture(m))
            if missing:
                log(f"{missing} mesh(es) have UVs but no texture image could be found; "
                    "they use their material colour. Add the textures folder to fix this.")
            return {"triangles": int(tris), "meshes": len(meshes), "name": main.stem,
                    "main": main.relative_to(s.files).as_posix(), "missing_textures": missing,
                    "extent": [float(v) for v in (hi - lo)]}

    @staticmethod
    def run_convert(s: Session, o: dict, log):
        with s.lock:
            source = o.get("palette") or "auto"
            if source == "auto":
                jars = find_minecraft_jars()
                source = str(jars[0]) if jars else "builtin"
            base = STATE.palette(source, log)
            opts = ConvertOptions(
                size=int(o.get("size", 64)), axis=o.get("axis", "max"), up=o.get("up", "y"),
                fill=(o.get("fill") or "none").strip(), palette=source,
                allow_gravity=bool(o.get("allow_gravity", False)),
                allow_unstable=bool(o.get("allow_unstable", True)),
                exclude=[exclude_pattern(x) for x in o.get("exclude", "").split(",") if x.strip()],
                shapes=[k for k in o.get("shapes", []) if k in ("slab", "stairs", "wall", "shelf", "trapdoor", "fence", "button")],
                name=o.get("name") or s.main.stem, preview=False,
            )
            out = s.out / f"{safe_name(opts.name)}.litematic"
            res = convert(s.main, out, opts, log=log, meshes=s.meshes, base_palette=base)
            s.result = res
            asset_src = palette_asset_source(source)
            payload = voxel_payload(res, asset_src)
            payload["texture_source"] = asset_src
            s.voxels = json.dumps(payload).encode()
            counts = [{"id": k, "count": v} for k, v in res.block_counts.items()]
            rgb = {b.id: list(b.rgb) for b in res.palette.blocks}
            for c in counts:
                c["rgb"] = rgb.get(c["id"], [128, 128, 128])
            return {"size": list(res.size), "total": res.total_blocks, "counts": counts,
                    "types": len(counts), "file": out.name, "palette_size": len(res.palette),
                    "palette_source": res.palette.source}


def _missing_texture(mesh) -> bool:
    vis = mesh.visual
    if getattr(vis, "kind", None) != "texture" or getattr(vis, "uv", None) is None:
        return False
    return not has_texture_image(getattr(vis, "material", None))


def _free_port(preferred=8765) -> int:
    for port in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return sock.getsockname()[1]
            except OSError:
                continue
    return 0


def start_server(port: int | None = None) -> tuple[ThreadingHTTPServer, str]:
    """The app's local server (only reachable from this PC), not yet serving."""
    WORK.mkdir(parents=True, exist_ok=True)
    port = port or _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return httpd, f"http://127.0.0.1:{port}/"


def save_result_as(session_id: str, dest: str) -> str:
    """Copy a session's .litematic to ``dest`` (used by the desktop window's Save dialog)."""
    s = STATE.sessions.get(session_id)
    if not s or not s.result:
        raise ValueError("nothing converted yet")
    shutil.copyfile(s.result.output, dest)
    return dest


def result_name(session_id: str) -> str:
    s = STATE.sessions.get(session_id)
    return s.result.output.name if s and s.result else "schematic.litematic"


def main(open_browser: bool = True, port: int | None = None):
    httpd, url = start_server(port)
    print(f"Litematicalizer {__version__} is running at {url}")
    print("Keep this window open while you use the app. Close it (or press Ctrl+C) to quit.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
