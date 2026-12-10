"""RAG 旁的确定性工具：活动区域、规格筛选和案例重算，均不写方案。"""
from dataclasses import dataclass
from math import cos, radians, sin

from furniture_catalog import propose_catalog_furniture
from furniture_schema import Furniture, footprints_overlap, validate_furniture_layout
from door_schema import get_door_clearances


@dataclass
class Zone:
    x_m: float
    z_m: float
    width_m: float
    depth_m: float
    rotation_deg: float


def check_activity_space(room, furniture, item_id, side, required_m, basis):
    validate_furniture_layout(room, furniture)
    item = next((f for f in furniture if f.id == item_id), None)
    if item is None:
        raise ValueError("家具不存在，请重新选择。")
    angle = radians(item.rotation_deg % 360)
    # 跟 Three.js 一致：local +Z 为模型正面。用户必须核对实际使用面。
    ux, uz = cos(angle), -sin(angle)
    vx, vz = sin(angle), cos(angle)
    if side in ("front", "back"):
        sign = 1 if side == "front" else -1
        distance = (item.depth_m + required_m) / 2
        zone = Zone(item.x_m + sign * vx * distance, item.z_m + sign * vz * distance,
                    item.width_m, required_m, item.rotation_deg)
    else:
        sign = 1 if side == "right" else -1
        distance = (item.width_m + required_m) / 2
        zone = Zone(item.x_m + sign * ux * distance, item.z_m + sign * uz * distance,
                    required_m, item.depth_m, item.rotation_deg)
    half_x = (abs(ux) * zone.width_m + abs(vx) * zone.depth_m) / 2
    half_z = (abs(uz) * zone.width_m + abs(vz) * zone.depth_m) / 2
    obstacles = []
    if (abs(zone.x_m) + half_x > room.width_m / 2 + .0001 or
            abs(zone.z_m) + half_z > room.depth_m / 2 + .0001):
        obstacles.append("房间边界")
    obstacles.extend(f.name for f in furniture if f.id != item.id and footprints_overlap(zone, f))
    obstacles.extend("房门预留区 " + z.door_id for z in
                     get_door_clearances(room.width_m, room.depth_m, room.doors) if footprints_overlap(zone, z))
    return {"status": "blocked" if obstacles else "clear", "furniture_id": item.id,
            "side": side, "required_m": required_m, "basis": basis,
            "obstacles": obstacles, "zone": vars(zone),
            "limitations": ["仅检查指定使用面的矩形区域；尺寸由用户提供，不是行业标准。",
                "模型正面为局部 +Z，请核对柜门、抽屉或座椅实际朝向。",
                "未模拟柜门转轴、椅子轨迹、全房通道连通和施工条件。"] +
                (["房门尚未确认，开门区域检查不完整。"] if room.doors is None else [])}


def screen_products(records, room, furniture, filters):
    results = []
    for record in records:
        doc = record["document"]
        spec = doc.get("product")
        if not spec or (filters.type and spec["type"] != filters.type):
            continue
        reasons = []
        for field in ("width_m", "depth_m", "height_m"):
            limit = getattr(filters, "max_" + field)
            if limit is not None and spec[field] > limit:
                reasons.append(f"{field} 超过筛选上限 {limit:g} 米")
        if spec["min_ceiling_m"] and room.height_m < spec["min_ceiling_m"]:
            reasons.append(f"此配置最低层高 {spec['min_ceiling_m']:g} 米")
        candidate = None
        if not reasons:
            try:
                candidate = propose_catalog_furniture(room,
                    [f for f in furniture if f.type != spec["type"]], spec["type"],
                    "preview-" + record["id"], {key: spec[key] for key in ("width_m", "depth_m", "height_m")})
            except ValueError:
                reasons.append("当前有限位置搜索未找到可放置位置")
        results.append({"document_id": record["id"], "revision": record["revision"],
            "title": doc["title"], "spec": spec, "source_url": doc["source_url"],
            "applicable_to": doc["applicable_to"], "status": "excluded" if reasons else "candidate",
            "reasons": reasons, "preview": candidate.model_dump() if candidate else None,
            "note": "按替换同类家具进行试算；未应用。未检查实际搬运、安装、使用面与配件。"})
    return results


def similar_cases(records, room):
    results = []
    for record in records:
        doc = record["document"]
        case = doc.get("case")
        if not case:
            continue
        original = case["room"]
        delta = abs(original["width_m"] - room.width_m) + abs(original["depth_m"] - room.depth_m)
        unknown = []
        for key in ("doors", "windows"):
            first, second = original[key], getattr(room, key)
            if first is None or second is None:
                delta += 1
                unknown.append(key + " 信息不完整")
                continue
            delta += abs(len(first) - len(second)) * .5
            for a, b in zip(sorted(first, key=lambda x: (x["wall"], x["offset_m"])),
                            sorted(second, key=lambda x: (x.wall, x.offset_m))):
                delta += 0.5 if a["wall"] != b.wall else abs(a["offset_m"] - b.offset_m)
                delta += abs(a["width_m"] - b.width_m)
        adjusted = []
        for raw in case["furniture"]:
            updated = {**raw, "x_m": raw["x_m"] * room.width_m / original["width_m"],
                       "z_m": raw["z_m"] * room.depth_m / original["depth_m"]}
            adjusted.append(Furniture.model_validate(updated))
        try:
            validate_furniture_layout(room, adjusted)
            valid, message = True, "按当前房间缩放中心位置后，通过现有基础摆放规则。"
        except ValueError as error:
            valid, message = False, str(error)
        results.append({"document_id": record["id"], "revision": record["revision"],
            "title": doc["title"], "distance": round(delta, 3),
            "simulated": case["simulated"], "feedback": case["feedback"],
            "room": original, "valid_in_current_room": valid, "message": message,
            "unknown": unknown, "preview": [f.model_dump() for f in adjusted] if valid else [],
            "note": "仅重算案例原有家具；未替换当前家具，未应用或保存。距离是排序指标，不是成功概率。"})
    return sorted(results, key=lambda r: (r["distance"], r["document_id"]))[:5]
