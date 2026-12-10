"""Typed spatial requests and conservative local interpretation. No model/network calls.

Room directions are those of the plan: left/right are X-/X+, back/front are Z-/Z+.
Quantities are metres; qualitative gaps are explicit search targets, not standards.
"""
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Literal

from pydantic import Field, model_validator
from knowledge_schema import StrictModel
from furniture_definitions import CATALOG

Side = Literal["left", "right", "front", "back"]
KINDS = Literal["center", "center_axis", "wall", "window", "away_wall", "away_window", "relative",
                "between", "separation", "move", "rotate", "keep", "zone"]
SIDE_NAMES = {"left": "左", "right": "右", "front": "前", "back": "后"}
WALL_NAMES = {side: name + "墙" for side, name in SIDE_NAMES.items()}
ALIASES = {"bed": ("床", "床位"), "wardrobe": ("衣柜", "柜子"), "desk": ("书桌", "桌子"),
           "nightstand":("床头柜",),"chair":("椅子","座椅")}
ALIASES.update({kind:(entry["name"],) for kind,entry in CATALOG.items() if kind not in ALIASES})


class SpatialConstraint(StrictModel):
    kind: KINDS
    furniture_id: str = Field(min_length=1, max_length=200)
    source_text: str = Field(min_length=1, max_length=500)
    strength: Literal["required", "preferred"] = "required"
    axis: Literal["x", "z"] | None = None
    wall: Side | None = None
    side: Side | None = None
    reference_id: str | None = Field(default=None, max_length=200)
    second_reference_id: str | None = Field(default=None, max_length=200)
    window_id: str | None = Field(default=None, max_length=200)
    distance_m: float | None = Field(default=None, ge=0, le=20)
    angle_deg: float | None = Field(default=None, ge=-360, le=360)
    rotation_mode: Literal["by", "to"] | None = None
    contact: Literal["edge", "back"] | None = None
    keep_scope: Literal["pose", "position", "rotation"] | None = None
    align: Literal["any", "center"] | None = None
    keep_position: bool | None = None

    @model_validator(mode="after")
    def arguments(self):
        allowed = {
            "center": set(), "center_axis": {"axis"}, "wall": {"wall", "distance_m", "contact"},
            "window": {"window_id", "distance_m"}, "away_wall": {"wall", "distance_m"},
            "away_window": {"window_id", "distance_m"},
            "relative": {"reference_id", "side", "distance_m", "align"},
            "between": {"reference_id", "second_reference_id"},
            "separation": {"reference_id", "distance_m"}, "move": {"side", "distance_m"},
            "rotate": {"angle_deg", "rotation_mode", "keep_position"}, "keep": {"keep_scope"}, "zone": {"side"},
        }[self.kind]
        arguments = set(type(self).model_fields) - {"kind", "furniture_id", "source_text", "strength"}
        if any(getattr(self, name) is not None for name in arguments - allowed):
            raise ValueError("空间约束包含不适用的参数。")
        required = {"center_axis": ("axis",), "wall": ("wall",), "relative": ("reference_id", "side"),
                    "between": ("reference_id", "second_reference_id"), "separation": ("reference_id", "distance_m"),
                    "move": ("side", "distance_m"), "rotate": ("angle_deg",), "zone": ("side",)}.get(self.kind, ())
        if any(getattr(self, key) is None for key in required):
            raise ValueError("空间约束缺少必要参数。")
        if self.kind == "move" and self.distance_m <= 0:
            raise ValueError("移动距离需要大于零。")
        if self.reference_id == self.furniture_id or self.second_reference_id in (self.furniture_id, self.reference_id) and self.second_reference_id is not None:
            raise ValueError("相对位置不能引用自身或重复的参照物。")
        return self


class SpatialQuestion(StrictModel):
    id: str
    question: str
    options: list[dict[str, str]] = Field(default_factory=list)
    input_unit: Literal["cm"] | None = None


@dataclass
class Interpretation:
    constraints: list[SpatialConstraint] = field(default_factory=list)
    questions: list[SpatialQuestion] = field(default_factory=list)
    unhandled: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    allow_rearrange: bool = False
    answer_keys: set[str] = field(default_factory=set)


def canonical(constraint):
    return json.dumps(constraint.model_dump(exclude={"source_text"}, exclude_none=True), sort_keys=True)


def validate_constraints(constraints, room, furniture, brief=None, *, allow_repeated_operations=True):
    ids = {item.id for item in furniture}
    windows = {window.id for window in room.windows or []}
    if len(constraints) > 16:
        raise ValueError("一次最多处理16条空间要求，请拆成两次调整。")
    unique = {}; operations = set()
    for index,raw in enumerate(constraints):
        item = raw if isinstance(raw, SpatialConstraint) else SpatialConstraint.model_validate(raw)
        if item.furniture_id not in ids or any(ref is not None and ref not in ids for ref in (item.reference_id, item.second_reference_id)):
            raise ValueError("空间要求引用了当前清单中不存在的家具。")
        if item.window_id is not None and item.window_id not in windows:
            raise ValueError("空间要求引用了不存在的窗户。")
        if brief is not None and item.source_text not in brief:
            raise ValueError("空间要求必须对应用户本次输入的连续原文。")
        key = canonical(item)
        if item.kind in ("move","rotate"):
            operation = (key,item.source_text)
            if not allow_repeated_operations and operation in operations:
                raise ValueError("AI重复输出同一条移动或旋转要求。")
            operations.add(operation)
            key += "#"+str(index)
        unique[key] = item
    return list(unique.values())


def quantity(text):
    if re.search(r"\d\s*/\s*\d|\d[eE][+-]?\d",text): return None
    if re.search(r"半\s*(米|m)(?![a-z])",text,re.I): return .5
    match = re.search(r"(\d+(?:\.\d+)?|[零一二两三四五六七八九十百]+(?:点[零一二三四五六七八九]+)?)\s*(厘米|公分|毫米|cm|mm|米|m)", text, re.I)
    if not match:
        return None
    value, unit = match.groups()
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        number = float(value)
    else:
        digits = dict(zip("零一二三四五六七八九", range(10))); digits["两"] = 2
        integer, _, decimal = value.partition("点")
        number, pending = 0, 0
        for char in integer:
            if char in ("十", "百"):
                number += (pending or 1) * (10 if char == "十" else 100); pending = 0
            else:
                pending = digits[char]
        number += pending
        if decimal: number += float("0." + "".join(str(digits[c]) for c in decimal))
    scale = .01 if unit.lower() in ("厘米", "公分", "cm") else .001 if unit.lower() in ("毫米", "mm") else 1
    tail = text[match.end():]
    if scale == 1 and tail.startswith("半"): return number+.5
    if scale == 1 and re.match(r"[零一二两三四五六七八九十百\d]",tail):
        extra = quantity(tail)
        return number+extra if extra is not None else None
    return number * scale


def entity_mentions(text, furniture):
    matches = []
    for item in furniture:
        for name in {item.name, item.id, *ALIASES.get(item.type,(item.category or item.name,))}:
            for match in re.finditer(re.escape(name), text):
                matches.append((match.start(), match.end(), item))
    selected = []
    for hit in sorted(matches, key=lambda entry: (-(entry[1] - entry[0]), entry[0])):
        if not any(hit[0] < other[1] and other[0] < hit[1] for other in selected): selected.append(hit)
    return sorted(selected, key=lambda entry: entry[0])


def parse_local(brief, room, furniture, answers=None):
    answers = answers or {}
    if "allow_rearrange" in answers and answers["allow_rearrange"] not in ("yes","no"):
        raise ValueError("请明确选择是否允许调整其他家具。")
    result = Interpretation()
    result.allow_rearrange = bool(re.search(r"(全屋|整体|整个房间|全部家具).*(安排|调整|布局|重排)|其他.{0,8}(可以|可|也|一起).{0,5}(调整|移动|安排)|其余.{0,8}(调整|移动)", brief))
    if re.search(r"重新(安排|摆放|布置|布局)", brief) and all(any(alias in brief for alias in ALIASES.get(item.type,(item.category or item.name,))) for item in furniture):
        result.allow_rearrange = True
    previous = None
    clauses = [part.strip() for part in re.split(r"[，,。；;\n]|然后|并且|同时|而且|但是|但|且|并(?=靠|把|将|向|往|转|旋|移|挪|居中)|再(?=向|往|把|将|转|旋|移)|(?<=[墙窗中])(?=不要靠|别靠|远离)", brief) if part.strip()]
    def ask(clause, furniture_id, kind, question, options, unit=None):
        qid = hashlib.sha256((brief + "|" + clause + "|" + furniture_id + "|" + kind).encode()).hexdigest()[:16]
        result.answer_keys.add(qid)
        if qid not in answers:
            result.questions.append(SpatialQuestion(id=qid, question=question, options=options, input_unit=unit))
            return None
        answer = answers[qid]
        if unit:
            distance = quantity(answer + "cm" if re.fullmatch(r"\d+(?:\.\d+)?", answer) else answer)
            if distance is None or not .001 <= distance <= 20: raise ValueError("请输入有效的移动距离（厘米），且不超过20米。")
            return distance
        if answer not in {option["value"] for option in options}: raise ValueError("空间问题的选项已经变化，请重新生成。")
        return answer
    def add(kind, item, source, **kwargs):
        strength = "preferred" if re.search(r"尽量|优先|最好|尽可能", source) else "required"
        result.constraints.append(SpatialConstraint(kind=kind, furniture_id=item.id, source_text=source, strength=strength, **kwargs))
    for clause in clauses:
        text = re.sub(r"\s+", "", clause)
        if re.search(r"-\d+(?:\.\d+)?(?:厘米|毫米|米|cm|mm|m)",text,re.I):
            raise ValueError("距离不能为负数，请用方向加正数距离表达。")
        unknown_object = re.search(r"床头柜|沙发|茶几|椅子|电视柜|书架", text)
        if unknown_object and unknown_object.group() not in {item.name for item in furniture} and re.search(r"放|移|摆|挪|转|靠|居中", text):
            result.unhandled.append(clause); result.blocked.append(clause); continue
        mentions = entity_mentions(text, furniture)
        targets = []
        for _, _, item in mentions:
            if item.id not in {other.id for other in targets}: targets.append(item)
        if targets: previous = targets[0]
        elif previous and re.search(r"移|挪|转|靠|居中|正中|中间", text): targets = [previous]
        if re.search(r"保留布局|只改风格|所有家具不动|全部不挪动|^不挪动$|^位置不变$", text):
            for item in furniture: add("keep", item, clause, keep_scope="pose")
            continue
        if not targets:
            if re.search(r"正中央|居中|中间|靠[左右前后]墙|[左右前后][移挪]|旋转", text):
                result.unhandled.append(clause); result.blocked.append(clause)
            continue
        if re.search(r"向[东西南北]|朝[东西南北]|抬高|降低|加高|缩小|放大|变大|变小|加宽|加长|换床|换衣柜|换书桌",text):
            result.unhandled.append(clause); result.blocked.append(clause); continue
        if re.search(r"(?:不要|别|不许).{0,5}(?:中间|居中|中央|放|摆|向[左右前后]|往[左右前后])", text):
            result.unhandled.append(clause); result.blocked.append(clause); continue
        start = len(result.constraints)
        if len(targets)>1 and re.search(r"(?:都|均)?(?:保持|维持)?(?:不动|别动|不要动|不移动|不挪动|位置不变)$",text):
            for item in targets: add("keep",item,clause,keep_scope="pose")
            continue
        if re.search(r"不要旋转|不旋转|不要转动|不转动|朝向不变",text):
            for item in targets: add("keep",item,clause,keep_scope="rotation")
            continue
        for item in targets:
            aliases = (item.name, *ALIASES.get(item.type,(item.category or item.name,)))
            if any(re.search(re.escape(name)+r"(?:的)?(?:先|暂时)?(?:保持|维持)?(?:不动|别动|不要动|不移动|不挪动|位置不变)",text) or
                   re.search(r"(?:不要|别)(?:移动|挪动|动)"+re.escape(name),text) or "保留"+name+"的位置" in text for name in aliases):
                scope = "position" if re.search(r"位置(?:保持|维持)?(?:不变|别变|不要变)",text) or "保留" in text else "pose"
                add("keep", item, clause, keep_scope=scope)
            elif any(re.search(re.escape(name)+r"的?位置(?:保持|维持)?(?:不变|别变|不要变)",text) for name in aliases):
                add("keep",item,clause,keep_scope="position")
            elif re.search(r"留在原地|留在原位|保持原位|保持原状",text):
                add("keep",item,clause,keep_scope="pose")
        if len(targets) == 2 and re.search(r"至少|不小于|不少于",text) and quantity(text) is not None:
            add("separation",targets[0],clause,reference_id=targets[1].id,distance_m=quantity(text)); continue
        if len(result.constraints) > start and not re.search(r"中间|中央|靠墙|旋转|[左右前后][移挪]", text): continue
        # Relative instructions identify target/reference explicitly and use plan directions.
        side_match = re.search(r"(左|右|前|后)(?:手)?(侧|边|面)", text)
        if len(targets) >= 2 and "之间" in text:
            if len(targets) >= 3:
                if text.index("之间") < mentions[2][0]: target,first,second = targets[2],targets[0],targets[1]
                else: target,first,second = targets[0],targets[1],targets[2]
                add("between", target, clause, reference_id=first.id, second_reference_id=second.id)
            elif quantity(text) is not None:
                add("separation", targets[0], clause, reference_id=targets[1].id, distance_m=quantity(text))
            else:
                result.unhandled.append(clause)
            continue
        if len(targets) >= 2 and side_match:
            side = {"左": "left", "右": "right", "前": "front", "后": "back"}[side_match.group(1)]
            if side_match.start() < mentions[1][0]: target, reference = targets[1], targets[0]
            else: target, reference = targets[0], targets[1]
            add("relative", target, clause, reference_id=reference.id, side=side, distance_m=quantity(text),
                align="center" if "正" + side_match.group(1) in text else "any")
            continue
        if len(targets) == 2 and re.search(r"旁边|旁|床边|一侧",text):
            beside = re.search(r"旁边|旁|床边|一侧",text)
            if beside.start() < mentions[1][0]: target,reference = targets[1],targets[0]
            else: target,reference = targets[0],targets[1]
            answer = ask(clause,target.id,"relative_side",f"希望{target.name}放在{reference.name}的哪一侧？方向以布局图为准。",
                [{"value":side,"label":name+"侧"} for side,name in SIDE_NAMES.items()])
            if answer is not None: add("relative",target,clause,reference_id=reference.id,side=answer,align="any",distance_m=quantity(text))
            continue
        wall_match = re.search(r"(左|右|前|后)(?:边的|侧|边)?墙", text)
        wall = {"左": "left", "右": "right", "前": "front", "后": "back"}.get(wall_match.group(1)) if wall_match else None
        negative = bool(re.search(r"不要靠|别靠|不靠|远离|不要贴", text))
        if "窗" in text and re.search(r"靠|近|窗边|远离", text):
            for item in targets: add("away_window" if negative else "window", item, clause, distance_m=quantity(text))
            continue
        if wall or "墙" in text and re.search(r"靠|贴|远离", text):
            if wall is None and not negative:
                answer = ask(clause, targets[0].id, "wall", "希望靠哪面墙？方向以布局图为准。",
                             [{"value": key, "label": label} for key, label in WALL_NAMES.items()])
                if answer is None: continue
                wall = answer
            for item in targets:
                add("away_wall" if negative else "wall", item, clause, wall=wall, distance_m=quantity(text),
                    **({"contact": "back" if "床头" in text or "背靠" in text else "edge"} if not negative else {}))
                if not negative and re.search(r"居中|中间|正中|左右对称", text):
                    add("center_axis", item, clause, axis="x" if wall in ("back", "front") else "z")
            continue
        if re.search(r"正中央|房间中心|房间中央|房间正中|整个房间中间", text):
            for item in targets: add("center", item, clause)
            continue
        if re.search(r"左右居中|左右对称|横向居中", text):
            for item in targets: add("center_axis", item, clause, axis="x")
            continue
        if re.search(r"前后居中|纵向居中", text):
            for item in targets: add("center_axis", item, clause, axis="z")
            continue
        if re.search(r"中间|居中|正中|中央", text):
            for item in targets:
                answer = ask(clause, item.id, "center", f"“{item.name}放中间”具体指哪一种？",
                    [{"value": "room", "label": "家具中心放在房间正中央"}, {"value": "back_wall", "label": "背面／床头靠后墙，左右居中"}])
                if answer == "room": add("center", item, clause)
                elif answer == "back_wall":
                    add("wall", item, clause, wall="back", contact="back")
                    add("center_axis", item, clause, axis="x")
            continue
        rotation = re.search(r"(?:旋转|转动|转|朝向)(?:到|为)?([+-]?\d+(?:\.\d+)?)(?:度|°)", text)
        if rotation or re.search(r"转个方向|换个朝向|调转", text):
            if "原地" in text:
                for item in targets: add("keep",item,clause,keep_scope="position")
            angle = float(rotation.group(1)) if rotation else None
            mode = "to" if re.search(r"朝向|转到|转为", text) else "by"
            if angle is None or mode == "by" and not re.search(r"顺时针|逆时针",text) and angle % 180:
                for item in targets:
                    choices = ([{"value": "cw", "label": f"按布局图顺时针{abs(angle):g}°"}, {"value": "ccw", "label": f"按布局图逆时针{abs(angle):g}°"}] if angle is not None else
                               [{"value": "cw90", "label": "顺时针90°"}, {"value": "ccw90", "label": "逆时针90°"}, {"value": "180", "label": "调转180°"}])
                    answer = ask(clause, item.id, "rotate", "希望怎样改变朝向？", choices)
                    if answer is not None:
                        presets = {"cw90": -90, "ccw90": 90, "180": 180}
                        value = presets[answer] if answer in presets else (-abs(angle) if answer == "cw" else abs(angle))
                        add("rotate", item, clause, angle_deg=value, rotation_mode="by", keep_position=True)
            else:
                if mode == "by" and "逆时针" not in text and "顺时针" in text: angle = -abs(angle)
                for item in targets: add("rotate", item, clause, angle_deg=angle, rotation_mode=mode, keep_position=True)
            continue
        move = re.search(r"(?:往|向|朝)?(左|右|前|后)(?:侧|边|面)?(?:移动|移|挪动|挪)|(?:移动|移|挪动|挪)(?:到|向|往)?(左|右|前|后)", text)
        if move:
            side = {"左": "left", "右": "right", "前": "front", "后": "back"}[move.group(1) or move.group(2)]
            distance = quantity(text)
            for item in targets:
                amount = distance if distance is not None else ask(clause, item.id, "distance", f"{item.name}向{SIDE_NAMES[side]}移动多少厘米？",
                    [{"value": "20cm", "label": "20厘米"}, {"value": "50cm", "label": "50厘米"}], unit="cm")
                if amount is not None: add("move", item, clause, side=side, distance_m=amount)
            continue
        if side_match and re.search(r"放|摆|靠|挪到|移到", text):
            for item in targets:
                add("zone", item, clause, side={"左": "left", "右": "right", "前": "front", "后": "back"}[side_match.group(1)])
            continue
        if len(result.constraints) == start and re.search(r"放|摆到|移|挪|旋转|转向|对着|朝向|朝门|别挡|距离|间距|间隔|离.{0,8}[米m]|远一点|近一点|换成|更换|替换|换个位置|调个位置|不变|(?:在|靠|留|保持).{0,8}(?:墙|窗|边|位置|原地)", text):
            result.unhandled.append(clause)
    result.constraints = validate_constraints(result.constraints, room, furniture, brief)
    # A reflow answer is handled by the solver; all other answers must belong to this exact brief.
    if any(key not in result.answer_keys and key != "allow_rearrange" for key in answers):
        raise ValueError("空间确认已经过期，请重新生成当前需求。")
    if answers.get("allow_rearrange") == "yes": result.allow_rearrange = True
    return result


def describe(constraint, furniture):
    names = {item.id: item.name for item in furniture}; item = constraint
    name = names.get(item.furniture_id, item.furniture_id)
    cm = lambda value: f"{value * 100:g}厘米"
    descriptions = {
        "center": "中心位于房间正中央", "center_axis": "左右居中" if item.axis == "x" else "前后居中",
        "wall": ("背面／床头" if item.contact == "back" else "边缘") + "靠" + WALL_NAMES.get(item.wall, "墙") + "，目标间距" + cm(item.distance_m if item.distance_m is not None else .05),
        "window": "靠近窗户（沿窗范围，距窗墙不超过" + cm(item.distance_m if item.distance_m is not None else .2) + "）",
        "away_wall": "离" + (WALL_NAMES.get(item.wall) if item.wall else "各面墙") + "至少" + cm(item.distance_m if item.distance_m is not None else .2),
        "away_window": "避开窗户附近区域",
        "relative": "在" + names.get(item.reference_id, "参照家具") + "的" + SIDE_NAMES.get(item.side, "") + "侧（按布局图）" + ("，边缘间距" + cm(item.distance_m) if item.distance_m is not None else ""),
        "between": "位于" + names.get(item.reference_id, "参照物1") + "与" + names.get(item.second_reference_id, "参照物2") + "之间",
        "separation": "与" + names.get(item.reference_id, "参照物") + "的占地间距至少" + cm(item.distance_m or 0),
        "move": "向" + SIDE_NAMES.get(item.side, "") + "移动" + cm(item.distance_m or 0),
        "rotate": ("原地" if item.keep_position is not False else "") + ("转到" if item.rotation_mode == "to" else "旋转") + f"{item.angle_deg or 0:g}°（布局图逆时针为正）",
        "keep": "保持" + {"pose": "位置和朝向", "position": "位置", "rotation": "朝向"}.get(item.keep_scope or "pose"),
        "zone": "中心位于房间" + SIDE_NAMES.get(item.side, "") + "半区",
    }
    return name + "：" + descriptions[item.kind]
