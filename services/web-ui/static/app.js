import * as THREE from "/vendor/three.module.min.js";
import { OrbitControls } from "/vendor/OrbitControls.js";

const state = {
  profile: null,
  live: null,
  showPlume: true,
  showSat: true,
  showCams: true,
  activeFeedId: null,
  selectedTank: null,
  selectedUnit: null,
  selectedShip: null,
  activeSkidUnit: "VPS-5",
  selectedSkidTag: "K-101",
  renderedControlsSkid: null,
};

let scene, camera, renderer, controls, raycaster, mouse;
let siteGroup = null;
let satMesh = null;
let instTanks = null;
let instTankLiquid = null;
let instPlume = null;
let windArrow = null;
let camGroup = null;
let camBeacons = {};
let clickableCams = [];
let aisGroup = null;
let aisMeshes = {};
let clickableShips = [];
let unitMeshes = {};
let skidHalos = {};
let clickableUnits = [];
let flareFlames = [];
let camAnimFrame = 0;
let sendChatQuestionGlobal = () => {};
let fleetPollTimer = null;
let lastFleetData = null;
let tourActive = false;
let tourIndex = 0;
let tourAutoTimer = null;
let tourBusy = false;
let isIdleSlept = false;

const fmt = (n) => Number(n ?? 0).toLocaleString("en-US");

function init3D() {
  const container = document.getElementById("canvas-3d");
  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x050912);
  scene.fog = new THREE.FogExp2(0x050912, 0.0018);

  camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.5, 900);
  camera.position.set(70, 72, 92);

  renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  container.appendChild(renderer.domElement);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.maxPolarAngle = Math.PI / 2 - 0.03;
  controls.target.set(-6, 2, -6);

  scene.add(new THREE.AmbientLight(0x9bc0e8, 0.8));
  const dir = new THREE.DirectionalLight(0xe4f1ff, 1.35);
  dir.position.set(60, 95, 45);
  scene.add(dir);

  const grid = new THREE.GridHelper(220, 88, 0x1e3a5f, 0x0f1d32);
  grid.position.y = 0.02;
  scene.add(grid);

  raycaster = new THREE.Raycaster();
  mouse = new THREE.Vector2();

  renderer.domElement.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    const rect = renderer.domElement.getBoundingClientRect();
    mouse.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
    mouse.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(mouse, camera);

    if (state.showCams && clickableCams.length) {
      const cHits = raycaster.intersectObjects(clickableCams, false);
      if (cHits.length && cHits[0].object.userData.feedId) {
        openCameraModal(cHits[0].object.userData.feedId);
        return;
      }
    }

    if (clickableShips.length) {
      const sHits = raycaster.intersectObjects(clickableShips, false);
      if (sHits.length && sHits[0].object.userData.aisShip) {
        state.selectedShip = sHits[0].object.userData.aisShip;
        state.selectedUnit = null;
        state.selectedTank = null;
        renderInspector();
        return;
      }
    }

    const uHits = raycaster.intersectObjects(clickableUnits, false);
    if (uHits.length && uHits[0].object.userData.unitId) {
      state.selectedUnit = uHits[0].object.userData.unitId;
      state.selectedTank = null;
      state.selectedShip = null;
      renderInspector();
      return;
    }
    if (instTanks) {
      const tHits = raycaster.intersectObject(instTanks, false);
      if (tHits.length && typeof tHits[0].instanceId === "number") {
        state.selectedTank = tHits[0].instanceId;
        state.selectedUnit = null;
        state.selectedShip = null;
        renderInspector();
      }
    }
  });

  window.addEventListener("resize", () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
  });

  const loop = () => {
    requestAnimationFrame(loop);
    camAnimFrame++;
    controls.update();
    // Subtle pulse on camera/sensor beacons
    const pulse = 1.0 + Math.sin(camAnimFrame * 0.08) * 0.14;
    for (const [fid, b] of Object.entries(camBeacons)) {
      b.rotation.y += 0.015;
      const isAlarm = b.userData.alarm;
      b.scale.setScalar(isAlarm ? pulse * 1.25 : 1.0);
    }
    // Live animated flare tip flame intensity driven by utilities.flare_mscfh
    const flRate = Number(state.live?.utilities?.flare_mscfh ?? 15);
    const flBoost = Math.min(2.8, Math.max(0.55, 0.55 + flRate / 45.0));
    const flicker = 1.0 + Math.sin(camAnimFrame * 0.27) * 0.14 + Math.cos(camAnimFrame * 0.43) * 0.08;
    for (const fl of flareFlames) {
      fl.scale.set(flBoost * 0.85, flBoost * flicker, flBoost * 0.85);
    }
    if (state.activeFeedId) renderLiveCameraCanvas();
    updateUnitCalloutPositions();
    renderer.render(scene, camera);
  };
  loop();
}

const unitCalloutEls = [];
const _projVec = new THREE.Vector3();

function rebuildUnitCallouts() {
  const layer = document.getElementById("unit-labels-layer");
  if (!layer) return;
  layer.innerHTML = "";
  unitCalloutEls.length = 0;
  const prof = state.profile;
  if (!prof) return;
  const skidSet = new Set(Object.keys(state.live?.unit_skids || {}));
  // Show clean labels for all Tier-2 skid units (plus main flare if < 4 labels)
  const units = prof.units || [];
  let targets = units.filter((u) => skidSet.has(u.id));
  if (!targets.length) targets = units.slice(0, 4);
  for (const u of targets) {
    const el = document.createElement("button");
    el.className = "unit-callout";
    el.textContent = u.id;
    el.title = `${u.id} — ${u.name} (click to inspect)`;
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      if (state.live?.unit_skids && state.live.unit_skids[u.id]) {
        openSkidModal(u.id);
      } else {
        state.selectedUnit = u.id;
        state.selectedTank = null;
        renderInspector();
      }
    });
    layer.appendChild(el);
    unitCalloutEls.push({ uid: u.id, el });
  }
}

function updateUnitCalloutPositions() {
  const layer = document.getElementById("unit-labels-layer");
  if (!layer || !camera) return;
  const visible = state.showLabels !== false;
  layer.style.display = visible ? "block" : "none";
  if (!visible || !unitCalloutEls.length) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  for (const item of unitCalloutEls) {
    const mesh = unitMeshes[item.uid];
    if (!mesh) { item.el.style.display = "none"; continue; }
    _projVec.copy(mesh.position);
    _projVec.y += (mesh.userData.height || 2.5) + 0.9;
    _projVec.project(camera);
    if (_projVec.z > 1.0) { item.el.style.display = "none"; continue; }
    const x = (_projVec.x * 0.5 + 0.5) * w;
    const y = (-_projVec.y * 0.5 + 0.5) * h;
    if (x < -40 || x > w + 40 || y < 56 || y > h - 20) {
      item.el.style.display = "none";
      continue;
    }
    item.el.style.display = "block";
    item.el.style.left = `${x.toFixed(0)}px`;
    item.el.style.top = `${y.toFixed(0)}px`;
    const skidSum = (state.live?.unit_skids?.[item.uid] || {}).summary || {};
    item.el.classList.toggle("is-alarm", (skidSum.alarm_count || 0) > 0);
  }
}

function disposeScene() {
  if (siteGroup) {
    siteGroup.traverse((obj) => {
      if (obj.geometry) obj.geometry.dispose();
      if (obj.material) {
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        mats.forEach((m) => {
          if (m.map) m.map.dispose();
          m.dispose();
        });
      }
    });
    scene.remove(siteGroup);
  }
  siteGroup = new THREE.Group();
  scene.add(siteGroup);
  satMesh = null;
  instTanks = null;
  instTankLiquid = null;
  instPlume = null;
  windArrow = null;
  camGroup = null;
  camBeacons = {};
  clickableCams = [];
  aisGroup = null;
  aisMeshes = {};
  clickableShips = [];
  unitMeshes = {};
  skidHalos = {};
  clickableUnits = [];
  flareFlames = [];
}

function buildIndustrialUnitGroup(u, r, h) {
  const grp = new THREE.Group();
  const id = String(u.id || "").toUpperCase();
  const cat = String(u.category || "").toLowerCase();
  const name = String(u.name || "").toLowerCase();
  const primaryMat = new THREE.MeshStandardMaterial({ color: u.color || "#22d3ee", roughness: 0.38, metalness: 0.48 });
  const steelMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.35, metalness: 0.68 });
  const darkMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.72, metalness: 0.25 });

  const addPart = (geo, mat, x, y, z, rx = 0, ry = 0, rz = 0) => {
    const m = new THREE.Mesh(geo, mat);
    m.position.set(x, y, z);
    if (rx) m.rotation.x = rx;
    if (ry) m.rotation.y = ry;
    if (rz) m.rotation.z = rz;
    m.userData = { unitId: u.id };
    grp.add(m);
    clickableUnits.push(m);
    return m;
  };

  // Concrete equipment pad plinth
  addPart(new THREE.BoxGeometry(r * 2.1, 0.16, r * 2.1), darkMat, 0, 0.08, 0);

  if (id.startsWith("FL-") || cat.includes("flare") || cat.includes("relief") || name.includes("flare")) {
    // 1. Elevated Flare Stack Derrick + Live Animated Flame Cone
    const sh = Math.max(h * 1.15, 4.2);
    addPart(new THREE.CylinderGeometry(r * 0.12, r * 0.22, sh, 12), steelMat, 0, sh * 0.5 + 0.16, 0);
    addPart(new THREE.CylinderGeometry(r * 0.28, r * 0.18, 0.5, 12), primaryMat, 0, sh + 0.2, 0);
    const flameMat = new THREE.MeshBasicMaterial({ color: 0xf97316, transparent: true, opacity: 0.92 });
    const flame = addPart(new THREE.ConeGeometry(r * 0.32, 1.35, 10), flameMat, 0, sh + 0.95, 0);
    flareFlames.push(flame);
    grp.userData = { unitId: u.id, height: sh + 1.4, primaryMat };
    return grp;
  }

  if (id.startsWith("CW-") || name.includes("cooling")) {
    // 2. Multi-Cell Induced-Draft Cooling Tower with Fan Shrouds
    const ch = Math.max(1.2, h * 0.72);
    addPart(new THREE.BoxGeometry(r * 2.1, ch, r * 1.45), primaryMat, 0, ch * 0.5 + 0.16, 0);
    const fanOff = [-0.62 * r, 0, 0.62 * r];
    for (const fx of fanOff) {
      addPart(new THREE.CylinderGeometry(r * 0.26, r * 0.30, 0.42, 14), steelMat, fx, ch + 0.34, 0);
    }
    grp.userData = { unitId: u.id, height: ch + 0.7, primaryMat };
    return grp;
  }

  if (id.includes("SPHERE") || id.startsWith("BOG-") || name.includes("sphere")) {
    // 3. Hortonsphere Pressure Storage Cluster
    const sr = Math.max(0.55, r * 0.52);
    const offsets = [[-sr * 1.15, -sr * 0.65], [sr * 1.15, -sr * 0.65], [0, sr * 1.05]];
    for (const [ox, oz] of offsets) {
      addPart(new THREE.SphereGeometry(sr, 18, 14), primaryMat, ox, sr + 0.48, oz);
      addPart(new THREE.CylinderGeometry(sr * 0.12, sr * 0.16, 0.55, 8), steelMat, ox, 0.38, oz);
    }
    grp.userData = { unitId: u.id, height: sr * 2 + 0.6, primaryMat };
    return grp;
  }

  if (id.startsWith("COGEN") || id.startsWith("GT-GEN") || name.includes("cogen") || name.includes("turbine")) {
    // 4. Cogeneration Power Plant Hall + Twin HRSG Exhaust Stacks
    const bh = Math.max(1.3, h * 0.55);
    addPart(new THREE.BoxGeometry(r * 2.0, bh, r * 1.5), primaryMat, 0, bh * 0.5 + 0.16, 0);
    addPart(new THREE.CylinderGeometry(r * 0.18, r * 0.22, h * 1.15, 12), steelMat, -r * 0.5, h * 0.58 + 0.16, -r * 0.35);
    addPart(new THREE.CylinderGeometry(r * 0.18, r * 0.22, h * 1.15, 12), steelMat, r * 0.5, h * 0.58 + 0.16, -r * 0.35);
    grp.userData = { unitId: u.id, height: h * 1.15 + 0.3, primaryMat };
    return grp;
  }

  if (id.startsWith("DOCK") || id.startsWith("BERTH") || id.startsWith("PAD-") || id.startsWith("RAIL") || cat.includes("marine") || cat.includes("export")) {
    // 5. Marine Loading Jetty / Rail Rack with Articulated Loading Arms
    const dh = 0.42;
    addPart(new THREE.BoxGeometry(r * 2.2, dh, r * 1.25), primaryMat, 0, dh * 0.5 + 0.16, 0);
    for (const ax of [-r * 0.48, r * 0.48]) {
      addPart(new THREE.CylinderGeometry(0.11, 0.13, 1.45, 8), steelMat, ax, dh + 0.85, 0);
      addPart(new THREE.CylinderGeometry(0.08, 0.08, 1.15, 8), primaryMat, ax, dh + 1.45, 0.38, Math.PI / 3);
    }
    grp.userData = { unitId: u.id, height: 2.1, primaryMat };
    return grp;
  }

  if (id.startsWith("DCU") || id.startsWith("COKER") || id.includes("FURN") || id.includes("SMR") || id.includes("SYNGAS") || cat.includes("pyrolysis") || cat.includes("resid")) {
    // 6. Fired Cracking Furnace / Delayed Coker (Radiant Firebox + Twin Coke Drums / Stacks)
    const fh = Math.max(1.4, h * 0.52);
    addPart(new THREE.BoxGeometry(r * 1.9, fh, r * 1.35), primaryMat, 0, fh * 0.5 + 0.16, 0);
    const drumR = r * 0.32;
    const drumH = Math.max(h * 1.05, 2.8);
    addPart(new THREE.CylinderGeometry(drumR, drumR, drumH, 14), steelMat, -r * 0.48, drumH * 0.5 + 0.16, 0);
    addPart(new THREE.CylinderGeometry(drumR, drumR, drumH, 14), steelMat, r * 0.48, drumH * 0.5 + 0.16, 0);
    grp.userData = { unitId: u.id, height: drumH + 0.3, primaryMat };
    return grp;
  }

  if (id.startsWith("VPS") || id.startsWith("PSLA") || id.startsWith("FCCU") || id.startsWith("PCLA") || id.includes("SPLITTER") || id.includes("FRAC") || id.startsWith("AGRU") || cat.includes("distill") || cat.includes("crack")) {
    // 7. Tall Distillation / Fractionation / FCCU Tower with Tray Platforms + Overhead Drum
    const th = Math.max(h * 1.12, 3.0);
    const tr = Math.max(0.45, r * 0.46);
    addPart(new THREE.CylinderGeometry(tr * 0.92, tr, th, 20), primaryMat, -r * 0.25, th * 0.5 + 0.16, 0);
    addPart(new THREE.SphereGeometry(tr * 0.92, 16, 10, 0, Math.PI * 2, 0, Math.PI / 2), steelMat, -r * 0.25, th + 0.16, 0);
    // Metallic platform deck rings
    for (const frac of [0.38, 0.72]) {
      addPart(new THREE.TorusGeometry(tr * 1.18, 0.06, 6, 20), steelMat, -r * 0.25, th * frac + 0.16, 0, Math.PI / 2);
    }
    // Companion vessel (FCC regenerator or Vacuum column / reflux drum)
    addPart(new THREE.CylinderGeometry(tr * 0.75, tr * 0.82, th * 0.68, 16), steelMat, r * 0.58, th * 0.34 + 0.16, r * 0.18);
    grp.userData = { unitId: u.id, height: th + tr + 0.3, primaryMat };
    return grp;
  }

  // 8. Default High-Pressure Chemical Reactor / Liquefaction Train (Twin Domed Vessels + HX)
  const vh = Math.max(h * 0.95, 2.0);
  const vr = Math.max(0.42, r * 0.42);
  addPart(new THREE.CylinderGeometry(vr, vr, vh, 16), primaryMat, -r * 0.38, vh * 0.5 + 0.16, 0);
  addPart(new THREE.SphereGeometry(vr, 14, 8, 0, Math.PI * 2, 0, Math.PI / 2), primaryMat, -r * 0.38, vh + 0.16, 0);
  addPart(new THREE.CylinderGeometry(vr * 0.85, vr * 0.85, vh * 0.82, 16), steelMat, r * 0.42, vh * 0.41 + 0.16, -r * 0.12);
  addPart(new THREE.CylinderGeometry(vr * 0.42, vr * 0.42, r * 1.25, 12), steelMat, 0, 0.58, r * 0.55, 0, 0, Math.PI / 2);
  grp.userData = { unitId: u.id, height: vh + vr + 0.25, primaryMat };
  return grp;
}

function buildSceneFromProfile(profile) {
  disposeScene();
  const bb = profile.satellite_bbox;
  const mpu = bb.meters_per_unit || 25.0;
  const ui = profile.ui_schema || {};
  const siteId = profile.site_id || "default";

  // Frame camera from active site schema
  if (Array.isArray(ui.default_camera_pos) && ui.default_camera_pos.length === 3) {
    camera.position.set(...ui.default_camera_pos);
  }
  if (Array.isArray(ui.default_camera_target) && ui.default_camera_target.length === 3) {
    controls.target.set(...ui.default_camera_target);
  }
  controls.update();

  // Satellite aerial plane (exact EPSG:3857 1:1 conformal alignment)
  const texLoader = new THREE.TextureLoader();
  const activeGroup = siteGroup;
  texLoader.load(`/api/plant/satellite-image?site=${encodeURIComponent(siteId)}&v=3857-2`, (tex) => {
    if (activeGroup !== siteGroup) { tex.dispose(); return; }
    tex.colorSpace = THREE.SRGBColorSpace;
    satMesh = new THREE.Mesh(
      new THREE.PlaneGeometry(bb.plane_size_units, bb.plane_size_units),
      new THREE.MeshBasicMaterial({ map: tex, transparent: true, opacity: 0.78 })
    );
    satMesh.rotation.x = -Math.PI / 2;
    satMesh.position.y = 0.05;
    satMesh.visible = state.showSat;
    siteGroup.add(satMesh);
  });

  // OSM perimeter fence
  const fencePts = (profile.geospatial?.fence_scene || []).map(([x, z]) => new THREE.Vector3(x, 0.25, z));
  if (fencePts.length > 2) {
    const fGeo = new THREE.BufferGeometry().setFromPoints(fencePts);
    siteGroup.add(new THREE.Line(fGeo, new THREE.LineBasicMaterial({ color: 0x38bdf8, opacity: 0.75, transparent: true })));
  }

  // OSM named pipelines
  for (const p of profile.geospatial?.pipelines || []) {
    const pts = (p.points_scene || []).map(([x, z]) => new THREE.Vector3(x, 0.35, z));
    if (pts.length < 2) continue;
    const geo = new THREE.BufferGeometry().setFromPoints(pts);
    siteGroup.add(new THREE.Line(geo, new THREE.LineBasicMaterial({ color: p.color || "#06b6d4", opacity: 0.7, transparent: true })));
  }

  // OSM storage tanks: translucent steel shells + live rising/falling inner liquid columns
  const tanks = profile.geospatial?.tanks || [];
  if (tanks.length) {
    const cylGeo = new THREE.CylinderGeometry(1, 1, 1, 18);
    const shellMat = new THREE.MeshStandardMaterial({ roughness: 0.4, metalness: 0.5, transparent: true, opacity: 0.34, depthWrite: false });
    const liqMat = new THREE.MeshStandardMaterial({ roughness: 0.3, metalness: 0.15 });
    instTanks = new THREE.InstancedMesh(cylGeo, shellMat, tanks.length);
    instTankLiquid = new THREE.InstancedMesh(cylGeo, liqMat, tanks.length);
    const dummy = new THREE.Object3D();
    const col = new THREE.Color();
    tanks.forEach((t, idx) => {
      const r = Math.max(0.28, (t.diam_m * 0.5) / mpu);
      const h = Math.max(0.45, t.height_m / (mpu * 0.65));
      dummy.position.set(t.scene_x, h * 0.5 + 0.08, t.scene_z);
      dummy.scale.set(r, h, r);
      dummy.updateMatrix();
      instTanks.setMatrixAt(idx, dummy.matrix);
      col.set("#cbd5e1");
      instTanks.setColorAt(idx, col);

      const lh = h * 0.58;
      dummy.position.set(t.scene_x, lh * 0.5 + 0.08, t.scene_z);
      dummy.scale.set(r * 0.88, lh, r * 0.88);
      dummy.updateMatrix();
      instTankLiquid.setMatrixAt(idx, dummy.matrix);
      col.set(t.color || "#38bdf8");
      instTankLiquid.setColorAt(idx, col);
    });
    instTanks.instanceMatrix.needsUpdate = true;
    instTanks.instanceColor.needsUpdate = true;
    instTankLiquid.instanceMatrix.needsUpdate = true;
    instTankLiquid.instanceColor.needsUpdate = true;
    siteGroup.add(instTankLiquid);
    siteGroup.add(instTanks);
  }

  // 3D Wind Direction Arrow anchored above site's primary flare / vent unit
  const anchorId = ui.wind_anchor_unit || "FL-MAIN";
  const flUnit = (profile.units || []).find((u) => u.id === anchorId) || (profile.units || [])[0];
  const flPos = flUnit ? new THREE.Vector3(flUnit.scene_xy[0], 12, flUnit.scene_xy[1]) : new THREE.Vector3(-27, 12, 1);
  windArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, -1), flPos, 11, 0x38bdf8, 2.8, 1.8);
  siteGroup.add(windArrow);

  camGroup = new THREE.Group();
  siteGroup.add(camGroup);

  aisGroup = new THREE.Group();
  siteGroup.add(aisGroup);

  // Process Units (Typed Industrial 3D Models) + glowing ground ring halos on Tier-2 Skid units
  const skidUnitIds = new Set(ui.skid_unit_ids || []);
  const unitPosById = {};
  for (const u of profile.units || []) {
    const [sx, sz] = u.scene_xy;
    unitPosById[u.id] = [sx, sz];
    const r = Math.max(0.85, (u.real_diam_m * 0.5) / (mpu * 1.4));
    const h = Math.max(1.3, u.real_height_m / (mpu * 0.45));
    const grp = buildIndustrialUnitGroup(u, r, h);
    grp.position.set(sx, 0.08, sz);
    siteGroup.add(grp);
    unitMeshes[u.id] = grp;

    if (skidUnitIds.has(u.id)) {
      const ring = new THREE.Mesh(
        new THREE.RingGeometry(r * 1.25, r * 1.62, 32),
        new THREE.MeshBasicMaterial({ color: 0x22d3ee, side: THREE.DoubleSide, transparent: true, opacity: 0.85 })
      );
      ring.rotation.x = -Math.PI / 2;
      ring.position.set(sx, 0.14, sz);
      siteGroup.add(ring);
      skidHalos[u.id] = ring;
    }
  }

  // Elevated Inter-Unit Process Pipe-Rack Bridges (`profile.edges`)
  for (const e of profile.edges || []) {
    const a = unitPosById[e.from];
    const b = unitPosById[e.to];
    if (!a || !b) continue;
    const midX = (a[0] + b[0]) * 0.5;
    const pts = [
      new THREE.Vector3(a[0], 0.72, a[1]),
      new THREE.Vector3(midX, 0.72, a[1]),
      new THREE.Vector3(midX, 0.72, b[1]),
      new THREE.Vector3(b[0], 0.72, b[1]),
    ];
    siteGroup.add(new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineBasicMaterial({ color: 0x475569, transparent: true, opacity: 0.52 })
    ));
  }

  // 3D NVIDIA Warp Volumetric Plume (InstancedMesh pool up to 400 voxels)
  const voxGeo = new THREE.SphereGeometry(1.0, 10, 10);
  const voxMat = new THREE.MeshBasicMaterial({ color: ui.plume_color || 0xf97316, transparent: true, opacity: 0.32, depthWrite: false });
  instPlume = new THREE.InstancedMesh(voxGeo, voxMat, 400);
  instPlume.count = 0;
  siteGroup.add(instPlume);
}

function formatControlVal(c, val) {
  const num = Number(val ?? c.default ?? 0);
  const dec = Number(c.decimals ?? 0);
  const txt = dec > 0 ? num.toFixed(dec) : fmt(Math.round(num));
  return c.unit ? `${txt} ${c.unit}` : txt;
}

function applySiteUISchema(profile) {
  const ui = profile.ui_schema || {};
  state.activeSkidUnit = ui.default_skid_unit || (ui.skid_unit_ids || [])[0] || "VPS-5";
  state.selectedSkidTag = null;
  state.renderedControlsSkid = null;
  state.selectedUnit = null;
  state.selectedTank = null;
  const insp = document.getElementById("inspector-card");
  if (insp) insp.style.display = "none";

  // Left-panel dynamic controls
  const cTitle = document.getElementById("controls-title");
  if (cTitle && ui.controls_title) cTitle.textContent = ui.controls_title;
  const ctrlList = document.getElementById("process-controls-list");
  if (ctrlList) {
    const ctrls = ui.controls || [];
    ctrlList.innerHTML = ctrls.map((c) => `
      <label class="slider-row">
        <span>${c.label}</span>
        <strong id="${c.lbl_id || `lbl-${c.key}`}" data-ctrl-lbl="${c.key}">${formatControlVal(c, c.default)}</strong>
        <input id="${c.id || `sl-${c.key}`}" data-ctrl-key="${c.key}" type="range" min="${c.min}" max="${c.max}" step="${c.step}" value="${c.default}" />
      </label>
    `).join("");
    ctrlList.querySelectorAll("input[data-ctrl-key]").forEach((inp) => {
      const key = inp.dataset.ctrlKey;
      const spec = ctrls.find((x) => x.key === key) || {};
      const lbl = ctrlList.querySelector(`strong[data-ctrl-lbl="${key}"]`);
      inp.addEventListener("input", () => { if (lbl) lbl.textContent = formatControlVal(spec, inp.value); });
      inp.addEventListener("change", async () => {
        try {
          const st = await postJson("/api/sim/controls", { [key]: Number(inp.value) }, `ctrl_${key}`);
          renderTelemetry(st);
        } catch (e) { if (e.name !== "AbortError") console.error(e); }
      });
    });
  }

  // Dynamic outage buttons
  const oTitle = document.getElementById("outage-title");
  if (oTitle && ui.outage_title) oTitle.textContent = ui.outage_title;
  const outWrap = document.getElementById("outage-buttons");
  if (outWrap) {
    outWrap.innerHTML = (ui.outage_buttons || []).map((b) =>
      `<button data-unit="${b.unit}">${b.label}</button>`
    ).join("");
    outWrap.querySelectorAll("button[data-unit]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const st = await postJson("/api/sim/controls", { toggle_unit_outage: btn.dataset.unit });
        renderTelemetry(st);
      });
    });
  }

  // Right-panel headers & trend legend
  const tTitle = document.getElementById("tanks-title");
  if (tTitle && ui.tanks_title) tTitle.textContent = ui.tanks_title;
  const zCol = document.getElementById("zone-flow-col");
  if (zCol && ui.zone_flow_col) zCol.textContent = ui.zone_flow_col;
  const pTitle = document.getElementById("physics-title");
  if (pTitle && ui.physics_title) pTitle.textContent = ui.physics_title;
  const piTitle = document.getElementById("pipes-title");
  if (piTitle && ui.pipes_title) piTitle.textContent = ui.pipes_title;

  const leg = document.getElementById("trend-legend");
  if (leg) {
    leg.innerHTML = (ui.trend_series || []).map((s) =>
      `<span class="leg-chip ${s.chip_cls || ""}" style="color:${s.color};border-color:${s.color}66">${s.label}</span>`
    ).join("");
  }

  // Dynamic Cyber Lab scenario buttons
  const drillWrap = document.getElementById("cyber-drill-buttons");
  if (drillWrap) {
    drillWrap.innerHTML = (ui.cyber_scenarios || []).map((sc) =>
      `<button data-scenario="${sc.id}" title="${sc.summary || ""}">${sc.short_label || sc.name}</button>`
    ).join("");
    drillWrap.querySelectorAll("button[data-scenario]").forEach((btn) => {
      btn.addEventListener("click", () => triggerCyberDrillGlobal(btn.dataset.scenario));
    });
  }

  // Dynamic Chat quick-chips & placeholder
  const chatInp = document.getElementById("chat-input");
  if (chatInp && ui.chat_placeholder) chatInp.placeholder = ui.chat_placeholder;
  const chipsWrap = document.getElementById("chat-chips");
  if (chipsWrap) {
    chipsWrap.innerHTML = (ui.chat_chips || []).map((ch) =>
      `<button data-q="${ch.q.replace(/"/g, "&quot;")}">${ch.label}</button>`
    ).join("");
    chipsWrap.querySelectorAll("button[data-q]").forEach((b) => {
      b.addEventListener("click", () => sendChatQuestionGlobal(b.dataset.q));
    });
  }
}

function updateTankLiquids3D(tanksState) {
  if (!instTankLiquid || !state.profile || !tanksState?.levels_pct?.length) return;
  const tanks = state.profile.geospatial?.tanks || [];
  const mpu = state.profile.satellite_bbox?.meters_per_unit || 25.0;
  const dummy = new THREE.Object3D();
  const col = new THREE.Color();
  const lvls = tanksState.levels_pct;
  for (let i = 0; i < tanks.length && i < lvls.length; i++) {
    const t = tanks[i];
    const pct = Math.max(5, Math.min(98, lvls[i])) / 100.0;
    const r = Math.max(0.28, (t.diam_m * 0.5) / mpu) * 0.88;
    const fullH = Math.max(0.45, t.height_m / (mpu * 0.65));
    const lh = Math.max(0.08, fullH * pct);
    dummy.position.set(t.scene_x, lh * 0.5 + 0.08, t.scene_z);
    dummy.scale.set(r, lh, r);
    dummy.updateMatrix();
    instTankLiquid.setMatrixAt(i, dummy.matrix);
    col.set(lvls[i] >= 90 ? "#ef4444" : lvls[i] <= 15 ? "#f59e0b" : (t.color || "#38bdf8"));
    instTankLiquid.setColorAt(i, col);
  }
  instTankLiquid.instanceMatrix.needsUpdate = true;
  if (instTankLiquid.instanceColor) instTankLiquid.instanceColor.needsUpdate = true;
}

function updateWindArrow(weather) {
  if (!windArrow || !weather) return;
  const dirDeg = Number(weather.active_wind_dir_deg ?? weather.wind_dir_deg ?? 155);
  const mph = Number(weather.active_wind_mph ?? weather.wind_mph ?? 10);
  const rad = ((dirDeg + 180) % 360) * (Math.PI / 180);
  const dir = new THREE.Vector3(Math.sin(rad), 0, -Math.cos(rad)).normalize();
  windArrow.setDirection(dir);
  windArrow.setLength(Math.min(20, 6 + mph * 0.35), 2.8, 1.8);
}

function renderTrendChart(history) {
  const cv = document.getElementById("trend-canvas");
  if (!cv || !history || history.length < 2) return;
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const padL = 28, padR = 46, padT = 8, padB = 14;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  ctx.clearRect(0, 0, W, H);

  // Subtle horizontal grid + Y-axis labels (0% / 50% / 100%)
  ctx.strokeStyle = "rgba(148,163,184,0.14)";
  ctx.fillStyle = "#64748b";
  ctx.font = "9px ui-monospace, Menlo, monospace";
  ctx.lineWidth = 1;
  [[0, "100%"], [0.5, "50%"], [1, "0%"]].forEach(([f, lbl]) => {
    const y = padT + f * plotH;
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
    ctx.fillText(lbl, 3, y + 3);
  });

  const drawLine = (key, color, minV, maxV) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.75;
    ctx.beginPath();
    let lastY = padT + plotH * 0.5;
    history.forEach((pt, idx) => {
      const x = padL + (idx / (history.length - 1)) * plotW;
      const frac = Math.max(0, Math.min(1, (pt[key] - minV) / Math.max(1e-6, maxV - minV)));
      const y = padT + (1 - frac) * plotH;
      lastY = y;
      if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
    return lastY;
  };
  const series = state.profile?.ui_schema?.trend_series || [
    { key: "crude_pct", color: "#38bdf8", min: 0, max: 100, unit: "%", decimals: 1 },
    { key: "export_pct", color: "#10b981", min: 0, max: 100, unit: "%", decimals: 1 },
    { key: "vps5_skin_f", color: "#f97316", min: 200, max: 900, unit: "°F", decimals: 0 },
  ];
  series.forEach((s) => drawLine(s.key, s.color, s.min, s.max));

  // Right-edge live numeric readouts + X-axis sim span
  const last = history[history.length - 1];
  const first = history[0];
  ctx.font = "9.5px ui-monospace, Menlo, monospace";
  series.forEach((s, idx) => {
    const val = Number(last[s.key] ?? 0);
    const txt = s.decimals > 0 ? `${val.toFixed(s.decimals)}${s.unit || ""}` : `${Math.round(val)}${s.unit || ""}`;
    ctx.fillStyle = s.color;
    ctx.fillText(txt, W - padR + 4, padT + 14 + idx * 20);
  });
  ctx.fillStyle = "#64748b";
  ctx.fillText(`${Number(first.sim_h).toFixed(1)}h`, padL, H - 3);
  ctx.fillText(`${Number(last.sim_h).toFixed(1)}h`, W - padR - 24, H - 3);
}

function syncCameraBeacons(feedsBundle) {
  const feeds = feedsBundle?.feeds || [];
  if (!camGroup) return;
  camGroup.visible = state.showCams;

  for (const f of feeds) {
    if (!camBeacons[f.id]) {
      const isCam = f.kind.startsWith("camera");
      const geo = isCam ? new THREE.OctahedronGeometry(1.15, 0) : new THREE.ConeGeometry(0.95, 2.1, 6);
      const mat = new THREE.MeshBasicMaterial({ color: isCam ? 0x22d3ee : 0xa855f7 });
      const m = new THREE.Mesh(geo, mat);
      m.position.set(f.scene_pos[0], f.scene_pos[1], f.scene_pos[2]);
      m.userData = { feedId: f.id, alarm: false };
      camGroup.add(m);
      camBeacons[f.id] = m;
      clickableCams.push(m);
    }
    const b = camBeacons[f.id];
    b.userData.alarm = Boolean(f.alarm);
    const baseCol = f.kind.startsWith("camera") ? 0x22d3ee : 0xa855f7;
    b.material.color.setHex(f.alarm ? 0xef4444 : baseCol);
  }

  // Update right-rail Cams tab alarm badge
  const alarmCount = feeds.filter((f) => f.alarm).length;
  const camTabBtn = document.getElementById("tab-btn-cams");
  if (camTabBtn) {
    camTabBtn.textContent = alarmCount > 0 ? `Cams (${alarmCount})` : "Cams";
    camTabBtn.classList.toggle("has-alarm", alarmCount > 0);
  }

  // Render right-panel clickable feeds list
  const listEl = document.getElementById("feeds-list");
  if (listEl) {
    listEl.innerHTML = feeds.map((f) => {
      const icon = f.kind === "camera_flir" ? "🌡" : f.kind === "camera_cctv" ? "📷" : "📡";
      return `<button class="feed-row ${f.alarm ? "alarm" : ""}" data-feed="${f.id}">
        <span>${icon} <strong>${f.id}</strong></span>
        <span class="f-metric">${f.primary_metric}</span>
      </button>`;
    }).join("");
    listEl.querySelectorAll(".feed-row").forEach((btn) => {
      btn.addEventListener("click", () => openCameraModal(btn.dataset.feed));
    });
  }
}

function renderCyberLab(cyber) {
  if (!cyber) return;
  const ids = cyber.ids || {};
  const alerts = ids.alerts || [];
  const active = cyber.active_drill || null;
  const rvp = ids.reported_vs_physics || {};

  // Right-rail Cyber tab badge
  const tabBtn = document.getElementById("tab-btn-cyber");
  if (tabBtn) {
    tabBtn.textContent = alerts.length > 0 ? `🛡 Cyber (${alerts.length})` : "🛡 Cyber";
    tabBtn.classList.toggle("has-alarm", alerts.length > 0);
  }

  // Highlight active drill button
  document.querySelectorAll("#cyber-drill-buttons button").forEach((b) => {
    b.classList.toggle("active-drill", Boolean(active && active.id === b.dataset.scenario));
  });

  const noteEl = document.getElementById("cyber-active-note");
  if (noteEl) {
    noteEl.innerHTML = active
      ? `Active Drill: <strong>${active.name}</strong> (<code>MITRE ${active.mitre_ics}</code>)`
      : "Launch any drill above to inject real Modbus/FDI/FMU/Warp anomalies and observe independent IDS detection.";
  }

  // IDS status pill
  const pill = document.getElementById("ids-status-pill");
  if (pill) {
    const sev = (ids.highest_severity || "OK").toUpperCase();
    pill.textContent = alerts.length > 0 ? `${sev} · ${alerts.length}` : "NOMINAL";
    pill.className = `sev-pill ${sev === "CRITICAL" ? "sev-critical" : sev === "HIGH" ? "sev-high" : sev === "WARN" ? "sev-warn" : "sev-ok"}`;
  }

  // FDI Reported vs. True Physics comparison box
  const spoofBox = document.getElementById("ids-spoof-compare");
  if (spoofBox) {
    if (rvp && rvp.tag) {
      spoofBox.style.display = "block";
      spoofBox.innerHTML = `
        <div class="sc-row"><span>OT Modbus/OPC-UA (${rvp.tag}):</span><strong>${rvp.ot_reported}%</strong></div>
        <div class="sc-row"><span>Independent SI Physics:</span><strong>${rvp.physics_actual}%</strong></div>
        <div class="sc-delta">🚨 FDI RESIDUAL DELTA: ${rvp.residual_delta}% (MITRE T0856)</div>
      `;
    } else {
      spoofBox.style.display = "none";
    }
  }

  // Structured IDS alerts list
  const listEl = document.getElementById("ids-alerts-list");
  if (listEl) {
    if (!alerts.length) {
      listEl.innerHTML = `<div class="note-box">No active cyber-physical anomalies detected.</div>`;
    } else {
      listEl.innerHTML = alerts.map((a) => {
        const cls = a.severity === "CRITICAL" ? "sev-critical" : a.severity === "HIGH" ? "sev-high" : "sev-warn";
        const camShort = String(a.cue_feed || "Cam").replace(/^CAM-/, "");
        return `<div class="ids-alert-card">
          <div class="ids-alert-head">
            <span class="sev-pill ${cls}">${a.id} · ${a.severity} · ${a.mitre_ics}</span>
            <button class="btn-subtle btn-xs nowrap" data-cue-feed="${a.cue_feed || "CAM-FLARE-IR"}" title="Open ${a.cue_feed || "camera"}">📷 ${camShort}</button>
          </div>
          <div class="ids-alert-title">${a.title}</div>
          <div class="ids-alert-detail">${a.detail}</div>
        </div>`;
      }).join("");
      listEl.querySelectorAll("button[data-cue-feed]").forEach((btn) => {
        btn.addEventListener("click", () => openCameraModal(btn.dataset.cueFeed));
      });
    }
  }

  // OT Protocol Write Audit list
  const audEl = document.getElementById("ot-audit-list");
  if (audEl) {
    const evs = (cyber.audit_recent || []).slice().reverse();
    if (!evs.length) {
      audEl.innerHTML = `<div class="note-box">No external OT writes audited yet.</div>`;
    } else {
      audEl.innerHTML = evs.map((e) => {
        const tsStr = e.ts ? new Date(e.ts * 1000).toTimeString().slice(0, 8) : "";
        return `<div class="audit-row"><span class="audit-proto">[${String(e.protocol || "ot").toUpperCase()}${tsStr ? " " + tsStr : ""}]</span> ${e.detail}</div>`;
      }).join("");
    }
  }

  // Top-center slim IDS Alert Banner
  const banner = document.getElementById("ids-banner");
  const insp = document.getElementById("inspector-card");
  const camEl = document.getElementById("camera-modal");
  if (banner) {
    if (alerts.length > 0) {
      const top = alerts[0];
      const cls = top.severity === "CRITICAL" ? "sev-critical" : top.severity === "HIGH" ? "sev-high" : "sev-warn";
      document.getElementById("ids-banner-sev").textContent = `${top.severity} · ${top.mitre_ics}`;
      document.getElementById("ids-banner-sev").className = `sev-pill ${cls}`;
      document.getElementById("ids-banner-msg").textContent = top.title;
      banner.dataset.cueFeed = top.cue_feed || active?.cue_feed || "CAM-FLARE-IR";
      banner.style.display = "flex";
      if (insp) insp.classList.add("below-banner");
      if (camEl) camEl.classList.add("below-banner");
    } else {
      banner.style.display = "none";
      if (insp) insp.classList.remove("below-banner");
      if (camEl) camEl.classList.remove("below-banner");
    }
  }
}

function layoutFloatingModals() {
  const cam = document.getElementById("camera-modal");
  const chat = document.getElementById("chat-drawer");
  const insp = document.getElementById("inspector-card");
  const skid = document.getElementById("skid-modal");
  if (!cam || !chat) return;
  const camOpen = cam.style.display !== "none";
  const chatOpen = chat.style.display !== "none";
  const skidOpen = Boolean(skid && skid.style.display !== "none");
  const narrow = window.innerWidth < 1500;
  // When Skid P&ID is open in the center, dock Chat cleanly onto the right rail (0px overlap with P&ID or sliders!)
  const dockChatRight = chatOpen && skidOpen && narrow;
  chat.classList.toggle("docked-right", dockChatRight);
  const stack = camOpen && chatOpen && narrow && !dockChatRight && !cam.dataset.userDragged;
  cam.classList.toggle("stacked-top", stack);
  chat.classList.toggle("compact-bottom", stack);
  if (insp) {
    insp.classList.toggle("below-cam", stack);
  }
}

function openCameraModal(feedId) {
  state.activeFeedId = feedId;
  document.getElementById("camera-modal").style.display = "block";
  const feeds = state.live?.sensor_feeds?.feeds || [];
  const f = feeds.find((x) => x.id === feedId);
  const vid = document.getElementById("cam-video");
  if (vid && f?.video_url) {
    if (vid.dataset.src !== f.video_url) {
      vid.dataset.src = f.video_url;
      vid.src = f.video_url;
      if (f.poster_url) vid.poster = f.poster_url;
    }
    vid.style.display = "block";
    vid.play().catch(() => {});
  } else if (vid) {
    vid.pause();
    vid.style.display = "none";
  }
  layoutFloatingModals();
  renderLiveCameraCanvas();
}

function renderLiveCameraCanvas() {
  const feeds = state.live?.sensor_feeds?.feeds || [];
  const f = feeds.find((x) => x.id === state.activeFeedId);
  if (!f) return;
  document.getElementById("cam-title").textContent = `${f.id} — ${f.name}`;
  document.getElementById("cam-mount").textContent = `${f.mount} · ${f.stream_url}`;
  document.getElementById("cam-badge").textContent = f.alarm ? "ALARM CUE" : (f.kind === "camera_flir" ? "FLIR IR · 5s LOOP" : f.kind === "camera_cctv" ? "CCTV PTZ · 5s LOOP" : "IIoT EDGE");
  document.getElementById("cam-meta").textContent =
    `Metric: ${f.primary_metric}` + (f.alarm_reason ? ` | ALERT: ${f.alarm_reason}` : " | Status: NOMINAL");

  const cv = document.getElementById("cam-canvas");
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const t = camAnimFrame * 0.06;
  ctx.clearRect(0, 0, W, H);

  if (f.video_url) {
    // Transparent live engineering HUD overlay on top of the 5-second Nano Banana looping MP4!
    // Corner reticle brackets
    ctx.strokeStyle = f.alarm ? "rgba(239,68,68,0.85)" : "rgba(34,211,238,0.55)";
    ctx.lineWidth = 1.5;
    const b = 16;
    [[10, 10, 1, 1], [W - 10, 10, -1, 1], [10, H - 10, 1, -1], [W - 10, H - 10, -1, -1]].forEach(([x, y, sx, sy]) => {
      ctx.beginPath(); ctx.moveTo(x + sx * b, y); ctx.lineTo(x, y); ctx.lineTo(x, y + sy * b); ctx.stroke();
    });

    // Subtle center thermal / optical crosshair
    const cx = W * 0.5, cy = H * 0.5;
    ctx.strokeStyle = "rgba(255,255,255,0.28)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx - 14, cy); ctx.lineTo(cx - 4, cy);
    ctx.moveTo(cx + 4, cy); ctx.lineTo(cx + 14, cy);
    ctx.moveTo(cx, cy - 14); ctx.lineTo(cx, cy - 4);
    ctx.moveTo(cx, cy + 4); ctx.lineTo(cx, cy + 14);
    ctx.stroke();

    // FLIR ironbow temperature scale bar on right edge for thermal cameras
    if (f.kind === "camera_flir") {
      const gx = W - 26, gy = 38, gw = 10, gh = H - 88;
      const grad = ctx.createLinearGradient(0, gy, 0, gy + gh);
      grad.addColorStop(0.0, "#fef9c3");
      grad.addColorStop(0.28, "#f97316");
      grad.addColorStop(0.62, "#a855f7");
      grad.addColorStop(1.0, "#1e1b4b");
      ctx.fillStyle = grad;
      ctx.fillRect(gx, gy, gw, gh);
      ctx.strokeStyle = "rgba(255,255,255,0.5)";
      ctx.strokeRect(gx, gy, gw, gh);
      ctx.fillStyle = "#f8fafc";
      ctx.font = "9px ui-monospace, Menlo, monospace";
      const [loLabel, hiLabel] = Array.isArray(f.flir_range) && f.flir_range.length === 2 ? f.flir_range : ["80°F", "520°F"];
      ctx.fillText(hiLabel, gx - 38, gy + 8);
      ctx.fillText(loLabel, gx - 38, gy + gh);
    }

    // Bottom live solver telemetry strip (100% site-driven from `f.hud_strip`)
    ctx.fillStyle = "rgba(2, 6, 23, 0.72)";
    ctx.fillRect(10, H - 34, W - 20, 24);
    ctx.fillStyle = f.alarm ? "#fca5a5" : "#e2e8f0";
    ctx.font = "11px ui-monospace, Menlo, monospace";
    const strip = f.hud_strip || `${f.id} · ${f.primary_metric}`;
    ctx.fillText(strip, 18, H - 18);
  } else {
    // Opaque oscilloscope / waveform display for non-optical IIoT edge sensors
    ctx.fillStyle = "#06101f"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "rgba(148,163,184,0.12)"; ctx.lineWidth = 1;
    for (let y = 45; y < H; y += 45) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    const amp = Number(f.telemetry?.rms_mm_s ?? f.telemetry?.h2s_ppm ?? 2.0);
    ctx.strokeStyle = f.alarm ? "#ef4444" : "#22d3ee"; ctx.lineWidth = 2;
    ctx.beginPath();
    for (let x = 0; x < W; x += 4) {
      const y = H * 0.52 + Math.sin(x * 0.06 + t * 2.5) * Math.min(82, amp * 8) + Math.sin(x * 0.19 - t * 4) * Math.min(26, amp * 3);
      if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.fillStyle = "#e2e8f0"; ctx.font = "11px ui-monospace, Menlo, monospace";
    ctx.fillText(`LIVE EDGE TELEMETRY: ${f.primary_metric}`, 14, H - 14);
  }

  // Top-left REC + SimClock OSD
  const blink = Math.floor(camAnimFrame / 18) % 2 === 0;
  ctx.fillStyle = "rgba(2, 6, 23, 0.72)"; ctx.fillRect(14, 14, 248, 22);
  ctx.fillStyle = f.alarm ? "#ef4444" : (blink ? "#34d399" : "#10b981");
  ctx.font = "10px ui-monospace, Menlo, monospace";
  ctx.fillText(`${blink ? "●" : "○"} LIVE  ${f.id}  SIM ${(state.live?.clock?.sim_hours ?? 0).toFixed(2)}h`, 20, 29);
}

function updatePlume3D(plume) {
  if (!instPlume) return;
  if (!state.showPlume || !plume || !plume.voxels?.length) {
    instPlume.count = 0;
    return;
  }
  const dummy = new THREE.Object3D();
  const baseCol = new THREE.Color(plume.color_hex || state.profile?.ui_schema?.plume_color || "#f97316");
  const baseHsl = { h: 0.08, s: 0.95, l: 0.55 };
  baseCol.getHSL(baseHsl);
  const col = new THREE.Color();
  const maxPpm = Math.max(1.0, plume.max_conc_ppm || 1.0);
  const voxels = plume.voxels.slice(0, 400);
  voxels.forEach((v, idx) => {
    const frac = Math.min(1.0, v.ppm / maxPpm);
    const s = 1.1 + frac * 2.4;
    dummy.position.set(v.sx, Math.max(1.2, v.sy), v.sz);
    dummy.scale.set(s, s * 0.65, s);
    dummy.updateMatrix();
    instPlume.setMatrixAt(idx, dummy.matrix);
    col.setHSL((baseHsl.h - frac * 0.05 + 1.0) % 1.0, Math.min(1.0, baseHsl.s), Math.max(0.38, Math.min(0.75, baseHsl.l + (0.5 - frac) * 0.14)));
    instPlume.setColorAt(idx, col);
  });
  instPlume.count = voxels.length;
  instPlume.instanceMatrix.needsUpdate = true;
  if (instPlume.instanceColor) instPlume.instanceColor.needsUpdate = true;
}

function openSkidModal(unitId = null, tag = null) {
  if (unitId) state.activeSkidUnit = unitId;
  const skids = state.live?.unit_skids || {};
  const sk = skids[state.activeSkidUnit] || state.live?.vps5_skid;
  if (tag) state.selectedSkidTag = tag;
  else if (sk && !(sk.equipment_by_tag || {})[state.selectedSkidTag]) {
    state.selectedSkidTag = sk.alarms?.[0]?.tag || sk.default_tag || sk.equipment?.[0]?.tag || "K-101";
  }
  const el = document.getElementById("skid-modal");
  if (!el) return;
  el.style.display = "block";
  layoutFloatingModals();
  renderSkidModal(skids);
}

async function sendActiveSkidPatch(patch) {
  const uid = state.activeSkidUnit || "VPS-5";
  const st = await postJson(`/api/skids/${encodeURIComponent(uid)}/controls`, patch, `skid_${uid}`);
  renderTelemetry(st);
}

function renderSkidModal(unitSkids) {
  const skids = unitSkids || state.live?.unit_skids || {};
  const schemaOrder = state.profile?.ui_schema?.skid_unit_ids || Object.keys(skids);
  const order = schemaOrder.filter((id) => Boolean(skids[id]));

  // Sync topbar `⚙ Skids` alarm count + 3D ground ring halo colors even when modal is closed
  let totalAlarms = 0;
  for (const uid of order) {
    const cnt = Number(skids[uid]?.summary?.alarm_count || 0);
    totalAlarms += cnt;
    const halo = skidHalos[uid];
    if (halo) halo.material.color.setHex(cnt > 0 ? 0xef4444 : 0x22d3ee);
  }
  const topBtn = document.getElementById("btn-toggle-skid");
  if (topBtn) {
    topBtn.textContent = totalAlarms > 0 ? `⚙ Skids (${totalAlarms})` : "⚙ Skids";
    topBtn.classList.toggle("has-alarm", totalAlarms > 0);
  }

  const modal = document.getElementById("skid-modal");
  if (!modal || modal.style.display === "none") return;
  const skid = skids[state.activeSkidUnit] || skids[order[0]] || state.live?.vps5_skid;
  if (!skid) return;
  const byTag = skid.equipment_by_tag || {};

  if (!byTag[state.selectedSkidTag]) {
    state.selectedSkidTag = skid.alarms?.[0]?.tag || skid.default_tag || skid.equipment?.[0]?.tag;
  }

  // Header & switcher pills
  const titleEl = document.getElementById("skid-modal-title");
  if (titleEl) titleEl.textContent = skid.skid_name || `${skid.unit_id} Equipment Skid`;
  const subEl = document.getElementById("skid-lib-sub");
  if (subEl) {
    const libs = Object.values(skid.libraries || {}).join(" · ");
    subEl.textContent = `${libs} · OpenUSD /${skid.unit_id.replace("-", "_")}/Equipment/*`;
  }

  const swEl = document.getElementById("skid-switcher");
  if (swEl) {
    swEl.innerHTML = order.map((uid) => {
      const sk = skids[uid];
      const ac = Number(sk?.summary?.alarm_count || 0);
      const cls = `${uid === state.activeSkidUnit ? "active" : ""} ${ac > 0 ? "has-alarm" : ""}`.trim();
      return `<button class="${cls}" data-skid-unit="${uid}">${sk.short_name || uid}${ac > 0 ? ` 🔴${ac}` : ""}</button>`;
    }).join("");
    swEl.querySelectorAll("button[data-skid-unit]").forEach((b) => {
      b.addEventListener("click", () => {
        state.activeSkidUnit = b.dataset.skidUnit;
        state.selectedSkidTag = null;
        state.renderedControlsSkid = null;
        renderSkidModal(state.live?.unit_skids);
      });
    });
  }

  // Data-driven quick-fault buttons in header
  const faultEl = document.getElementById("skid-fault-btns");
  if (faultEl && faultEl.dataset.unit !== state.activeSkidUnit) {
    faultEl.dataset.unit = state.activeSkidUnit;
    faultEl.innerHTML = (skid.quick_faults || []).map((qf, idx) =>
      `<button class="btn-subtle btn-xs nowrap" data-qf-idx="${idx}" title="${qf.title || ""}">${qf.label}</button>`
    ).join("");
    faultEl.querySelectorAll("button[data-qf-idx]").forEach((b) => {
      b.addEventListener("click", () => {
        const qf = (skid.quick_faults || [])[Number(b.dataset.qfIdx)];
        if (!qf) return;
        if (qf.scenario_id) triggerCyberDrillGlobal(qf.scenario_id);
        else if (qf.patch) sendActiveSkidPatch(qf.patch).catch(() => {});
      });
    });
  }

  // Data-driven SVG P&ID Renderer
  const layout = skid.pid_layout || { viewBox: "0 0 680 238", pipes: [], labels: [], nodes: [] };
  const nodeColor = (tag) => {
    const e = byTag[tag];
    if (!e) return { stroke: "#475569", fill: "#0f172a", txt: "#94a3b8" };
    if (e.alarm) return { stroke: "#ef4444", fill: "rgba(127,29,29,0.75)", txt: "#fecaca" };
    if (["STOP", "CLOSED", "STANDBY", "COOLDOWN", "HOLD", "IDLE"].includes(e.status)) {
      return { stroke: "#64748b", fill: "rgba(30,41,59,0.85)", txt: "#cbd5e1" };
    }
    return { stroke: "#22d3ee", fill: "rgba(15,23,42,0.92)", txt: "#e2e8f0" };
  };

  const pipesSvg = (layout.pipes || []).map((p) =>
    `<path d="${p.d}" stroke="${p.color || "#38bdf8"}" stroke-width="${p.width || 2}"${p.dashed ? ` stroke-dasharray="${p.dashed}"` : ""} />`
  ).join("");
  const labelsSvg = (layout.labels || []).map((l) =>
    `<text x="${l.x}" y="${l.y}" fill="${l.color || "#64748b"}" font-size="${l.bold ? 9 : 8}"${l.bold ? ' font-weight="700"' : ""} font-family="ui-monospace,Menlo,monospace">${l.text}</text>`
  ).join("");
  const nodesSvg = (layout.nodes || []).map((n) => {
    const c = nodeColor(n.tag);
    const sel = state.selectedSkidTag === n.tag;
    const e = byTag[n.tag] || {};
    const maxChars = Math.max(10, Math.floor((n.w - 6) / 4.6));
    const primTxt = String(e.primary || "").slice(0, maxChars);
    return `<g class="pid-node" data-skid-tag="${n.tag}">
      <rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="6" fill="${c.fill}" stroke="${sel ? "#f8fafc" : c.stroke}" stroke-width="${sel ? 2.4 : 1.5}" />
      <text x="${n.x + n.w / 2}" y="${n.y + 13}" text-anchor="middle" fill="${c.txt}" font-size="9.5" font-weight="700" font-family="ui-monospace,Menlo,monospace">${n.tag}</text>
      <text x="${n.x + n.w / 2}" y="${n.y + 24}" text-anchor="middle" fill="#94a3b8" font-size="7.4" font-family="ui-monospace,Menlo,monospace">${n.sub || e.status || ""}</text>
      <text x="${n.x + n.w / 2}" y="${n.y + n.h - 5}" text-anchor="middle" fill="${e.alarm ? "#fca5a5" : "#7dd3fc"}" font-size="7.2" font-family="ui-monospace,Menlo,monospace">${primTxt}</text>
    </g>`;
  }).join("");

  const wrap = document.getElementById("skid-pid-wrap");
  if (wrap) {
    wrap.innerHTML = `<svg viewBox="${layout.viewBox}" xmlns="http://www.w3.org/2000/svg"><g fill="none" stroke-linecap="round">${pipesSvg}</g>${labelsSvg}${nodesSvg}</svg>`;
    wrap.querySelectorAll(".pid-node").forEach((g) => {
      g.addEventListener("click", () => {
        state.selectedSkidTag = g.dataset.skidTag;
        renderSkidModal(state.live?.unit_skids);
      });
    });
  }

  // Selected equipment inspector
  const eq = byTag[state.selectedSkidTag];
  if (eq) {
    document.getElementById("skid-sel-title").textContent = `${eq.tag} — ${eq.name} (${eq.dexpi_class})`;
    const stPill = document.getElementById("skid-sel-status");
    stPill.textContent = eq.status;
    stPill.className = `sev-pill ${eq.alarm ? "sev-critical" : "sev-ok"}`;
    const mRows = Object.entries(eq.metrics || {})
      .filter(([, v]) => typeof v !== "object")
      .map(([k, v]) => `<div>${k}: <strong>${v}</strong></div>`)
      .join("");
    document.getElementById("skid-sel-body").innerHTML =
      (eq.alarm_reason ? `<div class="sd-alarm">🚨 ${eq.alarm_reason}</div>` : "") +
      `<div class="sd-grid">${mRows}</div>`;
  }

  // Dynamic Controls Panel (rebuild DOM only when active skid changes; sync values on every tick!)
  const ctrlPanel = document.getElementById("skid-controls-panel");
  const schema = skid.controls_schema || [];
  const ctrl = skid.controls || {};
  if (ctrlPanel && state.renderedControlsSkid !== state.activeSkidUnit) {
    state.renderedControlsSkid = state.activeSkidUnit;
    const ranges = schema.filter((c) => c.type === "range");
    const buttons = schema.filter((c) => c.type === "toggle" || c.type === "action");
    ctrlPanel.innerHTML =
      ranges.map((c) => `
        <label class="sk-ctrl">
          <span>${c.label}</span><strong data-sk-lbl="${c.key}"></strong>
          <input data-sk-sl="${c.key}" type="range" min="${c.min}" max="${c.max}" step="${c.step}" value="${ctrl[c.key] ?? c.min}" />
        </label>
      `).join("") +
      (buttons.length
        ? `<div class="sk-btn-row">${buttons.map((b) => `<button class="btn-subtle btn-xs" data-sk-btn="${b.key}" data-sk-type="${b.type}"></button>`).join("")}</div>`
        : "");

    ctrlPanel.querySelectorAll("input[data-sk-sl]").forEach((inp) => {
      inp.addEventListener("change", (e) => {
        sendActiveSkidPatch({ [inp.dataset.skSl]: Number(e.target.value) }).catch(() => {});
      });
    });
    ctrlPanel.querySelectorAll("button[data-sk-btn]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.skBtn;
        const type = btn.dataset.skType;
        if (type === "action") {
          sendActiveSkidPatch({ [key]: true }).catch(() => {});
        } else {
          const curVal = Boolean((state.live?.unit_skids?.[state.activeSkidUnit]?.controls || {})[key]);
          sendActiveSkidPatch({ [key]: !curVal }).catch(() => {});
        }
      });
    });
  }

  // Sync live labels & slider thumbs
  if (ctrlPanel) {
    for (const c of schema) {
      if (c.type === "range") {
        const val = ctrl[c.key];
        const sl = ctrlPanel.querySelector(`input[data-sk-sl="${c.key}"]`);
        if (sl && document.activeElement !== sl && val != null) sl.value = String(val);
        const lbl = ctrlPanel.querySelector(`strong[data-sk-lbl="${c.key}"]`);
        if (lbl && val != null) {
          lbl.textContent = c.step < 0.01 ? Number(val).toFixed(5) : `${Math.round(Number(val))}${c.unit || ""}`;
        }
      } else if (c.type === "toggle") {
        const btn = ctrlPanel.querySelector(`button[data-sk-btn="${c.key}"]`);
        const on = Boolean(ctrl[c.key]);
        if (btn) {
          btn.textContent = `${c.label.split(" ")[0]}: ${on ? c.on_label : c.off_label}`;
          btn.className = `${on ? "btn-accent" : "btn-subtle"} btn-xs`;
        }
      } else if (c.type === "action") {
        const btn = ctrlPanel.querySelector(`button[data-sk-btn="${c.key}"]`);
        if (btn) btn.textContent = c.btn_label || c.label;
      }
    }
  }
}

let triggerCyberDrillGlobal = () => {};

function renderInspector() {
  const card = document.getElementById("inspector-card");
  const title = document.getElementById("inspector-title");
  const body = document.getElementById("inspector-body");
  if (!state.live || !state.profile) return;

  const flowUnit = state.profile?.ui_schema?.flow_unit || state.live?.flow_unit || "BPCD";
  const volUnit = state.profile?.ui_schema?.volume_unit || state.live?.volume_unit || "BBL";

  if (state.selectedUnit) {
    const u = state.profile.units.find((x) => x.id === state.selectedUnit);
    const st = state.live.units?.[state.selectedUnit];
    if (!u || !st) return;
    card.style.display = "block";
    title.textContent = `Unit: ${u.id} — ${u.name}`;
    const unitSkid = (state.live.unit_skids || {})[u.id];
    const skidBtn = unitSkid
      ? `<div style="grid-column:1/-1;margin-top:4px;"><button id="btn-insp-open-skid" class="btn-accent btn-xs">⚙ Open ${u.id} Equipment Skid P&ID (${unitSkid.summary?.asset_count || 10} Assets)</button></div>`
      : "";
    const flowVal = st.flow_rate ?? st.flow_bpcd ?? 0;
    const tempDisplay = st.temp_c != null && flowUnit !== "BPCD" ? `${st.temp_c}°C (${st.temp_k} K)` : `${st.temp_f}°F (${st.temp_k} K)`;
    body.innerHTML = `
      <div>Status: <strong>${st.status}</strong> (${u.category})</div>
      <div>Flow: <strong>${fmt(flowVal)} ${flowUnit}</strong> (Rated ${fmt(u.rated_capacity ?? u.rated_bpcd)})</div>
      <div>Temp: <strong>${tempDisplay}</strong> · Press: <strong>${st.press_bar} bar</strong></div>
      <div>Thermal Mass: <strong>${u.thermal_mass_mj_k} MJ/K</strong> · Power: <strong>${u.electrical_mw} MW</strong></div>
      ${skidBtn}
    `;
    document.getElementById("btn-insp-open-skid")?.addEventListener("click", () => openSkidModal(u.id));
  } else if (state.selectedTank !== null) {
    const idx = state.selectedTank;
    const t = state.profile.geospatial?.tanks?.[idx];
    const tk = state.live.tanks;
    if (!t || !tk) return;
    card.style.display = "block";
    title.textContent = `Tank #${idx} · OSM ${t.osm_id}`;
    const capVal = volUnit === "m³" ? (t.cap_m3 ?? Math.round((t.cap_bbl || 0) * 0.158987)) : t.cap_bbl;
    const volVal = volUnit === "m³" && tk.vol_m3 ? tk.vol_m3[idx] : tk.vol_bbl[idx];
    body.innerHTML = `
      <div>Zone: <strong>${t.zone}</strong></div>
      <div>Dimensions: <strong>${t.diam_m} m Ø × ${t.height_m} m H</strong> (${fmt(capVal)} ${volUnit})</div>
      <div>Live Fill: <strong>${tk.levels_pct[idx]}%</strong> (${fmt(volVal)} ${volUnit})</div>
      <div>Hydrostatic Head: <strong>${tk.hydro_psi[idx]} PSI</strong> · Net: <strong>${tk.net_bpcd[idx]} ${flowUnit}</strong></div>
    `;
  } else if (state.selectedShip) {
    const v = state.selectedShip;
    card.style.display = "block";
    title.textContent = `🚢 ${v.name} (AIS)`;
    body.innerHTML = `
      <div>Type: <strong>${v.ship_type}</strong> · MMSI: <strong>${v.mmsi}</strong></div>
      <div>Status: <strong>${v.nav_status}</strong> · Speed: <strong>${v.sog_kn} kn</strong> · Course: <strong>${v.cog_deg}°</strong></div>
      <div>Position: <strong>${v.lat}°, ${v.lon}°</strong> · Distance: <strong>${v.dist_km} km</strong></div>
      <div>Source: <strong>Open Waters AIS (CC0-1.0)</strong>${v.destination ? ` · Dest: <strong>${v.destination}</strong>` : ""}</div>
    `;
  }
}

function renderTelemetry(st) {
  state.live = st;
  const clk = st.clock || {};
  document.getElementById("sim-clock-readout").textContent = `${clk.sim_hours.toFixed(2)}h · ${clk.paused ? "PAUSED" : clk.sim_speed + "x"}`;
  document.getElementById("sim-clock-readout").title = `Simulated elapsed: ${clk.sim_hours.toFixed(2)} h (${clk.sim_days.toFixed(2)} days)`;

  // Active speed button highlight + on-canvas wind/plume chip
  document.querySelectorAll("#speed-buttons button").forEach((btn) => {
    const sp = Number(btn.dataset.speed);
    const active = clk.paused ? sp === 0 : Math.abs(clk.sim_speed - sp) < 0.1;
    btn.classList.toggle("active", active);
  });
  const chip = document.getElementById("canvas-hud-chip");
  if (chip) {
    const w = st.weather || {};
    const pl = st.plume || {};
    const wm = Number(w.active_wind_mph ?? w.wind_mph ?? 10).toFixed(0);
    const wd = Math.round(Number(w.active_wind_dir_deg ?? w.wind_dir_deg ?? 155));
    chip.textContent = `🧭 Wind ${wm} mph @ ${wd}° · Plume ${pl.max_conc_ppm ?? 0} ppm`;
  }
  if (!unitCalloutEls.length && st.unit_skids && state.profile) rebuildUnitCallouts();

  // Outage button highlights + unit colors
  const offSet = new Set(st.offline_units || []);
  document.querySelectorAll("#outage-buttons button").forEach((btn) => {
    btn.classList.toggle("offline", offSet.has(btn.dataset.unit));
  });
  for (const [uid, mesh] of Object.entries(unitMeshes)) {
    const u = state.profile?.units?.find((x) => x.id === uid);
    const mat = mesh.userData?.primaryMat || mesh.material;
    if (mat?.color) mat.color.set(offSet.has(uid) ? "#334155" : (u?.color || "#22d3ee"));
  }

  // Sync dynamic left-panel process sliders with live control_values (when not actively dragged)
  const ctrlVals = st.control_values || {};
  const ctrlSpecs = state.profile?.ui_schema?.controls || [];
  for (const c of ctrlSpecs) {
    if (ctrlVals[c.key] == null) continue;
    const inp = document.querySelector(`#process-controls-list input[data-ctrl-key="${c.key}"]`);
    const lbl = document.querySelector(`#process-controls-list strong[data-ctrl-lbl="${c.key}"]`);
    if (inp && document.activeElement !== inp) inp.value = String(ctrlVals[c.key]);
    if (lbl && document.activeElement !== inp) lbl.textContent = formatControlVal(c, ctrlVals[c.key]);
  }

  // EOS / Thermo Summary Cards (schema-driven from active SitePack)
  const eosCards = st.ui_cards?.eos_cards || [];
  if (eosCards.length) {
    document.getElementById("eos-summary").innerHTML = eosCards
      .map((c) => `<div class="mini-item"><div class="k">${c.k}</div><div class="v">${c.v}</div></div>`)
      .join("");
  }

  // Tank Zone Ullage Horizons
  const zNames = state.profile?.ui_schema?.zone_labels || {};
  const zRows = Object.entries(st.zone_balances || {}).map(([zk, z]) => {
    const cls = z.alarm === "HH_ULLAGE" ? "alarm-hh" : z.alarm === "LL_SUCTION" ? "alarm-ll" : "";
    const nCls = z.net_flow_bpcd > 10 ? "pos" : z.net_flow_bpcd < -10 ? "neg" : "";
    const horizon = z.hours_to_hh_90 != null ? `HH ${z.hours_to_hh_90}h` : z.hours_to_ll_15 != null ? `LL ${z.hours_to_ll_15}h` : "Balanced";
    return `<tr><td>${zNames[zk] || z.label || zk}</td><td class="${cls}">${z.fill_pct}%</td><td class="${nCls}">${z.net_flow_bpcd > 0 ? "+" : ""}${fmt(z.net_flow_bpcd)}</td><td>${horizon}</td></tr>`;
  }).join("");
  document.getElementById("zone-tbody").innerHTML = zRows;

  // pandapipes Trunks
  const trunks = (st.pipes || []).filter((p) => p.kind === "trunk");
  document.getElementById("pipe-tbody").innerHTML = trunks.map((p) =>
    `<tr><td title="${p.label}">${p.id.replace("PIPE_", "")}</td><td>${p.dp_bar}</td><td>${p.mdot_kg_s}</td><td>${p.velocity_m_s}</td></tr>`
  ).join("");

  // Physics / Steam / Warp Plume cards (schema-driven from active SitePack)
  const pl = st.plume || {};
  const physCards = st.ui_cards?.physics_cards || [];
  if (physCards.length) {
    document.getElementById("physics-cards").innerHTML = physCards
      .map((c) => `<div class="mini-item"><div class="k">${c.k}</div><div class="v">${c.v}</div></div>`)
      .join("");
  }

  updateTankLiquids3D(st.tanks);
  updateWindArrow(st.weather);
  renderTrendChart(st.history);
  syncCameraBeacons(st.sensor_feeds);
  renderCyberLab(st.cyber_lab);
  renderSkidModal(st.unit_skids);
  updatePlume3D(pl);
  renderLiveSignals(st);
  syncAISVessels3D(st.live_signals?.ais);
  renderPurdueSIS(st.purdue_sis);
  renderSimSettings(st.sim_settings);
  renderInspector();
}

function renderPurdueSIS(p) {
  if (!p) return;
  const pill = document.getElementById("purdue-posture-pill");
  if (pill) {
    const unlocked = p.sis_keyswitch !== "RUN";
    const dmzOpen = !p.dmz_enforced;
    pill.textContent = unlocked ? `SIS ${p.sis_keyswitch}` : (dmzOpen ? "DMZ OPEN" : "HARDENED");
    pill.className = `sev-pill ${unlocked ? "sev-critical" : (dmzOpen ? "sev-high" : "sev-ok")}`;
  }
  const meta = document.getElementById("purdue-stack-meta");
  if (meta && p.stack) {
    meta.innerHTML = `<div><strong>L2:</strong> ${p.stack.bpcs}</div><div><strong>L1:</strong> ${p.stack.sis}</div><div><strong>L3.5:</strong> ${p.stack.dmz}</div>`;
  }
  document.querySelectorAll("#sis-keyswitch-btns button").forEach((b) => {
    b.classList.toggle("active", b.dataset.sis === p.sis_keyswitch);
  });
  const dmzBtn = document.getElementById("btn-toggle-dmz");
  if (dmzBtn) {
    dmzBtn.textContent = p.dmz_enforced ? "🛡 ENFORCED" : "⚠ BREACHED";
    dmzBtn.classList.toggle("active", !!p.dmz_enforced);
  }
}

function syncAISVessels3D(ais) {
  if (!aisGroup) return;
  const vessels = ais?.scene_vessels || [];
  const activeIds = new Set(vessels.map((v) => String(v.mmsi)));
  for (const [id, mesh] of Object.entries(aisMeshes)) {
    if (!activeIds.has(id)) {
      aisGroup.remove(mesh);
      mesh.geometry?.dispose?.();
      mesh.material?.dispose?.();
      delete aisMeshes[id];
    }
  }
  clickableShips = [];
  for (const v of vessels) {
    if (!Array.isArray(v.scene_xy)) continue;
    const id = String(v.mmsi);
    let mesh = aisMeshes[id];
    const isTanker = String(v.ship_type || "").includes("Tanker");
    if (!mesh) {
      const geo = new THREE.ConeGeometry(0.65, 2.2, 4);
      geo.rotateX(Math.PI / 2);
      const mat = new THREE.MeshStandardMaterial({
        color: isTanker ? 0xf59e0b : 0x22d3ee,
        emissive: isTanker ? 0x78350f : 0x0e7490,
        roughness: 0.3,
        metalness: 0.4,
      });
      mesh = new THREE.Mesh(geo, mat);
      aisGroup.add(mesh);
      aisMeshes[id] = mesh;
    }
    mesh.position.set(v.scene_xy[0], 0.55, v.scene_xy[1]);
    mesh.rotation.y = -((Number(v.cog_deg || 0) * Math.PI) / 180);
    mesh.userData = { aisShip: v };
    clickableShips.push(mesh);
  }
}

let lastSettingsSig = "";
function renderSimSettings(settings) {
  if (!settings) return;
  const sig = JSON.stringify(settings);
  if (sig === lastSettingsSig) return;
  lastSettingsSig = sig;

  const liveBtn = document.getElementById("btn-toggle-live-signals");
  if (liveBtn) {
    const on = settings.live_signals_enabled !== false;
    liveBtn.classList.toggle("active", on);
    const stEl = liveBtn.querySelector(".pop-state");
    if (stEl) stEl.textContent = on ? "ON" : "OFF";
  }

  const fmuList = document.getElementById("fmu-mode-toggles");
  const catalog = settings.fmu?.catalog || [];
  if (fmuList && catalog.length) {
    fmuList.innerHTML = catalog.map((item) => {
      const isAlg = item.mode === "algebraic";
      const us = item.last_solve_us > 0 ? ` · ${item.last_solve_us} µs` : "";
      return `
        <button class="pop-item pop-fmu-item${isAlg ? "" : " active"}" data-fmu-name="${item.name}" data-fmu-mode="${item.mode}" title="${item.label} (${item.sites}) — click to toggle Native C FMU vs Fast Algebraic">
          <span class="pop-fmu-name">
            <strong>${item.name}</strong>
            <span>${item.sites}${us}</span>
          </span>
          <span class="fmu-mode-pill${isAlg ? " is-alg" : ""}">${isAlg ? "ALGEBRAIC" : "C FMU"}</span>
        </button>
      `;
    }).join("");
    fmuList.querySelectorAll("button[data-fmu-name]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const name = btn.dataset.fmuName;
        const nextMode = btn.dataset.fmuMode === "algebraic" ? "native_fmu" : "algebraic";
        try {
          const st = await postJson("/api/sim/settings", { fmu_modes: { [name]: nextMode } }, "sim_settings");
          renderTelemetry(st);
        } catch (err) { console.error(err); }
      });
    });
  }
}

function renderLiveSignals(st) {
  const body = document.getElementById("live-signals-body");
  const badge = document.getElementById("live-sig-badge");
  const ls = st.live_signals;
  if (!body || !ls) return;

  if (badge) {
    const ok = Number(ls.live_sources_ok || 0);
    const tot = Number(ls.live_sources_total || 3);
    const coupled = ls.coupled !== false;
    badge.textContent = coupled ? `LIVE ${ok}/${tot}` : `UNCOUPLED ${ok}/${tot}`;
    badge.classList.toggle("is-off", !coupled);
  }

  const hy = ls.hydrology || {};
  const pg = ls.power_grid || {};
  const aq = ls.air_quality || {};
  const nw = ls.nws_alerts || {};

  const hydroMain = hy.kind === "river"
    ? `Stage ${hy.stage_ft ?? "—"} ft${hy.flow_kcfs ? ` · ${hy.flow_kcfs} kcfs` : ""} · H₂O ${hy.water_temp_c ?? "—"}°C`
    : `Tide ${hy.tide_ft_mllw != null ? (hy.tide_ft_mllw >= 0 ? "+" : "") + hy.tide_ft_mllw : "—"} ft MLLW · H₂O ${hy.water_temp_c ?? "—"}°C`;
  const hydroWarn = hy.marine_status && !String(hy.marine_status).startsWith("NORMAL");
  const hydroSub = `${hy.waterway || hy.source || "NOAA"} · CW Intake ${hy.coupled_cw_supply_c ?? "—"}°C`;

  const gridWarn = pg.grid_stress && pg.grid_stress !== "NORMAL";
  const gridMain = `${fmt(Math.round(pg.total_load_mw || 0))} MW · Gas ${pg.natural_gas_pct ?? 0}% · Ren ${pg.renewables_pct ?? 0}%`;
  const gridSub = `${pg.cogen_posture || "BALANCED PARALLEL"}${pg.ref_time && pg.ref_time !== "baseline" ? " · " + pg.ref_time : ""}`;

  const nwsCount = Number(nw.count || 0);
  const airWarn = nwsCount > 0 || Number(aq.us_aqi || 0) > 100;
  const airMain = `US AQI ${aq.us_aqi ?? "—"} (${aq.aqi_category || "GOOD"}) · PM2.5 ${aq.pm2_5_ug_m3 ?? "—"} · SO₂ ${aq.so2_ug_m3 ?? "—"} µg/m³`;
  const airSub = nwsCount > 0
    ? `⚠ NWS: ${nw.alerts[0]?.event || nw.status} · Fenceline ${ls.combined_fenceline_ppm ?? 0} ppm`
    : `NWS: ${nw.status || "No Active Advisories"} · Fenceline ${ls.combined_fenceline_ppm ?? 0} ppm`;

  const ais = ls.ais || {};
  const topV = (ais.vessels || [])[0];
  const berthSt = ais.berth_status || (ais.live ? "BERTH OPEN" : "CONNECTING");
  const berthBusy = String(berthSt).startsWith("VESSEL AT BERTH");
  const aisMain = `${ais.nearby_count ?? 0} vessels ≤${ais.radius_km ?? 22} km · ${ais.moored_count ?? 0} moored · ${ais.corridor_total ?? 0} corridor`;
  const aisSub = topV
    ? `${ais.berth_name || "Marine Berth"}: ${berthSt} · Closest: ${topV.name} (${topV.sog_kn} kn, ${topV.dist_km} km)`
    : `${ais.berth_name || "Marine Berth"}: ${berthSt} · Open Waters AIS (CC0-1.0)`;

  body.innerHTML = `
    <div class="live-sig-row${hydroWarn ? " is-alert" : ""}">
      <div class="ls-top"><span class="ls-src">🌊 NOAA ${hy.kind === "river" ? "River Gauge" : "Marine Tide"}</span><span class="ls-tag${hydroWarn ? " warn" : ""}">${hy.marine_status || "NORMAL"}</span></div>
      <div class="ls-val">${hydroMain}</div>
      <div class="ls-sub ellipsis" title="${hydroSub}">${hydroSub}</div>
    </div>
    <div class="live-sig-row">
      <div class="ls-top"><span class="ls-src">🚢 Open Waters AIS</span><span class="ls-tag${berthBusy ? " warn" : ""}">${ais.live ? berthSt : "CONNECTING"}</span></div>
      <div class="ls-val">${aisMain}</div>
      <div class="ls-sub ellipsis" title="${aisSub}">${aisSub}</div>
    </div>
    <div class="live-sig-row${gridWarn ? " is-alert" : ""}">
      <div class="ls-top"><span class="ls-src">⚡ MISO Bulk Grid</span><span class="ls-tag${gridWarn ? " warn" : ""}">${pg.grid_stress || "NORMAL"}</span></div>
      <div class="ls-val">${gridMain}</div>
      <div class="ls-sub ellipsis" title="${gridSub}">${gridSub}</div>
    </div>
    <div class="live-sig-row${airWarn ? " is-alert" : ""}">
      <div class="ls-top"><span class="ls-src">🌬 Ambient Air &amp; NWS</span><span class="ls-tag${airWarn ? " warn" : ""}">${nwsCount > 0 ? `${nwsCount} ADVISORY` : (aq.aqi_category || "GOOD")}</span></div>
      <div class="ls-val">${airMain}</div>
      <div class="ls-sub ellipsis" title="${airSub}">${airSub}</div>
    </div>
  `;
}

const activeControllers = {};
async function postJson(url, body, dedupeKey = null) {
  let signal;
  if (dedupeKey) {
    if (activeControllers[dedupeKey]) activeControllers[dedupeKey].abort();
    const ctrl = new AbortController();
    activeControllers[dedupeKey] = ctrl;
    signal = ctrl.signal;
  }
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!r.ok) {
    const bodyTxt = await r.text().catch(() => "");
    throw new Error(`HTTP ${r.status} ${r.statusText}${bodyTxt && !bodyTxt.trim().startsWith("<") ? " — " + bodyTxt.slice(0, 160) : ""}`);
  }
  return r.json();
}

function syncTopbarOffset() {
  const tb = document.getElementById("topbar");
  if (!tb) return;
  const bottom = Math.ceil(tb.getBoundingClientRect().bottom + 8);
  document.documentElement.style.setProperty("--topbar-bottom", `${bottom}px`);
}

function wireUI() {
  syncTopbarOffset();
  window.addEventListener("resize", () => { syncTopbarOffset(); layoutFloatingModals(); });
  if (typeof ResizeObserver !== "undefined") {
    const tb = document.getElementById("topbar");
    if (tb) new ResizeObserver(syncTopbarOffset).observe(tb);
  }

  // Right-rail segmented tabs (Overview | Hydraulics | Cams & IIoT)
  const setRightTab = (tabName) => {
    document.querySelectorAll("#right-tabs button").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".panel-right section[data-rtab]").forEach((sec) => {
      const allowed = sec.dataset.rtab.split(/\s+/);
      sec.style.display = allowed.includes(tabName) ? "block" : "none";
    });
  };
  document.querySelectorAll("#right-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => setRightTab(btn.dataset.tab));
  });

  // Floating inspector close button
  document.getElementById("btn-close-inspector")?.addEventListener("click", () => {
    state.selectedUnit = null;
    state.selectedTank = null;
    document.getElementById("inspector-card").style.display = "none";
  });

  // Draggable camera modal header
  const camModal = document.getElementById("camera-modal");
  const dragHandle = document.getElementById("cam-drag-handle");
  if (camModal && dragHandle) {
    let dragging = false, startX = 0, startY = 0, origL = 0, origT = 0;
    dragHandle.addEventListener("mousedown", (e) => {
      if (e.target.closest("button")) return;
      dragging = true;
      const rect = camModal.getBoundingClientRect();
      origL = rect.left; origT = rect.top;
      startX = e.clientX; startY = e.clientY;
      camModal.classList.remove("stacked-top");
      camModal.style.left = `${origL}px`;
      camModal.style.top = `${origT}px`;
      camModal.style.bottom = "auto";
      camModal.dataset.userDragged = "1";
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const nx = Math.max(8, Math.min(window.innerWidth - camModal.offsetWidth - 8, origL + (e.clientX - startX)));
      const ny = Math.max(60, Math.min(window.innerHeight - camModal.offsetHeight - 8, origT + (e.clientY - startY)));
      camModal.style.left = `${nx}px`;
      camModal.style.top = `${ny}px`;
    });
    window.addEventListener("mouseup", () => { dragging = false; });
  }

  document.querySelectorAll("#speed-buttons button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sp = Number(btn.dataset.speed);
      try {
        const st = await postJson("/api/sim/clock", sp === 0 ? { paused: true } : { paused: false, sim_speed: sp }, "clock");
        renderTelemetry(st);
      } catch (e) { if (e.name !== "AbortError") console.error(e); }
    });
  });
  document.getElementById("btn-step-1h").addEventListener("click", async () => {
    try {
      const st = await postJson("/api/sim/clock", { step_dt_s: 3600 }, "clock");
      renderTelemetry(st);
    } catch (e) { if (e.name !== "AbortError") console.error(e); }
  });
  document.getElementById("btn-reset").addEventListener("click", async () => {
    try {
      const st = await postJson("/api/sim/clock", { reset: true }, "clock");
      renderTelemetry(st);
    } catch (e) { if (e.name !== "AbortError") console.error(e); }
  });

  const bindSlider = (id, lblId, fmtFn, key) => {
    const el = document.getElementById(id);
    const lbl = document.getElementById(lblId);
    if (!el || !lbl) return;
    el.addEventListener("input", () => { lbl.textContent = fmtFn(el.value); });
    el.addEventListener("change", async () => {
      try {
        const st = await postJson("/api/sim/controls", { [key]: Number(el.value) }, `ctrl_${key}`);
        renderTelemetry(st);
      } catch (e) { if (e.name !== "AbortError") console.error(e); }
    });
  };
  bindSlider("sl-wind", "lbl-wind", (v) => `${Number(v).toFixed(1)} mph`, "wind_mph");
  bindSlider("sl-wind-dir", "lbl-wind-dir", (v) => `${v}°`, "wind_dir_deg");

  document.getElementById("btn-clear-outages").addEventListener("click", async () => {
    const st = await postJson("/api/sim/controls", { clear_outages: true });
    renderTelemetry(st);
  });

  document.getElementById("btn-toggle-cams").addEventListener("click", (e) => {
    state.showCams = !state.showCams;
    e.currentTarget.classList.toggle("active", state.showCams);
    if (camGroup) camGroup.visible = state.showCams;
  });
  document.getElementById("btn-alarm-cue").addEventListener("click", () => {
    const cue = state.live?.sensor_feeds?.recommended_cue_feed || state.profile?.ui_schema?.default_cue_feed || "CAM-FLARE-IR";
    openCameraModal(cue);
  });
  document.getElementById("btn-close-cam").addEventListener("click", () => {
    state.activeFeedId = null;
    const vid = document.getElementById("cam-video");
    if (vid) vid.pause();
    const camEl = document.getElementById("camera-modal");
    camEl.style.display = "none";
    delete camEl.dataset.userDragged;
    camEl.style.left = ""; camEl.style.top = ""; camEl.style.bottom = "";
    layoutFloatingModals();
  });

  // Plant Operations AI Chat Drawer (Gemini / LM Studio multi-turn + deterministic fallback)
  const chatDrawer = document.getElementById("chat-drawer");
  const chatHistory = [];
  let activeLlmModel = null;

  const refreshLlmStatus = async () => {
    const badge = document.getElementById("llm-status-badge");
    if (!badge) return;
    try {
      const st = await fetch("/api/chat/status").then((r) => r.json());
      if (st.connected && st.loaded_model) {
        activeLlmModel = st.loaded_model;
        const prov = st.provider || "Plant AI";
        badge.textContent = `🟢 ${prov}: ${st.loaded_model}`;
        badge.classList.add("online");
      } else {
        activeLlmModel = null;
        badge.textContent = "⚡ Deterministic Physics AI · Live Telemetry";
        badge.classList.remove("online");
      }
    } catch {
      badge.textContent = "⚡ Deterministic Physics AI · Live Telemetry";
      badge.classList.remove("online");
    }
  };

  document.getElementById("btn-toggle-chat").addEventListener("click", () => {
    const open = chatDrawer.style.display === "none";
    chatDrawer.style.display = open ? "flex" : "none";
    layoutFloatingModals();
    if (open) refreshLlmStatus();
  });
  document.getElementById("btn-close-chat").addEventListener("click", () => {
    chatDrawer.style.display = "none";
    layoutFloatingModals();
  });
  document.getElementById("btn-clear-chat").addEventListener("click", () => {
    chatHistory.length = 0;
    document.getElementById("chat-messages").innerHTML =
      `<div class="msg msg-bot">Conversation cleared. Live telemetry snapshot ready.</div>`;
  });

  const escapeHtml = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  const renderInlineMd = (s) => {
    const codeSpans = [];
    let out = escapeHtml(s)
      .replace(/\$\\Delta\$/g, "Δ")
      .replace(/\$\\mu\$/g, "µ")
      .replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeSpans.push(`<code>${code}</code>`) - 1;
      return `\u0000CODE${idx}\u0000`;
    });
    out = out
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/__(.+?)__/g, "<strong>$1</strong>")
      .replace(/~~(.+?)~~/g, "<del>$1</del>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>")
      .replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
    return out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSpans[Number(i)]);
  };

  const renderMarkdown = (src) => {
    const text = String(src ?? "").replace(/\r\n/g, "\n");
    const fenced = [];
    const masked = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = fenced.push(`<pre class="md-pre"><code>${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`) - 1;
      return `\n\u0000FENCE${idx}\u0000\n`;
    });

    const lines = masked.split("\n");
    const html = [];
    let i = 0;

    const isTableSep = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
    const splitRow = (line) =>
      line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());

    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }

      const fenceMatch = line.trim().match(/^\u0000FENCE(\d+)\u0000$/);
      if (fenceMatch) { html.push(fenced[Number(fenceMatch[1])]); i++; continue; }

      // GFM Table
      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = splitRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          rows.push(splitRow(lines[i]));
          i++;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${renderInlineMd(h)}</th>`).join("")}</tr></thead>`;
        const tbody = `<tbody>${rows.map((r) => `<tr>${headers.map((_, ci) => `<td>${renderInlineMd(r[ci] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody>`;
        html.push(`<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`);
        continue;
      }

      // Headings
      const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const lvl = Math.min(4, hMatch[1].length + 1);
        html.push(`<h${lvl} class="md-h">${renderInlineMd(hMatch[2])}</h${lvl}>`);
        i++;
        continue;
      }

      // Horizontal rule
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
        html.push(`<hr class="md-hr" />`);
        i++;
        continue;
      }

      // Blockquote
      if (/^\s*>\s?/.test(line)) {
        const bq = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          bq.push(renderInlineMd(lines[i].replace(/^\s*>\s?/, "")));
          i++;
        }
        html.push(`<blockquote class="md-bq">${bq.join("<br/>")}</blockquote>`);
        continue;
      }

      // Unordered list
      if (/^\s*[-*•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          items.push(`<li>${renderInlineMd(lines[i].replace(/^\s*[-*•]\s+/, ""))}</li>`);
          i++;
        }
        html.push(`<ul class="md-list">${items.join("")}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(`<li>${renderInlineMd(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`);
          i++;
        }
        html.push(`<ol class="md-list">${items.join("")}</ol>`);
        continue;
      }

      // Paragraph (accumulate contiguous plain lines)
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !/^\s*[-*•]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !/^\s*>\s?/.test(lines[i]) &&
        !/^\u0000FENCE\d+\u0000$/.test(lines[i].trim()) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))
      ) {
        para.push(renderInlineMd(lines[i]));
        i++;
      }
      html.push(`<p class="md-p">${para.join("<br/>")}</p>`);
    }
    return html.join("");
  };

  const appendChat = (role, text, engineLabel = "", toolTrace = []) => {
    const box = document.getElementById("chat-messages");
    const div = document.createElement("div");
    div.className = `msg ${role === "user" ? "msg-user" : "msg-bot"}`;
    if (engineLabel) {
      const hdr = document.createElement("div");
      hdr.className = "msg-engine";
      hdr.textContent = engineLabel;
      div.appendChild(hdr);
    }
    if (Array.isArray(toolTrace) && toolTrace.length > 0) {
      const row = document.createElement("div");
      row.className = "tool-trace-row";
      for (const t of toolTrace) {
        const pill = document.createElement("span");
        pill.className = "tool-pill";
        const argPairs = Object.entries(t.arguments || {})
          .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
          .join(", ");
        pill.textContent = `🔧 ${t.name}(${argPairs})`;
        pill.title = t.summary || `${t.name}(${argPairs})`;
        row.appendChild(pill);
      }
      div.appendChild(row);
    }
    const body = document.createElement("div");
    body.className = "msg-md";
    if (role === "user") {
      body.textContent = text;
    } else {
      body.innerHTML = renderMarkdown(text);
    }
    div.appendChild(body);
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
    return div;
  };

  const sendChatQuestion = async (q) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    appendChat("user", trimmed);
    const sendBtn = document.getElementById("chat-send-btn");
    if (sendBtn) sendBtn.disabled = true;
    const thinkingEl = appendChat("bot", activeLlmModel ? `Thinking with ${activeLlmModel}…` : "Querying live solvers…");
    thinkingEl.classList.add("msg-thinking");

    try {
      const res = await postJson("/api/chat", {
        question: trimmed,
        history: chatHistory.slice(-8),
        model: activeLlmModel,
        use_llm: true,
      });
      thinkingEl.remove();
      appendChat("bot", res.answer, res.engine || "", res.tool_trace || []);
      chatHistory.push({ role: "user", content: trimmed });
      chatHistory.push({ role: "assistant", content: res.answer });
      if (res.lmstudio_connected && res.model) {
        activeLlmModel = res.model;
        const badge = document.getElementById("llm-status-badge");
        const prov = (res.engine || "").split("·")[0].trim() || "Plant AI";
        if (badge) { badge.textContent = `🟢 ${prov}: ${res.model}`; badge.classList.add("online"); }
      }
      for (const act of res.actions || []) {
        if (act.type === "open_camera") openCameraModal(act.feed_id);
        if (act.type === "open_skid") openSkidModal(act.unit_id || "VPS-5", act.tag || null);
        if (act.type === "focus_unit") { state.selectedUnit = act.unit_id; state.selectedTank = null; renderInspector(); }
        if (act.type === "focus_tank") { state.selectedTank = act.tank_index; state.selectedUnit = null; renderInspector(); }
        if (act.type === "switch_site" && act.site_id) {
          const sel = document.getElementById("site-selector");
          if (sel) sel.value = act.site_id;
          switchSite(act.site_id);
        }
      }
    } catch (err) {
      thinkingEl.remove();
      appendChat("bot", `Chat error: ${err}`);
    } finally {
      if (sendBtn) sendBtn.disabled = false;
    }
  };
  sendChatQuestionGlobal = sendChatQuestion;
  document.getElementById("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("chat-input");
    const q = inp.value;
    inp.value = "";
    sendChatQuestion(q);
  });
  refreshLlmStatus();

  // Cyber Lab 1-click scenarios, containment & Agentic Plant AI Triage
  const triggerCyberDrill = async (scenarioId) => {
    const note = document.getElementById("cyber-active-note");
    if (note) note.textContent = `Injecting ${scenarioId}…`;
    try {
      const st = await postJson("/api/cyber/scenario", { scenario_id: scenarioId, reset_first: true });
      renderTelemetry(st);
      const cue = st.cyber_lab?.active_drill?.cue_feed;
      const skidOpen = document.getElementById("skid-modal")?.style.display !== "none";
      if (cue && !skidOpen) openCameraModal(cue);
    } catch (err) {
      if (note) note.textContent = `Drill error: ${err}`;
    }
  };
  triggerCyberDrillGlobal = triggerCyberDrill;
  const containCyberDrill = async () => {
    const note = document.getElementById("cyber-active-note");
    if (note) note.textContent = "Containing attack & restoring plant…";
    try {
      const st = await postJson("/api/cyber/contain", { reset_sim: true });
      renderTelemetry(st);
    } catch (err) {
      if (note) note.textContent = `Contain error: ${err}`;
    }
  };
  const triageWithPlantAI = () => {
    const active = state.live?.cyber_lab?.active_drill;
    const prompt = active?.triage_prompt
      || "Call `get_cyber_ids_status` and `get_ot_protocol_audit`, then give me an OT-SOC triage summary of any active alerts or confirm nominal status in Markdown.";
    chatDrawer.style.display = "flex";
    layoutFloatingModals();
    refreshLlmStatus();
    sendChatQuestion(prompt);
  };

  document.getElementById("btn-cyber-contain")?.addEventListener("click", containCyberDrill);
  document.getElementById("btn-cyber-triage")?.addEventListener("click", triageWithPlantAI);
  document.querySelectorAll("#sis-keyswitch-btns button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const st = await postJson("/api/cyber/purdue", { sis_keyswitch: btn.dataset.sis }, "purdue");
        renderTelemetry(st);
      } catch (e) { console.error(e); }
    });
  });
  document.getElementById("btn-toggle-dmz")?.addEventListener("click", async () => {
    const cur = state.live?.purdue_sis?.dmz_enforced !== false;
    try {
      const st = await postJson("/api/cyber/purdue", { dmz_enforced: !cur }, "purdue");
      renderTelemetry(st);
    } catch (e) { console.error(e); }
  });
  document.getElementById("btn-soc-json")?.addEventListener("click", () => { window.open("/api/cyber/soc-export?format=json", "_blank"); });
  document.getElementById("btn-soc-cef")?.addEventListener("click", () => { window.open("/api/cyber/soc-export?format=cef", "_blank"); });
  document.getElementById("btn-ids-contain")?.addEventListener("click", containCyberDrill);
  document.getElementById("btn-ids-triage")?.addEventListener("click", triageWithPlantAI);
  document.getElementById("btn-ids-cam")?.addEventListener("click", () => {
    const cue = document.getElementById("ids-banner")?.dataset.cueFeed || "CAM-FLARE-IR";
    openCameraModal(cue);
  });

  // Tier-2 Unified Multi-Unit Equipment Skid P&ID modal controls
  document.getElementById("btn-toggle-skid")?.addEventListener("click", () => {
    const el = document.getElementById("skid-modal");
    if (!el) return;
    if (el.style.display === "none") openSkidModal();
    else { el.style.display = "none"; layoutFloatingModals(); }
  });
  document.getElementById("btn-toggle-fleet")?.addEventListener("click", () => {
    const el = document.getElementById("fleet-modal");
    if (!el) return;
    if (el.style.display === "none") openFleetModal();
    else closeFleetModal();
  });
  document.getElementById("btn-toggle-tour")?.addEventListener("click", () => {
    if (tourActive) exitGuidedTour(false);
    else startGuidedTour(0);
  });
  document.getElementById("btn-tour-prev")?.addEventListener("click", () => goTourStep(tourIndex - 1));
  document.getElementById("btn-tour-next")?.addEventListener("click", () => goTourStep(tourIndex + 1));
  document.getElementById("btn-tour-auto")?.addEventListener("click", toggleTourAutoPlay);
  document.getElementById("btn-tour-exit")?.addEventListener("click", () => exitGuidedTour(true));
  document.getElementById("btn-tour-ai")?.addEventListener("click", () => {
    const step = TOUR_STEPS[tourIndex];
    if (!step?.aiPrompt) return;
    stopTourAutoPlay();
    closeFleetModal();
    openChatAndSend(step.aiPrompt);
  });
  window.addEventListener("keydown", (ev) => {
    if (!tourActive) return;
    if (ev.target && ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) return;
    if (ev.key === "ArrowRight") goTourStep(tourIndex + 1);
    else if (ev.key === "ArrowLeft") goTourStep(tourIndex - 1);
    else if (ev.key === "Escape") exitGuidedTour(false);
  });
  document.getElementById("btn-close-fleet")?.addEventListener("click", closeFleetModal);
  document.getElementById("btn-fleet-reset")?.addEventListener("click", resetFleetAll);
  document.getElementById("btn-fleet-briefing")?.addEventListener("click", () => {
    const ev = lastFleetData?.active_event;
    const prompt = ev?.briefing_prompt ||
      "Call `compare_sites` to inspect all 3 Gulf Coast facilities (Motiva Port Arthur, Sabine Pass LNG, BASF Geismar) and produce a concise executive Markdown Fleet Risk, Throughput & Tank Ullage Comparison Table.";
    closeFleetModal();
    openChatAndSend(prompt);
  });
  document.getElementById("btn-close-skid")?.addEventListener("click", () => {
    document.getElementById("skid-modal").style.display = "none";
    layoutFloatingModals();
  });
  document.getElementById("btn-skid-reset")?.addEventListener("click", () => {
    sendActiveSkidPatch({ reset: true }).catch(() => {});
  });

  document.getElementById("btn-toggle-plume").addEventListener("click", (e) => {
    state.showPlume = !state.showPlume;
    e.currentTarget.classList.toggle("active", state.showPlume);
    updatePlume3D(state.live?.plume);
  });
  document.getElementById("btn-toggle-sat").addEventListener("click", (e) => {
    state.showSat = !state.showSat;
    e.currentTarget.classList.toggle("active", state.showSat);
    if (satMesh) satMesh.visible = state.showSat;
  });
  document.getElementById("btn-export-usd").addEventListener("click", () => {
    window.open("/api/plant/openusd", "_blank");
  });
  const renderCalibBox = (res) => {
    const box = document.getElementById("calib-result");
    const foulLine = res.thermal_calibrated
      ? `<br/>Heater Fouling: <code>${res.initial_fouling_factor}</code> → <strong>${res.fitted_fouling_factor}</strong>`
      : "";
    box.innerHTML = `
      Fitted in <strong>${res.elapsed_ms} ms</strong> (${res.device}):<br/>
      Roughness: <code>${res.initial_roughness_mm}</code> → <strong>${res.fitted_roughness_mm} mm</strong><br/>
      Valve K: <code>${res.initial_valve_k}</code> → <strong>${res.fitted_valve_k}</strong>${foulLine}<br/>
      RMSE reduced <strong>${res.error_reduction_pct}%</strong> (${res.initial_rmse_bar} → ${res.final_rmse_bar} bar)
    `;
  };
  document.getElementById("btn-calibrate").addEventListener("click", async () => {
    document.getElementById("calib-result").textContent = "Running NVIDIA Warp wp.Tape autodiff calibration…";
    renderCalibBox(await postJson("/api/sim/calibrate", { iterations: 100, apply_result: true }));
  });
  document.getElementById("input-csv").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    document.getElementById("calib-result").textContent = `Calibrating from ${file.name}…`;
    const csv_text = await file.text();
    const res = await postJson("/api/sim/calibrate", { csv_text, iterations: 120, apply_result: true });
    renderCalibBox(res);
  });
}

function openChatAndSend(prompt) {
  const drawer = document.getElementById("chat-drawer");
  if (drawer) drawer.style.display = "flex";
  document.getElementById("btn-toggle-chat")?.classList.add("active");
  layoutFloatingModals();
  sendChatQuestionGlobal(prompt);
}

async function openFleetModal() {
  const modal = document.getElementById("fleet-modal");
  if (!modal) return;
  lastFleetRenderSig = "";
  document.getElementById("skid-modal").style.display = "none";
  document.getElementById("camera-modal").style.display = "none";
  modal.style.display = "flex";
  document.getElementById("btn-toggle-fleet")?.classList.add("active");
  await refreshFleetOverview();
  if (fleetPollTimer) clearInterval(fleetPollTimer);
  fleetPollTimer = setInterval(() => {
    if (!document.hidden && !isIdleSlept) refreshFleetOverview();
  }, 3000);
}

function closeFleetModal() {
  const modal = document.getElementById("fleet-modal");
  if (modal) modal.style.display = "none";
  document.getElementById("btn-toggle-fleet")?.classList.remove("active");
  if (fleetPollTimer) {
    clearInterval(fleetPollTimer);
    fleetPollTimer = null;
  }
}

async function refreshFleetOverview() {
  try {
    const data = await fetch("/api/fleet/overview").then((r) => r.json());
    lastFleetData = data;
    renderFleetModal(data);
    updateFleetTopbarBadge(data);
  } catch (err) {
    console.error("Fleet overview error:", err);
  }
}

function updateFleetTopbarBadge(data) {
  const btn = document.getElementById("btn-toggle-fleet");
  if (!btn || !data) return;
  const alerts = data.totals?.ids_alerts || 0;
  const n = data.site_count || 3;
  btn.textContent = alerts > 0 ? `🌐 Fleet (${alerts}!)` : `🌐 Fleet (${n})`;
  btn.classList.toggle("has-alarm", alerts > 0 || !!data.active_event);
}

async function triggerFleetScenario(scenarioId) {
  const banner = document.getElementById("fleet-event-banner");
  if (banner) {
    banner.style.display = "block";
    banner.innerHTML = `<strong>Executing regional disruption across all 7 Gulf Coast facilities…</strong> Stepping pandapipes, thermo/CoolProp, and compiled C FMUs…`;
  }
  try {
    const data = await postJson("/api/fleet/scenario", { scenario_id: scenarioId }, "fleet_scenario");
    lastFleetData = data;
    renderFleetModal(data, true);
    updateFleetTopbarBadge(data);
  } catch (err) {
    console.error("Fleet scenario failed:", err);
  }
}

async function resetFleetAll() {
  try {
    const data = await postJson("/api/fleet/reset", {}, "fleet_reset");
    lastFleetData = data;
    renderFleetModal(data, true);
    updateFleetTopbarBadge(data);
  } catch (err) {
    console.error("Fleet reset failed:", err);
  }
}

function renderGulfCoastMap(data) {
  const wrap = document.getElementById("fleet-map-wrap");
  if (!wrap) return;
  const sites = data.sites || [];
  const byId = Object.fromEntries(sites.map((s) => [s.site_id, s]));

  // Geographic projection: TX-LA Gulf Coast (lon -94.60..-90.20, lat 29.20..30.68)
  const px = (lon) => (((lon + 94.60) / 4.40) * 800 + 30).toFixed(1);
  const py = (lat) => (((30.68 - lat) / 1.48) * 196 + 18).toFixed(1);

  const labelOffsets = {
    motiva_port_arthur: { dx: -14, dy: -22, anchor: "end" },
    sabine_pass_lng: { dx: 14, dy: 24, anchor: "start" },
    lake_charles_cracker: { dx: 0, dy: -26, anchor: "middle" },
    exxon_baton_rouge: { dx: -18, dy: -6, anchor: "end" },
    basf_geismar: { dx: 18, dy: -18, anchor: "start" },
    shell_geismar: { dx: 18, dy: 10, anchor: "start" },
    st_james_crude_hub: { dx: -18, dy: 28, anchor: "end" },
  };

  const corridorSvg = (data.corridors || []).map((c) => {
    const a = byId[c.from_site];
    const b = byId[c.to_site];
    if (!a || !b) return "";
    const x1 = Number(px(a.lon)), y1 = Number(py(a.lat));
    const x2 = Number(px(b.lon)), y2 = Number(py(b.lat));
    const mx = (x1 + x2) / 2;
    const my = (y1 + y2) / 2 + (c.id === "corridor_giww_barge" ? 56 : (c.id === "corridor_tx_la_gas" ? -34 : (c.id === "corridor_bayou_bridge" ? 28 : 0)));
    const d = `M ${x1} ${y1} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${x2} ${y2}`;
    const lx = (0.25 * x1 + 0.5 * mx + 0.25 * x2 + (c.id === "corridor_tx_la_gas" ? -82 : (c.id === "corridor_bayou_bridge" ? -92 : 0))).toFixed(1);
    const ly = (0.25 * y1 + 0.5 * my + 0.25 * y2 + (c.id === "corridor_giww_barge" ? 13 : (c.id === "corridor_bayou_bridge" ? 16 : -9))).toFixed(1);
    const isCut = data.active_event?.id === "fleet_pipeline_cut" && c.id === "corridor_tx_la_gas";
    const col = isCut ? "#ef4444" : c.color;
    return `
      <path d="${d}" fill="none" stroke="${col}" stroke-width="${isCut ? 2.6 : 1.9}" stroke-opacity="0.72" class="fleet-corridor-line" />
      ${c.distance_km >= 180 ? `<text x="${lx}" y="${ly}" fill="${col}" font-size="8.8" font-family="ui-monospace,Menlo,monospace" text-anchor="middle" opacity="0.92">${c.label} (${c.distance_km} km)${isCut ? " ⚠ CUT" : ""}</text>` : ""}
    `;
  }).join("");

  const pinsSvg = sites.map((s) => {
    const x = Number(px(s.lon)), y = Number(py(s.lat));
    const sevCol = s.status === "CRITICAL" ? "#ef4444" : (s.status === "HIGH" || s.status === "ELEVATED" ? "#f59e0b" : "#10b981");
    const off = labelOffsets[s.site_id] || { dx: 16, dy: -12, anchor: "start" };
    // Wind vector arrow (blowing downwind: dir + 180 deg)
    const rad = ((s.wind_dir_deg + 180) * Math.PI) / 180;
    const wLen = Math.min(34, 12 + s.wind_mph * 0.22);
    const wx = (x + Math.sin(rad) * wLen).toFixed(1);
    const wy = (y - Math.cos(rad) * wLen).toFixed(1);
    return `
      <g class="fleet-pin" data-site="${s.site_id}">
        <line x1="${x}" y1="${y}" x2="${wx}" y2="${wy}" stroke="#38bdf8" stroke-width="1.6" stroke-opacity="0.75" />
        <circle cx="${wx}" cy="${wy}" r="2.2" fill="#38bdf8" />
        <circle cx="${x}" cy="${y}" r="${s.status === "CRITICAL" ? 18 : 13}" fill="${sevCol}" fill-opacity="0.18" stroke="${sevCol}" stroke-width="1.4" stroke-opacity="0.85" />
        <circle cx="${x}" cy="${y}" r="6.5" class="pin-core" fill="${sevCol}" stroke="#f8fafc" stroke-width="1.8" />
        <text x="${x + off.dx}" y="${y + off.dy}" fill="#f8fafc" font-size="11.5" font-weight="800" text-anchor="${off.anchor}">${s.short_name}</text>
        <text x="${x + off.dx}" y="${y + off.dy + 13}" fill="#94a3b8" font-size="9.5" font-family="ui-monospace,Menlo,monospace" text-anchor="${off.anchor}">${s.primary_kpi_value} · ${s.wind_mph} mph${s.ids_alert_count ? ` · ${s.ids_alert_count} ALERT` : ""}</text>
      </g>
    `;
  }).join("");

  wrap.innerHTML = `
    <svg viewBox="0 0 860 232" role="img" aria-label="Gulf Coast Regional Facility Corridor Map">
      <defs>
        <linearGradient id="landGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#132238" />
          <stop offset="100%" stop-color="#0b1729" />
        </linearGradient>
      </defs>
      <!-- Subtle Lat/Lon Grid -->
      <g stroke="rgba(56,189,248,0.09)" stroke-width="1">
        <line x1="30" y1="60" x2="830" y2="60" />
        <line x1="30" y1="120" x2="830" y2="120" />
        <line x1="30" y1="180" x2="830" y2="180" />
        <line x1="160" y1="12" x2="160" y2="220" />
        <line x1="430" y1="12" x2="430" y2="220" />
        <line x1="700" y1="12" x2="700" y2="220" />
      </g>
      <!-- Simplified TX-LA Gulf Coastline Silhouette -->
      <path d="M 10 10 L 850 10 L 850 128 L 795 142 L 760 172 L 732 152 L 690 165 L 610 178 L 535 162 L 450 175 L 365 154 L 265 146 L 178 148 L 154 143 L 138 148 L 88 164 L 10 184 Z"
            fill="url(#landGrad)" stroke="rgba(56,189,248,0.28)" stroke-width="1.4" />
      <!-- Sabine River / TX-LA Border & Mississippi River Industrial Corridor -->
      <path d="M 152 10 L 146 82 L 152 128 L 156 144" fill="none" stroke="rgba(56,189,248,0.32)" stroke-width="1.6" stroke-dasharray="3 3" />
      <path d="M 656 10 Q 674 42 692 70 Q 726 98 764 114 Q 802 142 824 190" fill="none" stroke="rgba(34,211,238,0.45)" stroke-width="2.6" />
      <!-- Geographic Context Labels -->
      <text x="64" y="34" fill="#64748b" font-size="10" font-weight="700" letter-spacing="0.14em">TEXAS</text>
      <text x="398" y="24" fill="#64748b" font-size="10" font-weight="700" letter-spacing="0.14em">LOUISIANA</text>
      <text x="722" y="36" fill="#38bdf8" font-size="9" opacity="0.65" font-family="ui-monospace,Menlo,monospace">Mississippi River Corridor</text>
      <text x="410" y="212" fill="#38bdf8" font-size="11" font-weight="700" opacity="0.45" letter-spacing="0.22em" text-anchor="middle">GULF OF MEXICO</text>
      <text x="36" y="220" fill="#475569" font-size="9" font-family="ui-monospace,Menlo,monospace">29.2°N – 30.6°N · 94.6°W – 90.2°W · Click any facility pin to enter live 3D Digital Twin · Live AIS: Open Waters (CC0)</text>
      ${corridorSvg}
      ${(data.ais_corridor?.vessels || []).map((v) => {
        const vx = px(v.lon), vy = py(v.lat);
        const col = String(v.ship_type || "").includes("Tanker") ? "#f59e0b" : "#38bdf8";
        return `<circle cx="${vx}" cy="${vy}" r="2.2" fill="${col}" fill-opacity="0.82" stroke="#020617" stroke-width="0.6"><title>${v.name} (${v.ship_type}) · ${v.sog_kn} kn · ${v.nav_status}</title></circle>`;
      }).join("")}
      ${pinsSvg}
    </svg>
  `;

  wrap.querySelectorAll(".fleet-pin").forEach((pin) => {
    pin.addEventListener("click", () => {
      const sid = pin.dataset.site;
      if (sid) enterSiteFromFleet(sid);
    });
  });
}

let lastFleetRenderSig = "";

function renderFleetModal(data, force = false) {
  const modal = document.getElementById("fleet-modal");
  const sig = JSON.stringify({
    ev: data.active_event?.id || null,
    t: data.totals,
    s: (data.sites || []).map((x) => [x.site_id, x.status, x.ids_alert_count, x.primary_kpi_value, x.secondary_kpi_value, x.active_in_hud]),
  });
  if (!force && sig === lastFleetRenderSig) return;
  if (!force && modal && modal.matches(":hover") && lastFleetRenderSig) {
    // Only update header pills & event banner while hovering so buttons/cards never flicker
    const prevKey = lastFleetRenderSig.split('"s":')[0];
    const nextKey = sig.split('"s":')[0];
    if (prevKey === nextKey) return;
  }
  lastFleetRenderSig = sig;
  const pillsEl = document.getElementById("fleet-totals-pills");
  const t = data.totals || {};
  if (pillsEl) {
    pillsEl.innerHTML = `
      <span class="fleet-pill">${t.facilities || 3} Facilities</span>
      <span class="fleet-pill">${t.units || 59} Units (${t.offline_units || 0} Offline)</span>
      <span class="fleet-pill">${t.tanks || 353} OSM Tanks</span>
      <span class="fleet-pill">${t.skids || 10} Skids · ${t.skid_assets || 104} Assets</span>
      <span class="fleet-pill">${t.cogen_mw || 0} MW Power</span>
      <span class="sev-pill ${t.highest_severity === "CRITICAL" ? "sev-critical" : (t.highest_severity === "HIGH" || t.highest_severity === "ELEVATED" ? "sev-high" : "sev-ok")}">${t.ids_alerts || 0} IDS ALERTS</span>
    `;
  }

  const scenEl = document.getElementById("fleet-scenario-buttons");
  if (scenEl) {
    scenEl.innerHTML = (data.scenarios || []).map((sc) => {
      const active = data.active_event?.id === sc.id ? " active" : "";
      return `<button class="fleet-scen-btn${active}" data-fscen="${sc.id}" title="${sc.summary}">${sc.short_label}</button>`;
    }).join("");
    scenEl.querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => triggerFleetScenario(b.dataset.fscen));
    });
  }

  const banner = document.getElementById("fleet-event-banner");
  if (banner) {
    if (data.active_event) {
      banner.style.display = "block";
      banner.innerHTML = `<strong>ACTIVE REGIONAL EVENT · ${data.active_event.name} (${data.active_event.category}):</strong> ${data.active_event.summary}`;
    } else {
      banner.style.display = "none";
    }
  }

  const liveStrip = document.getElementById("fleet-live-strip");
  const cl = data.corridor_live_signals;
  if (liveStrip && cl) {
    liveStrip.style.display = "flex";
    liveStrip.innerHTML = `
      <span><strong>📡 LIVE CORRIDOR:</strong></span>
      <span>🌊 Mississippi BR <strong>${cl.mississippi_br_ft ?? "—"} ft</strong> (${cl.mississippi_br_kcfs ?? "—"} kcfs) · Donaldsonville <strong>${cl.mississippi_don_ft ?? "—"} ft</strong></span>
      <span>⚓ Sabine Pass Tide <strong>${cl.sabine_tide_ft != null ? (cl.sabine_tide_ft >= 0 ? "+" : "") + cl.sabine_tide_ft : "—"} ft</strong> · Gulf H₂O <strong>${cl.gulf_water_temp_c ?? "—"}°C</strong></span>
      <span>🚢 Open Waters AIS <strong>${cl.ais_vessels_total ?? 0}</strong> vessels</span>
      <span>⚡ MISO Grid <strong>${fmt(Math.round(cl.miso_load_mw || 0))} MW</strong> (Gas ${cl.miso_gas_pct ?? "—"}% · ${cl.miso_stress || "NORMAL"})</span>
    `;
  }

  renderGulfCoastMap(data);

  const grid = document.getElementById("fleet-cards-grid");
  if (!grid) return;
  grid.innerHTML = (data.sites || []).map((s) => {
    const sevCls = s.status === "CRITICAL" ? "sev-critical" : (s.status === "HIGH" || s.status === "ELEVATED" ? "sev-high" : "sev-ok");
    const cardCls = `fleet-card${s.active_in_hud ? " is-active" : ""}${s.status === "CRITICAL" ? " is-critical" : ""}`;
    const zLabels = s.zone_labels || {};
    const zonesHtml = Object.entries(s.zone_balances || {}).slice(0, 4).map(([zk, z]) => {
      const pct = Number(z.fill_pct || 0);
      const warn = pct >= 85 || pct <= 18;
      const lbl = zLabels[zk] || z.label || zk;
      return `
        <div class="fc-zrow">
          <span class="ellipsis" title="${z.label || lbl}">${lbl}</span>
          <div class="fc-zbar"><div class="fc-zbar-fill${warn ? " warn" : ""}" style="width:${Math.min(100, Math.max(2, pct))}%"></div></div>
          <span style="text-align:right">${pct.toFixed(0)}%</span>
        </div>
      `;
    }).join("");

    const hor = s.min_horizon || {};
    const horTxt = hor.hours != null ? `${hor.hours}h → ${hor.bound}` : "Steady";
    const alertHtml = s.top_alert
      ? `<div class="fc-alert-box"><strong>${s.top_alert.id || s.top_alert.mitre_ics}:</strong> ${s.top_alert.title}</div>`
      : `<div class="fc-ok-box">NOMINAL · 0 IDS alerts · Mass closure ${s.mass_closure_err_pct}%</div>`;

    return `
      <div class="${cardCls}">
        <div class="fc-head">
          <div style="min-width:0">
            <div class="fc-title ellipsis">${s.short_name}</div>
            <div class="fc-sub ellipsis">${s.facility_type} · ${s.location}${s.active_in_hud ? " · <strong>ACTIVE</strong>" : ""}</div>
          </div>
          <span class="sev-pill ${sevCls}">${s.status}</span>
        </div>
        <div class="fc-kpis">
          <div class="fc-kpi"><div class="k">${s.primary_kpi_label}</div><div class="v ellipsis">${s.primary_kpi_value}</div></div>
          <div class="fc-kpi"><div class="k">${s.secondary_kpi_label}</div><div class="v ellipsis">${s.secondary_kpi_value}</div></div>
          <div class="fc-kpi"><div class="k">Min Tank Horizon</div><div class="v">${horTxt}</div></div>
          <div class="fc-kpi"><div class="k">Wind / Ambient</div><div class="v">${s.wind_mph} mph · ${s.ambient_temp_c}°C</div></div>
        </div>
        <div class="fc-zones">${zonesHtml}</div>
        ${alertHtml}
        <div class="fc-meta-row">
          <span>${s.unit_count} units (${s.offline_units.length} off) · ${s.tank_count} tanks</span>
          <span>${s.skid_count} skids / ${s.skid_total_assets} assets</span>
        </div>
        <div class="fc-actions">
          <button class="btn-accent btn-xs" data-enter-site="${s.site_id}">Enter 3D Twin →</button>
          <button class="btn-subtle btn-xs" data-ask-site="${s.site_id}">💬 Ask AI</button>
        </div>
      </div>
    `;
  }).join("");

  grid.querySelectorAll("[data-enter-site]").forEach((btn) => {
    btn.addEventListener("click", () => enterSiteFromFleet(btn.dataset.enterSite));
  });
  grid.querySelectorAll("[data-ask-site]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = btn.dataset.askSite;
      const sObj = (data.sites || []).find((x) => x.site_id === sid);
      closeFleetModal();
      openChatAndSend(`Give me a concise status & risk assessment for ${sObj?.short_name || sid} (site_id='${sid}') using live tools, formatted in Markdown.`);
    });
  });
}

async function enterSiteFromFleet(siteId) {
  closeFleetModal();
  const siteSel = document.getElementById("site-selector");
  if (siteSel) siteSel.value = siteId;
  await switchSite(siteId, true);
}

/* ==================== 7-CHAPTER GUIDED EXECUTIVE DEMO TOUR ==================== */

function setRightTab(tabName) {
  const btn = document.querySelector(`#right-tabs button[data-tab="${tabName}"]`);
  if (btn) btn.click();
}

const TOUR_STEPS = [
  {
    title: "Gulf Coast 7-Facility Digital Twin Corridor & Live AIS",
    narration:
      "Built 100% from non-NDA public data (1,345 real OSM tanks, conformal EPSG:3857 satellite imagery, EIA capacities) + live NOAA hydrology, MISO grid, and Open Waters AIS ship traffic. All 7 TX–LA facilities — Refining, LNG Export, Ethane Cracking, Verbund Chemicals, and Midstream Crude — solve simultaneously with 0.0% SI mass closure.",
    tech: "7 Facilities · 129 Units · 1,345 OSM Tanks · 8 Native C FMUs · Live AIS / NOAA / MISO · 8 MCP Servers",
    overFleet: true,
    run: async () => {
      await postJson("/api/fleet/reset", {}, "tour_reset");
      await openFleetModal();
    },
  },
  {
    title: "Motiva Port Arthur — Typed 3D Refinery & Tier-2 P&ID",
    narration:
      "Every one of Motiva's 182 OSM tanks, distillation columns, cooling towers, elevated pipe racks, and animated flare stacks aligns to its real satellite pad. Drilling into VPS-5 reveals 14 live DEXPI assets driven by compiled C VPS5HeaterCDU.fmu, ht heat-exchangers, and ISA-75.01 control valves.",
    tech: "Motiva Port Arthur (656.4k BPCD) · Typed 3D Geometry · pandapipes · thermo PRMIX · VPS5HeaterCDU.fmu",
    overFleet: false,
    run: async () => {
      closeFleetModal();
      const sel = document.getElementById("site-selector");
      if (sel) sel.value = "motiva_port_arthur";
      await switchSite("motiva_port_arthur", false);
      setRightTab("overview");
      openSkidModal("VPS-5", "H-101");
    },
  },
  {
    title: "Purdue L1 SIS vs. L2 BPCS & Tank FDI Spoof Detection",
    narration:
      "Now we launch a Stuxnet-style False-Data Injection attack freezing Modbus HR40009 & OPC-UA tank radar gauges while real crude inventory climbs unobserved. Our Physics-Residual IDS catches the lie immediately (MITRE T0856), backed by authentic Honeywell/Triconex Purdue L1 SIS keyswitch interlocks and one-click JSON/CEF SOC export.",
    tech: "Live Modbus :5025 + OPC-UA :4840 Spoof · Purdue L1 SIS / L3.5 DMZ · Physics-Residual IDS · CEF Export",
    overFleet: false,
    run: async () => {
      closeFleetModal();
      document.getElementById("skid-modal").style.display = "none";
      if (state.profile?.site_id !== "motiva_port_arthur") {
        const sel = document.getElementById("site-selector");
        if (sel) sel.value = "motiva_port_arthur";
        await switchSite("motiva_port_arthur", false);
      }
      setRightTab("cyber");
      const res = await postJson("/api/cyber/scenario", { scenario_id: "tank_fdi_spoof", reset_first: true }, "tour_fdi");
      renderTelemetry(res);
      document.getElementById("camera-modal").style.display = "none";
      layoutFloatingModals();
    },
  },
  {
    title: "Sabine Pass LNG — C3MR FMU, Cryogenic Rollover & FLIR",
    narration:
      "Switching cleanly into Cheniere Sabine Pass LNG (30 MTPA, compiled C C3MRLiquefaction.fmu, CoolProp -160°C Methane EOS, 5× 80m LNG tanks + live AIS Sabine Pass berth tracking). Triggering a stratified rollover lifts PSV-601, drives a dense cryogenic CH₄ cloud in NVIDIA Warp 1.20, and auto-cues the live FLIR flare camera.",
    tech: "Sabine Pass LNG · C3MRLiquefaction.fmu · CoolProp Methane EOS · NVIDIA Warp 1.20 · Live FLIR",
    overFleet: false,
    run: async () => {
      closeFleetModal();
      await postJson("/api/cyber/contain", { reset_sim: true }, "tour_clean").catch(() => {});
      const sel = document.getElementById("site-selector");
      if (sel) sel.value = "sabine_pass_lng";
      await switchSite("sabine_pass_lng", false);
      setRightTab("cyber");
      const res = await postJson("/api/cyber/scenario", { scenario_id: "lng_tank_rollover_bog", reset_first: true }, "tour_lng");
      renderTelemetry(res);
      openCameraModal("CAM-LNG-FLARE-IR");
    },
  },
  {
    title: "BASF & Shell Geismar — Toxic Cl₂ Plume & CSTR/SHOP FMUs",
    narration:
      "Inside North America's largest BASF Verbund complex on the Mississippi River (160 OSM tanks, Siemens PCS 7 / HIMA SIS, EOReactorCSTR.fmu, neighboring Shell Geismar's 251 OSM tanks & SHOPOligomerReactor.fmu). Tripping the PHOSGENE-1 caustic scrubber launches a ground-hugging yellow-green Cl₂/COCl₂ plume (ERPG-2: 3 ppm).",
    tech: "BASF Geismar · EOReactorCSTR.fmu · NOAA Baton Rouge River Gauge · Warp Cl₂ Dense-Gas (ERPG-2: 3 ppm)",
    overFleet: false,
    run: async () => {
      closeFleetModal();
      document.getElementById("camera-modal").style.display = "none";
      await postJson("/api/cyber/contain", { reset_sim: true }, "tour_clean").catch(() => {});
      const sel = document.getElementById("site-selector");
      if (sel) sel.value = "basf_geismar";
      await switchSite("basf_geismar", false);
      setRightTab("cyber");
      const res = await postJson("/api/cyber/scenario", { scenario_id: "basf_cl2_scrubber_leak", reset_first: true }, "tour_basf");
      renderTelemetry(res);
      document.getElementById("camera-modal").style.display = "none";
      layoutFloatingModals();
    },
  },
  {
    title: "ExxonMobil Baton Rouge — 583 OSM Tanks & 3 Native C FMUs",
    narration:
      "Jumping upriver to the 523.5k BPCD ExxonMobil Baton Rouge mega-refinery (583 real OSM tanks, live Mississippi River AIS dock traffic, and three compiled C FMUs: VPS5HeaterCDU, FCCURiserRegen, and DelayedCokerDrum). Triggering a PCLA-3 regenerator afterburn spikes cyclone temperature past 760°C and auto-cues the FCCU FLIR feed.",
    tech: "Exxon Baton Rouge (523.5k BPCD) · 583 OSM Tanks · FCCURiserRegen.fmu · DelayedCokerDrum.fmu · FLIR",
    overFleet: false,
    run: async () => {
      closeFleetModal();
      await postJson("/api/cyber/contain", { reset_sim: true }, "tour_clean").catch(() => {});
      const sel = document.getElementById("site-selector");
      if (sel) sel.value = "exxon_baton_rouge";
      await switchSite("exxon_baton_rouge", false);
      setRightTab("cyber");
      const res = await postJson("/api/cyber/scenario", { scenario_id: "xom_fccu_afterburn_attack", reset_first: true }, "tour_xom");
      renderTelemetry(res);
      openCameraModal("CAM-XOM-FCCU-IR");
    },
  },
  {
    title: "Coordinated 7-Facility ICS Campaign & Plant Operations AI",
    narration:
      "Finale: a synchronized TX–LA OT cyber campaign hits all 7 facilities simultaneously — Motiva, Sabine Pass, Lake Charles (EthaneCracker + LDPE FMUs), ExxonMobil Baton Rouge, BASF Geismar, Shell Geismar, and St. James Crude Hub (Joukowsky surge). Click any pin to jump mid-incident, or brief Plant Operations AI!",
    tech: "7-Site Coordinated ICS Drill · Live Gemini Plant Operations AI · 17 Live Tools · 8 MCP Endpoints",
    overFleet: true,
    aiPrompt:
      "CRITICAL: Coordinated OT cyber campaign just hit all 7 Gulf Coast facilities! Call `compare_sites`, rank all 7 sites by immediate life-safety & physical risk in a concise executive Markdown table, and recommend prioritized SOC containment order.",
    run: async () => {
      document.getElementById("camera-modal").style.display = "none";
      await openFleetModal();
      await triggerFleetScenario("fleet_coordinated_cyber");
    },
  },
];

function renderTourCard(loading = false) {
  const card = document.getElementById("tour-card");
  if (!card) return;
  const step = TOUR_STEPS[tourIndex];
  card.style.display = "block";
  card.classList.toggle("over-fleet", !!step.overFleet);
  document.getElementById("fleet-modal")?.classList.toggle("tour-open", true);
  document.getElementById("camera-modal")?.classList.toggle("tour-open", true);
  document.getElementById("tour-step-badge").textContent = `CHAPTER ${tourIndex + 1} / ${TOUR_STEPS.length}`;
  document.getElementById("tour-title").textContent = loading ? `${step.title} (Loading…)` : step.title;
  document.getElementById("tour-narration").textContent = step.narration;
  document.getElementById("tour-tech-pill").textContent = step.tech;

  const prog = document.getElementById("tour-progress");
  if (prog) {
    prog.innerHTML = TOUR_STEPS.map(
      (s, i) => `<div class="tour-seg${i < tourIndex ? " done" : ""}${i === tourIndex ? " active" : ""}" data-tidx="${i}" title="${i + 1}. ${s.title}"></div>`
    ).join("");
    prog.querySelectorAll(".tour-seg").forEach((el) => {
      el.addEventListener("click", () => goTourStep(Number(el.dataset.tidx)));
    });
  }

  const prevBtn = document.getElementById("btn-tour-prev");
  const nextBtn = document.getElementById("btn-tour-next");
  const autoBtn = document.getElementById("btn-tour-auto");
  const aiBtn = document.getElementById("btn-tour-ai");
  if (prevBtn) prevBtn.disabled = tourIndex === 0 || loading;
  if (nextBtn) {
    nextBtn.disabled = loading;
    nextBtn.textContent = tourIndex === TOUR_STEPS.length - 1 ? "Finish ✓" : "Next ▶";
  }
  if (autoBtn) {
    autoBtn.textContent = tourAutoTimer ? "⏸ Auto" : "▶ Auto";
    autoBtn.classList.toggle("active", !!tourAutoTimer);
  }
  if (aiBtn) aiBtn.style.display = step.aiPrompt ? "inline-block" : "none";
}

function stopTourAutoPlay() {
  if (tourAutoTimer) {
    clearInterval(tourAutoTimer);
    tourAutoTimer = null;
  }
  if (tourActive) renderTourCard(tourBusy);
}

function toggleTourAutoPlay() {
  if (tourAutoTimer) {
    stopTourAutoPlay();
    return;
  }
  tourAutoTimer = setInterval(() => {
    if (!tourActive || tourBusy) return;
    if (tourIndex >= TOUR_STEPS.length - 1) {
      stopTourAutoPlay();
      return;
    }
    goTourStep(tourIndex + 1);
  }, 11000);
  renderTourCard(tourBusy);
}

async function goTourStep(idx) {
  if (tourBusy) return;
  if (idx >= TOUR_STEPS.length) {
    await exitGuidedTour(true);
    return;
  }
  if (idx < 0) return;
  tourIndex = idx;
  tourBusy = true;
  renderTourCard(true);
  try {
    await TOUR_STEPS[tourIndex].run();
  } catch (err) {
    console.error("Tour chapter error:", err);
  } finally {
    tourBusy = false;
    if (tourActive) renderTourCard(false);
  }
}

async function startGuidedTour(startIdx = 0) {
  tourActive = true;
  document.getElementById("btn-toggle-tour")?.classList.add("active");
  await goTourStep(startIdx);
}

async function exitGuidedTour(restoreNominal = false) {
  stopTourAutoPlay();
  tourActive = false;
  document.getElementById("btn-toggle-tour")?.classList.remove("active");
  const card = document.getElementById("tour-card");
  if (card) card.style.display = "none";
  document.getElementById("fleet-modal")?.classList.remove("tour-open");
  document.getElementById("camera-modal")?.classList.remove("tour-open");
  if (restoreNominal) {
    closeFleetModal();
    document.getElementById("skid-modal").style.display = "none";
    document.getElementById("camera-modal").style.display = "none";
    try {
      await postJson("/api/fleet/reset", {}, "tour_exit_reset");
      const sel = document.getElementById("site-selector");
      if (sel) sel.value = "motiva_port_arthur";
      await switchSite("motiva_port_arthur", false);
      setRightTab("overview");
    } catch {}
  }
}

let isSwitchingSite = false;

async function switchSite(siteId, preserveState = false) {
  const siteSel = document.getElementById("site-selector");
  isSwitchingSite = true;
  if (siteSel) siteSel.disabled = true;
  try {
    // Close open site-specific modals before swapping
    document.getElementById("skid-modal").style.display = "none";
    document.getElementById("camera-modal").style.display = "none";
    state.activeFeedId = null;
    const res = await postJson("/api/sites/select", { site_id: siteId, preserve_state: !!preserveState }, "site_switch");
    state.profile = res.profile;
    if (siteSel && res.profile?.site_id) siteSel.value = res.profile.site_id;
    applySiteUISchema(res.profile);
    buildSceneFromProfile(res.profile);
    renderTelemetry(res.state);
    rebuildUnitCallouts();
    layoutFloatingModals();
  } catch (err) {
    if (err?.name !== "AbortError") console.error("Site switch failed:", err);
  } finally {
    isSwitchingSite = false;
    if (siteSel) siteSel.disabled = false;
  }
}

async function boot() {
  init3D();
  wireUI();

  const [health, sitesInfo, profile, live] = await Promise.all([
    fetch("/api/health").then((r) => r.json()),
    fetch("/api/sites").then((r) => r.json()),
    fetch("/api/plant/profile").then((r) => r.json()),
    fetch("/api/sim/state").then((r) => r.json()),
  ]);

  const siteSel = document.getElementById("site-selector");
  if (siteSel && Array.isArray(sitesInfo?.sites)) {
    siteSel.innerHTML = sitesInfo.sites
      .map((s) => `<option value="${s.site_id}"${s.active ? " selected" : ""}>${s.short_name}</option>`)
      .join("");
    siteSel.addEventListener("change", () => switchSite(siteSel.value, false));
    const fb = document.getElementById("btn-toggle-fleet");
    if (fb) fb.textContent = `🌐 Fleet (${sitesInfo.sites.length})`;
  }

  state.showLabels = true;
  state.profile = profile;
  applySiteUISchema(profile);
  buildSceneFromProfile(profile);
  renderTelemetry(live);
  rebuildUnitCallouts();
  const bootEl = document.getElementById("boot-overlay");
  if (bootEl) {
    bootEl.classList.add("fade-out");
    setTimeout(() => { bootEl.style.display = "none"; }, 260);
  }

  // Collapsible Clock & View Popovers (decluttered topbar)
  const clockPop = document.getElementById("clock-popover");
  const viewPop = document.getElementById("view-popover");
  const btnClockPop = document.getElementById("btn-clock-pop");
  const btnViewPop = document.getElementById("btn-view-pop");
  const closePopovers = () => {
    if (clockPop) clockPop.style.display = "none";
    if (viewPop) viewPop.style.display = "none";
    btnClockPop?.classList.remove("active");
    btnViewPop?.classList.remove("active");
  };
  const openPopoverAt = (pop, btn) => {
    if (!pop || !btn) return;
    const wasOpen = pop.style.display !== "none";
    closePopovers();
    if (!wasOpen) {
      const r = btn.getBoundingClientRect();
      pop.style.right = `${Math.max(10, window.innerWidth - r.right)}px`;
      pop.style.display = "flex";
      btn.classList.add("active");
    }
  };
  btnClockPop?.addEventListener("click", (e) => { e.stopPropagation(); openPopoverAt(clockPop, btnClockPop); });
  btnViewPop?.addEventListener("click", (e) => { e.stopPropagation(); openPopoverAt(viewPop, btnViewPop); });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".top-popover") && !e.target.closest("#btn-clock-pop") && !e.target.closest("#btn-view-pop")) {
      closePopovers();
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePopovers(); });

  // Sync ON/OFF badges inside View menu
  const syncViewStates = () => {
    const map = [
      ["btn-toggle-labels", state.showLabels !== false],
      ["btn-toggle-cams", state.showCams !== false],
      ["btn-toggle-plume", state.showPlume !== false],
      ["btn-toggle-sat", state.showSat !== false],
      ["btn-focus-3d", document.body.classList.contains("left-collapsed") && document.body.classList.contains("right-collapsed")],
    ];
    for (const [id, on] of map) {
      const b = document.getElementById(id);
      if (!b) continue;
      b.classList.toggle("active", !!on);
      const stEl = b.querySelector(".pop-state");
      if (stEl) stEl.textContent = on ? "ON" : "OFF";
    }
  };
  document.getElementById("btn-toggle-labels")?.addEventListener("click", () => {
    state.showLabels = !(state.showLabels !== false);
    syncViewStates();
  });
  ["btn-toggle-cams", "btn-toggle-plume", "btn-toggle-sat"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", () => setTimeout(syncViewStates, 10));
  });
  ["btn-alarm-cue", "btn-export-usd"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", closePopovers);
  });

  // Live External Signals coupling toggle & manual refresh
  document.getElementById("btn-toggle-live-signals")?.addEventListener("click", async (e) => {
    e.stopPropagation();
    const currentlyOn = state.live?.sim_settings?.live_signals_enabled !== false;
    try {
      const st = await postJson("/api/sim/settings", { live_signals_enabled: !currentlyOn }, "sim_settings");
      renderTelemetry(st);
    } catch (err) { console.error(err); }
  });
  document.getElementById("btn-refresh-live")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-refresh-live");
    if (btn) btn.textContent = "…";
    try {
      await fetch(`/api/live-signals?refresh=true`);
      const st = await fetch("/api/sim/state").then((r) => r.json());
      renderTelemetry(st);
    } catch (err) { console.error(err); }
    finally { if (btn) btn.textContent = "↻"; }
  });

  // Desktop Sidebar Collapse Tabs + Focus 3D Mode
  const btnColL = document.getElementById("btn-collapse-left");
  const btnColR = document.getElementById("btn-collapse-right");
  const syncCollapseArrows = () => {
    if (btnColL) btnColL.textContent = document.body.classList.contains("left-collapsed") ? "›" : "‹";
    if (btnColR) btnColR.textContent = document.body.classList.contains("right-collapsed") ? "‹" : "›";
    syncViewStates();
  };
  btnColL?.addEventListener("click", () => { document.body.classList.toggle("left-collapsed"); syncCollapseArrows(); });
  btnColR?.addEventListener("click", () => { document.body.classList.toggle("right-collapsed"); syncCollapseArrows(); });
  document.getElementById("btn-focus-3d")?.addEventListener("click", () => {
    const allHidden = document.body.classList.contains("left-collapsed") && document.body.classList.contains("right-collapsed");
    document.body.classList.toggle("left-collapsed", !allHidden);
    document.body.classList.toggle("right-collapsed", !allHidden);
    syncCollapseArrows();
    closePopovers();
  });
  syncCollapseArrows();

  // Mobile / tablet slide-over panel drawer toggles (< 1100px)
  const leftPanel = document.querySelector(".panel-left");
  const rightPanel = document.querySelector(".panel-right");
  const backdrop = document.getElementById("drawer-backdrop");
  const btnMobCtrl = document.getElementById("btn-mob-controls");
  const btnMobTel = document.getElementById("btn-mob-telemetry");
  const closeDrawers = () => {
    leftPanel?.classList.remove("drawer-open");
    rightPanel?.classList.remove("drawer-open");
    btnMobCtrl?.classList.remove("active");
    btnMobTel?.classList.remove("active");
    if (backdrop) backdrop.style.display = "none";
  };
  const toggleDrawer = (which) => {
    const isLeft = which === "left";
    const target = isLeft ? leftPanel : rightPanel;
    const wasOpen = target?.classList.contains("drawer-open");
    closeDrawers();
    if (!wasOpen && target) {
      target.classList.add("drawer-open");
      (isLeft ? btnMobCtrl : btnMobTel)?.classList.add("active");
      if (backdrop) backdrop.style.display = "block";
    }
  };
  btnMobCtrl?.addEventListener("click", () => toggleDrawer("left"));
  btnMobTel?.addEventListener("click", () => toggleDrawer("right"));
  backdrop?.addEventListener("click", closeDrawers);
  document.getElementById("btn-mob-fleet")?.addEventListener("click", () => { closeDrawers(); openFleetModal(); });
  document.getElementById("btn-mob-tour")?.addEventListener("click", () => { closeDrawers(); if (tourActive) exitGuidedTour(true); else startGuidedTour(0); });

  const wDev = health.solvers?.warp_spatial?.device || "cpu";
  const wVer = health.solvers?.warp_spatial?.warp_version || "1.20";
  const sb = document.getElementById("solver-badges");
  sb.textContent = `5 Solvers · Warp (${wDev})`;
  sb.title = `pandapipes · thermo PRMIX · CoolProp IAPWS-95 · FMPy Native FMU · NVIDIA Warp ${wVer} (${wDev}) · OPC-UA/Modbus`;

  if (new URLSearchParams(location.search).get("tour") === "1") {
    setTimeout(() => startGuidedTour(0), 600);
  }

  // Resilient WebSocket lifecycle with background-tab pause & 5-min idle auto-sleep
  // (prevents forgotten browser tabs from keeping Cloud Run GPU awake!)
  const IDLE_SLEEP_MS = 5 * 60 * 1000;
  let activeWs = null;
  let wsReconnectTimer = null;
  let wsRetryCount = 0;
  let lastUserActivityTs = Date.now();
  const sleepOverlay = document.getElementById("idle-sleep-overlay");
  const sleepSub = document.getElementById("idle-sleep-sub");

  const disconnectTelemetryWS = () => {
    if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
    if (activeWs) {
      const old = activeWs;
      activeWs = null;
      old.onclose = null;
      old.onerror = null;
      try { old.close(); } catch {}
    }
  };

  const enterIdleSleep = (reason = "Telemetry WebSocket paused after 5 min of inactivity so Cloud Run scales to zero ($0/hr).") => {
    isIdleSlept = true;
    disconnectTelemetryWS();
    if (sleepSub) sleepSub.textContent = reason;
    if (sleepOverlay) sleepOverlay.style.display = "flex";
  };

  const connectTelemetryWS = () => {
    if (document.hidden || isIdleSlept || activeWs) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/telemetry`);
    activeWs = ws;
    ws.onopen = () => { wsRetryCount = 0; };
    ws.onmessage = (ev) => {
      try {
        if (isSwitchingSite || document.hidden || isIdleSlept) return;
        const msg = JSON.parse(ev.data);
        if (state.profile && msg.site_id && msg.site_id !== state.profile.site_id) {
          isSwitchingSite = true;
          fetch("/api/plant/profile")
            .then((r) => r.json())
            .then((prof) => {
              state.profile = prof;
              if (siteSel) siteSel.value = prof.site_id;
              applySiteUISchema(prof);
              buildSceneFromProfile(prof);
              renderTelemetry(msg);
            })
            .finally(() => { isSwitchingSite = false; });
        } else {
          renderTelemetry(msg);
        }
      } catch {}
    };
    ws.onclose = () => {
      if (activeWs === ws) activeWs = null;
      if (document.hidden || isIdleSlept) return;
      wsRetryCount += 1;
      if (wsRetryCount > 4) {
        enterIdleSleep("Connection closed by server (scale-to-zero or deploy). Click Resume to reconnect.");
        return;
      }
      const delayMs = Math.min(30000, 2000 * Math.pow(2, wsRetryCount - 1));
      wsReconnectTimer = setTimeout(connectTelemetryWS, delayMs);
    };
    ws.onerror = () => { try { ws.close(); } catch {} };
  };

  const resumeFromIdle = async () => {
    isIdleSlept = false;
    wsRetryCount = 0;
    lastUserActivityTs = Date.now();
    if (sleepOverlay) sleepOverlay.style.display = "none";
    connectTelemetryWS();
    try {
      const st = await fetch("/api/sim/state").then((r) => r.json());
      renderTelemetry(st);
    } catch {}
  };

  const noteActivity = () => { lastUserActivityTs = Date.now(); };
  ["pointerdown", "keydown", "wheel", "touchstart", "input", "change"].forEach((evt) => {
    window.addEventListener(evt, noteActivity, { passive: true });
  });
  document.getElementById("btn-resume-session")?.addEventListener("click", resumeFromIdle);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      disconnectTelemetryWS();
    } else if (!isIdleSlept) {
      lastUserActivityTs = Date.now();
      connectTelemetryWS();
    }
  });
  window.addEventListener("pagehide", disconnectTelemetryWS);
  setInterval(() => {
    if (isIdleSlept || document.hidden || tourAutoTimer) return;
    if (Date.now() - lastUserActivityTs >= IDLE_SLEEP_MS) {
      enterIdleSleep();
    }
  }, 15000);

  connectTelemetryWS();
}

boot();
