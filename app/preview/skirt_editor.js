import * as THREE from "three";

export function skirtEditor(view, playback) {
  const form = document.querySelector("#skirt-edit");
  const pick = document.querySelector("#pick-skirt");
  const info = document.querySelector("#edit-status");
  const settings = id => document.getElementById(id);
  const node = view.model.scene.getObjectByName("dress");
  const meshes = [];
  node?.traverse(object => { if (object.isSkinnedMesh) meshes.push(object); });
  if (meshes.length !== 1) return null;
  const mesh = meshes[0];
  mesh.geometry = mesh.geometry.clone();
  const positions = mesh.geometry.attributes.position;
  const original = new Float32Array(positions.array);
  const neighbors = Array.from({ length: positions.count }, () => new Set());
  const indices = mesh.geometry.index?.array ??
    Array.from({ length: positions.count }, (_, index) => index);
  for (let i = 0; i < indices.length; i += 3) {
    const triangle = [indices[i], indices[i + 1], indices[i + 2]];
    for (let j = 0; j < 3; j++) {
      const a = triangle[j];
      const b = triangle[(j + 1) % 3];
      neighbors[a].add(b);
      neighbors[b].add(a);
    }
  }
  const welds = new Map();
  for (let i = 0; i < positions.count; i++) {
    const key = [positions.getX(i), positions.getY(i), positions.getZ(i)]
      .map(value => Math.round(value * 1e6)).join(",");
    const first = welds.get(key);
    if (first === undefined) welds.set(key, i);
    else {
      neighbors[i].add(first);
      neighbors[first].add(i);
    }
  }
  const deltas = new Float32Array(original.length);
  const selected = new Float32Array(positions.count);
  const bounds = new THREE.Box3().setFromBufferAttribute(positions);
  const center = bounds.getCenter(new THREE.Vector3());
  const size = bounds.getSize(new THREE.Vector3());
  const ray = new THREE.Raycaster();
  const cursor = new THREE.Vector2();
  const point = new THREE.Vector3();
  const marker = new THREE.Points(new THREE.BufferGeometry(),
    new THREE.PointsMaterial({ color: 0x83dcff, size: 4, sizeAttenuation: false, depthTest: false }));
  marker.frustumCulled = false;
  marker.renderOrder = 10;
  view.scene.add(marker);
  let anchor = null;
  let markerCount = 0;
  let previousFactor = -1;
  const falloff = () => THREE.MathUtils.clamp(Number(settings("repair-falloff").value), 0.02, 2);

  function refresh() {
    const outward = Number(settings("move-out").value) * size.x / 100;
    const down = Number(settings("move-down").value) * size.y / 100;
    const pinHem = settings("pin-hem").checked;
    let count = 0;
    for (let i = 0; i < positions.count; i++) {
      const p = i * 3;
      const dx = original[p] - center.x;
      const dz = original[p + 2] - center.z;
      const length = Math.hypot(dx, dz) || 1;
      const height = (original[p + 1] - bounds.min.y) / size.y;
      const waist = THREE.MathUtils.smoothstep(height, 0.72, 0.93);
      const hem = pinHem ? THREE.MathUtils.smoothstep(height, 0.08, 0.22) : 1;
      const weight = selected[i] * (1 - waist) * hem;
      if (weight > 0) count++;
      deltas[p] = dx / length * outward * weight;
      deltas[p + 1] = -down * weight;
      deltas[p + 2] = dz / length * outward * weight;
    }
    marker.geometry.dispose();
    marker.geometry = new THREE.BufferGeometry().setAttribute("position",
      new THREE.BufferAttribute(new Float32Array(count * 3), 3));
    markerCount = count;
    info.textContent = anchor ? count + " editable vertices · " + anchor.clip + " " +
      anchor.time.toFixed(3) + " s" : "Pause, then click the skirt in the candidate view.";
    previousFactor = -1;
  }

  function update() {
    const state = playback();
    const factor = anchor && state.clip === anchor.clip
      ? Math.max(0, 1 - Math.abs(state.time - anchor.time) / falloff())
      : 0;
    if (factor !== previousFactor) {
      for (let i = 0; i < original.length; i++) positions.array[i] = original[i] + deltas[i] * factor;
      positions.needsUpdate = true;
      previousFactor = factor;
    }
    marker.visible = pick.checked && markerCount > 0 && !state.playing && factor > 0;
    if (!marker.visible) return;
    view.scene.updateMatrixWorld(true);
    const attribute = marker.geometry.attributes.position;
    let index = 0;
    for (let i = 0; i < positions.count; i++) {
      if (!selected[i]) continue;
      const h = (original[i * 3 + 1] - bounds.min.y) / size.y;
      if (h >= 0.93 || (settings("pin-hem").checked && h <= 0.08)) continue;
      mesh.getVertexPosition(i, point).applyMatrix4(mesh.matrixWorld);
      attribute.setXYZ(index++, point.x, point.y, point.z);
    }
    marker.geometry.setDrawRange(0, index);
    attribute.needsUpdate = true;
  }

  pick.addEventListener("change", () => { view.controls.enabled = !pick.checked; });
  view.renderer.domElement.addEventListener("pointerdown", event => {
    if (!pick.checked || event.button !== 0) return;
    const state = playback();
    if (state.playing) {
      info.textContent = "Pause playback before picking a repair area.";
      return;
    }
    const rect = view.renderer.domElement.getBoundingClientRect();
    cursor.set((event.clientX - rect.left) / rect.width * 2 - 1,
      -(event.clientY - rect.top) / rect.height * 2 + 1);
    ray.setFromCamera(cursor, view.camera);
    view.scene.updateMatrixWorld(true);
    mesh.computeBoundingSphere();
    const hit = ray.intersectObject(mesh, false)[0];
    if (!hit) return;
    anchor = { clip: state.clip, time: state.time };
    const radius = THREE.MathUtils.clamp(Number(settings("brush-size").value), 8, 60) / 100 * size.y *
      mesh.matrixWorld.getMaxScaleOnAxis();
    selected.fill(0);
    const frontier = [hit.face.a, hit.face.b, hit.face.c];
    const visited = new Set(frontier);
    for (let next = 0; next < frontier.length; next++) {
      const i = frontier[next];
      mesh.getVertexPosition(i, point).applyMatrix4(mesh.matrixWorld);
      const distance = point.distanceTo(hit.point);
      if (distance >= radius) continue;
      selected[i] = 1 - THREE.MathUtils.smoothstep(distance, 0, radius);
      for (const neighbor of neighbors[i]) {
        if (!visited.has(neighbor)) frontier.push(neighbor);
        visited.add(neighbor);
      }
    }
    refresh();
  });
  form.addEventListener("input", event => {
    if (event.target.id !== "pick-skirt") refresh();
  });
  settings("clear-skirt").addEventListener("click", () => {
    anchor = null;
    selected.fill(0);
    refresh();
  });
  window.exportSkirtEdit = () => anchor && deltas.some(delta => delta !== 0)
    ? { ...anchor, falloff: falloff(), deltas: Array.from(deltas) }
    : null;
  form.hidden = false;
  return update;
}
