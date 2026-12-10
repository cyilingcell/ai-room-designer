"""Shared catalog and bounded, normalized box recipes; usable inside Blender without dependencies."""
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path

DEFINITIONS = json.loads(Path(__file__).with_name("furniture-definitions.json").read_text(encoding="utf-8"))
CATALOG = DEFINITIONS["catalog"]
FAMILIES = DEFINITIONS["families"]
LEGACY_TYPES = tuple(DEFINITIONS["legacy_types"])
FURNITURE_NAMES = {kind: entry["name"] for kind, entry in CATALOG.items()}
FURNITURE_NAMES["custom"] = "自定义家具"


def validate_parts(parts):
    if not isinstance(parts, list) or not 1 <= len(parts) <= DEFINITIONS["max_parts"]:
        raise ValueError("简化模型需要1～36个部件。")
    lower = [float("inf")] * 3
    upper = [-float("inf")] * 3
    for part in parts:
        if not isinstance(part, dict) or set(part) != {"size", "center", "material"}:
            raise ValueError("模型部件只接受size、center和material。")
        if part["material"] not in DEFINITIONS["materials"]:
            raise ValueError("模型部件材质无效。")
        for field in ("size", "center"):
            if not isinstance(part[field], list) or len(part[field]) != 3 or any(
                isinstance(n, bool) or not isinstance(n, (int, float)) or not isfinite(n) for n in part[field]
            ):
                raise ValueError("模型部件需要三个有限数值，顺序为宽／高／深或X／Y／Z。")
        for axis, (size, center) in enumerate(zip(part["size"], part["center"])):
            low, high = (0, 1) if axis == 1 else (-.5, .5)
            if not .005 <= size <= 1 or center - size / 2 < low - 1e-6 or center + size / 2 > high + 1e-6:
                raise ValueError("模型部件须处于单位外框内，尺寸比例0.005～1；Y从地面0到顶部1。")
            lower[axis] = min(lower[axis], center - size / 2)
            upper[axis] = max(upper[axis], center + size / 2)
    if any(abs(a - b) > 1e-6 for a, b in zip(lower + upper, [-.5, 0, -.5, .5, 1, .5])):
        raise ValueError("模型部件的整体外框须覆盖声明的宽、深、高，并接触地面。")
    return parts


def model_family(item):
    return item["model_spec"]["family"] if item["type"] == "custom" else CATALOG[item["type"]]["family"]


def model_parts(item):
    family = model_family(item)
    custom = item.get("model_spec") or {}
    parts = custom.get("parts") or FAMILIES[family]["parts"]
    return deepcopy(validate_parts(parts))


def scaled_model_parts(item, *, blender=False):
    w, h, d = item["width_m"], item["height_m"], item["depth_m"]
    result=[]
    for part in model_parts(item):
        size=[a*b for a,b in zip(part["size"],(w,h,d))]
        center=[a*b for a,b in zip(part["center"],(w,h,d))]
        if blender:
            size=[size[0],size[2],size[1]]
            center=[center[0],-center[2],center[1]]
        result.append({"size":size,"center":center,"material":part["material"]})
    return result


def estimate_ranges(item):
    return (FAMILIES[item.model_spec.family] if item.type == "custom" else CATALOG[item.type])["estimate_ranges"]


def requires_front_probe(item):
    return (FAMILIES[item.model_spec.family] if item.type == "custom" else CATALOG[item.type])["front"]


def category_label(item):
    return item.category if item.type == "custom" else FURNITURE_NAMES[item.type]


for _family in FAMILIES.values():
    validate_parts(_family["parts"])
