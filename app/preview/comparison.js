import * as THREE from "three";
import { GLTFLoader } from "./node_modules/three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "./node_modules/three/examples/jsm/controls/OrbitControls.js";
import { garmentEditor } from "./skirt_editor.js";

const play = document.querySelector("#play");
const clip = document.querySelector("#clip");
const timeline = document.querySelector("#time");
const clock = document.querySelector("#clock");
const status = document.querySelector("#status");
const params = new URLSearchParams(location.search);
const skirtName = params.get("skirt") || "";

function viewport(id, model, center, span) {
  const container = document.getElementById(id);
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setClearColor(0x242d39);
  container.append(renderer.domElement);
  const scene = new THREE.Scene();
  scene.add(model.scene, new THREE.HemisphereLight(0xffffff, 0x788391, 2));
  const key = new THREE.DirectionalLight(0xffffff, 2);
  key.position.copy(center).add(new THREE.Vector3(2, 4, 3).multiplyScalar(span));
  scene.add(key);
  const camera = new THREE.PerspectiveCamera(35, 1, span * 0.01, span * 100);
  camera.position.copy(center).add(new THREE.Vector3(1, 0.25, 1.7).multiplyScalar(span));
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.copy(center);
  controls.update();
  new ResizeObserver(() => {
    const { clientWidth: width, clientHeight: height } = container;
    if (!width || !height) return;
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height);
  }).observe(container);
  return { model, scene, renderer, camera, controls, mixer: new THREE.AnimationMixer(model.scene) };
}

async function start() {
  const ids = ["original", "candidate"];
  const loader = new GLTFLoader();
  const models = await Promise.all(ids.map(id => loader.loadAsync(params.get(id))));
  const box = new THREE.Box3().setFromObject(models[0].scene, true);
  const center = box.getCenter(new THREE.Vector3());
  const span = Math.max(box.getSize(new THREE.Vector3()).length(), 0.1);
  const views = models.map((model, index) => viewport(ids[index], model, center, span));
  const isolateSkirt = document.querySelector("#isolate-skirt");
  const meshes = views.map(view => {
    const dress = view.model.scene.getObjectByName(skirtName);
    const skirtMeshes = new Set();
    const otherMeshes = [];
    dress?.traverse(object => { if (object.isMesh) skirtMeshes.add(object); });
    view.model.scene.traverse(object => {
      if (object.isMesh && !skirtMeshes.has(object)) otherMeshes.push([object, object.visible]);
    });
    return { skirtMeshes, otherMeshes };
  });
  isolateSkirt.disabled = !meshes.every(view => view.skirtMeshes.size);
  isolateSkirt.addEventListener("change", () => {
    for (const view of meshes) {
      for (const [object, visible] of view.otherMeshes) object.visible = visible && !isolateSkirt.checked;
    }
  });
  const candidate = models[1];
  const highlightLabel = document.querySelector("#mesh-highlight");
  const highlightMaterial = new THREE.MeshBasicMaterial({
    color: 0x32dbff, opacity: 0.65, transparent: true,
    depthTest: false, depthWrite: false, side: THREE.FrontSide,
  });
  let highlighted = [];
  window.highlightCandidateMesh = selection => {
    const selectedNames = Array.isArray(selection) ? selection : selection ? [selection] : [];
    for (const { object, material, order } of highlighted) {
      object.material = material;
      object.renderOrder = order;
    }
    highlighted = [];
    highlightLabel.hidden = selectedNames.length === 0;
    if (!selectedNames.length) return;
    if (isolateSkirt.checked) isolateSkirt.click();
    const sourceNodes = candidate.parser.json.nodes;
    candidate.scene.traverse(object => {
      if (!object.isMesh) return;
      let ancestor = object;
      while (ancestor && candidate.parser.associations.get(ancestor)?.nodes === undefined) {
        ancestor = ancestor.parent;
      }
      const nodeIndex = candidate.parser.associations.get(ancestor)?.nodes;
      if (!selectedNames.includes(sourceNodes[nodeIndex]?.name)) return;
      highlighted.push({ object, material: object.material, order: object.renderOrder });
      object.material = highlightMaterial;
      object.renderOrder = 100;
    });
    const label = selectedNames.join(" + ");
    highlightLabel.textContent = highlighted.length ? label : `${label} · mesh unavailable`;
  };
  window.highlightCandidateMesh(params.get("highlight") || "");
  const saved = JSON.parse(params.get("state") || "{}");
  if (saved.camera && saved.target) {
    for (const view of views) {
      view.camera.position.fromArray(saved.camera);
      view.controls.target.fromArray(saved.target);
      view.controls.update();
    }
  }
  views.forEach((from, i) => {
    const to = views[1 - i];
    from.controls.addEventListener("change", () => {
      to.camera.position.copy(from.camera.position);
      to.camera.quaternion.copy(from.camera.quaternion);
      to.controls.target.copy(from.controls.target);
    });
  });

  const names = [...new Set(models[0].animations.map(action => action.name))]
    .filter(name => models[1].animations.some(action => action.name === name));
  names.forEach(name => clip.add(new Option(name, name)));
  let duration = 0;
  let time = 0;
  let playing = false;
  let previous;
  let repairMode = params.get("mode") || "skirt";
  let outerName = params.get("outer") || "";
  let reports = window.collisionReports || {};
  const collisionNav = document.querySelector("#collision-nav");
  const collisionTrack = document.querySelector("#collision-track");
  const collisionDetail = document.querySelector("#collision-detail");
  const editContact = document.querySelector("#edit-contact");
  const contactPatch = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({
    color: 0xff7236, transparent: true, opacity: 0.75, side: THREE.DoubleSide,
    depthTest: false, depthWrite: false,
  }));
  contactPatch.renderOrder = 9;
  contactPatch.visible = false;
  views[1].scene.add(contactPatch);
  let editor;
  function hideContact() {
    contactPatch.visible = false;
    editContact.hidden = true;
  }
  window.clearContact = hideContact;
  function showContact(faces) {
    contactPatch.geometry.dispose();
    contactPatch.geometry = new THREE.BufferGeometry().setAttribute("position",
      new THREE.Float32BufferAttribute(faces.flat(2), 3));
    contactPatch.visible = faces.length > 0;
    editContact.hidden = !contactPatch.visible || !editor;
  }
  editContact.addEventListener("click", () => {
    const positions = contactPatch.geometry.attributes.position;
    const point = new THREE.Vector3().fromBufferAttribute(positions, 0)
      .add(new THREE.Vector3().fromBufferAttribute(positions, 1))
      .add(new THREE.Vector3().fromBufferAttribute(positions, 2)).divideScalar(3);
    editor.selectContact(point);
  });
  views[1].renderer.domElement.addEventListener("pointerdown", event => {
    if (editContact.hidden || event.button !== 0) return;
    const rect = views[1].renderer.domElement.getBoundingClientRect();
    const cursor = new THREE.Vector2((event.clientX - rect.left) / rect.width * 2 - 1,
      1 - (event.clientY - rect.top) / rect.height * 2);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(cursor, views[1].camera);
    const hit = ray.intersectObject(contactPatch, false)[0];
    if (!hit) return;
    event.stopImmediatePropagation();
    editor.selectContact(hit.point);
  }, true);
  function showCollisions() {
    hideContact();
    const report = reports[repairMode]?.[clip.value];
    collisionTrack.replaceChildren();
    collisionNav.hidden = !report;
    if (!report || duration <= 0) return;
    const intervals = report.intervals;
    collisionTrack.dataset.stacked = String(intervals.some(interval => interval.lane !== undefined));
    collisionTrack.hidden = !intervals.length;
    collisionDetail.textContent = intervals.length
      ? collisionTrack.dataset.stacked === "true"
        ? "Upper track: inner contact · Lower track: cover contact · Select an interval to jump to its peak."
        : `${intervals.length} collision interval(s) · Select an orange marker to jump to its peak.`
      : "No intersections detected at the sampled poses.";
    for (const interval of intervals) {
      const marker = document.createElement("button");
      marker.className = "collision-marker";
      marker.style.setProperty("--lane", interval.lane ?? 0);
      marker.dataset.lane = interval.lane ?? 0;
      marker.style.left = `${Math.min(100, interval.start / duration * 100)}%`;
      marker.style.width = `${Math.max(0, (interval.end - interval.start) / duration * 100)}%`;
      marker.title = `${interval.start.toFixed(3)}–${interval.end.toFixed(3)} s · ${interval.label || interval.meshes.join(" + ")}`;
      marker.setAttribute("aria-label", marker.title);
      marker.setAttribute("aria-pressed", "false");
      marker.addEventListener("click", () => {
        playing = false;
        play.textContent = "Play";
        sample(interval.time);
        window.highlightCandidateMesh([]);
        if (isolateSkirt.checked) isolateSkirt.click();
        showContact(interval.faces || []);
        for (const button of collisionTrack.children) button.setAttribute("aria-pressed", "false");
        marker.setAttribute("aria-pressed", "true");
        const counts = interval.pairs
          ? Object.entries(interval.pairs).map(([pair, count]) => `${pair} ${count}`).join(" · ")
          : `${interval.meshes.join(" + ")} · ${interval.count}`;
        collisionDetail.textContent = `${time.toFixed(3)} s · Intersecting triangle pairs · ${counts}`;
      });
      collisionTrack.append(marker);
    }
  }
  window.setCollisionReports = value => {
    reports = value;
    showCollisions();
  };
  function sample(value) {
    time = Math.max(0, Math.min(duration, value));
    timeline.value = String(time);
    clock.value = time.toFixed(3) + " s";
    for (const view of views) {
      if (view.action) {
        view.action.paused = false;
        view.action.time = time;
        view.mixer.update(0);
      }
    }
  }
  function selectClip() {
    for (const view of views) {
      view.mixer.stopAllAction();
      const selected = view.model.animations.find(action => action.name === clip.value);
      view.action = view.mixer.clipAction(selected).setLoop(THREE.LoopOnce, 1).play();
      view.action.clampWhenFinished = true;
    }
    duration = Math.min(...views.map(view => view.action.getClip().duration));
    timeline.max = String(duration);
    sample(0);
    showCollisions();
  }
  if (names.length) {
    if (names.includes(saved.clip)) clip.value = saved.clip;
    clip.addEventListener("change", selectClip);
    timeline.addEventListener("input", () => {
      hideContact();
      sample(Number(timeline.value));
    });
    play.addEventListener("click", () => {
      playing = !playing;
      if (playing) hideContact();
      play.textContent = playing ? "Pause" : "Play";
    });
    play.disabled = clip.disabled = timeline.disabled = false;
    selectClip();
    if (saved.clip === clip.value && Number.isFinite(saved.time)) sample(saved.time);
  }
  let editorKey;
  window.exportGarmentEdit = () => editor?.exportEdit();
  window.setRepairMode = (mode, outer = outerName) => {
    repairMode = mode;
    outerName = outer;
    const skirtMode = mode === "skirt";
    const target = skirtMode ? skirtName : outerName;
    const key = JSON.stringify([mode, target]);
    if (key !== editorKey) {
      editor?.dispose();
      editor = names.length && target
        ? garmentEditor(views[1], () => ({ clip: clip.value, time, playing }), target, skirtMode)
        : null;
      editorKey = key;
    }
    const form = document.querySelector("#skirt-edit");
    form.hidden = !editor;
    document.querySelector("#pick-label").textContent = skirtMode ? "Pick skirt area" : "Pick garment area";
    document.querySelector("#pin-hem").closest("label").hidden = !skirtMode;
    isolateSkirt.closest("label").hidden = !skirtMode;
    if (!skirtMode) {
      if (isolateSkirt.checked) isolateSkirt.click();
    }
    showCollisions();
  };
  window.setRepairMode(...(window.repairSelection || [repairMode, outerName]));
  status.textContent = names.length ? "Drag either view to orbit. Scroll to zoom." : "No shared animation clips.";
  status.dataset.ready = "true";
  window.previewState = () => ({
    clip: clip.value, clips: names, time, skirt: skirtName,
    camera: views[0].camera.position.toArray(),
    target: views[0].controls.target.toArray(),
  });
  function render(now) {
    if (playing && previous !== undefined && duration > 0) {
      sample((time + Math.min((now - previous) / 1000, 0.1)) % duration);
    }
    previous = now;
    editor?.update();
    for (const view of views) view.renderer.render(view.scene, view.camera);
    requestAnimationFrame(render);
  }
  requestAnimationFrame(render);
}

start().catch(error => {
  status.textContent = "Preview unavailable: " + error.message;
  status.dataset.ready = "error";
  console.error(error);
});
