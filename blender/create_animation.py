"""
Cow vs Chicken Roast Battle
Procedural 2D pencil animation for Blender 4.x.

Drawing coordinate system:
- All artwork is authored in the WORLD XY plane.
- X is horizontal, Y is vertical, Z is depth.
- The orthographic camera is at (0, 0, 20), looking straight down -Z.
- Text objects use Blender's default local XY text plane, so they face the camera.
- Characters are built around local origin and parented to animated empties.

Run:
    blender --background --python blender/create_animation.py

Output:
    /tmp/cow_chicken.blend

The script creates a 20-second, 240-frame, 12-FPS scene. It does not render;
the GitHub Actions workflow can open the saved .blend and render it separately.
"""

import bpy
import math
import random
from mathutils import Vector

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SEED = 42
random.seed(SEED)

OUTPUT_BLEND = "/tmp/cow_chicken.blend"
FPS = 12
FRAME_START = 1
FRAME_END = 240

PAPER = (0.965, 0.949, 0.900, 1.0)
INK = (0.075, 0.070, 0.064, 1.0)
MID = (0.29, 0.27, 0.24, 1.0)
LIGHT = (0.63, 0.60, 0.54, 1.0)
PALE = (0.88, 0.85, 0.78, 1.0)
WHITE = (0.995, 0.985, 0.95, 1.0)

# ---------------------------------------------------------------------------
# General helpers
# ---------------------------------------------------------------------------

def set_linear_interpolation(obj):
    """Use smooth, clamped transitions where the Action API exposes F-curves."""
    if not obj.animation_data or not obj.animation_data.action:
        return
    try:
        fcurves = obj.animation_data.action.fcurves
        for fc in fcurves:
            for key in fc.keyframe_points:
                key.interpolation = 'BEZIER'
                key.handle_left_type = 'AUTO_CLAMPED'
                key.handle_right_type = 'AUTO_CLAMPED'
    except (AttributeError, RuntimeError, TypeError):
        # Blender's newer layered Action representation can differ by version.
        # Default keyframe interpolation remains valid if direct F-curve access
        # is unavailable.
        pass


def key_value(obj, data_path, frame, value, index=None):
    if index is None:
        setattr(obj, data_path, value)
        obj.keyframe_insert(data_path=data_path, frame=frame)
    else:
        getattr(obj, data_path)[index] = value
        obj.keyframe_insert(data_path=data_path, index=index, frame=frame)


def make_material(name, color, roughness=1.0):
    """Flat, lighting-independent material for the pencil-on-paper look."""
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
        # Very new Blender versions may consolidate shader nodes differently.
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = 0.0
        links.new(bsdf.outputs[0], output.inputs[0])
    return mat


_MATERIAL_CACHE = {}

def assign_material(obj, material):
    # Stroke helpers accept either an existing Blender material or an RGBA tuple.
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


def parent_keep_local(obj, parent):
    obj.parent = parent
    return obj


def stroke(name, points, material=INK, radius=0.018, parent=None,
           cyclic=False, duplicate=True, duplicate_offset=0.018,
           duplicate_radius=0.009):
    """Create a hand-drawn poly curve plus an offset, lighter sketch pass."""
    if len(points) < 2:
        return None

    def create_curve(obj_name, pts, mat, bevel):
        cu = bpy.data.curves.new(obj_name + "_Curve", 'CURVE')
        cu.dimensions = '3D'
        cu.resolution_u = 1
        cu.bevel_depth = bevel
        cu.bevel_resolution = 0
        cu.resolution_u = 1
        spline = cu.splines.new('POLY')
        spline.points.add(len(pts) - 1)
        for p, co in zip(spline.points, pts):
            p.co = (co[0], co[1], co[2] if len(co) > 2 else 0.0, 1.0)
        spline.use_cyclic_u = cyclic
        ob = bpy.data.objects.new(obj_name, cu)
        bpy.context.collection.objects.link(ob)
        assign_material(ob, mat)
        if parent:
            ob.parent = parent
        return ob

    pts = [(p[0], p[1], p[2] if len(p) > 2 else 0.0) for p in points]
    main = create_curve(name, pts, material, radius)

    if duplicate:
        # Deterministic slight displacement gives the line a graphite search-line feel.
        dx = random.uniform(-duplicate_offset, duplicate_offset)
        dy = random.uniform(-duplicate_offset, duplicate_offset)
        shifted = [(x + dx, y + dy, z - 0.006) for x, y, z in pts]
        create_curve(name + "_ghost", shifted, LIGHT, duplicate_radius)
    return main


_POLYGON_LAYER = 0


def polygon(name, points, fill_material, parent=None, outline=True,
            outline_material=INK, outline_radius=0.022, hatch=False):
    """Flat filled polygon mesh in XY, with irregular pencil outline."""
    global _POLYGON_LAYER
    verts = [(x, y, 0.0) for x, y in points]
    faces = [tuple(range(len(verts)))]
    mesh = bpy.data.meshes.new(name + "_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(fill_material)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    # Tiny deterministic depth offsets prevent coplanar fills from z-fighting.
    # Later shapes are slightly closer to the camera, matching drawing order.
    _POLYGON_LAYER += 1
    obj.location.z = min(_POLYGON_LAYER * 0.0005, 0.025)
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
        # Short decorative diagonal marks, deliberately sparse.
        count = max(3, int((max_x - min_x) * 4))
        for i in range(count):
            x = min_x + (i + 0.5) * (max_x - min_x) / count
            y = min_y + (i % 3) * 0.13
            hatch_pts = [(x, y, 0.045), (x + 0.13, y + 0.19, 0.045)]
            stroke(name + "_hatch_%02d" % i, hatch_pts, LIGHT,
                   0.007, parent=parent, duplicate=False)
    return obj


def ellipse_points(cx, cy, rx, ry, count=32, wobble=0.025, phase=0.0):
    pts = []
    for i in range(count):
        a = 2 * math.pi * i / count
        w = 1.0 + wobble * math.sin(3 * a + phase) + wobble * 0.45 * math.sin(7 * a)
        pts.append((cx + math.cos(a) * rx * w,
                    cy + math.sin(a) * ry * w,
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
             parent=None, extrude=0.0):
    cu = bpy.data.curves.new(name + "_Font", 'FONT')
    cu.body = body
    cu.size = size
    cu.align_x = align
    cu.align_y = 'CENTER'
    cu.extrude = extrude
    cu.resolution_u = 2
    ob = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(ob)
    ob.location = location
    assign_material(ob, material)
    if parent:
        ob.parent = parent
    return ob


def animate_scale(obj, keys):
    for frame, scale in keys:
        obj.scale = scale
        obj.keyframe_insert(data_path="scale", frame=frame)
    set_linear_interpolation(obj)


def animate_scale_many(objects, keys):
    for obj in objects:
        if obj:
            animate_scale(obj, keys)


def objects_named(*names):
    return [bpy.data.objects.get(name) for name in names]


def inverse_scale_keys(keys):
    inverted = []
    for frame, scale in keys:
        if scale[0] > 0.5:
            inverted.append((frame, (0.01, 0.01, 1)))
        else:
            inverted.append((frame, (1, 1, 1)))
    return inverted


def animate_rotation(obj, keys, axis=2):
    for frame, angle in keys:
        obj.rotation_euler[axis] = angle
        obj.keyframe_insert(data_path="rotation_euler", frame=frame)
    set_linear_interpolation(obj)


def animate_location(obj, keys):
    for frame, loc in keys:
        obj.location = loc
        obj.keyframe_insert(data_path="location", frame=frame)
    set_linear_interpolation(obj)


def visibility_keys(obj, start, end):
    """Show an object only during an inclusive frame interval."""
    obj.hide_render = True
    obj.keyframe_insert(data_path="hide_render", frame=1)
    obj.hide_render = False
    obj.keyframe_insert(data_path="hide_render", frame=start)
    obj.hide_render = False
    obj.keyframe_insert(data_path="hide_render", frame=end)
    if end < FRAME_END:
        obj.hide_render = True
        obj.keyframe_insert(data_path="hide_render", frame=end + 1)


# ---------------------------------------------------------------------------
# Scene and background
# ---------------------------------------------------------------------------

def clear_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for datablocks in (bpy.data.curves, bpy.data.meshes, bpy.data.cameras,
                       bpy.data.materials, bpy.data.lights):
        # Leave datablocks to Blender's orphan cleanup; avoids invalidating objects.
        pass


def setup_scene():
    scene = bpy.context.scene
    # Eevee Next is the engine in Blender 4.2+; Blender 4.0/4.1
    # still exposes the legacy Eevee engine identifier.
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
    except (TypeError, ValueError):
        scene.render.engine = 'BLENDER_EEVEE'

    # Property names are stable across the relevant Eevee versions, but
    # guard access so minor API changes do not prevent scene generation.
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
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.resolution_percentage = 100
    scene.render.use_overwrite = True

    # Workbench-like flat look via Eevee and emission materials.
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'Medium High Contrast'
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.world.color = (0.8, 0.8, 0.8)

    paper_mat = make_material("Warm Paper", PAPER)
    ink_mat = make_material("Graphite", INK)
    mid_mat = make_material("Soft Graphite", MID)
    light_mat = make_material("Construction Pencil", LIGHT)
    pale_mat = make_material("Pale Fill", PALE)
    white_mat = make_material("Chalk White", WHITE)

    # Emission makes flat colors stable and lighting-independent.
    for mat, color in ((paper_mat, PAPER), (ink_mat, INK), (mid_mat, MID),
                       (light_mat, LIGHT), (pale_mat, PALE), (white_mat, WHITE)):
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = color
            bsdf.inputs["Roughness"].default_value = 1.0
            bsdf.inputs["Metallic"].default_value = 0.0

    # Large XY paper plane behind all artwork.
    polygon("Paper_Backdrop",
            [(-30, -20), (30, -20), (30, 20), (-30, 20)],
            paper_mat, outline=False)

    # Subtle paper grain: fixed sparse flecks, not per-frame noise.
    for i in range(170):
        x = random.uniform(-8.0, 8.0)
        y = random.uniform(-4.5, 4.5)
        r = random.uniform(0.003, 0.010)
        fleck = ellipse_points(x, y, r, r * 0.7, count=7, wobble=0.1)
        stroke("Paper_Grain_%03d" % i, fleck, LIGHT, 0.0025,
               duplicate=False, cyclic=True)

    # Ground line and little grass marks.
    stroke("Ground_Line", [(-6.1, -1.78, 0.02), (6.1, -1.78, 0.02)],
           MID, 0.018, duplicate=True)
    for i in range(24):
        x = -5.8 + i * 0.5
        y = -1.82 + random.uniform(-0.025, 0.025)
        stroke("Grass_%02d" % i,
               [(x, y, 0.025), (x + 0.07, y + 0.12, 0.025)],
               LIGHT, 0.008, duplicate=False)

    # Orthographic camera looks straight down onto XY drawing plane.
    cam_data = bpy.data.cameras.new("Sketch_Camera")
    cam = bpy.data.objects.new("Sketch_Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (0.0, 0.0, 20.0)
    cam.rotation_euler = (0.0, 0.0, 0.0)  # Camera local -Z points down; local Y is screen-up.
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 12.0
    cam.data.lens = 50
    scene.camera = cam

    # No lights required for emission-like flat presentation, but add a gentle area
    # light so any future non-emission material additions remain visible.
    light_data = bpy.data.lights.new("Soft_Fill", type='AREA')
    light_data.energy = 250
    light_data.size = 12
    light_obj = bpy.data.objects.new("Soft_Fill", light_data)
    bpy.context.collection.objects.link(light_obj)
    light_obj.location = (0, 0, 10)

    return scene, cam, {
        "paper": paper_mat, "ink": ink_mat, "mid": mid_mat,
        "light": light_mat, "pale": pale_mat, "white": white_mat
    }


# ---------------------------------------------------------------------------
# Character builders
# ---------------------------------------------------------------------------

def create_cow(mats):
    root = make_empty("COW_ROOT", (-2.55, -0.12, 0.25))
    body_root = make_empty("Cow_Body_Group", (0, 0, 0), root)
    head_root = make_empty("Cow_Head_Group", (0.0, 0.92, 0.0), root)

    # Body and legs.
    ellipse("Cow_Body", 0.0, -0.48, 0.88, 0.76, mats["pale"],
            body_root, radius=0.025, hatch=True)
    # Irregular body patches.
    polygon("Cow_Patch_Left",
            [(-0.66, -0.22), (-0.52, 0.02), (-0.25, 0.05),
             (-0.16, -0.19), (-0.32, -0.48), (-0.58, -0.46)],
            mats["mid"], body_root, outline=False)
    polygon("Cow_Patch_Right",
            [(0.22, -0.58), (0.38, -0.31), (0.68, -0.34),
             (0.76, -0.63), (0.57, -0.88), (0.31, -0.83)],
            mats["mid"], body_root, outline=False)

    for x in (-0.48, 0.42):
        leg = polygon("Cow_Leg",
                      [(x - 0.15, -1.00), (x + 0.13, -1.00),
                       (x + 0.15, -1.55), (x - 0.12, -1.55)],
                      mats["pale"], body_root, outline=True, outline_radius=0.018)
        stroke("Cow_Hoof", [(x - 0.15, -1.48, 0.05),
                            (x + 0.16, -1.48, 0.05)],
               INK, 0.025, parent=body_root)

    # Tail.
    stroke("Cow_Tail", [(0.77, -0.28, 0.04), (1.05, -0.12, 0.04),
                        (1.20, -0.34, 0.04), (1.14, -0.48, 0.04)],
           INK, 0.025, parent=body_root)
    stroke("Cow_Tail_Tuft", [(1.10, -0.44, 0.05), (1.24, -0.55, 0.05),
                             (1.28, -0.40, 0.05)],
           MID, 0.018, parent=body_root)

    # Head silhouette, ears and horns.
    ellipse("Cow_Head", 0.0, 0.12, 0.86, 0.78, mats["pale"],
            head_root, radius=0.027)
    polygon("Cow_Left_Ear",
            [(-0.66, 0.48), (-1.16, 0.72), (-1.02, 0.28),
             (-0.66, 0.20)],
            mats["pale"], head_root, outline_radius=0.022)
    polygon("Cow_Right_Ear",
            [(0.66, 0.48), (1.16, 0.72), (1.02, 0.28),
             (0.66, 0.20)],
            mats["pale"], head_root, outline_radius=0.022)
    polygon("Cow_Left_Horn",
            [(-0.48, 0.72), (-0.58, 1.12), (-0.30, 0.91)],
            mats["pale"], head_root, outline_radius=0.022)
    polygon("Cow_Right_Horn",
            [(0.48, 0.72), (0.58, 1.12), (0.30, 0.91)],
            mats["pale"], head_root, outline_radius=0.022)

    # Forehead patch.
    polygon("Cow_Forehead_Patch",
            [(-0.22, 0.75), (-0.08, 0.91), (0.22, 0.82),
             (0.33, 0.54), (0.10, 0.43), (-0.18, 0.51)],
            mats["mid"], head_root, outline=False)

    # Eyes: white sockets, pupils, brows.
    eye_groups = []
    brow_groups = []
    for x in (-0.34, 0.34):
        ellipse("Cow_Eye_White", x, 0.28, 0.19, 0.23, mats["white"],
                head_root, radius=0.014)
        pupil = ellipse("Cow_Pupil", x + 0.035, 0.25, 0.075, 0.105,
                        mats["ink"], head_root, radius=0.006,
                        material=INK)
        eye_groups.append(pupil)
        brow = stroke("Cow_Eyebrow",
                      [(x - 0.19, 0.57, 0.06), (x, 0.64, 0.06),
                       (x + 0.19, 0.58, 0.06)],
                      INK, 0.035, parent=head_root)
        brow_groups.append(brow)

    # Muzzle.
    ellipse("Cow_Muzzle", 0.0, -0.28, 0.53, 0.34, mats["pale"],
            head_root, radius=0.022)
    for x in (-0.22, 0.22):
        ellipse("Cow_Nostril", x, -0.20, 0.055, 0.075, mats["mid"],
                head_root, radius=0.008)

    # Mouth variants.
    mouth_closed = stroke("Cow_Mouth_Closed",
                          [(-0.23, -0.48, 0.09), (0, -0.53, 0.09),
                           (0.23, -0.48, 0.09)],
                          INK, 0.025, parent=head_root)
    mouth_open = ellipse("Cow_Mouth_Open", 0.0, -0.53, 0.19, 0.12,
                         mats["mid"], head_root, radius=0.018)
    mouth_open.scale = (0.01, 0.01, 1.0)
    tongue = ellipse("Cow_Tongue", 0.0, -0.59, 0.09, 0.035,
                     mats["pale"], head_root, radius=0.008)
    tongue.scale = (0.01, 0.01, 1.0)

    # Animate mouth opening/closing during cow speaking intervals. The fill,
    # outline and sketch ghost must all scale together; otherwise the static
    # outline remains visible and the talking motion is almost invisible.
    cow_open_parts = objects_named(
        "Cow_Mouth_Open", "Cow_Mouth_Open_Outline", "Cow_Mouth_Open_Outline_ghost",
        "Cow_Tongue", "Cow_Tongue_Outline", "Cow_Tongue_Outline_ghost"
    )
    cow_closed_parts = objects_named("Cow_Mouth_Closed", "Cow_Mouth_Closed_ghost")
    for start, end in ((1, 28), (61, 88), (121, 148), (181, 188)):
        keys = [(1, (0.01, 0.01, 1)), (start, (0.01, 0.01, 1)),
                (start + 2, (1, 1, 1))]
        for f in range(start + 4, end - 1, 4):
            keys.extend([(f, (1, 1, 1)), (f + 2, (0.01, 0.01, 1))])
        keys.extend([(end - 1, (0.01, 0.01, 1)), (FRAME_END, (0.01, 0.01, 1))])
        animate_scale_many(cow_open_parts, keys)
        animate_scale_many(cow_closed_parts, inverse_scale_keys(keys))

    # Blinks.
    for eye in eye_groups:
        blink_keys = [(1, (1, 1, 1))]
        for f in (24, 56, 83, 116, 145, 176, 207, 232):
            blink_keys += [(f, (1, 1, 1)), (f + 1, (1, 0.08, 1)),
                           (f + 2, (1, 1, 1))]
        animate_scale(eye, blink_keys)

    animate_rotation(head_root, [
        (1, 0.0), (30, 0.02), (31, -0.03), (60, -0.03),
        (61, 0.08), (90, 0.08), (121, -0.07), (150, -0.07),
        (181, 0.0), (210, 0.0), (211, 0.04), (240, 0.0)
    ])
    animate_location(root, [
        (1, (-2.55, -0.12, 0.25)),
        (61, (-2.42, -0.08, 0.25)),
        (91, (-2.55, -0.12, 0.25)),
        (121, (-2.42, -0.10, 0.25)),
        (151, (-2.55, -0.12, 0.25)),
        (181, (-2.45, -0.08, 0.25)),
        (211, (-2.55, -0.12, 0.25))
    ])
    animate_rotation(body_root, [(1, 0), (30, 0.015), (61, -0.02),
                                 (90, 0), (121, 0.025), (150, 0),
                                 (181, -0.015), (210, 0), (240, 0)])
    return root, head_root, body_root


def create_chicken(mats):
    root = make_empty("CHICKEN_ROOT", (2.55, -0.12, 0.35))
    body_root = make_empty("Chicken_Body_Group", (0, 0, 0), root)
    head_root = make_empty("Chicken_Head_Group", (0.0, 0.82, 0.0), root)

    # Body and tail feathers.
    ellipse("Chicken_Body", 0.0, -0.43, 0.70, 0.91, mats["white"],
            body_root, radius=0.026, hatch=True)
    for i in range(3):
        y = -0.15 - i * 0.18
        stroke("Chicken_Tail_Feather_%d" % i,
               [(0.55, y, 0.04), (0.91, y + 0.13, 0.04),
                (0.82, y - 0.08, 0.04)],
               INK, 0.022, parent=body_root)

    # Legs and feet.
    for x in (-0.25, 0.27):
        stroke("Chicken_Leg",
               [(x, -1.20, 0.04), (x - 0.02, -1.55, 0.04)],
               INK, 0.025, parent=body_root)
        stroke("Chicken_Foot",
               [(x - 0.18, -1.55, 0.04), (x + 0.18, -1.55, 0.04),
                (x + 0.08, -1.62, 0.04)],
               INK, 0.022, parent=body_root)

    # Wings as independently animated groups.
    left_wing = make_empty("Chicken_Left_Wing_Pivot", (-0.48, -0.38, 0.06), body_root)
    polygon("Chicken_Left_Wing",
            [(-0.02, 0.20), (-0.42, 0.14), (-0.54, -0.12),
             (-0.30, -0.31), (0.00, -0.16)],
            mats["pale"], left_wing, outline_radius=0.022, hatch=True)
    right_wing = make_empty("Chicken_Right_Wing_Pivot", (0.48, -0.38, 0.06), body_root)
    polygon("Chicken_Right_Wing",
            [(0.02, 0.20), (0.42, 0.14), (0.54, -0.12),
             (0.30, -0.31), (0.00, -0.16)],
            mats["pale"], right_wing, outline_radius=0.022, hatch=True)

    # Head and comb.
    ellipse("Chicken_Head", 0.0, 0.12, 0.69, 0.65, mats["white"],
            head_root, radius=0.026)
    polygon("Chicken_Comb",
            [(-0.30, 0.62), (-0.42, 0.94), (-0.18, 0.85),
             (0.00, 1.10), (0.15, 0.83), (0.37, 0.91),
             (0.29, 0.60)],
            mats["pale"], head_root, outline_radius=0.024, hatch=True)

    # Eyes and brows.
    eye_groups = []
    brows = []
    for x in (-0.27, 0.27):
        ellipse("Chicken_Eye_White", x, 0.22, 0.17, 0.21,
                mats["white"], head_root, radius=0.012)
        pupil = ellipse("Chicken_Pupil", x + 0.025, 0.20, 0.065, 0.09,
                        mats["ink"], head_root, radius=0.006)
        eye_groups.append(pupil)
        brow = stroke("Chicken_Brow",
                      [(x - 0.14, 0.49, 0.06), (x, 0.55, 0.06),
                       (x + 0.14, 0.50, 0.06)],
                      INK, 0.028, parent=head_root)
        brows.append(brow)

    # Beak: closed line and open triangular beak, both on XY plane.
    beak_closed = stroke("Chicken_Beak_Closed",
                         [(-0.20, -0.08, 0.12), (0.0, -0.22, 0.12),
                          (0.20, -0.08, 0.12)],
                         INK, 0.035, parent=head_root)
    beak_open = polygon("Chicken_Beak_Open",
                        [(-0.22, -0.06), (0.22, -0.06), (0.0, -0.34)],
                        mats["pale"], head_root, outline_radius=0.022)
    beak_open.scale = (0.01, 0.01, 1.0)
    beak_inner = polygon("Chicken_Beak_Inner",
                         [(-0.12, -0.12), (0.12, -0.12), (0.0, -0.27)],
                         mats["mid"], head_root, outline=False)
    beak_inner.scale = (0.01, 0.01, 1.0)

    chicken_open_parts = objects_named(
        "Chicken_Beak_Open", "Chicken_Beak_Open_Outline", "Chicken_Beak_Open_Outline_ghost",
        "Chicken_Beak_Inner"
    )
    chicken_closed_parts = objects_named("Chicken_Beak_Closed", "Chicken_Beak_Closed_ghost")
    for start, end in ((31, 58), (91, 118), (151, 178), (189, 206)):
        keys = [(1, (0.01, 0.01, 1)), (start, (0.01, 0.01, 1)),
                (start + 2, (1, 1, 1))]
        for f in range(start + 4, end - 1, 4):
            keys.extend([(f, (1, 1, 1)), (f + 2, (0.01, 0.01, 1))])
        keys.extend([(end - 1, (0.01, 0.01, 1)), (FRAME_END, (0.01, 0.01, 1))])
        animate_scale_many(chicken_open_parts, keys)
        animate_scale_many(chicken_closed_parts, inverse_scale_keys(keys))

    for eye in eye_groups:
        blink_keys = [(1, (1, 1, 1))]
        for f in (18, 48, 77, 108, 138, 168, 198, 226):
            blink_keys += [(f, (1, 1, 1)), (f + 1, (1, 0.08, 1)),
                           (f + 2, (1, 1, 1))]
        animate_scale(eye, blink_keys)

    # Head/body attitude and wing flaps during the chicken's lines.
    animate_rotation(head_root, [
        (1, 0.0), (30, 0.0), (31, -0.08), (60, 0.08),
        (61, 0.0), (90, 0.02), (91, -0.09), (120, 0.09),
        (151, 0.10), (180, -0.03), (181, 0.0), (210, 0.0),
        (211, -0.02), (240, 0.0)
    ])
    flap_keys = [(1, 0.0), (30, 0.0)]
    for start in (31, 91, 151):
        for f in range(start, start + 27, 4):
            flap_keys.extend([(f, -0.42), (f + 2, 0.38)])
    flap_keys += [(180, 0.0), (181, 0.0), (240, 0.0)]
    animate_rotation(left_wing, flap_keys)
    animate_rotation(right_wing, [(f, -v) for f, v in flap_keys])
    animate_rotation(body_root, [(1, 0), (30, 0), (31, 0.025),
                                  (60, -0.025), (91, 0.02),
                                  (120, -0.02), (151, 0.035),
                                  (180, 0), (240, 0)])
    animate_location(root, [
        (1, (2.55, -0.12, 0.35)),
        (31, (2.48, -0.10, 0.35)),
        (61, (2.55, -0.12, 0.35)),
        (91, (2.48, -0.10, 0.35)),
        (121, (2.55, -0.12, 0.35)),
        (151, (2.45, -0.08, 0.35)),
        (181, (2.55, -0.12, 0.35)),
        (211, (2.55, -0.12, 0.35))
    ])
    return root, head_root, body_root, left_wing, right_wing


# ---------------------------------------------------------------------------
# Storyboard, captions, camera choreography
# ---------------------------------------------------------------------------

SHOTS = [
    (1, 30, "THE FARM ROAST BATTLE", "NARRATOR",
     "Welcome to the farm's first-ever roast battle!"),
    (31, 60, "CHICKEN STRIKES FIRST", "CHICKEN",
     "Cow, your internet is slower than your chewing!"),
    (61, 90, "COW FIRES BACK", "COW",
     "At least I don't buffer crossing the road!"),
    (91, 120, "CHICKEN DEFENDS", "CHICKEN",
     "I produce breakfast! What's your contribution, a traffic jam?"),
    (121, 150, "COW GETS CONFIDENT", "COW",
     "You're so small, even your shadow needs a magnifying glass!"),
    (151, 180, "CHICKEN'S COMEBACK", "CHICKEN",
     "You're so big, Google Maps must zoom out to find your feet!"),
    (181, 210, "UNEXPECTED TWIST", "COW",
     "Okay, that was actually good."),
    (211, 240, "THE WINNER", "NARRATOR",
     "The farmer wins. Free entertainment!")
]


def caption_center(frame_start):
    """Match the camera centre for each shot so captions remain screen-centred."""
    if 31 <= frame_start <= 60:
        return (2.15, 0.20)
    if 61 <= frame_start <= 90:
        return (-2.05, 0.20)
    if 91 <= frame_start <= 120:
        return (2.0, 0.20)
    if 121 <= frame_start <= 150:
        return (-2.0, 0.20)
    if 151 <= frame_start <= 180:
        return (2.0, 0.05)
    if 181 <= frame_start <= 210:
        return (0.0, 0.0)
    return (0.0, 0.0)


def add_caption(frame_start, frame_end, title, speaker, line, mats):
    # Text is in XY, Z in front of characters, facing the camera.
    # Keep caption within lower third; title is small, dialogue larger.
    center_x, center_y = caption_center(frame_start)
    group = make_empty("Caption_%03d" % frame_start, (center_x, center_y - 0.18, 1.4))
    title_obj = add_text("ShotTitle_%03d" % frame_start, title,
                         (0, -1.98, 0), 0.13, mats["mid"], parent=group)
    speaker_obj = add_text("Speaker_%03d" % frame_start, speaker,
                           (0, -2.16, 0), 0.16, mats["ink"], parent=group)
    dialogue_obj = add_text("Dialogue_%03d" % frame_start, line,
                            (0, -2.48, 0), 0.22, mats["ink"], parent=group)

    # Simple pop-in and hold. Visibility is keyed at shot boundaries.
    for obj in (title_obj, speaker_obj, dialogue_obj):
        obj.scale = (0.001, 0.001, 1)
        obj.keyframe_insert(data_path="scale", frame=frame_start)
        obj.scale = (1, 1, 1)
        obj.keyframe_insert(data_path="scale", frame=min(frame_start + 2, frame_end))
        if frame_end < FRAME_END:
            obj.keyframe_insert(data_path="scale", frame=frame_end)
            obj.scale = (0.001, 0.001, 1)
            obj.keyframe_insert(data_path="scale", frame=frame_end + 1)
        set_linear_interpolation(obj)
    return group


def setup_camera_animation(cam):
    # Ortho scale is the horizontal view width in landscape framing.
    # A 12-unit width gives a 6.75-unit visible height at 16:9.
    camera_keys = [
        (1, (0.0, 0.0, 20.0), 12.0),
        (30, (0.0, 0.0, 20.0), 12.0),
        (31, (2.15, 0.20, 20.0), 10.2),
        (60, (2.15, 0.20, 20.0), 10.2),
        (61, (-2.05, 0.20, 20.0), 10.2),
        (90, (-2.05, 0.20, 20.0), 10.2),
        (91, (2.0, 0.20, 20.0), 10.2),
        (120, (2.0, 0.20, 20.0), 10.2),
        (121, (-2.0, 0.20, 20.0), 10.2),
        (150, (-2.0, 0.20, 20.0), 10.2),
        (151, (2.0, 0.05, 20.0), 10.2),
        (180, (2.0, 0.05, 20.0), 10.2),
        (181, (0.0, 0.0, 20.0), 11.0),
        (210, (0.0, 0.0, 20.0), 11.0),
        (211, (0.0, 0.0, 20.0), 12.0),
        (240, (0.0, 0.0, 20.0), 12.0)
    ]
    for frame, loc, scale in camera_keys:
        cam.location = loc
        cam.keyframe_insert(data_path="location", frame=frame)
        cam.data.ortho_scale = scale
        cam.data.keyframe_insert(data_path="ortho_scale", frame=frame)
    set_linear_interpolation(cam)
    set_linear_interpolation(cam.data)


def add_reaction_marks(mats):
    # Comic emphasis lines around characters; fixed art, not particle effects.
    for i, (cx, cy) in enumerate(((-3.65, 1.15), (3.55, 1.25),
                                  (-3.6, -0.1), (3.6, -0.05))):
        for j in range(3):
            x = cx + (j - 1) * 0.12
            stroke("Reaction_Spark_%d_%d" % (i, j),
                   [(x, cy, 0.12), (x + 0.07, cy + 0.20, 0.12)],
                   MID, 0.012, duplicate=False)


def add_title_card(mats):
    title = add_text("Opening_Title", "COW  VS  CHICKEN",
                     (0, 2.75, 1.0), 0.43, mats["ink"])
    subtitle = add_text("Opening_Subtitle", "A VERY SERIOUS FARM DEBATE",
                        (0, 2.38, 1.0), 0.17, mats["mid"])
    # Small opening title appears briefly, then shrinks away.
    for obj in (title, subtitle):
        obj.scale = (1, 1, 1)
        obj.keyframe_insert(data_path="scale", frame=1)
        obj.keyframe_insert(data_path="scale", frame=18)
        obj.scale = (0.001, 0.001, 1)
        obj.keyframe_insert(data_path="scale", frame=21)
        set_linear_interpolation(obj)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    random.seed(SEED)
    clear_scene()
    scene, cam, mats = setup_scene()

    cow_root, cow_head, cow_body = create_cow(mats)
    chicken_root, chicken_head, chicken_body, left_wing, right_wing = create_chicken(mats)

    add_reaction_marks(mats)
    add_title_card(mats)

    for shot in SHOTS:
        add_caption(*shot[:2], *shot[2:], mats)

    setup_camera_animation(cam)

    # Scene metadata and render-safe defaults.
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
    # Eevee Next is the engine in Blender 4.2+; Blender 4.0/4.1
    # still exposes the legacy Eevee engine identifier.
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
    except (TypeError, ValueError):
        scene.render.engine = 'BLENDER_EEVEE'

    # Property names are stable across the relevant Eevee versions, but
    # guard access so minor API changes do not prevent scene generation.
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 16

    # Set an informative timeline and frame.
    scene.frame_set(1)
    scene.render.use_compositing = False
    scene.render.use_sequencer = False

    # Ensure the active camera is selected for background render.
    scene.camera = cam

    # Save exactly where the GitHub Actions workflow expects it.
    bpy.ops.wm.save_as_mainfile(filepath=OUTPUT_BLEND)
    print("Created Cow vs Chicken scene:", OUTPUT_BLEND)
    print("Frames:", FRAME_START, "-", FRAME_END, "at", FPS, "FPS")


if __name__ == "__main__":
    main()
