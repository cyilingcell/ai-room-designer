// 与 Python 使用相同的外部宽深、朝向和容差，检查摆放后的占地。
import { getDoorClearances } from "./door-rules.js";
import { getWindowClearances } from "./window-rules.js";
import { TYPES, validateRepresentation } from "./furniture-definitions.js";

const EPS = 0.0001;

export function validateRoomMeasurements(values) {
  const dimensions = [["width_m", 50], ["depth_m", 50], ["height_m", 10]];
  const fields = ["width_m", "depth_m", "height_m", "shape"];
  if (!values || Object.keys(values).length !== fields.length ||
      !fields.every(field => Object.hasOwn(values, field)) ||
      ![null, "矩形", "不规则"].includes(values.shape) ||
      dimensions.some(([field, max]) => values[field] !== null &&
        (!Number.isFinite(values[field]) || values[field] <= 0 || values[field] > max))) {
    throw new Error("尺寸提取结果的字段、单位或数值范围有误，请重新提取。");
  }
  return { ...values };
}

// 对象字段的书写顺序不影响快照；家具和门窗列表顺序仍需一致。
export function proposalSnapshot(room, furniture) {
  function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
    }
    return value;
  }
  return JSON.stringify(canonical({ room, furniture }));
}

export function validateLayoutProposal(room, current, proposal) {
  const candidate = proposal?.candidate;
  if (proposal?.kind !== "proposal" || !candidate ||
      typeof candidate.candidate_id !== "string" || !candidate.candidate_id.trim() ||
      typeof candidate.label !== "string" || !candidate.label.trim() || candidate.label.length > 150 ||
      !Number.isInteger(proposal.candidate_count) || proposal.candidate_count < 1 || proposal.candidate_count > 3 ||
      typeof proposal.reason !== "string" || !proposal.reason.trim() || proposal.reason.length > 1200 ||
      !Array.isArray(proposal.unmet_requests) || proposal.unmet_requests.length > 10 ||
      !proposal.unmet_requests.every(value => typeof value === "string" && value.length <= 1200)) {
    throw new Error("后端没有返回完整的布局提案，请重新生成。");
  }
  if (proposalSnapshot(room, current) !== proposalSnapshot(proposal.base_room, proposal.base_furniture)) {
    throw new Error("当前房间或家具已变化，请重新生成布局建议。");
  }
  validateFurnitureLayout(room, current);
  validateFurnitureLayout(room, candidate.furniture);
  const byId = new Map(current.map(item => [item.id, item]));
  const unchanged = ["id", "name", "type", "width_m", "depth_m", "height_m"];
  if (candidate.furniture.length !== current.length || candidate.furniture.some(item => {
    const original = byId.get(item.id);
    const metadata = value => ({ category:value.category ?? null, model_spec:value.model_spec ?? null,
      estimated_dimensions:value.estimated_dimensions || [] });
    return !original || unchanged.some(field => item[field] !== original[field]) ||
      proposalSnapshot(null, [metadata(item)]) !== proposalSnapshot(null, [metadata(original)]);
  })) throw new Error("布局提案不能增删家具或改变家具尺寸，请重新生成。");
  return candidate.furniture.map(item => ({ ...item }));
}

export function footprintsOverlap(first, second) {
  function axes(item) {
    const angle = (((item.rotation_deg % 360) + 360) % 360) * Math.PI / 180;
    const c = Math.cos(angle), s = Math.sin(angle);
    return [[c, -s], [s, c]];
  }
  const firstAxes = axes(first), secondAxes = axes(second);
  const delta = [second.x_m - first.x_m, second.z_m - first.z_m];
  function radius(item, itemAxes, axis) {
    return Math.abs(itemAxes[0][0] * axis[0] + itemAxes[0][1] * axis[1]) * item.width_m / 2 +
      Math.abs(itemAxes[1][0] * axis[0] + itemAxes[1][1] * axis[1]) * item.depth_m / 2;
  }
  for (const axis of [...firstAxes, ...secondAxes]) {
    const distance = Math.abs(delta[0] * axis[0] + delta[1] * axis[1]);
    if (distance >= radius(first, firstAxes, axis) + radius(second, secondAxes, axis) - EPS) {
      return false;
    }
  }
  return true;
}

export function validateFurnitureLayout(room, furniture) {
  if (room.shape !== "矩形" ||
      ![room.width_m, room.depth_m, room.height_m].every(value => Number.isFinite(value) && value > 0)) {
    throw new Error("请先确认矩形房间的宽度、进深和层高。");
  }
  if (!Array.isArray(furniture)) throw new Error("家具清单必须是数组。");
  const ids = new Set();
  const fields = ["id", "name", "type", "width_m", "depth_m", "height_m", "x_m", "z_m", "rotation_deg"];
  const allowedFields = [...fields, "estimated_dimensions", "category", "model_spec"];
  const dimensionFields = ["width_m", "depth_m", "height_m"];
  for (const item of furniture) {
    if (!item || fields.some(field => !Object.hasOwn(item, field)) ||
        Object.keys(item).some(field => !allowedFields.includes(field))) {
      throw new Error("家具字段不符合约定。");
    }
    // 与后端一致：旧家具可省略标记，新家具只允许标记三条尺寸轴，且不能重复。
    if (Object.hasOwn(item, "estimated_dimensions") &&
        (!Array.isArray(item.estimated_dimensions) ||
         item.estimated_dimensions.length > dimensionFields.length ||
         item.estimated_dimensions.some(field => !dimensionFields.includes(field)) ||
         new Set(item.estimated_dimensions).size !== item.estimated_dimensions.length)) {
      throw new Error("暂定尺寸标记只能包含不重复的宽度、进深和高度字段。");
    }
    if (typeof item.id !== "string" || !item.id.trim() || ids.has(item.id)) {
      throw new Error("家具 ID 必须非空且唯一。");
    }
    ids.add(item.id);
    if (typeof item.name !== "string" || !item.name.length || !Object.hasOwn(TYPES, item.type)) {
      throw new Error("家具名称或类型无效。");
    }
    validateRepresentation(item);
    if (![item.width_m, item.depth_m, item.height_m, item.x_m, item.z_m, item.rotation_deg].every(Number.isFinite) ||
        Math.min(item.width_m, item.depth_m, item.height_m) <= 0) {
      throw new Error("家具尺寸或位置格式有误。");
    }
    const angle = (((item.rotation_deg % 360) + 360) % 360) * Math.PI / 180;
    const c = Math.abs(Math.cos(angle)), s = Math.abs(Math.sin(angle));
    const halfX = (c * item.width_m + s * item.depth_m) / 2;
    const halfZ = (s * item.width_m + c * item.depth_m) / 2;
    if (item.x_m - halfX < -room.width_m / 2 - EPS ||
        item.x_m + halfX > room.width_m / 2 + EPS ||
        item.z_m - halfZ < -room.depth_m / 2 - EPS ||
        item.z_m + halfZ > room.depth_m / 2 + EPS ||
        item.height_m > room.height_m + EPS) {
      throw new Error(`${item.name}超出房间边界，请调整尺寸或位置。`);
    }
  }
  for (let i = 0; i < furniture.length; i++) {
    for (let j = i + 1; j < furniture.length; j++) {
      if (footprintsOverlap(furniture[i], furniture[j])) {
        throw new Error(`${furniture[i].name}与${furniture[j].name}重叠，请调整位置。`);
      }
    }
  }
  for (const zone of getDoorClearances(room)) {
    for (const item of furniture) {
      if (footprintsOverlap(item, zone)) {
        throw new Error(`${item.name}进入房门 ${zone.door_id} 的开门预留区，请调整位置。`);
      }
    }
  }
  for (const zone of getWindowClearances(room)) {
    for (const item of furniture) {
      if (item.height_m > zone.sill_height_m + EPS && footprintsOverlap(item, zone)) {
        throw new Error(`${item.name}高过窗台并进入窗户 ${zone.window_id} 的窗前预留区，请调整位置。`);
      }
    }
  }
}
