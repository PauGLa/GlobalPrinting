// Visor 3D único para todas las impresoras: cama, volumen de impresión, pieza (STL/3MF) y laminado (gcode).
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { TransformControls } from "three/addons/controls/TransformControls.js";
import { STLLoader } from "three/addons/loaders/STLLoader.js";

const BLUE = 0x2f80ff;
let state = null;

function el(id) { return document.getElementById(id); }

function makeScene(container, bed) {
  const [w, d, h] = bed;
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setSize(container.clientWidth, container.clientHeight);
  renderer.setClearColor(0x07090d);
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
    new THREE.MeshStandardMaterial({ color: 0x141b26, roughness: 0.9 }));
  plate.position.set(w / 2, d / 2, -0.05);
  scene.add(plate);
  const step = size > 500 ? 50 : 10;
  const grid = [];
  for (let x = 0; x <= w + 0.01; x += step) grid.push(x, 0, 0, x, d, 0);
  for (let y = 0; y <= d + 0.01; y += step) grid.push(0, y, 0, w, y, 0);
  const gridGeo = new THREE.BufferGeometry();
  gridGeo.setAttribute("position", new THREE.Float32BufferAttribute(grid, 3));
  scene.add(new THREE.LineSegments(gridGeo, new THREE.LineBasicMaterial({ color: 0x1f2836 })));
  // Volumen
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, d, h)),
    new THREE.LineBasicMaterial({ color: 0x24324a }));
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
  if (info.kind === "none") {
    el("v-canvas").innerHTML = `<div class="v-empty">${info.note || "No hay vista para este archivo."}</div>`;
    return;
  }
  const ctx = makeScene(el("v-canvas"), info.bed);
  state = ctx;
  try {
    if (info.kind === "toolpath") await showToolpath(ctx, jobId);
    else await showMesh(ctx, jobId, info);
  } catch (e) {
    el("v-status").textContent = "No se pudo cargar la vista: " + e.message;
  }
}

export function closeViewer() {
  if (state) { state.tc?.detach(); state.dispose(); state = null; }
}
