import * as THREE from "three";
import { GLTFLoader } from "./node_modules/three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "./node_modules/three/examples/jsm/controls/OrbitControls.js";
import { skirtEditor } from "./skirt_editor.js";

const play = document.querySelector("#play");
const clip = document.querySelector("#clip");
const timeline = document.querySelector("#time");
const clock = document.querySelector("#clock");
const status = document.querySelector("#status");
const params = new URLSearchParams(location.search);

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
    const dress = view.model.scene.getObjectByName("dress");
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
  function sample(value) {
    time = Math.max(0, Math.min(duration, value));
    timeline.value = String(time);
    clock.value = time.toFixed(3) + " s";
    for (const view of views) {
      if (view.action) {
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
  }
  if (names.length) {
    if (names.includes("walking")) clip.value = "walking";
    if (names.includes(saved.clip)) clip.value = saved.clip;
    clip.addEventListener("change", selectClip);
    timeline.addEventListener("input", () => sample(Number(timeline.value)));
    play.addEventListener("click", () => {
      playing = !playing;
      play.textContent = playing ? "Pause" : "Play";
    });
    play.disabled = clip.disabled = timeline.disabled = false;
    selectClip();
    if (saved.clip === clip.value && Number.isFinite(saved.time)) sample(saved.time);
  }
  const updateEditor = names.length
    ? skirtEditor(views[1], () => ({ clip: clip.value, time, playing }))
    : null;
  status.textContent = names.length ? "Drag either view to orbit. Scroll to zoom." : "No shared animation clips.";
  status.dataset.ready = "true";
  window.previewState = () => ({
    clip: clip.value, time,
    camera: views[0].camera.position.toArray(),
    target: views[0].controls.target.toArray(),
  });
  function render(now) {
    if (playing && previous !== undefined && duration > 0) {
      sample((time + Math.min((now - previous) / 1000, 0.1)) % duration);
    }
    previous = now;
    updateEditor?.();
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
