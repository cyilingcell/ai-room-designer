import * as THREE from "three";
import { TYPES, LEGACY_TYPES, modelParts, validateRepresentation } from "./furniture-definitions.js";

// 同一份家具记录，按 type 选择床、衣柜或书桌的简单模型。
export function createFurnitureModel(item, sofaTemplate = null) {
  const w = item.width_m, d = item.depth_m, h = item.height_m;
  if (![w, d, h, item.x_m, item.z_m, item.rotation_deg].every(Number.isFinite) ||
      Math.min(w, d, h) <= 0) {
    throw new Error("家具尺寸或位置格式有误。");
  }
  if (!Object.hasOwn(TYPES, item.type)) throw new Error("当前不支持这种家具类型。");
  validateRepresentation(item);
  const group = new THREE.Group();
  group.userData.furnitureId = item.id;

  function part(width, height, depth, x, y, z, color) {
    const mesh = new THREE.Mesh(
      new THREE.BoxGeometry(width, height, depth),
      new THREE.MeshStandardMaterial({ color, roughness: 0.9 }),
    );
    mesh.position.set(x, y, z);
    group.add(mesh);
  }

  if (item.type === "sofa" && sofaTemplate) {
    const upholstery = sofaTemplate.clone(true);
    upholstery.scale.set(w, h, d);
    group.add(upholstery);
  } else if (!LEGACY_TYPES.includes(item.type)) {
    const colors = { wood:0xb89472, fabric:0x809888, metal:0x54675d, trim:0xe4d6bf, neutral:0xc8c6be };
    for (const shape of modelParts(item)) {
      const [sw, sh, sd] = shape.size, [x, y, z] = shape.center;
      part(w * sw, h * sh, d * sd, w * x, h * y, d * z, colors[shape.material]);
    }
  } else if (item.type === "bed") {
    part(w, h * 0.28, d, 0, h * 0.14, 0, 0xb89472);
    part(w * 0.96, h * 0.20, d * 0.92, 0, h * 0.38, d * 0.02, 0xf5f3ed);
    part(w, h, d * 0.04, 0, h / 2, -d / 2 + d * 0.02, 0xb89472);
    part(w * 0.92, h * 0.03, d * 0.50, 0, h * 0.495, d * 0.20, 0x628572);
    part(w * 0.40, h * 0.08, d * 0.18, -w * 0.24, h * 0.52, -d * 0.29, 0xffffff);
    part(w * 0.40, h * 0.08, d * 0.18, w * 0.24, h * 0.52, -d * 0.29, 0xffffff);
  } else if (item.type === "wardrobe") {
    // 柜体、双门和把手全部包含在外部宽深高之内，柜门朝向局部 +Z。
    part(w * 0.04, h, d, -w * 0.48, h / 2, 0, 0xb89472);
    part(w * 0.04, h, d, w * 0.48, h / 2, 0, 0xb89472);
    part(w, h * 0.04, d, 0, h * 0.02, 0, 0xb89472);
    part(w, h * 0.04, d, 0, h * 0.98, 0, 0xb89472);
    part(w * 0.92, h * 0.92, d * 0.04, 0, h / 2, -d * 0.48, 0xb89472);
    part(w * 0.44, h * 0.92, d * 0.04, -w * 0.23, h / 2, d * 0.46, 0xe4d6bf);
    part(w * 0.44, h * 0.92, d * 0.04, w * 0.23, h / 2, d * 0.46, 0xe4d6bf);
    part(w * 0.015, h * 0.12, d * 0.04, -w * 0.04, h / 2, d * 0.48, 0x6a6f67);
    part(w * 0.015, h * 0.12, d * 0.04, w * 0.04, h / 2, d * 0.48, 0x6a6f67);
  } else if (item.type === "nightstand") {
    part(w, h * .82, d, 0, h * .59, 0, 0xb89472);
    for (const y of [h * .43,h * .75]) {
      part(w * .9, h * .27, d * .04, 0, y, d * .48, 0xe4d6bf);
      part(w * .25, h * .025, d * .035, 0, y, d * .4825, 0x54675d);
    }
    for (const x of [-w*.4,w*.4]) for (const z of [-d*.4,d*.4]) part(w*.08,h*.18,d*.08,x,h*.09,z,0x54675d);
  } else if (item.type === "chair") {
    part(w, h * .07, d * .95, 0, h * .51, d * .025, 0x809888);
    part(w * .92, h * .47, d * .08, 0, h * .765, -d * .46, 0x809888);
    for (const x of [-w*.4,w*.4]) for (const z of [-d*.4,d*.4]) part(w*.07,h*.475,d*.07,x,h*.2375,z,0x54675d);
  } else {
    const top = Math.min(0.05, h * 0.1), leg = Math.min(0.05, w * 0.1, d * 0.1);
    part(w, top, d, 0, h - top / 2, 0, 0xd4b38c);
    for (const x of [-w / 2 + leg / 2, w / 2 - leg / 2]) {
      for (const z of [-d / 2 + leg / 2, d / 2 - leg / 2]) {
        part(leg, h - top, leg, x, (h - top) / 2, z, 0x54675d);
      }
    }
  }

  group.position.set(item.x_m, 0, item.z_m);
  group.rotation.y = THREE.MathUtils.degToRad(item.rotation_deg % 360);
  group.updateWorldMatrix(true, true);
  return group;
}
