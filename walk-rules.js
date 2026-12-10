import { getDoorClearances } from "./door-rules.js";

// 演示用圆形身体，与家具的外部占地矩形做碰撞检查。
export const WALK_RADIUS = 0.2;
const EPS = 0.00001;
const STEP_M = 0.05;

export function canStand(position, room, furniture, radius = WALK_RADIUS) {
  const { x, z } = position;
  if (![x, z, radius, room.width_m, room.depth_m].every(Number.isFinite) || radius <= 0 ||
      room.width_m < radius * 2 || room.depth_m < radius * 2 ||
      x - radius < -room.width_m / 2 - EPS || x + radius > room.width_m / 2 + EPS ||
      z - radius < -room.depth_m / 2 - EPS || z + radius > room.depth_m / 2 + EPS) return false;
  for (const item of furniture) {
    if (![item.width_m, item.depth_m, item.x_m, item.z_m, item.rotation_deg].every(Number.isFinite) ||
        item.width_m <= 0 || item.depth_m <= 0) return false;
    const angle = (((item.rotation_deg % 360) + 360) % 360) * Math.PI / 180;
    const c = Math.cos(angle), s = Math.sin(angle);
    const dx = x - item.x_m, dz = z - item.z_m;
    const localX = c * dx - s * dz, localZ = s * dx + c * dz;
    const nearestX = Math.max(-item.width_m / 2, Math.min(item.width_m / 2, localX));
    const nearestZ = Math.max(-item.depth_m / 2, Math.min(item.depth_m / 2, localZ));
    if ((localX - nearestX) ** 2 + (localZ - nearestZ) ** 2 < (radius - EPS) ** 2) return false;
  }
  return true;
}

export function findWalkStart(room, furniture, radius = WALK_RADIUS) {
  const preferred = getDoorClearances(room).map(zone => ({ x: zone.x_m, z: zone.z_m }));
  preferred.push({ x: 0, z: 0 });
  for (const point of preferred) if (canStand(point, room, furniture, radius)) return point;
  if (![room.width_m, room.depth_m].every(Number.isFinite) || room.width_m < radius * 2 || room.depth_m < radius * 2) return null;
  // 有限数量的候选点，避免大房间使浏览器进行无界搜索。
  const nx = Math.min(50, Math.max(1, Math.ceil((room.width_m - radius * 2) / 0.15)));
  const nz = Math.min(50, Math.max(1, Math.ceil((room.depth_m - radius * 2) / 0.15)));
  const candidates = [];
  for (let i = 0; i <= nx; i++) {
    for (let j = 0; j <= nz; j++) candidates.push({
      x: -room.width_m / 2 + radius + (room.width_m - radius * 2) * i / nx,
      z: -room.depth_m / 2 + radius + (room.depth_m - radius * 2) * j / nz,
    });
  }
  candidates.sort((a, b) => a.x * a.x + a.z * a.z - b.x * b.x - b.z * b.z);
  return candidates.find(point => canStand(point, room, furniture, radius)) || null;
}

export function moveWithCollisions(position, dx, dz, room, furniture, radius = WALK_RADIUS) {
  if (![dx, dz].every(Number.isFinite) || !canStand(position, room, furniture, radius)) {
    return { ...position, blocked: true };
  }
  const distance = Math.hypot(dx, dz), steps = Math.max(1, Math.ceil(distance / STEP_M));
  if (steps > 1000) return { ...position, blocked: true };
  const result = { x: position.x, z: position.z, blocked: false };
  for (let i = 0; i < steps; i++) {
    // 分段移动，并逐轴处理，让身体能沿障碍物滑动。
    if (canStand({ x: result.x + dx / steps, z: result.z }, room, furniture, radius)) result.x += dx / steps;
    else result.blocked = true;
    if (canStand({ x: result.x, z: result.z + dz / steps }, room, furniture, radius)) result.z += dz / steps;
    else result.blocked = true;
  }
  return result;
}
