"""Blender 4.5 LTS 后台脚本。使用本地模型与材质，强制 Cycles GPU。"""
import json
import math
import os
import sys
import time
from collections import Counter
from pathlib import Path

PIPELINE_VERSION = "saved-scene-v2"
SOFA_ASSET = "glam-velvet-sofa-v1"


def load_sofa_collection(bpy, root):
    """Import the packed unit-size glTF once, keeping only its instanced geometry."""
    existing = set(bpy.data.objects)
    result = bpy.ops.import_scene.gltf(filepath=str(root / "vendor/furniture/glam-velvet-sofa.glb"),
                                       import_pack_images=True)
    objects = set(bpy.data.objects) - existing
    if "FINISHED" not in result or not any(obj.type == "MESH" for obj in objects):
        raise RuntimeError("Detailed sofa GLB did not import")
    collection = bpy.data.collections.new(SOFA_ASSET)
    for obj in objects:
        if obj.type not in {"MESH", "EMPTY"}:
            raise RuntimeError("Unexpected non-furniture object in sofa GLB")
        for source in list(obj.users_collection):
            source.objects.unlink(obj)
        collection.objects.link(obj)
    return collection


def gpu_devices(bpy, requested_backend=None):
    # 实测AutoDL RTX2080Ti的OptiX在首个采样后非法访存，先以CUDA做对照。
    # 明确指定的后端不自动切换；缺设备就报错，始终禁用CPU回退。
    requested = (requested_backend or os.getenv("ROOM_CYCLES_BACKEND", "CUDA")).strip().upper()
    policies = {"CUDA": ("CUDA",), "OPTIX": ("OPTIX",), "AUTO": ("OPTIX", "CUDA")}
    if requested not in policies:
        raise ValueError("ROOM_CYCLES_BACKEND must be CUDA, OPTIX or AUTO; CPU is not supported.")
    preferences = bpy.context.preferences.addons["cycles"].preferences
    for backend in policies[requested]:
        try:
            preferences.compute_device_type = backend
            preferences.refresh_devices()
            devices = [d for d in preferences.devices if d.type == backend]
            if devices:
                for device in preferences.devices:
                    device.use = device.type == backend
                return backend, [{"name": d.name, "type": d.type} for d in devices]
        except (RuntimeError, TypeError):
            continue
    raise RuntimeError(f"No supported NVIDIA GPU detected for {requested}. CPU fallback is disabled.")


def render_saved(bpy, output, report_path, payload, settings):
    """Render only after loading the saved scene, matching the successful probe."""
    from render_worker.home_styling import HOME_REVISION
    from furniture_definitions import DEFINITIONS, model_parts
    started = time.monotonic()
    bpy.ops.wm.open_mainfile(filepath=str(output.with_suffix(".blend")), load_ui=False, use_scripts=False)
    backend, devices = gpu_devices(bpy)
    # Loading a blend replaces the scene; never keep the builder's bpy references.
    scene = bpy.context.scene
    if scene.camera is None:
        raise RuntimeError("Saved room scene has no camera")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    scene.cycles.samples = settings["samples"]
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    if hasattr(scene.cycles, "denoising_use_gpu"):
        scene.cycles.denoising_use_gpu = False
    scene.render.resolution_x, scene.render.resolution_y = settings["width"], settings["height"]
    scene.render.resolution_percentage = 100
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 2
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(output)
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    for layer in scene.view_layers:
        layer.samples = 0
    print(json.dumps({"pipeline": PIPELINE_VERSION, "stage": "render-saved", "backend": backend,
                      "devices": devices}), flush=True)
    bpy.ops.render.render(write_still=True)
    report = {"engine": "CYCLES", "used_gpu": True, "backend": backend, "devices": devices,
              "pipeline": PIPELINE_VERSION, "blender_version": bpy.app.version_string,
              "renderer_revision": HOME_REVISION,
              "elapsed_s": round(time.monotonic() - started, 2),
              "resolution": [settings["width"], settings["height"]], "samples": settings["samples"],
              "denoising": True, "adaptive_sampling": True,
              "design_goal": payload.get("design_goal", "rest"),
              "styling_items": json.loads(scene.get("room_styling_items", "[]")),
              "owned_furniture_count":len(payload.get("furniture",[])),"owned_furniture_types":dict(Counter(i["type"] for i in payload.get("furniture",[]))),
              "suppressed_suggestions":payload.get("suppressed_suggestions",[]),
              "open_furniture_version":1,"furniture_definition_revision":DEFINITIONS["version"],
              "sofa_asset_ids":[obj["room_sofa_id"] for obj in scene.objects
                                if obj.get("room_sofa_id") and obj.instance_collection
                                and obj.instance_collection.name == SOFA_ASSET],
              "simplified_furniture":[{"id":item["id"],"category":item["category"],
                  "family":item["model_spec"]["family"],"part_count":len(model_parts(item))}
                  for item in payload.get("furniture",[]) if item["type"]=="custom"],
              "camera": list(scene.camera.location), "style_id": payload["style_id"],
              "note": "家具模型按方案尺寸展示；未进行现场核验。"}
    if report["sofa_asset_ids"]:
        report.update(sofa_asset=SOFA_ASSET, sofa_credit="GlamVelvetSofa · Eric Chadwick / Wayfair, CC BY 4.0")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    import bpy
    from mathutils import Vector
    args = sys.argv[sys.argv.index("--") + 1:]
    if args and args[0] == "--probe":
        backend, devices = gpu_devices(bpy)
        report = {"backend": backend, "devices": devices, "gpu_available": True,
                  "blender_version": bpy.app.version_string}
        Path(args[1]).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return
    phase = args.pop(0) if args and args[0] in ("--build", "--render-saved") else None
    source, output, report_path = map(Path, args)
    payload = json.loads(source.read_text(encoding="utf-8"))
    # 此脚本运行在 Blender 自带 Python；不依赖宿主环境的 Pydantic。
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from render_styles import PALETTES, SETTINGS
    from render_worker.home_styling import dress_room, camera_choices
    from furniture_definitions import LEGACY_TYPES, scaled_model_parts
    settings = SETTINGS[payload["quality"]]
    if phase == "--render-saved":
        render_saved(bpy, output, report_path, payload, settings)
        return
    room, furniture = payload["room"], payload["furniture"]
    style, settings = PALETTES[payload["style_id"]], SETTINGS[payload["quality"]]
    width, depth, height = (room[k] for k in ("width_m", "depth_m", "height_m"))
    if not all(isinstance(n, (int, float)) and math.isfinite(n) for n in (width, depth, height)):
        raise ValueError("Invalid room dimensions")

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    scene.cycles.samples = settings["samples"]
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.transparent_max_bounces = 8
    scene.render.resolution_x, scene.render.resolution_y = settings["width"], settings["height"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    scene.render.filepath = str(output)
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = -.35
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (.75, .82, 1, 1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value = .16
    sky = scene.world.node_tree.nodes.new("ShaderNodeTexSky")
    sky.sky_type = "NISHITA"; sky.sun_disc = False; sky.sun_elevation = .65; sky.sun_rotation = -.8
    scene.world.node_tree.links.new(sky.outputs["Color"], scene.world.node_tree.nodes["Background"].inputs[0])

    def material(name, color, roughness=.65, texture=None):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        shader = nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*color, 1)
        shader.inputs["Roughness"].default_value = roughness
        if texture:
            coordinates = nodes.new("ShaderNodeTexCoord")
            mapping = nodes.new("ShaderNodeVectorMath"); mapping.operation = "MULTIPLY"
            mapping.inputs[1].default_value = (3, 55, 3) if texture == "wood" else (140, 140, 140)
            noise = nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 2
            noise.inputs["Detail"].default_value = 3
            ramp = nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].color = (*[c * .72 for c in color], 1)
            ramp.color_ramp.elements[1].color = (*[min(c * 1.2, 1) for c in color], 1)
            bump = nodes.new("ShaderNodeBump"); bump.inputs["Strength"].default_value = .18
            bump.inputs["Distance"].default_value = .006 if texture == "wood" else .002
            links.new(coordinates.outputs["Generated"], mapping.inputs[0])
            links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
            links.new(noise.outputs["Fac"], ramp.inputs[0])
            links.new(ramp.outputs[0], shader.inputs["Base Color"])
            links.new(noise.outputs["Fac"], bump.inputs["Height"])
            links.new(bump.outputs["Normal"], shader.inputs["Normal"])
        return mat

    wall_mat = material("mineral wall", style["wall"], .85, "plaster")
    wood = material("natural wood grain", style["wood"], .42, "wood")
    linen = material("woven linen", style["fabric"], .88, "fabric")
    cotton = material("cotton bedding", (.88, .87, .82), .9, "fabric")
    metal = material("brushed metal", style["metal"], .3)
    metal.node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = .65
    trim = material("warm painted finish", [min(c + .08, 1) for c in style["wall"]], .55)
    floor_wood = material("oak floor", (.48, .34, .20), .48, "wood")
    glass = material("window glass", (.94, .97, 1), .035)
    glass_shader = glass.node_tree.nodes["Principled BSDF"]
    glass_shader.inputs["Transmission Weight"].default_value = 1
    glass_shader.inputs["IOR"].default_value = 1.45

    def box(name, size, location, mat, parent=None, bevel=.01):
        bpy.ops.mesh.primitive_cube_add(size=1, location=location)
        obj = bpy.context.object; obj.name = name; obj.dimensions = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        if parent:
            obj.parent = parent
        obj.data.materials.append(mat)
        if bevel and min(size) > .008:
            mod = obj.modifiers.new("soft manufactured edges", "BEVEL")
            mod.width = min(bevel, min(size) / 4); mod.segments = 3
            obj.modifiers.new("weighted normals", "WEIGHTED_NORMAL")
        return obj

    # 地板分缝与程序化木纹，不下载外部付费贴图。
    box("floor foundation", (width + .2, depth + .2, .06), (0, 0, -.04), trim)
    plank_width = max(.18, width / 90)
    for row in range(math.ceil(width / plank_width)):
        left = -width / 2 + row * plank_width
        pw = min(plank_width, width / 2 - left)
        shift = .6 if row % 2 else 0
        boundaries = sorted(set([-depth / 2, depth / 2] + [
            max(-depth / 2, min(depth / 2, -depth / 2 + j * 1.2 + shift))
            for j in range(math.ceil(depth / 1.2) + 1)]))
        for low, high in zip(boundaries, boundaries[1:]):
            if high - low > .002:
                box("oak plank", (pw - .0015, high - low - .0015, .025),
                    (left + pw / 2, (low + high) / 2, -.0125), floor_wood, bevel=.0007)

    # 墙面按真实洞口分块，门窗与原项目的 offset 约定保持一致。
    def wall_box(wall, along, bottom, length, tall, thickness, mat, name):
        if wall in ("back", "front"):
            obj = box(name, (length, thickness, tall),
                      (-width / 2 + along + length / 2, (1 if wall == "back" else -1) * depth / 2, bottom + tall / 2), mat)
        else:
            obj = box(name, (thickness, length, tall),
                      ((-1 if wall == "left" else 1) * width / 2, depth / 2 - along - length / 2, bottom + tall / 2), mat)
        return obj

    def area_light(name, position, target, power, size, color=(1, .91, .78)):
        data = bpy.data.lights.new(name, "AREA"); data.energy = power; data.shape = "DISK"; data.size = size; data.color = color
        obj = bpy.data.objects.new(name, data); scene.collection.objects.link(obj); obj.location = position
        # Lighting helpers must not appear as disks through the real window glass.
        obj.visible_camera = False; obj.visible_glossy = False; obj.visible_transmission = False
        data.specular_factor = 0
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
        return obj

    for wall in ("back", "front", "left", "right"):
        length = width if wall in ("back", "front") else depth
        openings = [(o, 0.0) for o in room["doors"] if o["wall"] == wall]
        openings += [(o, o["sill_height_m"]) for o in room["windows"] if o["wall"] == wall]
        xs = sorted(set([0, length] + [v for o, _ in openings for v in (o["offset_m"], o["offset_m"] + o["width_m"])]))
        zs = sorted(set([0, height] + [v for o, sill in openings for v in (sill, sill + o["height_m"])]))
        for x0, x1 in zip(xs, xs[1:]):
            for z0, z1 in zip(zs, zs[1:]):
                middle_x, middle_z = (x0 + x1) / 2, (z0 + z1) / 2
                hole = any(o["offset_m"] < middle_x < o["offset_m"] + o["width_m"] and sill <= middle_z < sill + o["height_m"] for o, sill in openings)
                if not hole:
                    wall_box(wall, x0, z0, x1 - x0, z1 - z0, .12, wall_mat, "wall " + wall)
        for opening, sill in openings:
            offset, ow, oh = opening["offset_m"], opening["width_m"], opening["height_m"]
            for along in (offset, offset + ow - .035):
                wall_box(wall, along, sill, .035, oh, .16, trim, "opening frame")
            for bottom in (sill, sill + oh - .035):
                wall_box(wall, offset, bottom, ow, .035, .16, trim, "opening frame")
            if sill > 0 or "sill_height_m" in opening:
                pane = wall_box(wall, offset + .04, sill + .04, ow - .08, oh - .08, .012, glass, "window pane")
                p = pane.location.copy()
                area_light("soft daylight", p, (0, 0, .65), 170, max(ow, oh), (.84, .91, 1))
            else:
                wall_box(wall, offset + .04, 0, ow - .08, oh - .04, .04, wood, "closed room door")
        # 踢脚线分段，避开门洞。
        for x0, x1 in zip(xs, xs[1:]):
            if not any(sill == 0 and o["offset_m"] < (x0 + x1) / 2 < o["offset_m"] + o["width_m"] for o, sill in openings):
                wall_box(wall, x0, 0, x1 - x0, .065, .15, trim, "skirting")
    box("ceiling", (width + .2, depth + .2, .08), (0, 0, height + .04), wall_mat)
    area_light("ceiling bounced light", (0, 0, height - .07), (0, 0, 0), 35, min(width, depth) * .7)
    area_light("camera fill", (-width / 3, -depth / 3, 2.1), (0, 0, 1), 12, 2)

    # 所有物件包围在用户的家具外部宽深高内，坐标映射 x,-z,height。
    sofa_collection = None
    for item in furniture:
        w, d, h = (item[k] for k in ("width_m", "depth_m", "height_m"))
        group = bpy.data.objects.new(item["id"], None); scene.collection.objects.link(group)
        group.location = (item["x_m"], -item["z_m"], 0)
        group.rotation_euler.z = math.radians(item["rotation_deg"])
        def part(name, size, location, mat=wood, bevel=.012):
            return box(item["name"] + " " + name, size, location, mat, group, bevel)
        if item["type"] == "sofa":
            if sofa_collection is None:
                sofa_collection = load_sofa_collection(bpy, root)
            group.instance_type = "COLLECTION"
            group.instance_collection = sofa_collection
            group.scale = (w, d, h)
            group["room_sofa_id"] = item["id"]
        elif item["type"] not in LEGACY_TYPES:
            materials = {"wood":wood,"fabric":linen,"metal":metal,"trim":trim,"neutral":cotton}
            for index, shape in enumerate(scaled_model_parts(item, blender=True)):
                part("shared part " + str(index), shape["size"], shape["center"], materials[shape["material"]])
        elif item["type"] == "bed":
            part("upholstered frame", (w, d, h * .22), (0, 0, h * .18), linen, .035)
            part("headboard", (w, min(d * .05, .08), h), (0, d / 2 - min(d * .025, .04), h / 2), linen, .04)
            part("mattress", (w * .96, d * .93, h * .18), (0, 0, h * .38), cotton, .045)
            def cloth(name, ww, dd, center_y, top, mat, amplitude):
                nx, ny = 42, 40
                vertices, faces = [], []
                for j in range(ny + 1):
                    v = j / ny
                    for i in range(nx + 1):
                        u = i / nx
                        fold = amplitude * (math.sin(u * 28 + math.sin(v * 9)) * .55 + math.sin(v * 37 + u * 7) * .3)
                        edge = max(0, (abs(u - .5) - .42) / .08)
                        vertices.append(((u - .5) * ww, center_y + (v - .5) * dd, top + fold - edge * h * .065))
                for j in range(ny):
                    for i in range(nx):
                        a = j * (nx + 1) + i; faces.append((a, a + 1, a + nx + 2, a + nx + 1))
                data = bpy.data.meshes.new(name); data.from_pydata(vertices, [], faces); data.update()
                obj = bpy.data.objects.new(name, data); scene.collection.objects.link(obj); obj.parent = group
                obj.data.materials.append(mat)
                for polygon in data.polygons: polygon.use_smooth = True
                solid = obj.modifiers.new("soft fabric edge", "SOLIDIFY"); solid.thickness = .007
            cloth("soft folded duvet", w * .95, d * .68, -d * .12, h * .51, cotton, min(.018, h * .04))
            cloth("textile bed runner", w * .955, d * .26, -d * .30, h * .55, linen, min(.015, h * .03))
            for sign in (-1, 1):
                bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, location=(sign * w * .235, d * .29, h * .51))
                pillow = bpy.context.object; pillow.name = "soft sewn pillow"
                pillow.dimensions = (w * .40, d * .23, h * .13)
                bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
                pillow.parent = group
                pillow.data.materials.append(cotton)
                for polygon in pillow.data.polygons: polygon.use_smooth = True
            for sign in (-1, 1):
                for end in (-1, 1):
                    part("feet", (min(.07, w / 8), min(.07, d / 8), h * .10), (sign * w * .42, end * d * .40, h * .05), metal)
        elif item["type"] == "wardrobe":
            part("cabinet", (w, d * .94, h), (0, d * .03, h / 2), wood)
            for sign in (-1, 1):
                part("door", (w * .488, d * .045, h * .97), (sign * w * .248, -d * .465, h / 2), trim, .006)
                part("handle", (min(.012, w / 80), d * .035, h * .12), (sign * w * .035, -d * .495, h * .48), metal, .003)
        elif item["type"] == "desk":
            top = min(.045, h * .1); leg = min(.045, w * .08, d * .08)
            part("top", (w, d, top), (0, 0, h - top / 2), wood)
            for sign in (-1, 1):
                for end in (-1, 1):
                    part("leg", (leg, leg, h - top), (sign * (w - leg) / 2, end * (d - leg) / 2, (h - top) / 2), metal)
            # Independent suggested desktop accessories are added by the home-staging layer.
        elif item["type"] == "nightstand":
            part("cabinet", (w,d,h*.82), (0,0,h*.59), wood, .015)
            for z in (h*.43,h*.75):
                part("drawer", (w*.9,d*.04,h*.27), (0,-d*.48,z), trim, .006)
                part("handle", (w*.25,d*.035,h*.025), (0,-d*.4825,z), metal, .002)
            for sx in (-1,1):
                for sy in (-1,1):
                    part("feet", (w*.08,d*.08,h*.18), (sx*w*.4,sy*d*.4,h*.09),metal,.003)
        elif item["type"] == "chair":
            part("seat", (w,d*.95,h*.07), (0,-d*.025,h*.51),linen,.018)
            part("back", (w*.92,d*.08,h*.47), (0,d*.46,h*.765),linen,.02)
            for sx in (-1,1):
                for sy in (-1,1):
                    part("leg", (w*.07,d*.07,h*.475), (sx*w*.4,sy*d*.4,h*.2375),metal,.004)

    accessories = dress_room(bpy, scene, payload, {"wood": wood, "metal": metal, "trim": trim}, box, material, area_light)
    # Compare interior viewpoints to avoid a wardrobe filling the foreground. Walls remain intact.
    position, target_point = camera_choices(room, furniture, accessories, payload["viewpoint"] == "reverse", payload.get("design_goal", "rest"))
    camera_data = bpy.data.cameras.new("interior camera")
    camera = bpy.data.objects.new("interior camera", camera_data); scene.collection.objects.link(camera)
    camera.location = position
    target = Vector(target_point)
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.lens = 20; camera_data.sensor_width = 36; camera_data.clip_start = .04
    scene.camera = camera
    bpy.ops.wm.save_as_mainfile(filepath=str(output.with_suffix(".blend")))
    if phase == "--build":
        print(json.dumps({"pipeline": PIPELINE_VERSION, "stage": "scene-built"}), flush=True)
        return
    # Compatibility for direct CLI use; the service uses two separate processes.
    render_saved(bpy, output, report_path, payload, settings)


if __name__ == "__main__":
    main()
