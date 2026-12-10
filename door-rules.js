// 与 door_schema.py 一致：门洞起边的距离使用房间固定坐标，不随视角变化。
const EPS = 0.0001;
const WALLS = ["back", "front", "left", "right"];

export function validateDoors(room) {
  const doors = room.doors ?? [];
  if (!Array.isArray(doors)) throw new Error("房门信息必须是列表或 null。");
  if (!doors.length) return doors;
  if (room.shape !== "矩形") throw new Error("当前门的位置规则仅支持矩形房间。");
  const fields = ["id", "wall", "offset_m", "width_m", "height_m"];
  const ids = new Set(), intervals = Object.fromEntries(WALLS.map(wall => [wall, []]));
  for (const door of doors) {
    if (!door || fields.some(field => !Object.hasOwn(door, field)) ||
        Object.keys(door).some(field => !fields.includes(field))) {
      throw new Error("房门字段不符合约定。");
    }
    if (typeof door.id !== "string" || !door.id.trim() || ids.has(door.id)) {
      throw new Error("房门 ID 必须非空且唯一。");
    }
    ids.add(door.id);
    if (!WALLS.includes(door.wall) ||
        ![door.offset_m, door.width_m, door.height_m].every(Number.isFinite) ||
        door.offset_m < 0 || door.width_m <= 0 || door.height_m <= 0) {
      throw new Error("房门的位置或尺寸格式有误。");
    }
    const horizontal = ["back", "front"].includes(door.wall);
    const length = horizontal ? room.width_m : room.depth_m;
    const inwardLength = horizontal ? room.depth_m : room.width_m;
    if (door.offset_m + door.width_m > length + EPS) throw new Error(`房门 ${door.id} 的洞口超出墙面。`);
    if (door.height_m > room.height_m + EPS) throw new Error(`房门 ${door.id} 的高度超出层高。`);
    if (door.width_m > inwardLength + EPS) throw new Error(`房门 ${door.id} 的开门预留区超出房间。`);
    intervals[door.wall].push([door.offset_m, door.offset_m + door.width_m]);
  }
  for (const spans of Object.values(intervals)) {
    spans.sort((a, b) => a[0] - b[0]);
    for (let i = 1; i < spans.length; i++) {
      if (spans[i][0] < spans[i - 1][1] - EPS) throw new Error("同一面墙上的门洞不能重叠。");
    }
  }
  return doors;
}

export function getDoorClearances(room) {
  return validateDoors(room).map(door => {
    const size = door.width_m;
    const horizontal = ["back", "front"].includes(door.wall);
    const x = horizontal ? -room.width_m / 2 + door.offset_m + size / 2
      : door.wall === "left" ? -room.width_m / 2 + size / 2 : room.width_m / 2 - size / 2;
    const z = horizontal ? (door.wall === "back" ? -room.depth_m / 2 + size / 2 : room.depth_m / 2 - size / 2)
      : -room.depth_m / 2 + door.offset_m + size / 2;
    return { door_id: door.id, x_m: x, z_m: z, width_m: size, depth_m: size, rotation_deg: 0 };
  });
}
