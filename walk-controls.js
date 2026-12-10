import { Euler } from "three";
import { canStand, findWalkStart, moveWithCollisions } from "./walk-rules.js";

export function enableWalkControls({ camera, controls, view, room, furniture, walls }) {
  const button = document.getElementById("walk-toggle");
  const message = document.getElementById("walk-message");
  if (!button || !message) throw new Error("请先添加室内漫游的按钮和提示区。");
  const keys = new Set(), angles = new Euler(0, 0, 0, "YXZ");
  const movementKeys = ["KeyW", "KeyA", "KeyS", "KeyD", "ArrowUp", "ArrowLeft", "ArrowDown", "ArrowRight"];
  let walking = false, snapshot = null, drag = null, lastTime = null;
  let yaw = 0, pitch = 0;
  const eyeHeight = 1.6, speed = 1.1;
  view.tabIndex = 0;

  function setMessage(text) { if (message.textContent !== text) message.textContent = text; }
  function updateWalls() {
    if (walking) for (const wall of Object.values(walls)) wall.visible = true;
    else {
      walls.back.visible = camera.position.z >= 0; walls.front.visible = !walls.back.visible;
      walls.left.visible = camera.position.x >= 0; walls.right.visible = !walls.left.visible;
    }
  }
  function stopDrag() {
    const previous = drag; drag = null;
    if (previous && view.hasPointerCapture?.(previous.id)) view.releasePointerCapture(previous.id);
  }
  function stopInput() { keys.clear(); stopDrag(); }
  function focusView() { view.focus({ preventScroll: true }); }
  function applyLook() { camera.quaternion.setFromEuler(angles.set(pitch, yaw, 0, "YXZ")); }
  function walkingMessage(blocked = false) {
    setMessage("室内漫游：WASD或方向键行走，左键拖动转头，Esc返回俯视。" +
      (blocked ? "前方有墙或家具，请换个方向。" : "点击三维画面后即可操作。"));
  }
  function placeAt(point) {
    camera.position.set(point.x, eyeHeight, point.z);
    // 使初始视线朝向房间中心，中心点则朝向后墙。
    yaw = point.x === 0 && point.z === 0 ? 0 : Math.atan2(point.x, point.z);
    pitch = 0; applyLook();
  }
  function enter() {
    if (walking) return true;
    if (room.height_m <= eyeHeight + 0.1) { setMessage("层高不足以使用当前1.6米的演示视线高度。"); return false; }
    const point = findWalkStart(room, furniture);
    if (!point) { setMessage("当前布局没有找到可站立的位置，请先调整家具。"); return false; }
    // 排空旋转惯性后保存俯视状态，避免切换回来时突然跳动。
    const damping = controls.enableDamping;
    controls.enableDamping = false; controls.update(); controls.enableDamping = damping;
    snapshot = { position: camera.position.clone(), quaternion: camera.quaternion.clone(),
      target: controls.target.clone(), fov: camera.fov, zoom: camera.zoom, enabled: controls.enabled };
    controls.enabled = false; walking = true; stopInput(); lastTime = null;
    camera.fov = 65; camera.updateProjectionMatrix(); placeAt(point);
    button.textContent = "返回俯视"; button.setAttribute("aria-pressed", "true");
    view.style.cursor = "grab"; focusView();
    view.scrollIntoView?.({ block: "center", behavior: "smooth" });
    updateWalls(); walkingMessage(); return true;
  }
  function exit(reason = "已返回俯视，可继续调整家具。") {
    if (!walking) return;
    walking = false; stopInput(); lastTime = null;
    camera.position.copy(snapshot.position); camera.quaternion.copy(snapshot.quaternion);
    camera.fov = snapshot.fov; camera.zoom = snapshot.zoom; camera.updateProjectionMatrix();
    controls.target.copy(snapshot.target); controls.enabled = snapshot.enabled; controls.update();
    snapshot = null; view.style.cursor = "";
    button.textContent = "进入房间"; button.setAttribute("aria-pressed", "false");
    updateWalls(); setMessage(reason);
  }
  function resetOverview() { exit(); controls.reset(); updateWalls(); setMessage("已恢复初始俯视角度。"); }

  button.addEventListener("click", () => walking ? exit() : enter());
  view.addEventListener("pointerdown", event => {
    if (!walking || event.button !== 0) return;
    focusView(); drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    view.setPointerCapture?.(event.pointerId); view.style.cursor = "grabbing"; event.preventDefault();
  });
  view.addEventListener("pointermove", event => {
    if (!walking || !drag || event.pointerId !== drag.id) return;
    yaw -= (event.clientX - drag.x) * 0.003;
    pitch = Math.max(-Math.PI / 2 + 0.1, Math.min(Math.PI / 2 - 0.1, pitch - (event.clientY - drag.y) * 0.003));
    drag.x = event.clientX; drag.y = event.clientY; applyLook(); event.preventDefault();
  });
  for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) view.addEventListener(name, () => {
    stopDrag(); if (walking) view.style.cursor = "grab";
  });
  view.addEventListener("blur", stopInput);
  window.addEventListener("blur", stopInput);
  document.addEventListener("visibilitychange", () => { if (document.hidden) stopInput(); });
  window.addEventListener("keydown", event => {
    if (!walking || event.isComposing) return;
    if (event.code === "Escape") { event.preventDefault(); exit(); return; }
    if (event.altKey || event.ctrlKey || event.metaKey) { keys.clear(); return; }
    if (!(document.activeElement === view || view.contains(document.activeElement))) return;
    if (movementKeys.includes(event.code)) { keys.add(event.code); event.preventDefault(); }
  });
  window.addEventListener("keyup", event => { keys.delete(event.code); });

  function update(time) {
    const current = Number.isFinite(time) ? time : performance.now();
    const delta = lastTime === null ? 0 : Math.min(0.05, Math.max(0, (current - lastTime) / 1000));
    lastTime = current;
    if (!walking) { controls.update(); updateWalls(); return; }
    if (!canStand({ x: camera.position.x, z: camera.position.z }, room, furniture)) {
      const safe = findWalkStart(room, furniture);
      if (!safe) { exit("布局已变化，没有找到可站立的位置，已返回俯视。"); return; }
      stopInput(); placeAt(safe); setMessage("布局已变化，已移到可站立的位置。点击画面继续漫游。");
    }
    if (!(document.activeElement === view || view.contains(document.activeElement))) keys.clear();
    const forward = Number(keys.has("KeyW") || keys.has("ArrowUp")) - Number(keys.has("KeyS") || keys.has("ArrowDown"));
    const right = Number(keys.has("KeyD") || keys.has("ArrowRight")) - Number(keys.has("KeyA") || keys.has("ArrowLeft"));
    const length = Math.hypot(forward, right);
    if (length && delta) {
      const amount = speed * delta / length;
      const dx = (-Math.sin(yaw) * forward + Math.cos(yaw) * right) * amount;
      const dz = (-Math.cos(yaw) * forward - Math.sin(yaw) * right) * amount;
      const next = moveWithCollisions({ x: camera.position.x, z: camera.position.z }, dx, dz, room, furniture);
      camera.position.set(next.x, eyeHeight, next.z); walkingMessage(next.blocked);
    }
    updateWalls();
  }
  button.setAttribute("aria-pressed", "false");
  setMessage("点击“进入房间”；WASD行走、左键拖动转头、Esc返回俯视。");
  return { enter, exit, update, resetOverview, isWalking: () => walking };
}
