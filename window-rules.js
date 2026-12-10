import { validateDoors } from "./door-rules.js";

// 本原型的演示摆放规则，与 Python 中的 WINDOW_CLEARANCE_M 一致。
export const WINDOW_CLEARANCE_M = 0.2;
const EPS = 0.0001;

export function validateWindows(room) {
  const doors = validateDoors(room);
  const windows = room.windows ?? [];
  if (!Array.isArray(windows)) throw new Error("窗户信息必须是列表或 null。");
  if (!windows.length) return windows;
  if (room.shape !== "矩形") throw new Error("当前窗的位置规则仅支持矩形房间。");
  const fields = ["id", "wall", "offset_m", "width_m", "height_m", "sill_height_m"];
  const walls = ["back", "front", "left", "right"];
  const ids = new Set(doors.map(door => door.id));
  const openings = Object.fromEntries(walls.map(wall => [wall, []]));
  for (const door of doors) openings[door.wall].push([door.offset_m, door.offset_m + door.width_m, 0, door.height_m]);
  for (const window of windows) {
    if (!window || fields.some(field => !Object.hasOwn(window, field)) ||
        Object.keys(window).some(field => !fields.includes(field))) {
      throw new Error("窗户字段不符合约定。");
    }
    if (typeof window.id !== "string" || !window.id.trim() || ids.has(window.id)) {
      throw new Error("门窗 ID 必须非空且互不重复。");
    }
    ids.add(window.id);
    if (!walls.includes(window.wall) ||
        ![window.offset_m, window.width_m, window.height_m, window.sill_height_m].every(Number.isFinite) ||
        window.offset_m < 0 || window.width_m <= 0 || window.height_m <= 0 || window.sill_height_m < 0) {
      throw new Error("窗户的位置或尺寸格式有误。");
    }
    const length = ["back", "front"].includes(window.wall) ? room.width_m : room.depth_m;
    if (window.offset_m + window.width_m > length + EPS) throw new Error(`窗户 ${window.id} 的洞口超出墙面。`);
    const top = window.sill_height_m + window.height_m;
    if (top > room.height_m + EPS) throw new Error(`窗户 ${window.id} 的窗顶超出层高。`);
    const rectangle = [window.offset_m, window.offset_m + window.width_m, window.sill_height_m, top];
    for (const other of openings[window.wall]) {
      if (Math.min(rectangle[1], other[1]) - Math.max(rectangle[0], other[0]) > EPS &&
          Math.min(rectangle[3], other[3]) - Math.max(rectangle[2], other[2]) > EPS) {
        throw new Error("同一面墙上的门窗洞口不能重叠。");
      }
    }
    openings[window.wall].push(rectangle);
  }
  return windows;
}

export function getWindowClearances(room) {
  return validateWindows(room).map(window => {
    const horizontal = ["back", "front"].includes(window.wall);
    const inward = Math.min(WINDOW_CLEARANCE_M, horizontal ? room.depth_m : room.width_m);
    const x = horizontal ? -room.width_m / 2 + window.offset_m + window.width_m / 2
      : window.wall === "left" ? -room.width_m / 2 + inward / 2 : room.width_m / 2 - inward / 2;
    const z = horizontal ? (window.wall === "back" ? -room.depth_m / 2 + inward / 2 : room.depth_m / 2 - inward / 2)
      : -room.depth_m / 2 + window.offset_m + window.width_m / 2;
    return { window_id: window.id, sill_height_m: window.sill_height_m, x_m: x, z_m: z,
      width_m: horizontal ? window.width_m : inward, depth_m: horizontal ? inward : window.width_m, rotation_deg: 0 };
  });
}
