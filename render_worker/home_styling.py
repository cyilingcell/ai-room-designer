"""Procedural home staging and camera scoring. Blender host Python needs no packages.

Accessories are visual suggestions, separate from owned furniture and budget.
Floor props avoid room bounds, owned furniture and the prototype door/window zones.
These tests do not certify real access, installation or manufacturer clearances.
"""
import math
import json

THEMES = {
    "warm-contemporary": {"rug": (.43, .39, .29), "curtain": (.68, .64, .53), "accent": (.23, .34, .22), "art": (.57, .28, .13)},
    "quiet-natural": {"rug": (.33, .29, .22), "curtain": (.55, .54, .44), "accent": (.31, .35, .25), "art": (.25, .32, .24)},
    "urban-monochrome": {"rug": (.18, .19, .19), "curtain": (.34, .34, .32), "accent": (.27, .16, .10), "art": (.48, .34, .19)},
}
HOME_REVISION = "home-2.3"


def local_position(item, side=0.0, forward=0.0):
    angle = math.radians(item["rotation_deg"])
    return (item["x_m"] + math.cos(angle) * side + math.sin(angle) * forward,
            item["z_m"] - math.sin(angle) * side + math.cos(angle) * forward)


def overlap(a, b):
    def axes(item):
        angle = math.radians(item.get("rotation_deg", 0))
        c, s = math.cos(angle), math.sin(angle)
        return ((c, -s), (s, c))
    aa, bb = axes(a), axes(b)
    delta = b["x_m"] - a["x_m"], b["z_m"] - a["z_m"]
    def radius(item, basis, axis):
        return sum(abs(basis[index][0] * axis[0] + basis[index][1] * axis[1]) * item[key] / 2
                   for index, key in enumerate(("width_m", "depth_m")))
    return all(abs(delta[0] * axis[0] + delta[1] * axis[1]) < radius(a, aa, axis) + radius(b, bb, axis) - .0001
               for axis in (*aa, *bb))


def fits(room, item):
    angle = math.radians(item.get("rotation_deg", 0))
    hx = (abs(math.cos(angle)) * item["width_m"] + abs(math.sin(angle)) * item["depth_m"]) / 2
    hz = (abs(math.sin(angle)) * item["width_m"] + abs(math.cos(angle)) * item["depth_m"]) / 2
    return abs(item["x_m"]) + hx <= room["width_m"] / 2 - .025 and abs(item["z_m"]) + hz <= room["depth_m"] / 2 - .025


def opening_zones(room):
    result = []
    for kind, openings in (("door", room["doors"]), ("window", room["windows"])):
        for opening in openings:
            span = opening["width_m"]
            strip = span if kind == "door" else .2
            along = opening["offset_m"] + span / 2
            if opening["wall"] in ("back", "front"):
                x, z = -room["width_m"] / 2 + along, (-1 if opening["wall"] == "back" else 1) * (room["depth_m"] / 2 - strip / 2)
                w, d = span, strip
            else:
                x, z = (-1 if opening["wall"] == "left" else 1) * (room["width_m"] / 2 - strip / 2), -room["depth_m"] / 2 + along
                w, d = strip, span
            result.append({"x_m": x, "z_m": z, "width_m": w, "depth_m": d, "rotation_deg": 0,
                           "sill": opening.get("sill_height_m", 0), "kind": kind})
    return result


def floor_accessories(room, furniture, goal, suppressed=()):
    result = []
    hidden=set(suppressed)|{i["type"] for i in furniture if i["type"] in ("nightstand","chair")}
    zones = opening_zones(room)
    def add(kind, x, z, w, d, h, angle=0):
        item = {"kind": kind, "x_m": x, "z_m": z, "width_m": w, "depth_m": d, "height_m": h, "rotation_deg": angle}
        if not fits(room, item) or any(overlap(item, other) for other in [*furniture, *result]):
            return False
        if any(overlap(item, zone) and (zone["kind"] == "door" or h > zone["sill"]) for zone in zones):
            return False
        # Protect a modest illustrative area in front of the wardrobe from staging props.
        for cabinet in (other for other in furniture if other["type"] == "wardrobe"):
            front = dict(cabinet)
            front["x_m"], front["z_m"] = local_position(cabinet, forward=cabinet["depth_m"] / 2 + .25)
            front["depth_m"] = .45
            if overlap(item, front):
                return False
        result.append(item)
        return True
    desk = next((item for item in furniture if item["type"] == "desk"), None)
    bed = next((item for item in furniture if item["type"] == "bed"), None)
    if desk and "chair" not in hidden:
        x, z = local_position(desk, forward=desk["depth_m"] / 2 + .30)
        add("chair", x, z, .48, .48, min(.84, room["height_m"] - .15), desk["rotation_deg"])
    if bed and "nightstand" not in hidden:
        for sign in (-1, 1):
            x, z = local_position(bed, side=sign * (bed["width_m"] / 2 + .26), forward=-bed["depth_m"] * .32)
            base_height = min(.50, bed["height_m"] * .52)
            added = add("nightstand", x, z, .42, .40, base_height + .42, bed["rotation_deg"])
            if added:
                result[-1]["base_height_m"] = base_height
            if added and goal != "rest":
                break
    if goal != "open":
        points = [(sx * (room["width_m"] / 2 - .28), sz * (room["depth_m"] / 2 - .28)) for sx in (-1, 1) for sz in (-1, 1)]
        for x, z in points:
            if add("plant", x, z, .40, .40, min(.90, room["height_m"] / 2)):
                break
    return result


def frame_overflow(position, target, item, lens=20):
    """Bounding-box projection onto a 4:3 frame. Lower is better, zero fits."""
    forward = tuple(target[index] - position[index] for index in range(3))
    length = math.sqrt(sum(value * value for value in forward)) or 1
    forward = tuple(value / length for value in forward)
    right = (forward[1], -forward[0], 0)
    length = math.hypot(right[0], right[1]) or 1
    right = tuple(value / length for value in right)
    up = (right[1] * forward[2], -right[0] * forward[2], right[0] * forward[1] - right[1] * forward[0])
    tan_x, tan_y = 36 / (2 * lens), 36 / (2 * lens) * .75
    overflow = 0
    for side in (-item["width_m"] / 2, item["width_m"] / 2):
        for front in (-item["depth_m"] / 2, item["depth_m"] / 2):
            x, z = local_position(item, side, front)
            for height in (0, item["height_m"]):
                delta = (x - position[0], -z - position[1], height - position[2])
                depth = sum(delta[i] * forward[i] for i in range(3))
                if depth < .05:
                    overflow += 4
                    continue
                px = sum(delta[i] * right[i] for i in range(3)) / depth / tan_x
                py = sum(delta[i] * up[i] for i in range(3)) / depth / tan_y
                overflow += min(4, max(0, abs(px) - .90) + max(0, abs(py) - .90))
    return overflow / 8


def camera_choices(room, furniture, accessories, reverse=False, goal="rest"):
    w, d = room["width_m"], room["depth_m"]
    eye = min(1.5, room["height_m"] * .56)
    x, z = w / 2 - .25, d / 2 - .25
    points = [(-x, z), (x, -z), (x, z), (-x, -z), (0, z), (0, -z), (-x, 0), (x, 0)]
    weights = {"rest": {"bed": .65, "desk": .20, "wardrobe": .15},
               "work": {"bed": .42, "desk": .43, "wardrobe": .15},
               "open": {"bed": .50, "desk": .25, "wardrobe": .25},
               "storage": {"bed": .42, "desk": .18, "wardrobe": .40}}.get(goal,
               {"bed": .52, "desk": .28, "wardrobe": .20})
    weights.update(nightstand=.12,chair=.12)
    weights.update(sofa=.45, dining_table=.35, custom=.30)
    for item in furniture:
        weights.setdefault(item["type"], .20)
    total_weight = sum(weights.get(item["type"], .12) for item in furniture) or 1
    target = (sum(item["x_m"] * weights.get(item["type"], .12) for item in furniture) / total_weight,
              sum(item["z_m"] * weights.get(item["type"], .12) for item in furniture) / total_weight)
    def blocked(point, obstacle, margin=0):
        a = math.radians(obstacle.get("rotation_deg", 0))
        dx, dz = point[0] - obstacle["x_m"], point[1] - obstacle["z_m"]
        xx, zz = math.cos(a) * dx - math.sin(a) * dz, math.sin(a) * dx + math.cos(a) * dz
        return abs(xx) < obstacle["width_m"] / 2 + margin and abs(zz) < obstacle["depth_m"] / 2 + margin
    ranked = []
    for point in points:
        if any(blocked(point, item, .14) for item in [*furniture, *accessories]):
            continue
        target_angle = math.atan2(target[1] - point[1], target[0] - point[0])
        score = 0
        for item in furniture:
            distance = math.hypot(item["x_m"] - point[0], item["z_m"] - point[1])
            angle = abs((math.atan2(item["z_m"] - point[1], item["x_m"] - point[0]) - target_angle + math.pi) % (2 * math.pi) - math.pi)
            score += weights[item["type"]] * (2 if angle < math.radians(37) else -2)
            if item["type"] == "wardrobe":
                score -= 2.5 / max(.25, distance - max(item["width_m"], item["depth_m"]) / 2)
            for other in furniture:
                if other["id"] == item["id"] or other["height_m"] < eye:
                    continue
                if any(blocked((point[0] + (item["x_m"] - point[0]) * t,
                                point[1] + (item["z_m"] - point[1]) * t), other) for t in (.2, .4, .6, .8)):
                    score -= weights[item["type"]] * 3
        score += math.hypot(point[0] - target[0], point[1] - target[1]) * .12
        camera = (point[0], -point[1], eye)
        aim = (target[0], -target[1], min(1.0, room["height_m"] * .4))
        overflow = {item["id"]: frame_overflow(camera, aim, item) for item in furniture}
        score -= sum(overflow[item["id"]] * weights[item["type"]] * 8 for item in furniture)
        main_types = ({"bed", "wardrobe"} if goal == "storage" else {"bed", "desk"}) | {"sofa", "dining_table", "custom"}
        complete = all(overflow[item["id"]] <= .03 for item in furniture if item["type"] in main_types)
        ranked.append((score, point, complete))
    ranked.sort(key=lambda entry: (not entry[2], -entry[0]))
    if not ranked:
        raise RuntimeError("No unobstructed interior camera position found")
    if reverse and len(ranked) > 1:
        primary = ranked[0][1]
        alternatives = [entry for entry in ranked[1:] if entry[2]] or ranked[1:]
        alternative = max(alternatives, key=lambda entry: math.hypot(entry[1][0] - primary[0], entry[1][1] - primary[1]))
        point = alternative[1]
    else:
        point = ranked[0][1]
    return (point[0], -point[1], eye), (target[0], -target[1], min(1.0, room["height_m"] * .4))


def art_mount(room, bed, art_width, art_height, center_z):
    rotation = bed["rotation_deg"] % 360
    nearest = round(rotation / 90) * 90 % 360
    if abs((rotation - nearest + 180) % 360 - 180) > 1:
        return None
    wall = {0: "back", 90: "left", 180: "front", 270: "right"}[nearest]
    hx, hz = local_position(bed, forward=-bed["depth_m"] / 2)
    gaps = {"back": hz + room["depth_m"] / 2, "front": room["depth_m"] / 2 - hz,
            "left": hx + room["width_m"] / 2, "right": room["width_m"] / 2 - hx}
    gap = gaps[wall]
    along = hx + room["width_m"] / 2 if wall in ("back", "front") else hz + room["depth_m"] / 2
    length = room["width_m"] if wall in ("back", "front") else room["depth_m"]
    low, high = along - art_width / 2, along + art_width / 2
    if not 0 <= gap < .2 or low < .04 or high > length - .04 or center_z + art_height / 2 > room["height_m"] - .1:
        return None
    for opening in [*room["doors"], *room["windows"]]:
        bottom = opening.get("sill_height_m", 0)
        if opening["wall"] == wall and max(low, opening["offset_m"]) < min(high, opening["offset_m"] + opening["width_m"]) \
                and max(center_z - art_height / 2, bottom) < min(center_z + art_height / 2, bottom + opening["height_m"]):
            return None
    return bed["depth_m"] / 2 + gap - .085


def dress_room(bpy, scene, payload, mats, box, material, area_light):
    """Create independent suggestion objects; owned furniture data is never modified."""
    from mathutils import Vector
    room, furniture = payload["room"], payload["furniture"]
    goal, style_id = payload.get("design_goal", "rest"), payload["style_id"]
    theme = THEMES[style_id]
    items = []
    curtain_mat = material("layered linen curtains", theme["curtain"], .92, "fabric")
    shade_mat = material("warm lit fabric shade", theme["curtain"], .8, "fabric")
    shade_bsdf = shade_mat.node_tree.nodes.get("Principled BSDF")
    if shade_bsdf.inputs.get("Emission Color") is not None:
        shade_bsdf.inputs["Emission Color"].default_value = (1, .65, .32, 1)
        shade_bsdf.inputs["Emission Strength"].default_value = .10
    rug_mat = material("woven area rug", theme["rug"], .98, "fabric")
    accent_mat = material("ceramic and textiles accent", theme["accent"], .48)
    art_mat = material("abstract art pigment", theme["art"], .9)
    paper_mat = material("warm paper", (.72, .69, .60), .9)
    leaf_mat = material("living foliage", (.08, .20, .09), .7)
    def mesh(name, vertices, faces, mat, parent=None, smooth=False):
        data = bpy.data.meshes.new(name)
        data.from_pydata(vertices, [], faces); data.update()
        obj = bpy.data.objects.new(name, data); scene.collection.objects.link(obj)
        obj.data.materials.append(mat)
        if parent: obj.parent = parent
        if smooth:
            for polygon in data.polygons: polygon.use_smooth = True
        return obj
    def cylinder(name, location, radius, depth, mat, parent=None, radius_top=None):
        if radius_top is None:
            bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=radius, depth=depth, location=location)
        else:
            bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=radius, radius2=radius_top, depth=depth, end_fill_type="NOTHING", location=location)
        obj = bpy.context.object; obj.name = name; obj.data.materials.append(mat)
        if parent: obj.parent = parent
        for polygon in obj.data.polygons: polygon.use_smooth = True
        return obj
    def sphere(name, location, size, mat, parent=None):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, location=location)
        obj = bpy.context.object; obj.name = name; obj.dimensions = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        obj.data.materials.append(mat)
        if parent: obj.parent = parent
        for polygon in obj.data.polygons: polygon.use_smooth = True
        return obj
    def group(item, name):
        obj = bpy.data.objects.new(name, None); scene.collection.objects.link(obj)
        obj.location = (item["x_m"], -item["z_m"], 0); obj.rotation_euler.z = math.radians(item["rotation_deg"])
        return obj
    def lamp(parent, center, base_z, size=1):
        x, y = center
        cylinder("suggested lamp base", (x, y, base_z + .016), .075 * size, .032, mats["metal"], parent)
        cylinder("suggested lamp stem", (x, y, base_z + .14 * size), .010 * size, .25 * size, mats["metal"], parent)
        shade_z = base_z + .30 * size
        cylinder("open fabric lamp shade", (x, y, shade_z), .13 * size, .19 * size, shade_mat, parent, radius_top=.09 * size)
        light = bpy.data.lights.new("warm practical lamp", "POINT"); light.energy = 5 * size; light.color = (1, .72, .43); light.shadow_soft_size = .045
        obj = bpy.data.objects.new("warm practical lamp", light); scene.collection.objects.link(obj); obj.parent = parent; obj.location = (x, y, shade_z - .045)

    # Layered fabric panels frame the actual window rather than changing its opening.
    w, d, h = room["width_m"], room["depth_m"], room["height_m"]
    def wall_point(wall, along, z, inset=.15):
        if wall in ("back", "front"):
            return (-w / 2 + along, (1 if wall == "back" else -1) * (d / 2 - inset), z)
        return ((-1 if wall == "left" else 1) * (w / 2 - inset), d / 2 - along, z)
    for opening in room["windows"]:
        wall, offset, span = opening["wall"], opening["offset_m"], opening["width_m"]
        length = w if wall in ("back", "front") else d
        top = min(h - .10, opening["sill_height_m"] + opening["height_m"] + .16)
        low, high = max(.025, offset - .16), min(length - .025, offset + span + .16)
        for left, right in ((low, min(high, offset + span * .18)), (max(low, offset + span * .82), high)):
            if right - left < .05: continue
            verts, faces = [], []
            nu, nv = 28, 22
            for j in range(nv + 1):
                v = j / nv
                for i in range(nu + 1):
                    u = i / nu
                    along = left + (right - left) * u
                    z = .08 + (top - .08) * v + .009 * math.cos(u * math.pi * 8) * (1 - v)
                    verts.append(wall_point(wall, along, z, .14 + .032 * math.cos(u * math.pi * 10)))
            for j in range(nv):
                for i in range(nu):
                    a = j * (nu + 1) + i; faces.append((a, a + 1, a + nu + 2, a + nu + 1))
            panel = mesh("suggested folded linen curtain", verts, faces, curtain_mat, smooth=True)
            solid = panel.modifiers.new("fabric thickness", "SOLIDIFY"); solid.thickness = .0015
        a, b = Vector(wall_point(wall, low, top + .025)), Vector(wall_point(wall, high, top + .025))
        pole = cylinder("suggested curtain rail", tuple((a + b) / 2), .012, (b - a).length, mats["metal"])
        pole.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
        items.append("窗帘")

    bed = next((item for item in furniture if item["type"] == "bed"), None)
    if bed:
        parent = group(bed, "suggested bedroom soft furnishing")
        rw, rd = bed["width_m"] + .85, bed["depth_m"] * 1.05
        rx, rz = local_position(bed, forward=bed["depth_m"] * .20)
        rug = {"x_m": rx, "z_m": rz, "width_m": rw, "depth_m": rd, "rotation_deg": bed["rotation_deg"]}
        for _ in range(10):
            if fits(room, rug): break
            rug["width_m"] *= .92; rug["depth_m"] *= .92
        if fits(room, rug):
            rp = group(rug, "suggested rug placement")
            box("suggested woven rug", (rug["width_m"], rug["depth_m"], .014), (0, 0, .009), rug_mat, rp, .008)
            for sign in (-1, 1):
                box("rug woven border", (rug["width_m"] * .97, .018, .001), (0, sign * rug["depth_m"] * .45, .017), curtain_mat, rp, 0)
            items.append("地毯")
        # Art stays over the bed only if its head is near a wall and the height fits.
        ah = min(.65, h * .23); az = max(bed["height_m"] + .15 + ah / 2, 1.60)
        aw = min(bed["width_m"] * .7, 1.15)
        mount = art_mount(room, bed, aw + .06, ah + .06, az)
        if mount is not None:
            box("suggested framed artwork", (aw + .06, .035, ah + .06), (0, mount, az), mats["wood"], parent, .006)
            box("artwork background", (aw, .012, ah), (0, mount - .024, az), paper_mat, parent, 0)
            box("abstract art field", (aw * .42, .004, ah * .61), (-aw * .18, mount - .033, az + ah * .04), art_mat, parent, .01)
            sphere("abstract art oval", (aw * .15, mount - .04, az - ah * .06), (aw * .45, .008, ah * .72), accent_mat, parent)
            items.append("挂画")

    accessories = floor_accessories(room, furniture, goal,payload.get("suppressed_suggestions",[]))
    for item in accessories:
        parent = group(item, "suggested " + item["kind"])
        if item["kind"] == "chair":
            box("suggested upholstered chair seat", (.45, .44, .075), (0, 0, .45), accent_mat, parent, .035)
            box("suggested upholstered chair back", (.45, .065, .36), (0, -.20, .67), accent_mat, parent, .03)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    box("chair leg", (.024, .024, .42), (sx * .17, sy * .16, .21), mats["metal"], parent, .004)
            items.append("书桌椅")
        elif item["kind"] == "nightstand":
            hh = item["base_height_m"]
            box("suggested bedside cabinet", (.40, .38, hh * .76), (0, 0, hh * .58), mats["wood"], parent, .018)
            box("nightstand drawer", (.37, .018, hh * .30), (0, -.195, hh * .67), mats["trim"], parent, .005)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    box("nightstand feet", (.026, .026, hh * .2), (sx * .15, sy * .14, hh * .1), mats["metal"], parent, .003)
            lamp(parent, (0, 0), hh)
            items.extend(["床头柜", "床头灯"])
        else:
            cylinder("suggested ceramic planter", (0, 0, .16), .14, .30, accent_mat, parent)
            for index in range(16):
                angle = index * 2.39996
                radius = .08 + .075 * math.sin(index * 1.7) ** 2
                center = (math.cos(angle) * radius, math.sin(angle) * radius, .40 + (index % 5) * .075)
                leaf = sphere("plant leaf", center, (.09, .035, .28), leaf_mat, parent)
                leaf.rotation_euler = (.4 * math.sin(angle), .45 * math.cos(angle), angle)
                stem = cylinder("plant stem", (center[0] / 2, center[1] / 2, center[2] / 2 + .1), .003, center[2] - .15, mats["wood"], parent)
                stem.rotation_euler = Vector((center[0], center[1], center[2] - .2)).to_track_quat("Z", "Y").to_euler()
            items.append("绿植")
    desk = next((item for item in furniture if item["type"] == "desk"), None)
    if desk:
        parent = group(desk, "suggested desktop accessories")
        ww, dd, hh = desk["width_m"], desk["depth_m"], desk["height_m"]
        for index in range(3 if goal == "work" else 2):
            box("suggested book", (min(.23, ww * .24), min(.16, dd * .35), .022),
                (-ww * .26, 0, hh + .012 + index * .025), paper_mat if index % 2 else art_mat, parent, .003)
        cylinder("suggested ceramic cup", (ww * .27, -dd * .1, hh + .045), .035, .085, accent_mat, parent)
        lamp_x, lamp_z = local_position(desk, side=ww * .27, forward=-dd * .23)
        lamp_zone = {"x_m": lamp_x, "z_m": lamp_z, "width_m": .24, "depth_m": .24, "rotation_deg": 0}
        blocked_window = any(zone["kind"] == "window" and hh + .34 > zone["sill"] and overlap(lamp_zone, zone) for zone in opening_zones(room))
        if hh + .42 < room["height_m"] - .1 and not blocked_window:
            lamp(parent, (ww * .27, dd * .23), hh, .8)
            items.append("阅读灯")
        items.extend(["书籍", "杯子"])
    # Store display metadata inside the blend; the renderer reads it after reload.
    scene["room_styling_items"] = json.dumps(list(dict.fromkeys(items)), ensure_ascii=False)
    return accessories
