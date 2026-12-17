import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const $ = (id) => document.getElementById(id);
const state = { info: null, session: null, model: null, converting: false, pending: false, voxelSize: null };

// ------------------------------------------------------------------ viewports
class Viewport {
  constructor(host) {
    this.host = host;
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.localClippingEnabled = true;
    this.renderer.setClearColor(0x15171c);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
    this.camera.position.set(60, 50, 90);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = false;
    this.controls.addEventListener('change', () => { this.render(); this.onChange?.(); });
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x445066, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.8);
    sun.position.set(0.6, 1, 0.45);
    this.scene.add(sun);
    const fill = new THREE.DirectionalLight(0xffffff, 0.5);
    fill.position.set(-0.7, 0.2, -0.6);
    this.scene.add(fill);
    this.content = new THREE.Group();
    this.scene.add(this.content);
    this.grid = null;
    new ResizeObserver(() => this.resize()).observe(host);
  }
  attach() {
    if (!this.renderer.domElement.parentNode) {
      this.host.querySelector('.placeholder')?.remove();
      this.host.appendChild(this.renderer.domElement);
      this.resize();
    }
  }
  resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.render();
  }
  render() { this.renderer.render(this.scene, this.camera); }
  clear() {
    for (const child of [...this.content.children]) {
      this.content.remove(child);
      child.traverse?.((o) => {
        if (!o.geometry?.userData.shared) o.geometry?.dispose();
        const m = o.material;
        (Array.isArray(m) ? m : m ? [m] : []).forEach((x) => { if (!x.userData.shared) x.dispose(); });
      });
    }
  }
  setGrid(sx, sz, visible) {
    if (this.grid) { this.scene.remove(this.grid); this.grid.geometry.dispose(); }
    const n = Math.max(sx, sz, 1);
    this.grid = new THREE.GridHelper(n, n, 0x4a5060, 0x30343e);
    this.grid.position.set(n / 2, 0, n / 2);
    this.grid.visible = visible;
    this.scene.add(this.grid);
  }
  frame(size) {
    const [sx, sy, sz] = size;
    const center = new THREE.Vector3(sx / 2, sy / 2, sz / 2);
    const r = Math.max(sx, sy, sz);
    this.controls.target.copy(center);
    this.camera.near = r / 200; this.camera.far = r * 50;
    this.camera.position.copy(center).add(new THREE.Vector3(0.9, 0.55, 1.25).multiplyScalar(r * 1.15));
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.render();
  }
}

const modelView = new Viewport($('model-view'));
// Metallic / PBR models look black without something to reflect.
modelView.scene.environment = new THREE.PMREMGenerator(modelView.renderer)
  .fromScene(new RoomEnvironment(), 0.04).texture;
modelView.scene.environmentIntensity = 0.45;
const voxelView = new Viewport($('voxel-view'));
let syncing = false;
function link(a, b) {
  a.onChange = () => {
    if (syncing || !$('link').checked) return;
    syncing = true;
    b.camera.position.copy(a.camera.position);
    b.camera.quaternion.copy(a.camera.quaternion);
    b.camera.near = a.camera.near; b.camera.far = a.camera.far;
    b.camera.updateProjectionMatrix();
    b.controls.target.copy(a.controls.target);
    b.controls.update();
    b.render();
    syncing = false;
  };
}
link(modelView, voxelView);
link(voxelView, modelView);

// Same rotations as litematicalizer.voxelize.UP_ROTATIONS (model up axis -> +Y).
function upMatrix(up) {
  const m = new THREE.Matrix4();
  const X = new THREE.Vector3(1, 0, 0), Z = new THREE.Vector3(0, 0, 1);
  switch (up) {
    case 'z': return m.makeRotationAxis(X, -Math.PI / 2);
    case 'x': return m.makeRotationAxis(Z, Math.PI / 2);
    case '-y': return m.makeRotationAxis(X, Math.PI);
    case '-z': return m.makeRotationAxis(X, Math.PI / 2);
    case '-x': return m.makeRotationAxis(Z, -Math.PI / 2);
    default: return m;
  }
}

// Place the original model in block coordinates, exactly like the voxeliser does.
function placeModel() {
  if (!state.model) return null;
  const { inner, outer } = state.model;
  inner.matrixAutoUpdate = false;
  inner.matrix.copy(upMatrix($('up').value));
  outer.scale.setScalar(1); outer.position.set(0, 0, 0);
  outer.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(inner);
  const ext = box.getSize(new THREE.Vector3());
  const axis = $('axis').value;
  const ref = axis === 'max' ? Math.max(ext.x, ext.y, ext.z) : ext[axis];
  const size = Number($('size').value) || 64;
  const s = size / (ref || 1);
  outer.scale.setScalar(s);
  outer.position.copy(box.min).multiplyScalar(-s);
  outer.updateMatrixWorld(true);
  return [Math.max(1, Math.ceil(ext.x * s - 1e-6)), Math.max(1, Math.ceil(ext.y * s - 1e-6)),
          Math.max(1, Math.ceil(ext.z * s - 1e-6))];
}

// ------------------------------------------------------------------ server calls
async function api(path, body, raw) {
  const res = await fetch(path, body === undefined ? {} : {
    method: 'POST', body: raw ? body : JSON.stringify(body),
    headers: raw ? {} : { 'Content-Type': 'application/json' },
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function log(text, cls) {
  const el = $('log');
  const line = document.createElement('div');
  line.textContent = text;
  if (cls) line.className = cls;
  el.appendChild(line);
  el.scrollTop = el.scrollHeight;
}

function busy(text) {
  $('busy').hidden = !text;
  $('busy-text').textContent = text || '';
}

async function runJob(path, body) {
  const { job } = await api(path, body);
  let since = 0;
  for (;;) {
    await new Promise((r) => setTimeout(r, 250));
    const s = await api(`/api/job?id=${job}&since=${since}`);
    s.log.forEach((l) => { log(l); if (!l.includes('\n')) busy(l); });
    since = s.next;
    if (s.status === 'done') return s.result;
    if (s.status === 'error') throw new Error(s.error);
  }
}

// ------------------------------------------------------------------ loading a model
// Files are passed around as { file, path } so folder structure survives the upload.
const extOf = (name) => name.slice(name.lastIndexOf('.')).toLowerCase();
const MODEL_PRIORITY = ['.gltf', '.glb', '.blend', '.fbx', '.obj', '.dae', '.3mf', '.usdz', '.usd', '.usdc',
  '.usda', '.abc', '.x3d', '.wrl', '.stl', '.ply', '.off'];
function pickMain(items) {
  const models = items.filter((it) => MODEL_PRIORITY.includes(extOf(it.path)));
  models.sort((a, b) => (MODEL_PRIORITY.indexOf(extOf(a.path)) - MODEL_PRIORITY.indexOf(extOf(b.path)))
    || (a.path.split('/').length - b.path.split('/').length));
  return models[0] || null; // null: let the server look inside zips
}

const asItems = (fileList) => [...fileList].map((f) => ({ file: f, path: f.webkitRelativePath || f.name }));

// Dropped folders: walk them with the entries API.
async function itemsFromDrop(dt) {
  const entries = [...dt.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.length) return asItems(dt.files);
  const out = [];
  async function walk(entry, prefix) {
    if (entry.isFile) {
      const file = await new Promise((res, rej) => entry.file(res, rej));
      out.push({ file, path: prefix + file.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
        if (!batch.length) break;
        for (const e of batch) await walk(e, `${prefix}${entry.name}/`);
      }
    }
  }
  for (const e of entries) await walk(e, '');
  return out;
}

async function upload(session, items, prefix = '') {
  let n = 0;
  for (const it of items) {
    busy(`Uploading ${++n} of ${items.length}...`);
    await api(`/api/upload?session=${session}&name=${encodeURIComponent(prefix + it.path)}`, it.file, true);
  }
}

async function loadModel() {
  const ext = state.main ? extOf(state.main) : '';
  busy(state.info.blender_formats.includes(ext) ? 'Converting with Blender...' : 'Loading model...');
  const info = await runJob('/api/load', { session: state.session, main: state.main });
  state.main = info.main;
  $('model-info').textContent = `${info.main}: ${info.triangles.toLocaleString()} triangles in ${info.meshes} mesh(es)`;
  $('tex-warning').hidden = !info.missing_textures;
  $('tex-warning-text').textContent = `${info.missing_textures} part(s) of the model have no texture. ` +
    'If its textures are in a folder somewhere else, add that folder:';
  await showModel();
  $('convert').disabled = false;
  await convertNow();
}

async function openItems(items) {
  if (!items.length) return;
  const main = pickMain(items);
  const hasZip = items.some((it) => extOf(it.path) === '.zip');
  if (!main && !hasZip) {
    log(`None of these is a model file I can read (${state.info.formats.join(', ')}).`, 'error');
    $('log-box').open = true;
    return;
  }
  if (main && state.info.blender_formats.includes(extOf(main.path)) && !state.info.blender) {
    log(`${extOf(main.path)} files need Blender installed. Install it from blender.org, or export the model as .glb from Blender.`, 'error');
    $('log-box').open = true;
    return;
  }
  try {
    $('convert').disabled = true;
    const { session } = await api('/api/session', {});
    await upload(session, items);
    state.session = session;
    state.main = main ? main.path : null;
    await loadModel();
  } catch (e) {
    log(e.message, 'error'); $('log-box').open = true;
  } finally {
    busy('');
  }
}

async function addTextures(items) {
  if (!state.session || !items.length) return;
  try {
    await upload(state.session, items, `_added_textures/${Date.now()}/`);
    await loadModel();
  } catch (e) {
    log(e.message, 'error'); $('log-box').open = true;
  } finally {
    busy('');
  }
}

async function showModel() {
  const gltf = await new GLTFLoader().loadAsync(`/api/model.glb?session=${state.session}&t=${Date.now()}`);
  modelView.clear();
  const inner = new THREE.Group(), outer = new THREE.Group();
  inner.add(gltf.scene); outer.add(inner);
  gltf.scene.traverse((o) => {
    if (o.isMesh) {
      const mats = Array.isArray(o.material) ? o.material : [o.material];
      mats.forEach((m) => { m.side = THREE.DoubleSide; });
    }
  });
  modelView.content.add(outer);
  state.model = { inner, outer };
  modelView.attach();
  const dims = placeModel();
  modelView.setGrid(dims[0], dims[2], $('gridlines').checked);
  modelView.frame(dims);
  modelView.onChange?.();
}

// ------------------------------------------------------------------ converting
function options() {
  const fill = $('fill').value === 'custom' ? ($('fill-block').value.trim() || 'stone') : $('fill').value;
  return {
    size: Number($('size').value) || 64, axis: $('axis').value, up: $('up').value, fill,
    palette: $('palette').value, allow_gravity: $('gravity').checked,
    allow_unstable: $('unstable').checked, exclude: $('exclude').value,
    shapes: ['slab', 'stairs', 'shelf', 'trapdoor', 'fence', 'button', 'wall'].filter((k) => $(`shape-${k}`).checked),
  };
}

async function convertNow() {
  if (!state.session) return;
  if (state.converting) { state.pending = true; return; }
  state.converting = true;
  $('convert').disabled = true;
  try {
    busy('Converting...');
    const res = await runJob('/api/convert', { session: state.session, options: options() });
    busy('Building 3D preview...');
    const vox = await api(`/api/voxels?session=${state.session}`);
    showResult(res, vox);
  } catch (e) {
    log(e.message, 'error'); $('log-box').open = true;
  } finally {
    state.converting = false;
    $('convert').disabled = false;
    busy('');
    if (state.pending) { state.pending = false; convertNow(); }
  }
}

const texLoader = new THREE.TextureLoader();
const texCache = new Map();
const clipPlane = new THREE.Plane(new THREE.Vector3(0, -1, 0), 1e6);
function texture(source, ref) {
  const key = `${source}|${ref}`;
  if (!texCache.has(key)) {
    const t = texLoader.load(`/api/texture?source=${encodeURIComponent(source)}&ref=${encodeURIComponent(ref)}`,
      () => voxelView.render());
    t.magFilter = THREE.NearestFilter;
    t.minFilter = THREE.NearestMipmapLinearFilter;
    t.colorSpace = THREE.SRGBColorSpace;
    texCache.set(key, t);
  }
  return texCache.get(key);
}

function blockMaterials(group, source, useTextures) {
  const mat = (opts) => new THREE.MeshLambertMaterial({ ...opts, clippingPlanes: [clipPlane] });
  const tx = group.textures || {};
  if (useTextures && source && tx.side) {
    // Cut-out textures (trapdoors with holes...): see-through pixels are dropped, and
    // shaped blocks show their far faces through the holes.
    const tex = (ref) => ({ map: texture(source, ref), alphaTest: 0.5,
      side: group.boxes ? THREE.DoubleSide : THREE.FrontSide });
    const side = mat(tex(tx.side));
    const top = mat(tex(tx.top || tx.side));
    const bottom = mat(tex(tx.bottom || tx.side));
    return [side, side, top, bottom, side, side]; // +x -x +y -y +z -z
  }
  const c = (rgb) => new THREE.Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace);
  const side = mat({ color: c(group.rgb) });
  return [side, side, mat({ color: c(group.top || group.rgb) }), mat({ color: c(group.bottom || group.rgb) }), side, side];
}

// Geometry for a block made of boxes in 0..1 block space (slabs, stairs, walls).
// Faces are grouped like BoxGeometry (+x -x +y -y +z -z) so the same 6 materials apply,
// and UVs come from the face's position in the block so textures line up like in game.
const geomCache = new Map();
function boxesGeometry(boxes) {
  const key = JSON.stringify(boxes);
  if (geomCache.has(key)) return geomCache.get(key);
  const pos = [], nor = [], uv = [], groups = [[], [], [], [], [], []];
  const faces = [
    { n: [1, 0, 0], c: (b) => [[b[3], b[1], b[5]], [b[3], b[1], b[2]], [b[3], b[4], b[2]], [b[3], b[4], b[5]]], uv: (p) => [1 - p[2], p[1]] },
    { n: [-1, 0, 0], c: (b) => [[b[0], b[1], b[2]], [b[0], b[1], b[5]], [b[0], b[4], b[5]], [b[0], b[4], b[2]]], uv: (p) => [p[2], p[1]] },
    { n: [0, 1, 0], c: (b) => [[b[0], b[4], b[5]], [b[3], b[4], b[5]], [b[3], b[4], b[2]], [b[0], b[4], b[2]]], uv: (p) => [p[0], 1 - p[2]] },
    { n: [0, -1, 0], c: (b) => [[b[0], b[1], b[2]], [b[3], b[1], b[2]], [b[3], b[1], b[5]], [b[0], b[1], b[5]]], uv: (p) => [p[0], p[2]] },
    { n: [0, 0, 1], c: (b) => [[b[0], b[1], b[5]], [b[3], b[1], b[5]], [b[3], b[4], b[5]], [b[0], b[4], b[5]]], uv: (p) => [p[0], p[1]] },
    { n: [0, 0, -1], c: (b) => [[b[3], b[1], b[2]], [b[0], b[1], b[2]], [b[0], b[4], b[2]], [b[3], b[4], b[2]]], uv: (p) => [1 - p[0], p[1]] },
  ];
  let v = 0;
  for (const b of boxes) {
    faces.forEach((f, fi) => {
      const corners = f.c(b);
      for (const p of corners) {
        pos.push(p[0] - 0.5, p[1] - 0.5, p[2] - 0.5);
        nor.push(...f.n);
        uv.push(...f.uv(p));
      }
      groups[fi].push(v, v + 1, v + 2, v, v + 2, v + 3);
      v += 4;
    });
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  const index = [];
  groups.forEach((idx, mi) => { g.addGroup(index.length, idx.length, mi); index.push(...idx); });
  g.setIndex(index);
  g.userData.shared = true;
  geomCache.set(key, g);
  return g;
}

// Geometry from the game's own model elements (used for shelves), with their texture
// coordinates, turned by `turns` x 90 degrees clockwise (seen from above) like blockstates do.
// Returns [geometry, texture refs in material order].
function elementsGeometry(elements, turns) {
  const key = JSON.stringify([elements, turns]);
  if (geomCache.has(key)) return geomCache.get(key);
  const corners = {
    east: (b) => [[b[3], b[1], b[5]], [b[3], b[1], b[2]], [b[3], b[4], b[2]], [b[3], b[4], b[5]]],
    west: (b) => [[b[0], b[1], b[2]], [b[0], b[1], b[5]], [b[0], b[4], b[5]], [b[0], b[4], b[2]]],
    up: (b) => [[b[0], b[4], b[5]], [b[3], b[4], b[5]], [b[3], b[4], b[2]], [b[0], b[4], b[2]]],
    down: (b) => [[b[0], b[1], b[2]], [b[3], b[1], b[2]], [b[3], b[1], b[5]], [b[0], b[1], b[5]]],
    south: (b) => [[b[0], b[1], b[5]], [b[3], b[1], b[5]], [b[3], b[4], b[5]], [b[0], b[4], b[5]]],
    north: (b) => [[b[3], b[1], b[2]], [b[0], b[1], b[2]], [b[0], b[4], b[2]], [b[3], b[4], b[2]]],
  };
  const normals = { east: [1, 0, 0], west: [-1, 0, 0], up: [0, 1, 0], down: [0, -1, 0], south: [0, 0, 1], north: [0, 0, -1] };
  const turn = (x, z) => { for (let i = 0; i < turns; i++) [x, z] = [1 - z, x]; return [x, z]; };
  const pos = [], nor = [], uv = [], byTex = new Map();
  let v = 0;
  for (const el of elements) {
    const b = [...el.from, ...el.to].map((c) => c / 16);
    for (const [face, spec] of Object.entries(el.faces)) {
      const [u0, v0, u1, v1] = (spec.uv || [0, 0, 16, 16]).map((c) => c / 16);
      const uvs = [[u0, 1 - v1], [u1, 1 - v1], [u1, 1 - v0], [u0, 1 - v0]];
      corners[face](b).forEach((p, i) => {
        const [x, z] = turn(p[0], p[2]);
        pos.push(x - 0.5, p[1] - 0.5, z - 0.5);
        const n = normals[face];
        const [nx, nz] = turn(n[0] + 0.5, n[2] + 0.5).map((c) => c - 0.5);
        nor.push(nx, n[1], nz);
        uv.push(...uvs[i]);
      });
      if (!byTex.has(spec.texture)) byTex.set(spec.texture, []);
      byTex.get(spec.texture).push(v, v + 1, v + 2, v, v + 2, v + 3);
      v += 4;
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  const index = [], texs = [];
  for (const [t, idx] of byTex) { g.addGroup(index.length, idx.length, texs.length); index.push(...idx); texs.push(t); }
  g.setIndex(index);
  g.userData.shared = true;
  const out = [g, texs];
  geomCache.set(key, out);
  return out;
}

function buildVoxels() {
  const vox = state.voxels;
  if (!vox) return;
  voxelView.clear();
  const box = boxesGeometry([[0, 0, 0, 1, 1, 1]]);
  const m = new THREE.Matrix4();
  const useTextures = $('textures').checked;
  for (const g of vox.groups) {
    const bytes = Uint8Array.from(atob(g.positions), (ch) => ch.charCodeAt(0));
    const pos = new Uint16Array(bytes.buffer);
    let geom = g.boxes ? boxesGeometry(g.boxes) : box;
    let mats = blockMaterials(g, vox.texture_source, useTextures);
    if (g.model && useTextures && vox.texture_source) {
      const [mg, texs] = elementsGeometry(g.model, g.turns || 0);
      geom = mg;
      mats = texs.map((t) => new THREE.MeshLambertMaterial({
        map: texture(vox.texture_source, t), alphaTest: 0.5, side: THREE.DoubleSide, clippingPlanes: [clipPlane] }));
    }
    const mesh = new THREE.InstancedMesh(geom, mats, g.count);
    for (let i = 0; i < g.count; i++) {
      m.makeTranslation(pos[3 * i] + 0.5, pos[3 * i + 1] + 0.5, pos[3 * i + 2] + 0.5);
      mesh.setMatrixAt(i, m);
    }
    mesh.instanceMatrix.needsUpdate = true;
    mesh.userData.block = g.id;
    voxelView.content.add(mesh);
  }
  voxelView.render();
}

function showResult(res, vox) {
  const first = !state.voxelSize;
  const changed = !state.voxelSize || state.voxelSize.join() !== vox.size.join();
  state.voxels = vox;
  state.voxelSize = vox.size;
  voxelView.attach();
  buildVoxels();
  const [sx, sy, sz] = vox.size;
  voxelView.setGrid(sx, sz, $('gridlines').checked);
  const dims = placeModel();
  modelView.setGrid(dims[0], dims[2], $('gridlines').checked);
  modelView.render();
  $('layer').max = sy; $('layer').value = sy; setLayer();
  if (first || changed) { voxelView.frame(vox.size); voxelView.onChange?.(); }
  $('dims').textContent = `${sx} x ${sy} x ${sz}`;

  $('result').hidden = false;
  $('stats').innerHTML = '';
  const stat = (k, v) => { $('stats').insertAdjacentHTML('beforeend', `<b>${k}</b><span>${v}</span>`); };
  stat('Size', `${sx} wide x ${sy} tall x ${sz} deep`);
  stat('Blocks', res.total.toLocaleString());
  stat('Block types', `${res.types} (of ${res.palette_size} available)`);
  stat('Colours from', res.palette_source.split(/[\\/]/).pop());
  $('download').href = `/api/download?session=${state.session}&t=${Date.now()}`;
  $('download').textContent = `Download ${res.file}`;
  $('save-msg').textContent = '';

  const tex = new Map(vox.groups.map((g) => [g.id, g.textures?.side]));
  const list = $('counts');
  list.innerHTML = '';
  for (const c of res.counts) {
    const li = document.createElement('li');
    const sw = document.createElement('span');
    sw.className = 'sw';
    sw.style.background = `rgb(${c.rgb.join(',')})`;
    const t = tex.get(c.id);
    if (t && vox.texture_source) {
      sw.style.backgroundImage = `url("/api/texture?source=${encodeURIComponent(vox.texture_source)}&ref=${encodeURIComponent(t)}")`;
    }
    const name = document.createElement('span');
    name.textContent = c.id.replace('minecraft:', '').replaceAll('_', ' ');
    const n = document.createElement('span');
    n.className = 'n';
    const stacks = Math.floor(c.count / 64), rest = c.count % 64;
    n.textContent = `${c.count.toLocaleString()}` + (stacks ? ` (${stacks}x64${rest ? ` + ${rest}` : ''})` : '');
    const x = document.createElement('button');
    x.className = 'never';
    x.textContent = '\u00d7';
    x.title = `Never use ${name.textContent}: add it to the "Never use" list and convert again`;
    x.addEventListener('click', () => neverUse(c.id));
    const thumb = document.createElement('span');
    thumb.className = 'thumb';
    thumb.append(sw, x);
    li.append(thumb, name, n);
    list.appendChild(li);
  }
}

// Add one exact block to the "Never use" list and convert again.
function neverUse(id) {
  const entry = '=' + id.replace('minecraft:', '');
  const items = $('exclude').value.split(',').map((s) => s.trim()).filter(Boolean);
  if (!items.includes(entry)) items.push(entry);
  $('exclude').value = items.join(', ');
  clearTimeout(timer);
  convertNow();
}

function setLayer() {
  const v = Number($('layer').value), max = Number($('layer').max);
  clipPlane.constant = v >= max ? 1e6 : v;
  $('layer-val').textContent = v >= max ? 'all' : `${v} of ${max}`;
  voxelView.render();
}

// ------------------------------------------------------------------ wiring
let timer = null;
function settingsChanged(reposition) {
  if (reposition && state.model) {
    const dims = placeModel();
    modelView.setGrid(dims[0], dims[2], $('gridlines').checked);
    modelView.render();
  }
  if (!$('auto').checked || !state.session) return;
  clearTimeout(timer);
  timer = setTimeout(convertNow, 450);
}

async function init() {
  state.info = await api('/api/info');
  $('version').textContent = `v${state.info.version}`;
  $('formats').textContent = state.info.formats.join(' ');
  const pal = $('palette');
  for (const j of state.info.jars) {
    const name = j.split(/[\\/]/).slice(-2, -1)[0];
    pal.add(new Option(`Minecraft ${name} (installed)`, j));
  }
  pal.add(new Option('Built-in colours (no textures)', 'builtin'));
  for (const f of state.info.schematic_folders) $('save-folder').add(new Option(f.name, f.path));
  $('save-row').hidden = !state.info.schematic_folders.length;
  if (!state.info.jars.length) log('No installed Minecraft found, so built-in block colours will be used.');
}

$('pick-files').addEventListener('click', () => $('file').click());
$('pick-folder').addEventListener('click', () => $('folder').click());
$('add-textures').addEventListener('click', () => $('tex-folder').click());
$('file').addEventListener('change', (e) => { openItems(asItems(e.target.files)); e.target.value = ''; });
$('folder').addEventListener('change', (e) => { openItems(asItems(e.target.files)); e.target.value = ''; });
$('tex-folder').addEventListener('change', (e) => { addTextures(asItems(e.target.files)); e.target.value = ''; });
const drop = $('drop');
['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('over')));
document.body.addEventListener('dragover', (e) => e.preventDefault());
document.body.addEventListener('drop', async (e) => {
  e.preventDefault();
  drop.classList.remove('over');
  const items = await itemsFromDrop(e.dataTransfer);
  // Dropping only images onto a loaded model adds them as textures.
  if (state.session && items.length && items.every((it) => /\.(png|jpe?g|tga|bmp|tiff?|webp|dds)$/i.test(it.path))) {
    addTextures(items);
  } else {
    openItems(items);
  }
});

$('size-range').addEventListener('input', () => { $('size').value = $('size-range').value; settingsChanged(true); });
$('size').addEventListener('change', () => { $('size-range').value = $('size').value; settingsChanged(true); });
['axis', 'up'].forEach((id) => $(id).addEventListener('change', () => settingsChanged(true)));
['palette', 'gravity', 'unstable', 'exclude', 'fill-block', 'shape-slab', 'shape-stairs', 'shape-shelf', 'shape-trapdoor', 'shape-fence', 'shape-button', 'shape-wall'].forEach((id) => $(id).addEventListener('change', () => settingsChanged(false)));
$('fill').addEventListener('change', () => { $('fill-block').hidden = $('fill').value !== 'custom'; settingsChanged(false); });
$('convert').addEventListener('click', convertNow);
$('textures').addEventListener('change', buildVoxels);
$('gridlines').addEventListener('change', () => {
  [modelView, voxelView].forEach((v) => { if (v.grid) { v.grid.visible = $('gridlines').checked; v.render(); } });
});
$('layer').addEventListener('input', setLayer);
$('link').addEventListener('change', () => voxelView.onChange?.());
$('save').addEventListener('click', async () => {
  try {
    const r = await api('/api/save', { session: state.session, folder: $('save-folder').value });
    $('save-msg').textContent = `Saved to ${r.saved}`;
  } catch (e) { $('save-msg').textContent = e.message; }
});

// In the desktop app (Litematicalizer.exe) the Download button opens a normal Save dialog.
$('download').addEventListener('click', async (ev) => {
  if (!window.pywebview?.api?.save_result) return;
  ev.preventDefault();
  try {
    const where = await window.pywebview.api.save_result(state.session);
    if (where) $('save-msg').textContent = `Saved to ${where}`;
  } catch (e) { $('save-msg').textContent = String(e.message || e); }
});

init().catch((e) => log(e.message, 'error'));
window.litematicalizer = { modelView, voxelView, state };
