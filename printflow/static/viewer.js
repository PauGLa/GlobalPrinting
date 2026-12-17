// Visor 3D único para todas las impresoras: cama, volumen de impresión, pieza (STL/3MF) y laminado (gcode).
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { TransformControls } from "three/addons/controls/TransformControls.js";
import { STLLoader } from "three/addons/loaders/STLLoader.js";

const BLUE = 0x2f80ff;
let state = null;

function el(id) { return document.getElementById(id); }

// ---- La impresora, para saber siempre dónde estás ----
const PRINTER_COLOR = { resin: 0xff8a1f, fdm: 0x9aa0aa };
export function printerSvg(tech) {
  if (tech === "resin")  // Form: base, tapa naranja translúcida y plataforma
    return `<svg viewBox="0 0 64 72" width="56" height="62"><rect x="8" y="50" width="48" height="16" rx="2" fill="#3a3a40"/>
      <rect x="12" y="8" width="40" height="44" rx="3" fill="#ff8a1f" opacity=".55" stroke="#ff8a1f"/>
      <rect x="20" y="16" width="24" height="4" fill="#d4d4d8"/><rect x="31" y="10" width="2" height="8" fill="#d4d4d8"/>
      <rect x="18" y="46" width="28" height="4" fill="#71717a"/></svg>`;
  return `<svg viewBox="0 0 64 72" width="56" height="62"><rect x="8" y="6" width="4" height="60" fill="#a1a1aa"/>
    <rect x="52" y="6" width="4" height="60" fill="#a1a1aa"/><rect x="8" y="6" width="48" height="4" fill="#a1a1aa"/>
    <rect x="8" y="28" width="48" height="3" fill="#d4d4d8"/><path d="M30 31h6l-3 6z" fill="#ff5a4e"/>
    <rect x="12" y="54" width="40" height="4" fill="#71717a"/><rect x="6" y="64" width="52" height="4" fill="#3a3a40"/></svg>`;
}

function labelPlane(text, sub, width) {  // nombre de la impresora "pintado" delante de la cama
  const c = document.createElement("canvas"); c.width = 1024; c.height = 160;
  const g = c.getContext("2d");
  g.fillStyle = "#ffffff"; g.font = "600 72px Inter, Segoe UI, sans-serif"; g.fillText(text, 8, 78);
  g.fillStyle = "#a1a1aa"; g.font = "400 40px Inter, Segoe UI, sans-serif"; g.fillText(sub, 8, 138);
  const tex = new THREE.CanvasTexture(c); tex.anisotropy = 4;
  const w = Math.min(width, 420), m = new THREE.Mesh(new THREE.PlaneGeometry(w, w * 160 / 1024),
    new THREE.MeshBasicMaterial({ map: tex, transparent: true }));
  return m;
}

function dressPrinter(scene, info) {  // un esbozo de la máquina alrededor del volumen
  const [w, d, h] = info.bed, tech = info.technology;
  // estructura semitransparente: se ve la máquina pero nunca tapa la pieza
  const mat = new THREE.MeshStandardMaterial({ color: PRINTER_COLOR[tech] || 0x9aa0aa, roughness: .6, transparent: true, opacity: .22, depthWrite: false });
  if (tech === "resin") {
    const cover = new THREE.Mesh(new THREE.BoxGeometry(w * 1.15, d * 1.3, h * 1.05),
      new THREE.MeshStandardMaterial({ color: 0xff8a1f, transparent: true, opacity: .10, depthWrite: false }));
    cover.position.set(w / 2, d / 2, h * 1.05 / 2); scene.add(cover);
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(cover.geometry), new THREE.LineBasicMaterial({ color: 0xff8a1f }));
    edges.position.copy(cover.position); scene.add(edges);
    const base = new THREE.Mesh(new THREE.BoxGeometry(w * 1.25, d * 1.4, 18), new THREE.MeshStandardMaterial({ color: 0x2a2a30 }));
    base.position.set(w / 2, d / 2, -10); scene.add(base);
  } else {
    const t = Math.max(5, Math.min(w, d) * .015);
    for (const [x, y] of [[-t, -t], [w + t, -t], [-t, d + t], [w + t, d + t]]) {
      const post = new THREE.Mesh(new THREE.BoxGeometry(t, t, h + t), mat); post.position.set(x, y, (h + t) / 2); scene.add(post);
    }
    for (const y of [-t, d + t]) { const bar = new THREE.Mesh(new THREE.BoxGeometry(w + 3 * t, t, t), mat); bar.position.set(w / 2, y, h + t); scene.add(bar); }
    const gantry = new THREE.Mesh(new THREE.BoxGeometry(t * .8, d + 2 * t, t * .8), mat); gantry.position.set(w * .2, d / 2, h * .55); scene.add(gantry);
  }
  const lab = labelPlane(info.printer || "Sin impresora", `${info.technology === "resin" ? "Resina" : "FDM"} · ${info.bed.join(" × ")} mm`, w);
  lab.position.set(lab.geometry.parameters.width / 2, -Math.max(20, d * .08), 0.5); scene.add(lab);
}

function overlay(container, info) {
  const o = document.createElement("div");
  o.className = "v-printer";
  o.innerHTML = `${printerSvg(info.technology)}<div><div class="v-pname">${info.printer || "Sin impresora asignada"}</div>
    <div class="v-pmeta">${info.technology === "resin" ? "Resina" : info.technology === "fdm" ? "Filamento" : ""} · ${info.bed.join(" × ")} mm${info.material ? " · " + info.material : ""}</div></div>`;
  container.appendChild(o);
}

function makeScene(container, bed) {
  const [w, d, h] = bed;
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setSize(container.clientWidth, container.clientHeight);
  renderer.setClearColor(0x0e0e10);
  container.innerHTML = "";
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, container.clientWidth / container.clientHeight, 1, 20000);
  camera.up.set(0, 0, 1);
  const size = Math.max(w, d, h);
  camera.position.set(w * 0.5 + size * 0.9, -size * 0.9, size * 0.8);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(w / 2, d / 2, Math.min(h, size) * 0.15);
  controls.update();

  scene.add(new THREE.HemisphereLight(0xdde8ff, 0x1a2230, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(w, -d, h * 2);
  scene.add(sun);

  // Cama
  const plate = new THREE.Mesh(new THREE.PlaneGeometry(w, d),
    new THREE.MeshStandardMaterial({ color: 0x232328, roughness: 0.9 }));
  plate.position.set(w / 2, d / 2, -0.05);
  scene.add(plate);
  const step = size > 500 ? 50 : 10;
  const grid = [];
  for (let x = 0; x <= w + 0.01; x += step) grid.push(x, 0, 0, x, d, 0);
  for (let y = 0; y <= d + 0.01; y += step) grid.push(0, y, 0, w, y, 0);
  const gridGeo = new THREE.BufferGeometry();
  gridGeo.setAttribute("position", new THREE.Float32BufferAttribute(grid, 3));
  scene.add(new THREE.LineSegments(gridGeo, new THREE.LineBasicMaterial({ color: 0x34343b })));
  // Volumen
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, d, h)),
    new THREE.LineBasicMaterial({ color: 0x4a4a52 }));
  box.position.set(w / 2, d / 2, h / 2);
  scene.add(box);

  let alive = true;
  const loop = () => { if (!alive) return; renderer.render(scene, camera); requestAnimationFrame(loop); };
  loop();
  const onResize = () => {
    camera.aspect = container.clientWidth / container.clientHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(container.clientWidth, container.clientHeight);
  };
  addEventListener("resize", onResize);
  return { renderer, scene, camera, controls, bed,
    dispose() { alive = false; removeEventListener("resize", onResize); renderer.dispose(); } };
}

// Acerca la cámara a la pieza (en camas grandes como la Giga, la pieza se vería diminuta)
function fitTo(ctx, box) {
  if (box.isEmpty()) return;
  const c = new THREE.Vector3(), sz = new THREE.Vector3();
  box.getCenter(c); box.getSize(sz);
  const r = Math.max(sz.x, sz.y, sz.z, 40);
  ctx.controls.target.copy(c);
  ctx.camera.position.set(c.x + r * 1.3, c.y - r * 1.5, c.z + r * 1.2);
  ctx.controls.update();
}

async function showToolpath(ctx, jobId) {
  el("v-status").textContent = "Cargando el laminado…";
  const data = await (await fetch(`/api/jobs/${jobId}/toolpath.json`)).json();
  const pos = [], col = [], ends = [];
  const zmax = data.z[data.z.length - 1] || 1;
  const c = new THREE.Color();
  data.segs.forEach((s, i) => {
    const z = data.z[i];
    c.setHSL(0.6 - 0.12 * (z / zmax), 0.85, 0.55);
    for (let k = 0; k < s.length; k += 4) {
      pos.push(s[k], s[k + 1], z, s[k + 2], s[k + 3], z);
      col.push(c.r, c.g, c.b, c.r, c.g, c.b);
    }
    ends.push(pos.length / 3);
  });
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  const lines = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ vertexColors: true }));
  ctx.scene.add(lines);
  fitTo(ctx, new THREE.Box3().setFromObject(lines));

  const slider = el("v-layer");
  slider.hidden = false;
  slider.max = data.z.length;
  slider.value = data.z.length;
  const label = el("v-layer-label");
  const update = () => {
    const n = +slider.value;
    geo.setDrawRange(0, n ? ends[n - 1] : 0);
    label.textContent = n ? `Capa ${n} de ${data.z.length} · Z ${data.z[n - 1].toFixed(2)} mm` : "Sin capas";
  };
  slider.oninput = update;
  update();
  el("v-status").textContent = data.simplified ? "Vista aligerada (pieza muy grande)." : "";
}

async function showMesh(ctx, jobId, info) {
  el("v-status").textContent = "Cargando la pieza…";
  const buf = await (await fetch(`/api/jobs/${jobId}/mesh.stl`)).arrayBuffer();
  const geo = new STLLoader().parse(buf);
  geo.computeBoundingBox();
  const bb = geo.boundingBox;
  const center = new THREE.Vector3();
  bb.getCenter(center);
  // La pieza gira sobre su centro y se apoya en la cama
  geo.translate(-center.x, -center.y, -bb.min.z);
  geo.computeVertexNormals();
  const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: BLUE, roughness: 0.55, metalness: 0.05 }));
  const [w, d] = ctx.bed;
  const p = info.placement;
  const inBed = bb.min.x >= 0 && bb.max.x <= w && bb.min.y >= 0 && bb.max.y <= d;
  if (p) { mesh.position.set(p.x, p.y, 0); mesh.rotation.z = THREE.MathUtils.degToRad(p.rz || 0); }
  else if (inBed) mesh.position.set(center.x, center.y, 0);     // posición del slicer
  else mesh.position.set(w / 2, d / 2, 0);                        // STL suelto: al centro
  ctx.scene.add(mesh);

  const tc = new TransformControls(ctx.camera, ctx.renderer.domElement);
  tc.attach(mesh);
  tc.setMode("translate");
  tc.showZ = false;
  tc.addEventListener("dragging-changed", e => { ctx.controls.enabled = !e.value; });
  tc.addEventListener("objectChange", () => check());
  ctx.scene.add(tc.getHelper());
  ctx.tc = tc;

  const box = new THREE.Box3();
  function check() {
    mesh.position.z = 0;
    box.setFromObject(mesh);
    const out = box.min.x < 0 || box.min.y < 0 || box.max.x > w || box.max.y > d || box.max.z > ctx.bed[2];
    mesh.material.color.set(out ? 0xff5d5d : BLUE);
    const s = new THREE.Vector3(); box.getSize(s);
    el("v-status").textContent = (out ? "⚠ La pieza se sale de la cama. " : "") +
      `Tamaño ${s.x.toFixed(0)} × ${s.y.toFixed(0)} × ${s.z.toFixed(0)} mm`;
    el("v-save").disabled = false;
  }
  el("v-edit").hidden = false;
  el("v-move").onclick = () => { tc.setMode("translate"); tc.showX = tc.showY = true; tc.showZ = false; };
  el("v-rotate").onclick = () => { tc.setMode("rotate"); tc.showX = tc.showY = false; tc.showZ = true; };
  el("v-center").onclick = () => { mesh.position.set(w / 2, d / 2, 0); check(); };
  el("v-save").onclick = async () => {
    const placement = { x: +mesh.position.x.toFixed(2), y: +mesh.position.y.toFixed(2),
                        rz: +THREE.MathUtils.radToDeg(mesh.rotation.z).toFixed(1) };
    const r = await fetch(`/api/jobs/${jobId}`, { method: "PATCH", headers: { "Content-Type": "application/json" },
                                                  body: JSON.stringify({ placement }) });
    el("v-status").textContent = r.ok ? "Posición guardada: se usará al laminar." : "No se pudo guardar.";
    el("v-save").disabled = r.ok;
  };
  check();
  fitTo(ctx, new THREE.Box3().setFromObject(mesh).union(new THREE.Box3(
    new THREE.Vector3(mesh.position.x - 1, mesh.position.y - 1, 0), new THREE.Vector3(mesh.position.x + 1, mesh.position.y + 1, 1))));
  el("v-save").disabled = true;
}

export async function openViewer(jobId, title) {
  closeViewer();
  const info = await (await fetch(`/api/jobs/${jobId}/preview`)).json();
  el("v-title").textContent = title;
  el("v-sub").textContent = `${info.printer || "Sin impresora"} · cama ${info.bed.join(" × ")} mm` + (info.file ? ` · ${info.file}` : "");
  el("v-layer").hidden = true; el("v-layer-label").textContent = "";
  el("v-edit").hidden = true; el("v-status").textContent = "";
  el("viewer").showModal();
  const host = el("v-canvas");
  if (info.kind === "none" || info.kind === "image") {
    host.innerHTML = info.kind === "image"
      ? `<div class="v-image"><img src="/api/jobs/${jobId}/render.png" alt=""><div class="muted v-img-note">Vista de PreForm (archivo .form)</div></div>`
      : `<div class="v-empty">${info.note || "No hay vista para este archivo."}</div>`;
    if (info.kind === "image") {
      const img = host.querySelector("img");
      img.onerror = () => { el("v-status").textContent = "PreForm no ha podido generar la imagen"; };
      img.onload = () => trimImage(img);
    }
    overlay(host, info); confirmBar(host, jobId, info);
    return;
  }
  const ctx = makeScene(host, info.bed);
  dressPrinter(ctx.scene, info);
  overlay(host, info); confirmBar(host, jobId, info);
  state = ctx;
  try {
    if (info.kind === "toolpath") await showToolpath(ctx, jobId);
    else await showMesh(ctx, jobId, info);
  } catch (e) {
    el("v-status").textContent = "No se pudo cargar la vista: " + e.message;
  }
}

function trimImage(img) {  // quita el margen transparente que deja PreForm alrededor de las piezas
  if (img.dataset.trimmed) return;
  const w = img.naturalWidth, h = img.naturalHeight, c = document.createElement("canvas");
  c.width = w; c.height = h;
  const g = c.getContext("2d"); g.drawImage(img, 0, 0);
  const d = g.getImageData(0, 0, w, h).data;
  let x0 = w, y0 = h, x1 = -1, y1 = -1;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    if (d[(y * w + x) * 4 + 3] > 8) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
  }
  if (x1 < 0) return;
  const pad = Math.round(Math.max(x1 - x0, y1 - y0) * 0.04);
  x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad); x1 = Math.min(w - 1, x1 + pad); y1 = Math.min(h - 1, y1 + pad);
  if (x0 === 0 && y0 === 0 && x1 === w - 1 && y1 === h - 1) return;
  const o = document.createElement("canvas");
  o.width = x1 - x0 + 1; o.height = y1 - y0 + 1;
  o.getContext("2d").drawImage(c, x0, y0, o.width, o.height, 0, 0, o.width, o.height);
  img.dataset.trimmed = "1"; img.src = o.toDataURL("image/png");
}

function confirmBar(host, jobId, info) {  // pieza "posible": pedir que alguien la confirme
  if (!info.excel || info.certain || info.kind === "none") return;
  const b = document.createElement("div");
  b.className = "v-confirm";
  b.innerHTML = `<span>Pieza <b>posible</b> (${info.how || "la más parecida"}): ${info.file}. ¿Es esta?</span>
    <button class="primary" data-a="ok">Sí, es esta</button><button data-a="other">Elegir otra</button>`;
  b.onclick = async e => { const a = e.target.dataset.a; if (!a) return;
    if (a === "ok") { await fetch(`/api/jobs/${jobId}/link/confirm`, {method: "POST", headers: {"X-User": encodeURIComponent(document.getElementById("who")?.value || "")}}); b.remove(); }
    else { el("viewer").close(); window.openJob?.(jobId); } };
  host.appendChild(b);
}

export function closeViewer() {
  if (state) { state.tc?.detach(); state.dispose(); state = null; }
}
