"""Renders the board in Blender. Blender runs this file; the plugin never imports it.

    blender --background --python blender_scene.py -- scene.json output.png|.jpg|.mp4

scene.json has the plugin's settings, and "board", "glb", "samples", and "frames" for a movie.
"""
import importlib.util
import json
import math
import os
import sys

import bpy
from mathutils import Matrix, Vector

# Blender has its own module called gpu.
_spec = importlib.util.spec_from_file_location(
    "studio_gpu", os.path.join(os.path.dirname(os.path.abspath(__file__)), "gpu.py"))
board_view = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(board_view)

FPS = 24
BLUR_FSTOP = 0.2
LIGHT_DISTANCE = 13  # the board is 8 units long
# Colours are linear light. The first two are the pins of KiCad's own 3D models.
STEEL = (0.645, 0.638, 0.572), (0.778, 0.77, 0.626)
GOLD_PIN = (0.709, 0.504, 0.21)
FLOOR = (0.42, 0.44, 0.48)
GOLD, SOLDER = (0.90, 0.50, 0.13), (0.80, 0.79, 0.76)


def linear(value):
    """The colour "#rrggbb" as linear light."""
    return [(int(value[i:i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)]


def bounds(obj):
    corners = [obj.matrix_world @ Vector(v) for v in obj.bound_box]
    return [Vector([pick(c[i] for c in corners) for i in range(3)]) for pick in (min, max)]


def load_board(path):
    """Import the GLB file, centred and scaled as in gpu.camera.

    Returns the object that turns the board, the height of its lowest and highest point,
    and the board's own meshes, without the components.
    """
    bpy.ops.import_scene.gltf(filepath=path)
    bpy.context.view_layer.update()
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    own = [o for o in meshes if not (o.parent and o.parent.parent)]
    area = lambda b: (b[1].x - b[0].x) * (b[1].y - b[0].y)
    low, high = max((bounds(o) for o in own or meshes), key=area)
    scale = board_view.BOARD_UNITS / max(high.x - low.x, high.y - low.y)
    centre = Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, high.z / 2))
    ends = [(z - centre.z) * scale for o in meshes for z in (bounds(o)[0].z, bounds(o)[1].z)]
    spin = bpy.data.objects.new("spin", None)
    bpy.context.scene.collection.objects.link(spin)
    for obj in [o for o in bpy.data.objects if o.parent is None and o is not spin]:
        obj.parent = spin
        obj.matrix_parent_inverse = Matrix.Scale(scale, 4) @ Matrix.Translation(-centre)
    return spin, min(ends), max(ends), own


def set_material(material, colour, metallic=0.0, roughness=0.4):
    tree = material.node_tree
    shader = tree.nodes["Principled BSDF"]
    for link in list(shader.inputs["Alpha"].links):
        tree.links.remove(link)
    for name, value in (("Base Color", (*colour, 1)), ("Metallic", metallic),
                        ("Roughness", roughness), ("Alpha", 1)):
        shader.inputs[name].default_value = value
    return shader


def make_mask(material, colour):
    """Solder mask: a tinted film that shows the copper below it."""
    shader = set_material(material, [v ** 1.25 * 0.5 for v in colour], roughness=0.4)
    shader.inputs["Specular IOR Level"].default_value = 0.35
    shader.inputs["Coat Weight"].default_value = 0.2
    shader.inputs["Coat Roughness"].default_value = 0.25
    nodes, links = material.node_tree.nodes, material.node_tree.links
    peak = max(max(colour), 0.001)
    strength = 0.7 * min(1, peak / 0.2)  # a black mask hides more
    clear = nodes.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (*[(v / peak) ** 1.1 * strength for v in colour], 1)
    mix = nodes.new("ShaderNodeMixShader")
    mix.inputs[0].default_value = 0.62
    end = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(shader.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], end.inputs["Surface"])


def make_materials(own):
    """KiCad's file has all components as rough metal, so guess from the colours.

    Returns the material of the pads.
    """
    board = {m for o in own for m in o.data.materials}
    near = lambda a, b: all(abs(x - y) < 0.03 for x, y in zip(a, b))
    pads = None
    for material in bpy.data.materials:
        shader = material.node_tree and material.node_tree.nodes.get("Principled BSDF")
        if not shader:
            continue
        colour = list(shader.inputs["Base Color"].default_value)[:3]
        rough = shader.inputs["Roughness"].default_value
        if material in board:
            if shader.inputs["Metallic"].default_value > 0.5:
                if colour[2] < 0.1:
                    set_material(material, GOLD, 1, 0.28)
                else:
                    set_material(material, SOLDER, 1, 0.32)
                    pads = material
            elif rough > 0.85:  # printed text
                set_material(material, colour, roughness=0.6)
            elif rough > 0.7:  # the board's core
                set_material(material, [v * 0.6 for v in colour], roughness=0.7)
            else:
                make_mask(material, colour)
        elif any(near(colour, c) for c in STEEL):
            set_material(material, colour, 1, 0.25)
        elif near(colour, GOLD_PIN):
            set_material(material, GOLD, 1, 0.2)
        else:
            set_material(material, [max(v, 0.012) for v in colour], roughness=0.5 if max(colour) < 0.08 else 0.4)
    return pads


def gild(own, material, board):
    """Make pads without solder paste gold. KiCad puts all pads in one grey mesh."""
    try:
        pads = board_view.read_pads(board)
    except (OSError, ValueError):
        return
    if not pads or not material:
        return
    pasted = {}
    for x, y, front, paste in pads:
        if paste:
            pasted.setdefault((int(x), int(y), front), []).append((x, y))
    gold = material.copy()
    set_material(gold, GOLD, 1, 0.28)
    for obj in own:
        mesh = obj.data
        if material not in list(mesh.materials):
            continue
        # Find the separate pieces: vertices joined by a face have the same root.
        root = list(range(len(mesh.vertices)))

        def find(v):
            while root[v] != v:
                root[v] = root[root[v]]
                v = root[v]
            return v

        for face in mesh.polygons:
            first = find(face.vertices[0])
            for v in face.vertices[1:]:
                root[find(v)] = first
        boxes = {}
        for number, vertex in enumerate(mesh.vertices):
            p = obj.matrix_world @ vertex.co  # called before the board is scaled: metres
            x, y = p.x * 1000, -p.y * 1000
            b = boxes.setdefault(find(number), [x, x, y, y, p.z])
            b[:] = min(b[0], x), max(b[1], x), min(b[2], y), max(b[3], y), max(b[4], p.z)

        def has_paste(b):
            x0, x1, y0, y1, z = b
            if x1 - x0 > 20 or y1 - y0 > 20:
                return False
            return any(x0 <= x <= x1 and y0 <= y <= y1
                       for i in range(int(x0), int(x1) + 1) for j in range(int(y0), int(y1) + 1)
                       for x, y in pasted.get((i, j, z > 0.0007), ()))

        plain = {r for r, b in boxes.items() if not has_paste(b)}
        mesh.materials.append(gold)
        for face in mesh.polygons:
            if find(face.vertices[0]) in plain:
                face.material_index = len(mesh.materials) - 1


def place_camera(s, camera):
    """The same view as kicad-cli."""
    aspect = s["width"] / s["height"]
    _, v = board_view.camera(s, (0, 0, 0), 1, aspect)
    view = Matrix([[v[col * 4 + row] for col in range(4)] for row in range(4)])
    to_glb = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
    camera.matrix_world = (view @ to_glb).inverted()
    distance = board_view.DISTANCE / max(board_view.MIN_ZOOM, s["zoom"] / 100)
    camera.data.dof.focus_distance = distance  # the middle of the board
    camera.data.ortho_scale = 2 * distance * board_view.HALF_VIEW


def add_camera(s, scene):
    data = bpy.data.cameras.new("camera")
    camera = scene.camera = bpy.data.objects.new("camera", data)
    scene.collection.objects.link(camera)
    data.sensor_fit, data.angle = "VERTICAL", math.radians(45)
    data.clip_start, data.clip_end = 0.1, 500
    if not s["perspective"]:
        data.type = "ORTHO"
    place_camera(s, camera)
    return camera


def add_lights(s, scene, eye):
    """Large soft lights. They stay still while the board turns."""
    lights = s["lights"]

    def add(name, direction, size, share=1.0):
        level, colour = lights[name]
        if not level:
            return
        data = bpy.data.lights.new(name, "AREA")
        data.shape, data.size = "DISK", size
        data.energy = (math.pi * LIGHT_DISTANCE) ** 2 * level / 100 * share
        data.color = linear(colour)
        light = bpy.data.objects.new(name, data)
        scene.collection.objects.link(light)
        direction = Vector(direction).normalized()
        light.location = direction * LIGHT_DISTANCE
        light.rotation_mode = "QUATERNION"
        light.rotation_quaternion = direction.to_track_quat("Z", "Y")

    add("top", (0, 0, 1), 12)
    add("bottom", (0, 0, -1), 12)
    height = math.radians(lights["elevation"])
    start = math.atan2(eye.y, eye.x) if abs(eye.x) + abs(eye.y) > 0.01 else -math.pi / 2
    # Uneven, so that edges and pins get some shape.
    for turn, share in ((60, 0.9), (140, 0.7), (220, 1.3), (300, 0.45)):
        a = start + math.radians(turn)
        add("side", (math.cos(height) * math.cos(a), math.cos(height) * math.sin(a),
                     math.copysign(math.sin(height), eye.z)), 9, share)
    add("camera", eye, 3)
    world = scene.world = bpy.data.worlds.new("world")
    world.use_nodes = True
    sky = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    sky.inputs[0].default_value, sky.inputs[1].default_value = (0.75, 0.8, 0.9, 1), 0.3


def add_floor(height, colour, catcher):
    bpy.ops.mesh.primitive_plane_add(size=400, location=(0, 0, height))
    floor = bpy.context.object
    material = bpy.data.materials.new("floor")
    material.use_nodes = True
    set_material(material, colour, roughness=0.55)
    floor.data.materials.append(material)
    floor.is_shadow_catcher = catcher


def use_gpu(scene):
    """Use the graphics card if Cycles supports it, else the CPU."""
    settings = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"):
        try:
            settings.compute_device_type = kind
            settings.get_devices()
        except (TypeError, ValueError):
            continue
        if any(d.type == kind for d in settings.devices):
            for device in settings.devices:
                device.use = device.type == kind
            scene.cycles.device = "GPU"
            scene.cycles.denoising_use_gpu = True  # off by default, and slower on the CPU
            return


def main(config, output):
    with open(config, encoding="utf-8") as f:
        s = json.load(f)
    movie = output.endswith(".mp4")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, render, cycles = bpy.context.scene, bpy.context.scene.render, bpy.context.scene.cycles
    render.engine = "CYCLES"
    spin, lowest, highest, own = load_board(s["glb"])
    pads = make_materials(own)
    gild(own, pads, s["board"])
    camera = add_camera(s, scene)
    eye = camera.matrix_world.translation
    add_lights(s, scene, eye)
    see_through = s["background"] == "transparent" and not movie
    render.film_transparent = see_through
    if not see_through or s["floor"]:
        colour = linear(s["background_colour"]) if s["background"] == "colour" else FLOOR
        add_floor(lowest - 0.05 if eye.z >= 0 else highest + 0.05, colour, see_through)

    use_gpu(scene)
    cycles.samples, cycles.use_adaptive_sampling, cycles.adaptive_threshold = s["samples"], True, 0.02
    cycles.transparent_max_bounces = 16
    cycles.use_denoising, cycles.denoiser = True, "OPENIMAGEDENOISE"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    render.resolution_x, render.resolution_y, render.resolution_percentage = s["width"], s["height"], 100
    render.filepath = output
    image = render.image_settings
    frames = s["frames"] if movie else 1

    def report(*_):
        print("Rendering: %d %%" % (100 * scene.frame_current // frames), flush=True)

    bpy.app.handlers.render_post.append(report)
    if movie:
        render.use_persistent_data = True  # keep the board loaded between frames
        render.fps, scene.frame_start, scene.frame_end = FPS, 1, frames
        spin.rotation_mode = "XYZ"

        moving = s["turn_style"] == "cinematic"
        if moving and s["perspective"]:
            # The scene is much larger than a real board, so this is only a light blur.
            camera.data.dof.use_dof, camera.data.dof.aperture_fstop = True, BLUR_FSTOP

        def turn(current, *_):
            part = (current.frame_current - 1) / frames
            spin.rotation_euler.z = 2 * math.pi * part
            if moving:
                place_camera(board_view.cinematic(s, part), camera)

        bpy.app.handlers.frame_change_pre.append(turn)
        if hasattr(image, "media_type"):  # Blender 5
            image.media_type = "VIDEO"
        image.file_format = "FFMPEG"
        render.ffmpeg.format, render.ffmpeg.codec = "MPEG4", "H264"
        render.ffmpeg.constant_rate_factor = "HIGH"
        bpy.ops.render.render(animation=True)
    else:
        scene.frame_set(1)
        image.file_format = "PNG" if output.endswith(".png") else "JPEG"
        image.color_mode, image.quality = "RGBA" if see_through else "RGB", 95 if image.file_format == "JPEG" else 15
        bpy.ops.render.render(write_still=True)


main(*sys.argv[sys.argv.index("--") + 1:])
