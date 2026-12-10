import * as THREE from "three";
import { getDoorClearances, validateDoors } from "./door-rules.js";
import { getWindowClearances, validateWindows } from "./window-rules.js";

// 按门窗边界划分墙面，只在洞口之外生成墙块。
export function createRoomShell(scene, room) {
  const w = room.width_m, d = room.depth_m, h = room.height_m, t = 0.08;
  if (room.shape !== "矩形" || ![w, d, h].every(value => Number.isFinite(value) && value > 0)) {
    throw new Error("请先确认矩形房间的宽度、进深和层高。");
  }
  const doors = validateDoors(room);
  const windows = validateWindows(room);
  const materials = {
    back: new THREE.MeshStandardMaterial({ color: 0xf5f5f0, roughness: 0.9 }),
    front: new THREE.MeshStandardMaterial({ color: 0xf5f5f0, roughness: 0.9 }),
    left: new THREE.MeshStandardMaterial({ color: 0xe0e8e1, roughness: 0.9 }),
    right: new THREE.MeshStandardMaterial({ color: 0xe0e8e1, roughness: 0.9 }),
    frame: new THREE.MeshStandardMaterial({ color: 0xb89472, roughness: 0.9 }),
    windowFrame: new THREE.MeshStandardMaterial({ color: 0xe9ece8, roughness: 0.8 }),
    glass: new THREE.MeshStandardMaterial({ color: 0x8ac5e3, roughness: 0.2,
      opacity: 0.3, transparent: true, depthWrite: false, side: THREE.DoubleSide }),
  };
  const floor = new THREE.Mesh(new THREE.BoxGeometry(w, 0.06, d),
    new THREE.MeshStandardMaterial({ color: 0xc9d9cb, roughness: 0.9 }));
  floor.position.y = -0.03;
  scene.add(floor);

  const walls = {};
  for (const wall of ["back", "front", "left", "right"]) {
    const group = new THREE.Group();
    group.name = wall + "-wall";
    walls[wall] = group;
    scene.add(group);
    const horizontal = ["back", "front"].includes(wall);
    const length = horizontal ? w : d;
    const extension = horizontal ? t : 0;
    function segment(start, end, bottom, top, material = materials[wall]) {
      if (end - start <= 1e-9 || top - bottom <= 1e-9) return;
      const isFrame = material === materials.frame || material === materials.windowFrame;
      const thickness = isFrame ? t + 0.004 : material === materials.glass ? 0.008 : t;
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(
        horizontal ? end - start : thickness,
        top - bottom,
        horizontal ? thickness : end - start,
      ), material);
      const along = -length / 2 + (start + end) / 2;
      mesh.position.set(
        horizontal ? along : (wall === "left" ? -w / 2 - t / 2 : w / 2 + t / 2),
        (bottom + top) / 2,
        horizontal ? (wall === "back" ? -d / 2 - t / 2 : d / 2 + t / 2) : along,
      );
      group.add(mesh);
      return mesh;
    }
    const openings = [
      ...doors.filter(door => door.wall === wall).map(door => ({ id: door.id, kind: "door",
        start: door.offset_m, end: door.offset_m + door.width_m, bottom: 0, top: door.height_m })),
      ...windows.filter(window => window.wall === wall).map(window => ({ id: window.id, kind: "window",
        start: window.offset_m, end: window.offset_m + window.width_m,
        bottom: window.sill_height_m, top: window.sill_height_m + window.height_m })),
    ];
    const alongCuts = [...new Set([-extension, length + extension,
      ...openings.flatMap(opening => [opening.start, opening.end])])].sort((a, b) => a - b);
    const verticalCuts = [...new Set([0, h,
      ...openings.flatMap(opening => [Math.max(0, Math.min(h, opening.bottom)), Math.max(0, Math.min(h, opening.top))])])].sort((a, b) => a - b);
    for (let i = 1; i < alongCuts.length; i++) {
      for (let j = 1; j < verticalCuts.length; j++) {
        const middle = (alongCuts[i - 1] + alongCuts[i]) / 2;
        const level = (verticalCuts[j - 1] + verticalCuts[j]) / 2;
        const isOpening = openings.some(opening => middle > opening.start && middle < opening.end &&
          level > opening.bottom && level < opening.top);
        if (!isOpening) segment(alongCuts[i - 1], alongCuts[i], verticalCuts[j - 1], verticalCuts[j]);
      }
    }
    for (const opening of openings) {
      const { start, end, bottom, top } = opening;
      const material = opening.kind === "door" ? materials.frame : materials.windowFrame;
      segment(start - 0.03, start, bottom, top, material);
      segment(end, end + 0.03, bottom, top, material);
      segment(start - 0.03, end + 0.03, top, Math.min(h, top + 0.03), material);
      if (opening.kind === "window") {
        segment(start - 0.03, end + 0.03, Math.max(0, bottom - 0.03), bottom, material);
        const pane = segment(start, end, bottom, top, materials.glass);
        if (pane) pane.userData.windowGlass = opening.id;
        const middle = (start + end) / 2, level = (bottom + top) / 2;
        segment(middle - 0.015, middle + 0.015, bottom, top, material);
        segment(start, end, level - 0.015, level + 0.015, material);
      }
    }
  }

  function paintZones(zones, name, color, borderColor) {
    const group = new THREE.Group();
    group.name = name;
    for (const zone of zones) {
      const surface = new THREE.Mesh(new THREE.PlaneGeometry(zone.width_m, zone.depth_m),
        new THREE.MeshBasicMaterial({ color, opacity: 0.25, transparent: true,
          depthWrite: false, side: THREE.DoubleSide }));
      surface.rotation.x = -Math.PI / 2;
      surface.position.set(zone.x_m, 0.006, zone.z_m);
      surface.renderOrder = 1;
      group.add(surface);
      const x = zone.x_m, z = zone.z_m, hw = zone.width_m / 2, hd = zone.depth_m / 2;
      const outline = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(x - hw, 0.01, z - hd), new THREE.Vector3(x + hw, 0.01, z - hd),
        new THREE.Vector3(x + hw, 0.01, z + hd), new THREE.Vector3(x - hw, 0.01, z + hd),
      ]), new THREE.LineBasicMaterial({ color: borderColor }));
      outline.renderOrder = 2;
      group.add(outline);
    }
    scene.add(group);
    return group;
  }
  const doorZones = paintZones(getDoorClearances(room), "door-clearances", 0xe5ab44, 0xb7791f);
  const windowZones = paintZones(getWindowClearances(room), "window-clearances", 0x72b8d9, 0x397a9b);
  return { ...walls, floor, doorZones, windowZones };
}
