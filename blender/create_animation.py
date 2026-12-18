"""
Cow vs Chicken Roast Battle — version 2

Procedural 2D pencil animation for Blender 4.x with character acting,
word-timed mouth shapes, camera-relative captions, and an edge-tts-generated
dialogue timeline.

All artwork is authored in the world XY plane. The orthographic camera is at
positive Z looking down -Z. The script does not render; GitHub Actions renders
the saved blend file so local compute remains unnecessary.
"""

import bpy
import json
import math
import random
import re
from pathlib import Path

SEED = 42
random.seed(SEED)

ROOT_DIR = Path(__file__).resolve().parents[1]
EPISODE_PATH = ROOT_DIR / "episode.json"
TIMING_PATH = ROOT_DIR / "output" / "audio" / "timing.json"
OUTPUT_BLEND = "/tmp/cow_chicken.blend"
FPS = 12
FRAME_START = 1
FRAME_END = 240  # replaced by the generated audio timeline in main()

PAPER = (0.965, 0.949, 0.900, 1.0)
INK = (0.075, 0.070, 0.064, 1.0)
MID = (0.29, 0.27, 0.24, 1.0)
LIGHT = (0.63, 0.60, 0.54, 1.0)
PALE = (0.88, 0.85, 0.78, 1.0)
WHITE = (0.995, 0.985, 0.95, 1.0)

BASES = {}
_POLYGON_LAYER = 0
_MATERIAL_CACHE = {}

# ---------------------------------------------------------------------------
# Timeline loading
# ---------------------------------------------------------------------------

def load_episode():
    with open(EPISODE_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


def estimate_words(line, duration):
    """Fallback word timings used only when scene generation is smoke-tested
    before the cloud audio pass has produced timing.json."""
    tokens = line.split()
    if not tokens:
        return []
    usable = max(0.2, duration - 0.15)
    step = usable / len(tokens)
    words = []
    cursor = 0.06
    for token in tokens:
        end = min(duration, cursor + step * 0.86)
        words.append({"text": token, "start": round(cursor, 4), "end": round(end, 4)})
        cursor += step
    return words


def fallback_timeline():
    """Approximate the edge-tts timeline for local Blender smoke tests."""
    episode = load_episode()
    fps = int(episode.get("fps", FPS))
    shots = []
    cursor = 1
    for source in episode["shots"]:
        shot = dict(source)
        words = shot["line"].split()
        estimated_duration = max(1.15, 0.34 * len(words) + 0.38)
        speech_frames = max(1, int(math.ceil(estimated_duration * fps)))
        lead = int(shot.get("lead_frames", 7))
        tail = int(shot.get("tail_frames", 10))
        length = lead + speech_frames + tail
        shot["start_frame"] = cursor
        shot["speech_start_frame"] = cursor + lead
        shot["speech_end_frame"] = shot["speech_start_frame"] + speech_frames - 1
        shot["end_frame"] = cursor + length - 1
        shot["audio_duration"] = estimated_duration
        shot["words"] = estimate_words(shot["line"], estimated_duration)
        shots.append(shot)
        cursor = shot["end_frame"] + 1
    frame_end = cursor - 1
    return {
        "fps": fps,
        "frame_end": frame_end,
        "duration": frame_end / fps,
        "shots": shots,
        "fallback": True,
    }


def load_timeline():
    if TIMING_PATH.exists():
        with open(TIMING_PATH, "r", encoding="utf-8") as handle:
            timeline = json.load(handle)
        if int(timeline.get("fps", FPS)) == FPS and timeline.get("shots"):
            return timeline
    return fallback_timeline()

# ---------------------------------------------------------------------------
# Blender helpers
# ---------------------------------------------------------------------------

def set_interpolation(obj, interpolation='BEZIER'):
    if not obj or not obj.animation_data or not obj.animation_data.action:
        return
    try:
        for fc in obj.animation_data.action.fcurves:
            for key in fc.keyframe_points:
                key.interpolation = interpolation
                if interpolation == 'BEZIER':
                    key.handle_left_type = 'AUTO_CLAMPED'
                    key.handle_right_type = 'AUTO_CLAMPED'
    except (AttributeError, RuntimeError, TypeError):
        pass


def make_material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    try:
        emission = nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = color
        emission.inputs["Strength"].default_value = 1.0
        links.new(emission.outputs[0], output.inputs[0])
    except RuntimeError:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = 1.0
        bsdf.inputs["Metallic"].default_value = 0.0
        links.new(bsdf.outputs[0], output.inputs[0])
    return mat


def assign_material(obj, material):
    if isinstance(material, (tuple, list)):
        color = tuple(float(v) for v in material)
        key = tuple(round(v, 5) for v in color)
        if key not in _MATERIAL_CACHE:
            _MATERIAL_CACHE[key] = make_material(
                "Procedural_%02d" % len(_MATERIAL_CACHE), color
            )
        material = _MATERIAL_CACHE[key]
    if hasattr(obj.data, "materials"):
        obj.data.materials.clear()
        obj.data.materials.append(material)
    return obj


def make_empty(name, location=(0, 0, 0), parent=None):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.empty_display_type = 'PLAIN_AXES'
    obj.empty_display_size = 0.15
    obj.location = location
    if parent:
        obj.parent = parent
    return obj


def stroke(name, points, material=INK, radius=0.018, parent=None,
           cyclic=False, duplicate=True, duplicate_offset=0.018,
           duplicate_radius=0.009, variable_width=True):
    """Create an irregular graphite polyline plus a lighter construction pass."""
    if len(points) < 2:
        return None

    def create_curve(obj_name, pts, mat, bevel, width_seed=0):
        cu = bpy.data.curves.new(obj_name + "_Curve", 'CURVE')
        cu.dimensions = '3D'
        cu.resolution_u = 1
        cu.bevel_depth = bevel
        cu.bevel_resolution = 0
        spline = cu.splines.new('POLY')
        spline.points.add(len(pts) - 1)
        for index, (point, co) in enumerate(zip(spline.points, pts)):
            point.co = (co[0], co[1], co[2] if len(co) > 2 else 0.0, 1.0)
            if variable_width:
                point.radius = 0.86 + 0.16 * math.sin(index * 1.73 + width_seed)
            else:
                point.radius = 1.0
        spline.use_cyclic_u = cyclic
        ob = bpy.data.objects.new(obj_name, cu)
        bpy.context.collection.objects.link(ob)
        assign_material(ob, mat)
        if parent:
            ob.parent = parent
        return ob

    pts = [(p[0], p[1], p[2] if len(p) > 2 else 0.0) for p in points]
    main = create_curve(name, pts, material, radius, random.random() * 4.0)

    if duplicate:
        dx = random.uniform(-duplicate_offset, duplicate_offset)
        dy = random.uniform(-duplicate_offset, duplicate_offset)
        shifted = [(x + dx, y + dy, z - 0.006) for x, y, z in pts]
        create_curve(name + "_ghost", shifted, LIGHT, duplicate_radius,
                     random.random() * 4.0)
    return main


def polygon(name, points, fill_material, parent=None, outline=True,
            outline_material=INK, outline_radius=0.022, hatch=False):
    """Flat filled polygon mesh in XY with a rough pencil contour."""
    global _POLYGON_LAYER
    verts = [(x, y, 0.0) for x, y in points]
    faces = [tuple(range(len(verts)))]
    mesh = bpy.data.meshes.new(name + "_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(fill_material)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    _POLYGON_LAYER += 1
    obj.location.z = min(_POLYGON_LAYER * 0.00035, 0.025)
    if parent:
        obj.parent = parent

    if outline:
        outline_pts = [(x, y, 0.035) for x, y in points]
        stroke(name + "_Outline", outline_pts, outline_material,
               outline_radius, parent=parent, cyclic=True)

    if hatch:
        min_x = min(p[0] for p in points)
        max_x = max(p[0] for p in points)
        min_y = min(p[1] for p in points)
        max_y = max(p[1] for p in points)
        count = max(4, int((max_x - min_x) * 4.5))
        for i in range(count):
            x = min_x + (i + 0.5) * (max_x - min_x) / count
            y = min_y + (i % 4) * 0.105
            stroke(name + "_hatch_%02d" % i,
                   [(x, y, 0.045), (x + 0.12, y + 0.18, 0.045)],
                   LIGHT, 0.0065, parent=parent, duplicate=False)
    return obj


def ellipse_points(cx, cy, rx, ry, count=32, wobble=0.025, phase=0.0):
    pts = []
    for i in range(count):
        angle = 2.0 * math.pi * i / count
        wobble_scale = (1.0 + wobble * math.sin(3 * angle + phase) +
                        wobble * 0.45 * math.sin(7 * angle + phase))
        pts.append((cx + math.cos(angle) * rx * wobble_scale,
                    cy + math.sin(angle) * ry * wobble_scale,
                    0.0))
    return pts


def ellipse(name, cx, cy, rx, ry, fill, parent=None, radius=0.018,
            material=INK, hatch=False):
    pts = ellipse_points(cx, cy, rx, ry)
    return polygon(name, [(p[0], p[1]) for p in pts], fill,
                   parent=parent, outline=True,
                   outline_material=material, outline_radius=radius,
                   hatch=hatch)


def add_text(name, body, location, size, material=INK, align='CENTER',
             parent=None):
    cu = bpy.data.curves.new(name + "_Font", 'FONT')
    cu.body = body
    cu.size = size
    cu.align_x = align
    cu.align_y = 'CENTER'
    cu.extrude = 0.0
    cu.resolution_u = 2
    obj = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    assign_material(obj, material)
    if parent:
        obj.parent = parent
    return obj


def key_scale(obj, frame, scale):
    obj.scale = scale
    obj.keyframe_insert(data_path="scale", frame=frame)


def animate_scale(obj, keys):
    for frame, scale in keys:
        key_scale(obj, frame, scale)
    set_interpolation(obj)


def animate_rotation(obj, keys):
    for frame, angle in keys:
        obj.rotation_euler[2] = angle
        obj.keyframe_insert(data_path="rotation_euler", frame=frame)
    set_interpolation(obj)


def animate_location(obj, keys):
    for frame, location in keys:
        obj.location = location
        obj.keyframe_insert(data_path="location", frame=frame)
    set_interpolation(obj)


def register_base(obj):
    BASES[obj.name] = (
        tuple(obj.location),
        tuple(obj.rotation_euler),
        tuple(obj.scale),
    )


def register_many(*objects):
    for obj in objects:
        if obj:
            register_base(obj)


def pose_object(obj, frame, loc_offset=None, rot_z=None, scale=None):
    """Keyframe a rig control relative to its construction-time transform."""
    if obj.name not in BASES:
        register_base(obj)
    base_loc, base_rot, base_scale = BASES[obj.name]
    if loc_offset is not None:
        obj.location = tuple(base_loc[i] + loc_offset[i] for i in range(3))
        obj.keyframe_insert(data_path="location", frame=frame)
    if rot_z is not None:
        obj.rotation_euler[2] = base_rot[2] + rot_z
        obj.keyframe_insert(data_path="rotation_euler", frame=frame)
    if scale is not None:
        if isinstance(scale, (int, float)):
            scale = (scale, scale, scale)
        obj.scale = scale
        obj.keyframe_insert(data_path="scale", frame=frame)
    set_interpolation(obj)


def hide_show_key(obj, frame, visible, amount=1.0):
    if visible:
        key_scale(obj, frame, (amount, amount, 1.0))
    else:
        key_scale(obj, frame, (0.001, 0.001, 1.0))


def reveal_object(obj, start, end, amount=1.0):
    """Pop a caption object in for an inclusive frame interval."""
    hide_show_key(obj, 1, False)
    if start > 1:
        hide_show_key(obj, start, False)
    hide_show_key(obj, min(start + 1, end), True, amount)
    hide_show_key(obj, end, True, amount)
    if end < FRAME_END:
        hide_show_key(obj, end + 1, False)
    set_interpolation(obj, 'BEZIER')

# ---------------------------------------------------------------------------
# Scene and paper treatment
# ---------------------------------------------------------------------------

def clear_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)


def setup_scene():
    scene = bpy.context.scene
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
    except (TypeError, ValueError):
        scene.render.engine = 'BLENDER_EEVEE'
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 16

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.frame_start = FRAME_START
    scene.frame_end = FRAME_END
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.film_transparent = False
    scene.render.filepath = '/tmp/frames/frame_'
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 2
    scene.render.use_file_extension = True
    scene.render.use_overwrite = True
    scene.render.use_compositing = False
    scene.render.use_sequencer = False

    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'Medium High Contrast'
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.world.color = (0.8, 0.8, 0.8)

    mats = {
        "paper": make_material("Warm Paper", PAPER),
        "ink": make_material("Graphite", INK),
        "mid": make_material("Soft Graphite", MID),
        "light": make_material("Construction Pencil", LIGHT),
        "pale": make_material("Pale Fill", PALE),
        "white": make_material("Chalk White", WHITE),
    }

    polygon("Paper_Backdrop",
            [(-30, -20), (30, -20), (30, 20), (-30, 20)],
            mats["paper"], outline=False)

    # Deterministic paper flecks and fibers; fixed in space, never animated.
    for i in range(210):
        x = random.uniform(-8.2, 8.2)
        y = random.uniform(-4.7, 4.7)
        if i % 5 == 0:
            length = random.uniform(0.025, 0.070)
            angle = random.uniform(0, math.pi)
            pts = [(x, y, -0.01),
                   (x + math.cos(angle) * length,
                    y + math.sin(angle) * length, -0.01)]
            stroke("Paper_Fiber_%03d" % i, pts, LIGHT, 0.0022, duplicate=False)
        else:
            radius = random.uniform(0.0025, 0.008)
            fleck = ellipse_points(x, y, radius, radius * 0.65,
                                   count=7, wobble=0.1)
            stroke("Paper_Grain_%03d" % i, fleck, LIGHT, 0.0021,
                   duplicate=False, cyclic=True)

    stroke("Ground_Line", [(-6.15, -1.78, 0.02), (6.15, -1.78, 0.02)],
           MID, 0.018, duplicate=True)
    for i in range(26):
        x = -5.95 + i * 0.47
        y = -1.82 + random.uniform(-0.025, 0.025)
        stroke("Grass_%02d" % i,
               [(x, y, 0.025), (x + 0.07, y + 0.12, 0.025)],
               LIGHT, 0.0075, duplicate=False)

    cam_data = bpy.data.cameras.new("Sketch_Camera")
    cam = bpy.data.objects.new("Sketch_Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (0.0, 0.0, 20.0)
    cam.rotation_euler = (0.0, 0.0, 0.0)
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 12.0
    cam.data.lens = 50
    scene.camera = cam

    light_data = bpy.data.lights.new("Soft_Fill", type='AREA')
    light_data.energy = 250
    light_data.size = 12
    light_obj = bpy.data.objects.new("Soft_Fill", light_data)
    bpy.context.collection.objects.link(light_obj)
    light_obj.location = (0, 0, 10)

    return scene, cam, mats

# ---------------------------------------------------------------------------
# Rigged character builders
# ---------------------------------------------------------------------------

def create_eye(prefix, x, y, rx, ry, head, face_material, mats,
               pupil_offset=(0.03, -0.02)):
    pivot = make_empty(prefix + "_Pivot", (x, y, 0.0), head)
    ellipse(prefix + "_White", 0.0, 0.0, rx, ry, mats["white"],
            pivot, radius=0.013)
    pupil = ellipse(prefix + "_Pupil", pupil_offset[0], pupil_offset[1],
                    rx * 0.38, ry * 0.45, mats["ink"], pivot,
                    radius=0.005, material=INK)
    # Small chalk catchlight makes gaze direction easier to read.
    ellipse(prefix + "_Catchlight", pupil_offset[0] - rx * 0.10,
            pupil_offset[1] + ry * 0.12, rx * 0.075, ry * 0.07,
            mats["white"], pivot, radius=0.002, material=WHITE)

    lid = make_empty(prefix + "_UpperLid", (0.0, ry * 0.76, 0.04), pivot)
    lid_points = [
        (-rx * 0.98, 0.0), (-rx * 0.70, -ry * 0.48),
        (0.0, -ry * 1.03), (rx * 0.70, -ry * 0.48),
        (rx * 0.98, 0.0), (0.0, ry * 0.16),
    ]
    polygon(prefix + "_LidCover", lid_points, face_material,
            lid, outline=False)
    stroke(prefix + "_LidLine",
           [(-rx * 0.90, -ry * 0.05, 0.055),
            (-rx * 0.35, -ry * 0.52, 0.055),
            (0.0, -ry * 0.90, 0.055),
            (rx * 0.35, -ry * 0.52, 0.055),
            (rx * 0.90, -ry * 0.05, 0.055)],
           MID, 0.008, parent=lid, duplicate=False)
    lid.scale = (1.0, 0.04, 1.0)
    return pivot, pupil, lid


def create_brow(prefix, x, y, width, head):
    pivot = make_empty(prefix + "_Pivot", (x, y, 0.05), head)
    stroke(prefix,
           [(-width * 0.5, -0.015, 0.02), (0.0, 0.055, 0.02),
            (width * 0.5, -0.005, 0.02)],
           INK, 0.031, parent=pivot, duplicate=True, duplicate_radius=0.010)
    return pivot


def make_mouth_group(name, parent):
    group = make_empty(name, (0.0, 0.0, 0.0), parent)
    group.scale = (0.001, 0.001, 1.0)
    return group


def create_cow_mouths(head, mats):
    anchor = make_empty("Cow_Mouth_Rig", (0.0, -0.43, 0.11), head)
    mouths = {}

    closed = make_mouth_group("Cow_Mouth_Closed_Rig", anchor)
    stroke("Cow_Mouth_Closed",
           [(-0.23, 0.00, 0.06), (0.0, -0.045, 0.06),
            (0.23, 0.00, 0.06)],
           INK, 0.025, parent=closed)
    mouths["closed"] = closed

    open_group = make_mouth_group("Cow_Mouth_Open_Rig", anchor)
    ellipse("Cow_Mouth_Open", 0.0, -0.01, 0.16, 0.095,
            mats["mid"], open_group, radius=0.016)
    mouths["open"] = open_group

    wide = make_mouth_group("Cow_Mouth_Wide_Rig", anchor)
    ellipse("Cow_Mouth_Wide", 0.0, -0.02, 0.245, 0.165,
            mats["mid"], wide, radius=0.018)
    ellipse("Cow_Tongue", 0.0, -0.105, 0.10, 0.045,
            mats["pale"], wide, radius=0.007)
    mouths["wide"] = wide

    smirk = make_mouth_group("Cow_Mouth_Smirk_Rig", anchor)
    stroke("Cow_Mouth_Smirk",
           [(-0.20, -0.035, 0.06), (0.02, -0.035, 0.06),
            (0.24, 0.055, 0.06)],
           INK, 0.027, parent=smirk)
    mouths["smirk"] = smirk

    smile = make_mouth_group("Cow_Mouth_Smile_Rig", anchor)
    stroke("Cow_Mouth_Smile",
           [(-0.24, 0.015, 0.06), (0.0, -0.075, 0.06),
            (0.24, 0.015, 0.06)],
           INK, 0.028, parent=smile)
    mouths["smile"] = smile

    closed.scale = (1.0, 1.0, 1.0)
    return anchor, mouths


def create_chicken_mouths(head, mats):
    anchor = make_empty("Chicken_Beak_Rig", (0.0, -0.08, 0.12), head)

    # Upper beak remains anchored; lower shapes articulate beneath it.
    polygon("Chicken_Upper_Beak",
            [(-0.22, 0.03), (0.22, 0.03), (0.0, -0.12)],
            mats["pale"], anchor, outline_radius=0.021)

    mouths = {}
    closed = make_mouth_group("Chicken_Beak_Closed_Rig", anchor)
    stroke("Chicken_Beak_Closed",
           [(-0.18, -0.075, 0.065), (0.0, -0.135, 0.065),
            (0.18, -0.075, 0.065)],
           INK, 0.029, parent=closed)
    mouths["closed"] = closed

    open_group = make_mouth_group("Chicken_Beak_Open_Rig", anchor)
    polygon("Chicken_Lower_Beak_Open",
            [(-0.14, -0.07), (0.14, -0.07), (0.0, -0.225)],
            mats["pale"], open_group, outline_radius=0.018)
    polygon("Chicken_Beak_Shadow_Open",
            [(-0.08, -0.085), (0.08, -0.085), (0.0, -0.17)],
            mats["mid"], open_group, outline=False)
    mouths["open"] = open_group

    wide = make_mouth_group("Chicken_Beak_Wide_Rig", anchor)
    polygon("Chicken_Lower_Beak_Wide",
            [(-0.18, -0.07), (0.18, -0.07), (0.0, -0.34)],
            mats["pale"], wide, outline_radius=0.020)
    polygon("Chicken_Beak_Shadow_Wide",
            [(-0.11, -0.09), (0.11, -0.09), (0.0, -0.265)],
            mats["mid"], wide, outline=False)
    mouths["wide"] = wide

    smirk = make_mouth_group("Chicken_Beak_Smirk_Rig", anchor)
    stroke("Chicken_Beak_Smirk",
           [(-0.16, -0.08, 0.065), (0.02, -0.10, 0.065),
            (0.20, -0.015, 0.065)],
           INK, 0.029, parent=smirk)
    mouths["smirk"] = smirk

    smile = make_mouth_group("Chicken_Beak_Smile_Rig", anchor)
    stroke("Chicken_Beak_Smile",
           [(-0.18, -0.055, 0.065), (0.0, -0.15, 0.065),
            (0.18, -0.055, 0.065)],
           INK, 0.027, parent=smile)
    mouths["smile"] = smile

    closed.scale = (1.0, 1.0, 1.0)
    return anchor, mouths


def create_cow(mats):
    root = make_empty("COW_ROOT", (-2.65, -0.12, 0.25))
    body_root = make_empty("Cow_Body_Control", (0, 0, 0), root)
    torso = make_empty("Cow_Torso_Deform", (0, 0, 0), body_root)
    head = make_empty("Cow_Head_Control", (0.0, 0.92, 0.0), root)

    ellipse("Cow_Body", 0.0, -0.48, 0.88, 0.76, mats["pale"],
            torso, radius=0.027, hatch=True)
    polygon("Cow_Patch_Left",
            [(-0.66, -0.22), (-0.52, 0.02), (-0.25, 0.05),
             (-0.16, -0.19), (-0.32, -0.48), (-0.58, -0.46)],
            mats["mid"], torso, outline=False)
    polygon("Cow_Patch_Right",
            [(0.22, -0.58), (0.38, -0.31), (0.68, -0.34),
             (0.76, -0.63), (0.57, -0.88), (0.31, -0.83)],
            mats["mid"], torso, outline=False)
    # Loose construction curves keep the torso from looking like vector art.
    stroke("Cow_Chest_Construction",
           [(-0.55, -0.12, 0.055), (-0.18, -0.02, 0.055),
            (0.28, -0.10, 0.055)],
           LIGHT, 0.008, parent=torso, duplicate=False)

    legs = {}
    for side, x in (("Left", -0.43), ("Right", 0.43)):
        pivot = make_empty("Cow_" + side + "_Leg_Control", (x, -0.98, 0.02), body_root)
        polygon("Cow_" + side + "_Leg",
                [(-0.15, 0.02), (0.13, 0.02),
                 (0.15, -0.55), (-0.12, -0.55)],
                mats["pale"], pivot, outline=True, outline_radius=0.018)
        stroke("Cow_" + side + "_Hoof",
               [(-0.15, -0.48, 0.055), (0.16, -0.48, 0.055)],
               INK, 0.026, parent=pivot)
        legs[side.lower()] = pivot

    stroke("Cow_Tail", [(0.77, -0.28, 0.04), (1.05, -0.12, 0.04),
                        (1.20, -0.34, 0.04), (1.14, -0.48, 0.04)],
           INK, 0.025, parent=torso)
    stroke("Cow_Tail_Tuft", [(1.10, -0.44, 0.05), (1.24, -0.55, 0.05),
                             (1.28, -0.40, 0.05)],
           MID, 0.018, parent=torso)

    ellipse("Cow_Head", 0.0, 0.12, 0.86, 0.78, mats["pale"],
            head, radius=0.028)
    polygon("Cow_Left_Ear",
            [(-0.66, 0.48), (-1.16, 0.72), (-1.02, 0.28),
             (-0.66, 0.20)],
            mats["pale"], head, outline_radius=0.022)
    polygon("Cow_Right_Ear",
            [(0.66, 0.48), (1.16, 0.72), (1.02, 0.28),
             (0.66, 0.20)],
            mats["pale"], head, outline_radius=0.022)
    polygon("Cow_Left_Horn",
            [(-0.48, 0.72), (-0.58, 1.12), (-0.30, 0.91)],
            mats["pale"], head, outline_radius=0.022)
    polygon("Cow_Right_Horn",
            [(0.48, 0.72), (0.58, 1.12), (0.30, 0.91)],
            mats["pale"], head, outline_radius=0.022)
    polygon("Cow_Forehead_Patch",
            [(-0.22, 0.75), (-0.08, 0.91), (0.22, 0.82),
             (0.33, 0.54), (0.10, 0.43), (-0.18, 0.51)],
            mats["mid"], head, outline=False)

    eye_data = []
    for side, x in (("Left", -0.34), ("Right", 0.34)):
        eye_data.append(create_eye(
            "Cow_" + side + "_Eye", x, 0.28, 0.19, 0.23,
            head, mats["pale"], mats,
            pupil_offset=(0.035, -0.025),
        ))

    brows = {
        "left": create_brow("Cow_Left_Eyebrow", -0.34, 0.59, 0.39, head),
        "right": create_brow("Cow_Right_Eyebrow", 0.34, 0.59, 0.39, head),
    }

    ellipse("Cow_Muzzle", 0.0, -0.28, 0.53, 0.34, mats["pale"],
            head, radius=0.022)
    for x in (-0.22, 0.22):
        ellipse("Cow_Nostril", x, -0.20, 0.055, 0.075, mats["mid"],
                head, radius=0.008)
    stroke("Cow_Muzzle_Construction",
           [(-0.34, -0.39, 0.055), (0.0, -0.46, 0.055),
            (0.34, -0.39, 0.055)],
           LIGHT, 0.007, parent=head, duplicate=False)

    mouth_anchor, mouths = create_cow_mouths(head, mats)

    rig = {
        "root": root,
        "body": body_root,
        "torso": torso,
        "head": head,
        "legs": legs,
        "eyes": [item[0] for item in eye_data],
        "pupils": [item[1] for item in eye_data],
        "lids": [item[2] for item in eye_data],
        "brows": brows,
        "mouth_anchor": mouth_anchor,
        "mouths": mouths,
        "species": "cow",
    }
    register_many(root, body_root, torso, head, legs["left"], legs["right"],
                  brows["left"], brows["right"], mouth_anchor,
                  *rig["eyes"], *rig["pupils"])
    return rig


def create_chicken(mats):
    root = make_empty("CHICKEN_ROOT", (2.65, -0.12, 0.35))
    body_root = make_empty("Chicken_Body_Control", (0, 0, 0), root)
    torso = make_empty("Chicken_Torso_Deform", (0, 0, 0), body_root)
    head = make_empty("Chicken_Head_Control", (0.0, 0.82, 0.0), root)

    ellipse("Chicken_Body", 0.0, -0.43, 0.70, 0.91, mats["white"],
            torso, radius=0.027, hatch=True)
    for i in range(3):
        y = -0.15 - i * 0.18
        stroke("Chicken_Tail_Feather_%d" % i,
               [(0.55, y, 0.04), (0.91, y + 0.13, 0.04),
                (0.82, y - 0.08, 0.04)],
               INK, 0.022, parent=torso)
    stroke("Chicken_Body_Construction",
           [(-0.43, -0.08, 0.055), (-0.05, -0.22, 0.055),
            (0.39, -0.12, 0.055)],
           LIGHT, 0.007, parent=torso, duplicate=False)

    wings = {}
    left_wing = make_empty("Chicken_Left_Wing_Control", (-0.48, -0.38, 0.06), torso)
    polygon("Chicken_Left_Wing",
            [(0.00, 0.18), (-0.20, 0.06), (-0.30, -0.23),
             (-0.22, -0.52), (-0.07, -0.36), (0.02, -0.60),
             (0.10, -0.20), (0.08, 0.04)],
            mats["pale"], left_wing, outline_radius=0.022, hatch=True)
    stroke("Chicken_Left_Wing_Line",
           [(-0.04, 0.06, 0.055), (-0.15, -0.20, 0.055),
            (-0.05, -0.39, 0.055)],
           MID, 0.009, parent=left_wing, duplicate=False)
    wings["left"] = left_wing

    right_wing = make_empty("Chicken_Right_Wing_Control", (0.48, -0.38, 0.06), torso)
    polygon("Chicken_Right_Wing",
            [(0.00, 0.18), (0.20, 0.06), (0.30, -0.23),
             (0.22, -0.52), (0.07, -0.36), (-0.02, -0.60),
             (-0.10, -0.20), (-0.08, 0.04)],
            mats["pale"], right_wing, outline_radius=0.022, hatch=True)
    stroke("Chicken_Right_Wing_Line",
           [(0.04, 0.06, 0.055), (0.15, -0.20, 0.055),
            (0.05, -0.39, 0.055)],
           MID, 0.009, parent=right_wing, duplicate=False)
    wings["right"] = right_wing

    legs = {}
    for side, x in (("Left", -0.25), ("Right", 0.27)):
        pivot = make_empty("Chicken_" + side + "_Leg_Control", (x, -1.18, 0.04), body_root)
        stroke("Chicken_" + side + "_Leg",
               [(0.0, 0.0, 0.04), (-0.02, -0.36, 0.04)],
               INK, 0.025, parent=pivot)
        stroke("Chicken_" + side + "_Foot",
               [(-0.18, -0.36, 0.04), (0.18, -0.36, 0.04),
                (0.08, -0.43, 0.04)],
               INK, 0.022, parent=pivot)
        legs[side.lower()] = pivot

    ellipse("Chicken_Head", 0.0, 0.12, 0.69, 0.65, mats["white"],
            head, radius=0.027)
    polygon("Chicken_Comb",
            [(-0.30, 0.62), (-0.42, 0.94), (-0.18, 0.85),
             (0.00, 1.10), (0.15, 0.83), (0.37, 0.91),
             (0.29, 0.60)],
            mats["pale"], head, outline_radius=0.024, hatch=True)

    eye_data = []
    for side, x in (("Left", -0.27), ("Right", 0.27)):
        eye_data.append(create_eye(
            "Chicken_" + side + "_Eye", x, 0.22, 0.17, 0.21,
            head, mats["white"], mats,
            pupil_offset=(0.025, -0.018),
        ))

    brows = {
        "left": create_brow("Chicken_Left_Brow", -0.27, 0.50, 0.29, head),
        "right": create_brow("Chicken_Right_Brow", 0.27, 0.50, 0.29, head),
    }

    mouth_anchor, mouths = create_chicken_mouths(head, mats)

    rig = {
        "root": root,
        "body": body_root,
        "torso": torso,
        "head": head,
        "legs": legs,
        "wings": wings,
        "eyes": [item[0] for item in eye_data],
        "pupils": [item[1] for item in eye_data],
        "lids": [item[2] for item in eye_data],
        "brows": brows,
        "mouth_anchor": mouth_anchor,
        "mouths": mouths,
        "species": "chicken",
    }
    register_many(root, body_root, torso, head,
                  legs["left"], legs["right"],
                  wings["left"], wings["right"],
                  brows["left"], brows["right"], mouth_anchor,
                  *rig["eyes"], *rig["pupils"])
    return rig

# ---------------------------------------------------------------------------
# Facial animation and acting
# ---------------------------------------------------------------------------

def set_mouth_shape(rig, frame, shape, amount=1.0):
    if shape not in rig["mouths"]:
        shape = "closed"
    for name, group in rig["mouths"].items():
        hide_show_key(group, frame, name == shape, amount)
    for group in rig["mouths"].values():
        set_interpolation(group)


def choose_word_mouth(word_text):
    clean = re.sub(r"[^A-Za-z]", "", word_text).lower()
    if not clean:
        return "open"
    # Vowel-weighted deterministic variation: broad vowels and longer words get
    # the wide shape, short consonant-heavy words use the smaller open shape.
    broad = sum(clean.count(v) for v in "aou")
    if len(clean) >= 5 and broad >= 2:
        return "wide"
    if "oo" in clean or "ow" in clean or "augh" in clean:
        return "wide"
    if len(clean) >= 7 and sum(ord(c) for c in clean) % 3 == 0:
        return "wide"
    return "open"


def animate_word_mouth(rig, shot, final_shape="smirk"):
    """Use edge-tts word boundaries as approximate syllable/acting events."""
    words = shot.get("words", [])
    speech_start = int(shot["speech_start_frame"])
    speech_end = int(shot["speech_end_frame"])
    hold_end = int(shot["end_frame"])

    set_mouth_shape(rig, 1, "closed")
    set_mouth_shape(rig, max(1, speech_start - 1), "closed")

    if not words:
        # Deterministic fallback for local smoke tests.
        frame = speech_start
        while frame < speech_end:
            set_mouth_shape(rig, frame, "wide" if (frame // 3) % 2 else "open")
            set_mouth_shape(rig, min(frame + 2, speech_end), "closed")
            frame += 4
    else:
        for word in words:
            ws = speech_start + int(math.floor(float(word.get("start", 0.0)) * FPS))
            we = speech_start + int(math.ceil(float(word.get("end", 0.0)) * FPS))
            ws = max(speech_start, min(ws, speech_end))
            we = max(ws + 2, min(we, speech_end + 1))
            shape = choose_word_mouth(word.get("text", ""))
            amount = 1.0 if shape == "wide" else 0.82
            set_mouth_shape(rig, ws, shape, amount)
            # Longer words get a secondary vowel beat instead of a mechanical
            # uniform open/close cycle.
            if we - ws >= 4:
                set_mouth_shape(rig, ws + 2, "open" if shape == "wide" else "wide", 0.9)
            set_mouth_shape(rig, we, "closed")

    set_mouth_shape(rig, speech_end + 1, final_shape)
    set_mouth_shape(rig, max(speech_end + 2, hold_end - 1), final_shape)


def set_gaze(rig, frame, x_offset, y_offset=0.0):
    for pupil in rig["pupils"]:
        pose_object(pupil, frame, loc_offset=(x_offset, y_offset, 0.0))


def set_eye_scale(rig, frame, scale):
    for eye in rig["eyes"]:
        pose_object(eye, frame, scale=(scale, scale, 1.0))


def set_brows(rig, frame, mode):
    modes = {
        "neutral": (0.0, 0.0, 0.0),
        "angry": (-0.25, 0.25, -0.055),
        "annoyed": (-0.16, 0.16, -0.035),
        "surprised": (0.10, -0.10, 0.105),
        "smug": (-0.08, 0.22, 0.025),
        "sad": (0.20, -0.20, -0.025),
    }
    left_angle, right_angle, y_shift = modes.get(mode, modes["neutral"])
    pose_object(rig["brows"]["left"], frame,
                loc_offset=(0.0, y_shift, 0.0), rot_z=left_angle)
    pose_object(rig["brows"]["right"], frame,
                loc_offset=(0.0, y_shift, 0.0), rot_z=right_angle)


def set_face(rig, frame, expression, gaze_x=None):
    if expression == "annoyed":
        set_brows(rig, frame, "annoyed")
        set_eye_scale(rig, frame, 0.93)
    elif expression == "angry":
        set_brows(rig, frame, "angry")
        set_eye_scale(rig, frame, 0.90)
    elif expression == "surprised":
        set_brows(rig, frame, "surprised")
        set_eye_scale(rig, frame, 1.12)
    elif expression == "smug":
        set_brows(rig, frame, "smug")
        set_eye_scale(rig, frame, 0.96)
    elif expression == "happy":
        set_brows(rig, frame, "neutral")
        set_eye_scale(rig, frame, 1.0)
    else:
        set_brows(rig, frame, "neutral")
        set_eye_scale(rig, frame, 1.0)
    if gaze_x is not None:
        set_gaze(rig, frame, gaze_x, -0.005)


def key_neutral(rig, frame):
    controls = [rig["root"], rig["body"], rig["torso"], rig["head"]]
    controls.extend(rig.get("legs", {}).values())
    controls.extend(rig.get("wings", {}).values())
    for control in controls:
        base_scale = BASES.get(control.name, ((0, 0, 0), (0, 0, 0), (1, 1, 1)))[2]
        pose_object(control, frame, loc_offset=(0.0, 0.0, 0.0),
                    rot_z=0.0, scale=base_scale)
    set_face(rig, frame, "neutral")


def animate_blinks(rig, offset):
    # Eyelid covers descend over the eye rather than merely scaling pupils.
    for lid_index, lid in enumerate(rig["lids"]):
        keys = [(1, (1.0, 0.04, 1.0))]
        blink_number = 0
        frame = offset
        while frame < FRAME_END - 4:
            blink_offset = 1 if (lid_index == 1 and blink_number % 4 == 2) else 0
            f = frame + blink_offset
            keys.extend([
                (f, (1.0, 0.04, 1.0)),
                (f + 1, (1.0, 0.48, 1.0)),
                (f + 2, (1.0, 1.02, 1.0)),
                (f + 3, (1.0, 0.44, 1.0)),
                (f + 4, (1.0, 0.04, 1.0)),
            ])
            blink_number += 1
            frame += 39 + (blink_number % 3) * 5
        keys.append((FRAME_END, (1.0, 0.04, 1.0)))
        animate_scale(lid, keys)


def animate_intro(cow, chicken, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    key_neutral(cow, start)
    key_neutral(chicken, start)

    # Cow is proud; chicken visibly evaluates the opponent.
    set_face(cow, start + 2, "smug", gaze_x=0.035)
    pose_object(cow["head"], start + 2, rot_z=0.055, loc_offset=(0.0, 0.03, 0.0))
    pose_object(cow["torso"], start + 2, scale=(1.025, 0.985, 1.0))

    set_face(chicken, start + 2, "annoyed", gaze_x=-0.035)
    pose_object(chicken["head"], start + 2, rot_z=-0.07)
    pose_object(chicken["wings"]["left"], start + 2, rot_z=-0.08)
    pose_object(chicken["wings"]["right"], start + 2, rot_z=0.08)

    # Small weight shifts keep even the establishing shot alive.
    middle = (start + end) // 2
    pose_object(cow["root"], middle, loc_offset=(0.035, 0.015, 0.0))
    pose_object(chicken["root"], middle + 1, loc_offset=(-0.03, 0.01, 0.0))
    pose_object(cow["root"], end, loc_offset=(0.0, 0.0, 0.0))
    pose_object(chicken["root"], end, loc_offset=(0.0, 0.0, 0.0))


def animate_chicken_speaker(chicken, cow, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    speech_start = shot["speech_start_frame"]
    speech_end = shot["speech_end_frame"]

    key_neutral(chicken, start)
    key_neutral(cow, start)

    # Anticipation: pull away and compress before thrusting toward the cow.
    anticipate = max(start + 1, speech_start - 4)
    pose_object(chicken["root"], anticipate, loc_offset=(0.09, -0.015, 0.0))
    pose_object(chicken["head"], anticipate, rot_z=-0.13, loc_offset=(0.02, -0.025, 0.0))
    pose_object(chicken["torso"], anticipate, scale=(1.055, 0.935, 1.0))
    pose_object(chicken["wings"]["left"], anticipate, rot_z=0.20)
    pose_object(chicken["wings"]["right"], anticipate, rot_z=-0.12)
    set_face(chicken, anticipate, "annoyed", gaze_x=-0.055)

    # Delivery: chest out, head forward, left wing points across the stage.
    pose_object(chicken["root"], speech_start, loc_offset=(-0.15, 0.025, 0.0))
    pose_object(chicken["head"], speech_start, rot_z=0.10, loc_offset=(-0.045, 0.045, 0.0))
    pose_object(chicken["torso"], speech_start, scale=(0.945, 1.065, 1.0))
    pose_object(chicken["wings"]["left"], speech_start, rot_z=-0.98)
    pose_object(chicken["wings"]["right"], speech_start, rot_z=0.28)
    set_face(chicken, speech_start, "angry", gaze_x=-0.065)

    # Two broad accent beats inside the actual speech, spaced by its duration.
    for index, fraction in enumerate((0.34, 0.68)):
        frame = speech_start + int((speech_end - speech_start) * fraction)
        direction = 1 if index % 2 == 0 else -1
        pose_object(chicken["head"], frame,
                    rot_z=0.12 * direction,
                    loc_offset=(-0.05, 0.055 if index == 0 else 0.02, 0.0))
        pose_object(chicken["torso"], frame,
                    scale=(0.96, 1.045, 1.0) if index == 0 else (1.035, 0.96, 1.0))
        pose_object(chicken["wings"]["left"], frame,
                    rot_z=-0.72 if index == 0 else -1.12)
        pose_object(chicken["wings"]["right"], frame,
                    rot_z=0.18 if index == 0 else 0.38)

    # Punchline and held smug pose. The hold is part of the joke.
    punch = speech_end
    pose_object(chicken["root"], punch, loc_offset=(-0.18, 0.045, 0.0))
    pose_object(chicken["head"], punch, rot_z=0.16, loc_offset=(-0.06, 0.07, 0.0))
    pose_object(chicken["torso"], punch, scale=(0.93, 1.085, 1.0))
    pose_object(chicken["wings"]["left"], punch, rot_z=-1.18)
    pose_object(chicken["wings"]["right"], punch, rot_z=0.42)
    set_face(chicken, punch, "smug", gaze_x=-0.065)
    pose_object(chicken["root"], end - 1, loc_offset=(-0.16, 0.035, 0.0))
    pose_object(chicken["torso"], end - 1, scale=(0.96, 1.045, 1.0))
    pose_object(chicken["head"], end, rot_z=0.09, loc_offset=(-0.035, 0.045, 0.0))

    animate_cow_listening(cow, shot)


def animate_cow_listening(cow, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    speech_start = shot["speech_start_frame"]
    speech_end = shot["speech_end_frame"]

    # Cow tracks the chicken, becomes annoyed, then physically recoils on the
    # punchline instead of remaining a neutral spectator.
    set_gaze(cow, speech_start, 0.060, -0.005)
    set_face(cow, speech_start + 2, "annoyed", gaze_x=0.060)
    pose_object(cow["head"], speech_start + 3, rot_z=-0.07,
                loc_offset=(0.02, -0.015, 0.0))

    reaction = max(speech_start + 3, speech_end - 1)
    pose_object(cow["root"], reaction, loc_offset=(-0.10, 0.02, 0.0))
    pose_object(cow["head"], reaction, rot_z=0.12,
                loc_offset=(0.035, 0.045, 0.0))
    pose_object(cow["torso"], reaction, scale=(1.035, 0.955, 1.0))
    set_face(cow, reaction, "surprised", gaze_x=0.065)
    set_face(cow, end - 2, "annoyed", gaze_x=0.055)
    pose_object(cow["head"], end, rot_z=0.05, loc_offset=(0.015, 0.01, 0.0))


def animate_cow_speaker(cow, chicken, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    speech_start = shot["speech_start_frame"]
    speech_end = shot["speech_end_frame"]

    key_neutral(cow, start)
    key_neutral(chicken, start)

    anticipate = max(start + 1, speech_start - 4)
    pose_object(cow["root"], anticipate, loc_offset=(-0.08, -0.01, 0.0))
    pose_object(cow["head"], anticipate, rot_z=-0.12,
                loc_offset=(-0.015, -0.035, 0.0))
    pose_object(cow["torso"], anticipate, scale=(1.045, 0.945, 1.0))
    set_face(cow, anticipate, "annoyed", gaze_x=0.055)

    # The cow leans into the response and uses a hoof stomp as a percussive
    # accent rather than gesturing with a static body.
    pose_object(cow["root"], speech_start, loc_offset=(0.14, 0.025, 0.0))
    pose_object(cow["head"], speech_start, rot_z=0.095,
                loc_offset=(0.045, 0.045, 0.0))
    pose_object(cow["torso"], speech_start, scale=(0.955, 1.045, 1.0))
    set_face(cow, speech_start, "angry", gaze_x=0.065)

    middle = speech_start + max(2, (speech_end - speech_start) // 2)
    pose_object(cow["legs"]["right"], middle - 1, rot_z=-0.25,
                loc_offset=(0.0, 0.10, 0.0))
    pose_object(cow["legs"]["right"], middle + 1, rot_z=0.08,
                loc_offset=(0.0, -0.015, 0.0))
    pose_object(cow["torso"], middle + 1, scale=(1.035, 0.955, 1.0))
    pose_object(cow["head"], middle + 1, rot_z=-0.04,
                loc_offset=(0.02, -0.02, 0.0))

    punch = speech_end
    pose_object(cow["root"], punch, loc_offset=(0.17, 0.035, 0.0))
    pose_object(cow["head"], punch, rot_z=0.13,
                loc_offset=(0.055, 0.06, 0.0))
    pose_object(cow["torso"], punch, scale=(0.94, 1.065, 1.0))
    set_face(cow, punch, "smug", gaze_x=0.065)
    pose_object(cow["root"], end - 1, loc_offset=(0.14, 0.02, 0.0))
    pose_object(cow["torso"], end - 1, scale=(0.97, 1.025, 1.0))
    pose_object(cow["head"], end, rot_z=0.07, loc_offset=(0.03, 0.03, 0.0))

    animate_chicken_listening(chicken, shot)


def animate_chicken_listening(chicken, shot):
    end = shot["end_frame"]
    speech_start = shot["speech_start_frame"]
    speech_end = shot["speech_end_frame"]

    set_gaze(chicken, speech_start, -0.052, -0.004)
    set_face(chicken, speech_start + 2, "annoyed", gaze_x=-0.052)
    pose_object(chicken["head"], speech_start + 3, rot_z=0.06,
                loc_offset=(-0.01, -0.01, 0.0))

    reaction = max(speech_start + 3, speech_end - 1)
    pose_object(chicken["root"], reaction, loc_offset=(0.11, 0.025, 0.0))
    pose_object(chicken["head"], reaction, rot_z=-0.13,
                loc_offset=(0.02, 0.04, 0.0))
    pose_object(chicken["torso"], reaction, scale=(1.04, 0.94, 1.0))
    pose_object(chicken["wings"]["left"], reaction, rot_z=-0.34)
    pose_object(chicken["wings"]["right"], reaction, rot_z=0.34)
    set_face(chicken, reaction, "surprised", gaze_x=-0.060)
    set_face(chicken, end - 2, "annoyed", gaze_x=-0.052)
    pose_object(chicken["head"], end, rot_z=-0.045, loc_offset=(0.0, 0.01, 0.0))


def animate_laughing(rig, start, end, phase=0):
    frame = start + phase
    beat = 0
    while frame <= end:
        raised = beat % 2 == 0
        pose_object(rig["root"], frame,
                    loc_offset=(0.0, 0.055 if raised else 0.0, 0.0))
        pose_object(rig["torso"], frame,
                    scale=(1.035, 0.945, 1.0) if raised else (0.97, 1.025, 1.0))
        pose_object(rig["head"], frame,
                    rot_z=(0.08 if raised else -0.04) * (1 if rig["species"] == "cow" else -1),
                    loc_offset=(0.0, 0.035 if raised else 0.0, 0.0))
        set_mouth_shape(rig, frame, "wide" if raised else "open")
        set_face(rig, frame, "happy")
        frame += 4
        beat += 1
    set_mouth_shape(rig, end + 1, "smile")
    pose_object(rig["root"], end + 1, loc_offset=(0.0, 0.0, 0.0))
    pose_object(rig["torso"], end + 1, scale=(1.0, 1.0, 1.0))


def animate_twist(cow, chicken, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    speech_start = shot["speech_start_frame"]
    speech_end = shot["speech_end_frame"]

    key_neutral(cow, start)
    key_neutral(chicken, start)

    # Cow begins offended, chicken remains dangerously pleased with itself.
    set_face(cow, start + 1, "angry", gaze_x=0.065)
    pose_object(cow["head"], start + 1, rot_z=-0.11)
    set_face(chicken, start + 1, "smug", gaze_x=-0.055)
    pose_object(chicken["wings"]["left"], start + 1, rot_z=-0.55)

    # The compliment is a visible reconsideration, not just another line.
    set_face(cow, speech_start - 1, "surprised", gaze_x=0.065)
    pose_object(cow["head"], speech_start - 1, rot_z=0.10,
                loc_offset=(0.025, 0.055, 0.0))
    pose_object(cow["torso"], speech_start, scale=(0.96, 1.045, 1.0))
    set_face(cow, speech_end, "happy", gaze_x=0.055)
    pose_object(cow["head"], speech_end, rot_z=0.04,
                loc_offset=(0.02, 0.035, 0.0))

    # Chicken realizes the cow genuinely liked the joke.
    set_face(chicken, speech_end + 1, "surprised", gaze_x=-0.045)
    pose_object(chicken["head"], speech_end + 1, rot_z=-0.08,
                loc_offset=(0.0, 0.04, 0.0))

    laugh_start = min(end - 4, speech_end + 3)
    animate_laughing(cow, laugh_start, end, phase=0)
    animate_laughing(chicken, laugh_start, end, phase=2)


def animate_ending(cow, chicken, shot):
    start = shot["start_frame"]
    end = shot["end_frame"]
    key_neutral(cow, start)
    key_neutral(chicken, start)
    animate_laughing(cow, start + 1, end - 2, phase=0)
    animate_laughing(chicken, start + 1, end - 2, phase=2)

    # Shared final pose: adversaries, but now visibly in on the joke together.
    set_face(cow, end - 1, "happy", gaze_x=0.025)
    set_face(chicken, end - 1, "happy", gaze_x=-0.025)
    set_mouth_shape(cow, end - 1, "smile")
    set_mouth_shape(chicken, end - 1, "smile")
    pose_object(cow["head"], end, rot_z=0.03)
    pose_object(chicken["head"], end, rot_z=-0.03)


def perform_episode(cow, chicken, shots):
    for shot in shots:
        speaker = shot["speaker"]
        shot_id = shot["id"]

        if shot_id == "intro":
            animate_intro(cow, chicken, shot)
        elif shot_id == "twist":
            animate_twist(cow, chicken, shot)
            animate_word_mouth(cow, shot, final_shape="smile")
        elif shot_id == "ending":
            animate_ending(cow, chicken, shot)
        elif speaker == "CHICKEN":
            animate_chicken_speaker(chicken, cow, shot)
            animate_word_mouth(chicken, shot, final_shape="smirk")
        elif speaker == "COW":
            animate_cow_speaker(cow, chicken, shot)
            animate_word_mouth(cow, shot, final_shape="smirk")

# ---------------------------------------------------------------------------
# Camera-relative captions, impact accents, and camera choreography
# ---------------------------------------------------------------------------

def normalize_caption_text(text):
    text = " ".join(text.split())
    return re.sub(r"\s+([,.!?;:])", r"\1", text)


def caption_phrases(shot):
    """Group edge-tts words into short readable caption beats."""
    words = shot.get("words", [])
    if not words:
        tokens = shot["line"].split()
        words = []
        for index, token in enumerate(tokens):
            words.append({
                "text": token,
                "start": index * 0.32,
                "end": index * 0.32 + 0.25,
            })

    groups = []
    current = []
    for word in words:
        current.append(word)
        text = normalize_caption_text(" ".join(item["text"] for item in current))
        terminal = bool(re.search(r"[.!?]['\"]?$", word["text"]))
        if len(current) >= 5 or len(text) >= 34 or (terminal and len(current) >= 2):
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    speech_start = int(shot["speech_start_frame"])
    speech_end = int(shot["speech_end_frame"])
    result = []
    previous_start = speech_start
    for group in groups:
        start = speech_start + int(math.floor(float(group[0].get("start", 0.0)) * FPS))
        end = speech_start + int(math.ceil(float(group[-1].get("end", 0.0)) * FPS)) + 1
        start = max(speech_start, previous_start, min(start, speech_end))
        end = max(start + 1, min(end, speech_end + 2))
        result.append({
            "text": normalize_caption_text(" ".join(item["text"] for item in group)),
            "start": start,
            "end": end,
        })
        previous_start = start
    return result


def create_caption_overlay(cam):
    # Parenting to the camera makes captions immune to world-space camera
    # movement. Z places the overlay just in front of the drawing plane.
    overlay = make_empty("Camera_Caption_Overlay", (0.0, 0.0, -18.52), cam)
    register_base(overlay)
    return overlay


def add_caption(shot, overlay, mats):
    start = int(shot["start_frame"])
    end = int(shot["end_frame"])
    group = make_empty("Caption_" + shot["id"], (0.0, 0.0, 0.0), overlay)

    # Small scene label at the upper left, clear of the close-up head poses.
    # Dialogue sits on an opaque rough-edged paper plaque, so crossing
    # character/ground lines never reduce readability.
    title = add_text("ShotTitle_" + shot["id"], shot["title"],
                     (-2.88, 2.72, 0.05), 0.165, mats["mid"],
                     align='LEFT', parent=group)
    reveal_object(title, start, end)

    phrases = caption_phrases(shot)
    longest = max((len(item["text"]) for item in phrases), default=18)
    half_width = min(3.05, max(1.55, 0.052 * longest + 0.58))
    plate = make_empty("Caption_Plate_" + shot["id"], (0.0, -2.43, 0.015), group)
    polygon("Caption_Plate_Fill_" + shot["id"],
            [(-half_width, -0.48), (half_width, -0.48),
             (half_width, 0.48), (-half_width, 0.48)],
            mats["paper"], plate, outline=True,
            outline_material=MID, outline_radius=0.011)
    reveal_object(plate, start, end)

    speaker = add_text("Speaker_" + shot["id"], shot["speaker"],
                       (0.0, -2.20, 0.06), 0.198, mats["mid"], parent=group)
    reveal_object(speaker, start, end)

    for index, phrase in enumerate(phrases):
        text = add_text("Dialogue_%s_%02d" % (shot["id"], index),
                        phrase["text"], (0.0, -2.61, 0.07),
                        0.295, mats["ink"], parent=group)
        if index + 1 < len(phrases):
            visible_end = max(phrase["end"], phrases[index + 1]["start"] - 1)
        else:
            # Hold the final phrase through the reaction pause.
            visible_end = end
        reveal_object(text, phrase["start"], min(visible_end, end))
    return group


def add_title_card(overlay, mats):
    title = add_text("Opening_Title", "COW  VS  CHICKEN",
                     (0.0, 2.15, 0.12), 0.42, mats["ink"], parent=overlay)
    subtitle = add_text("Opening_Subtitle", "A VERY SERIOUS FARM DEBATE",
                        (0.0, 1.79, 0.12), 0.17, mats["mid"], parent=overlay)
    for obj in (title, subtitle):
        hide_show_key(obj, 1, True)
        key_scale(obj, 15, (1.0, 1.0, 1.0))
        key_scale(obj, 18, (0.001, 0.001, 1.0))
        set_interpolation(obj)


def add_impact_marks(shot, mats):
    if shot["speaker"] == "NARRATOR":
        return
    x = 2.65 if shot["speaker"] == "CHICKEN" else -2.65
    pivot = make_empty("Impact_" + shot["id"], (x, 1.62, 1.05))
    for index, angle in enumerate((-0.75, -0.25, 0.28, 0.78)):
        length = 0.22 + 0.04 * (index % 2)
        dx = math.sin(angle) * length
        dy = math.cos(angle) * length
        stroke("Impact_Line_%s_%d" % (shot["id"], index),
               [(dx * 0.35, dy * 0.35, 0.0), (dx, dy, 0.0)],
               MID, 0.014, parent=pivot, duplicate=False)
    punch = int(shot["speech_end_frame"])
    reveal_object(pivot, punch, min(punch + 4, int(shot["end_frame"])))


def composition_for_shot(shot):
    if shot["speaker"] == "CHICKEN":
        return (2.65, 0.0, 8.0)
    if shot["speaker"] == "COW":
        return (-2.65, 0.0, 8.0)
    return (0.0, 0.05, 12.0)


def add_camera_key(keys, frame, x, y, scale):
    frame = int(frame)
    item = (frame, x, y, scale)
    if keys and keys[-1][0] == frame:
        keys[-1] = item
    else:
        keys.append(item)


def setup_camera_animation(cam, overlay, shots):
    keys = []
    for shot in shots:
        start = int(shot["start_frame"])
        end = int(shot["end_frame"])
        speech_start = int(shot["speech_start_frame"])
        speech_end = int(shot["speech_end_frame"])
        x, y, close_scale = composition_for_shot(shot)

        if shot["speaker"] in ("COW", "CHICKEN"):
            # Start slightly wider, then make a controlled four-to-eight-frame
            # push into the punchline. No listener is left half-cropped.
            start_scale = close_scale + 0.45
            middle_scale = close_scale + 0.16
            punch_scale = close_scale - 0.12
            mid_frame = min(speech_start + 4, max(start + 1, speech_end - 3))
            push_frame = max(mid_frame + 1, speech_end - 4)
            add_camera_key(keys, start, x, y, start_scale)
            add_camera_key(keys, mid_frame, x, y, middle_scale)
            add_camera_key(keys, push_frame, x, y, punch_scale)
            add_camera_key(keys, end, x, y, punch_scale)

            if shot["id"] == "twist" and speech_end + 1 < end:
                # Once the cow concedes, cut back to the shared reaction.
                wx, wy, wide = composition_for_shot({"speaker": "NARRATOR"})
                add_camera_key(keys, speech_end + 1, wx, wy, wide - 0.3)
                add_camera_key(keys, end, wx, wy, wide)
        else:
            wx, wy, wide = composition_for_shot(shot)
            if shot["id"] == "ending":
                add_camera_key(keys, start, wx, wy, wide - 0.55)
                add_camera_key(keys, end, wx, wy, wide)
            else:
                add_camera_key(keys, start, wx, wy, wide)
                add_camera_key(keys, end, wx, wy, wide)

    keys.sort(key=lambda item: item[0])
    if not keys or keys[0][0] != 1:
        keys.insert(0, (1, 0.0, 0.05, 12.0))

    for frame, x, y, ortho in keys:
        cam.location = (x, y, 20.0)
        cam.keyframe_insert(data_path="location", frame=frame)
        cam.data.ortho_scale = ortho
        cam.data.keyframe_insert(data_path="ortho_scale", frame=frame)
        ratio = ortho / 12.0
        overlay.scale = (ratio, ratio, 1.0)
        overlay.keyframe_insert(data_path="scale", frame=frame)

    set_interpolation(cam, 'LINEAR')
    set_interpolation(cam.data, 'LINEAR')
    set_interpolation(overlay, 'LINEAR')


def add_reaction_marks(mats):
    for i, (cx, cy) in enumerate(((-3.75, 1.18), (3.75, 1.25),
                                  (-3.72, -0.10), (3.72, -0.04))):
        for j in range(3):
            x = cx + (j - 1) * 0.12
            stroke("Reaction_Spark_%d_%d" % (i, j),
                   [(x, cy, 0.12), (x + 0.07, cy + 0.20, 0.12)],
                   LIGHT, 0.010, duplicate=False)

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global FRAME_END, FPS

    random.seed(SEED)
    timeline = load_timeline()
    FPS = int(timeline.get("fps", FPS))
    FRAME_END = int(timeline.get("frame_end", FRAME_END))

    clear_scene()
    scene, cam, mats = setup_scene()

    cow = create_cow(mats)
    chicken = create_chicken(mats)

    animate_blinks(cow, 9)
    animate_blinks(chicken, 15)
    perform_episode(cow, chicken, timeline["shots"])

    overlay = create_caption_overlay(cam)
    add_title_card(overlay, mats)
    for shot in timeline["shots"]:
        add_caption(shot, overlay, mats)
        add_impact_marks(shot, mats)

    add_reaction_marks(mats)
    setup_camera_animation(cam, overlay, timeline["shots"])

    scene.render.filepath = "/tmp/frames/frame_"
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.frame_start = FRAME_START
    scene.frame_end = FRAME_END
    scene.camera = cam
    scene.frame_set(1)
    scene["production_version"] = "cow-vs-chicken-v2-character-acting"
    scene["audio_timeline_source"] = "fallback" if timeline.get("fallback") else "edge-tts"

    bpy.ops.wm.save_as_mainfile(filepath=OUTPUT_BLEND)
    print("Created Cow vs Chicken scene:", OUTPUT_BLEND)
    print("Frames: 1 - {} at {} FPS ({:.2f}s)".format(
        FRAME_END, FPS, FRAME_END / FPS
    ))
    print("Timeline source:", "fallback" if timeline.get("fallback") else "edge-tts")
    print("Objects:", len(bpy.data.objects))


if __name__ == "__main__":
    main()
