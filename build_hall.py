"""Data center hall digital twin, built in Blender from a rack list.

Run headless:
    blender -b --factory-startup --python build_hall.py -- --out OUT_DIR [--racks racks.csv] [--video] [--frames 240]

What it does
1. Reads a rack list (CSV). With no CSV it writes a synthetic one (seeded, no real site data).
2. Builds the hall: raised floor grid with perforated tiles in the cold aisles, racks in rows,
   hot aisle containment, cooling units (CRAH) on the walls, overhead cable trays, row labels.
3. Colors each rack by one of two views (--color-by):
   load    front strip shows power draw (cool blue to hot red); beacons mark alarms, maintenance
           and unbalanced feeds.
   status  the vendor view: each rack shows its project stage (submittal open, late, on the way,
           delivered, installed). Racks not on site yet are drawn as tinted outlines, and a
           magenta beacon marks any rack whose draw exceeds its design power budget.
4. Writes hall.json (every rack with its position and attributes) so a local model can answer
   questions about the hall, a GLB for a web viewer, a hero still, and optionally a flythrough MP4.

Units are meters. Standard rack: 0.6 m wide, 1.2 m deep, 2.0 m tall (42U). Floor tile 0.6 m.
"""

import argparse
import csv
import json
import math
import os
import random
import sys

import bpy
from mathutils import Vector
from datetime import date, timedelta

# ---------------------------------------------------------------------------
# Arguments

argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--racks", default="")
ap.add_argument("--video", action="store_true")
ap.add_argument("--frames", type=int, default=240)
ap.add_argument("--res", type=int, default=1280)
ap.add_argument("--color-by", choices=["load", "status"], default="load",
                help="load: strip shows power draw. status: racks show submittal, delivery and install stage")
args = ap.parse_args(argv)
os.makedirs(args.out, exist_ok=True)

RACK_W, RACK_D, RACK_H = 0.6, 1.2, 2.0
TILE = 0.6
COLD_AISLE = 1.2  # two tiles
HOT_AISLE = 1.2

# ---------------------------------------------------------------------------
# Rack list


# Synthetic project data. Vendors are placeholders; dates are relative to AS_OF, the data date.
AS_OF = date(2027, 2, 1)
VENDOR = {"compute": "VENDOR_A", "storage": "VENDOR_B", "network": "VENDOR_C", "gpu": "VENDOR_D"}
BUDGET = {"compute": 8.0, "storage": 6.0, "network": 4.0, "gpu": 20.0}  # design kW per rack


def synthetic_racks(path):
    """Six rows of twelve racks. Rows face each other in pairs: A/B share a hot aisle, and so on."""
    rnd = random.Random(42)
    rows = "ABCDEF"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rack_id", "row", "position", "kw", "pdu_a_kw", "pdu_b_kw", "u_used", "status", "role",
                    "vendor", "kw_budget", "submittal", "delivery", "install", "need_by", "eta"])
        rnd2 = random.Random(7)  # separate stream, so the power data above stays as it was
        for i, r in enumerate(rows):
            for p in range(1, 13):
                role = rnd.choices(["compute", "storage", "network", "gpu"], [5, 2, 1, 2])[0]
                if p in (1, 12):
                    role = "network"
                base = {"compute": 6.5, "storage": 4.5, "network": 2.5, "gpu": 18.0}[role]
                kw = round(max(0.8, rnd.gauss(base, base * 0.18)), 1)
                split = rnd.gauss(0.5, 0.04)
                if rnd.random() < 0.06:
                    split = rnd.choice([0.25, 0.78])  # an unbalanced feed worth flagging
                a = round(kw * split, 1)
                status = "ok"
                if rnd.random() < 0.04:
                    status = "maintenance"
                if rnd.random() < 0.03:
                    status = "alarm"
                vendor, budget = VENDOR[role], BUDGET[role]
                need_by = date(2027, 1, 20) + timedelta(days=10 * i)  # rows are installed A first
                progress = 1 - i / (len(rows) - 1)
                submittal = "approved"
                if rnd2.random() < 0.06:
                    submittal = "revise_resubmit"
                elif i >= 4 and rnd2.random() < 0.3:
                    submittal = "in_review"
                if submittal != "approved":
                    delivery, install = "not_shipped", "not_started"
                else:
                    x = rnd2.random()
                    delivery = "delivered" if x < progress * 0.92 else ("in_transit" if x < progress * 0.92 + 0.35 else "not_shipped")
                    install = ("installed" if rnd2.random() < progress else "set_in_place") if delivery == "delivered" else "not_started"
                if delivery == "delivered":
                    eta = need_by - timedelta(days=rnd2.randint(3, 20))
                else:
                    eta = max(AS_OF + timedelta(days=rnd2.randint(1, 6)), need_by + timedelta(days=round(rnd2.gauss(-4, 9))))
                w.writerow([f"{r}{p:02d}", r, p, kw, a, round(kw - a, 1), rnd.randint(18, 42), status, role,
                            vendor, budget, submittal, delivery, install, need_by.isoformat(), eta.isoformat()])


racks_csv = args.racks or os.path.join(args.out, "racks.csv")
if not args.racks:
    synthetic_racks(racks_csv)

with open(racks_csv, newline="") as f:
    racks = list(csv.DictReader(f))
for r in racks:
    r["position"] = int(r["position"])
    for k in ("kw", "pdu_a_kw", "pdu_b_kw"):
        r[k] = float(r[k])
    r["u_used"] = int(r["u_used"])
    # Project fields are optional, so an older rack list still builds.
    r["vendor"] = r.get("vendor") or "UNKNOWN"
    r["kw_budget"] = float(r.get("kw_budget") or BUDGET.get(r["role"], 8.0))
    r["submittal"] = r.get("submittal") or "approved"
    r["delivery"] = r.get("delivery") or "delivered"
    r["install"] = r.get("install") or "installed"
    r["need_by"] = r.get("need_by") or AS_OF.isoformat()
    r["eta"] = r.get("eta") or r["need_by"]
    nb, et = date.fromisoformat(r["need_by"]), date.fromisoformat(r["eta"])
    r["over_budget"] = "yes" if r["kw"] > r["kw_budget"] else "no"
    r["days_late"] = max(0, (et - nb).days) if r["delivery"] != "delivered" else 0
    r["late"] = "yes" if r["days_late"] > 0 else "no"
    if r["submittal"] != "approved":
        r["stage"] = "submittal_open"
    elif r["late"] == "yes":
        r["stage"] = "late"
    elif r["delivery"] != "delivered":
        r["stage"] = "on_the_way"
    elif r["install"] == "installed":
        r["stage"] = "installed"
    else:
        r["stage"] = "delivered"

rows = sorted({r["row"] for r in racks})
per_row = max(r["position"] for r in racks)

# Row layout along Y. Pairs face away from their shared hot aisle:
# cold | row A (faces -Y) | hot | row B (faces +Y) | cold | row C ...
row_y = {}
row_facing = {}
y = COLD_AISLE
for i, row in enumerate(rows):
    if i % 2 == 0:
        row_y[row] = y + RACK_D / 2
        row_facing[row] = -1
        y += RACK_D + HOT_AISLE
    else:
        row_y[row] = y + RACK_D / 2
        row_facing[row] = 1
        y += RACK_D + COLD_AISLE

X0 = 3.0  # space for cooling units on the west wall
hall_w = X0 + per_row * RACK_W + 3.0
hall_d = y + 0.6
WALL_H = 4.2

# ---------------------------------------------------------------------------
# Scene and materials

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"


def mat(name, color, rough=0.5, metal=0.0, emit=None, strength=0.0, alpha=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = strength
    if alpha < 1:
        b.inputs["Alpha"].default_value = alpha
        if hasattr(m, "surface_render_method"):
            m.surface_render_method = "BLENDED"
        elif hasattr(m, "blend_method"):
            m.blend_method = "BLEND"
    return m


def pattern(m, scale, c1, c2, mortar, mortar_color, bump=0.0, vertical=False):
    """Drive a material's base color with a brick grid: floor tile seams, perforated door mesh.
    vertical=True maps the grid onto the X/Z plane (rack doors face along Y)."""
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    vec = tc.outputs["Object"]
    if vertical:
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        comb = nt.nodes.new("ShaderNodeCombineXYZ")
        nt.links.new(vec, sep.inputs[0])
        nt.links.new(sep.outputs["X"], comb.inputs["X"])
        nt.links.new(sep.outputs["Z"], comb.inputs["Y"])
        vec = comb.outputs[0]
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.offset = 0.0
    br.inputs["Scale"].default_value = scale
    br.inputs["Color1"].default_value = (*c1, 1)
    br.inputs["Color2"].default_value = (*c2, 1)
    br.inputs["Mortar"].default_value = (*mortar_color, 1)
    br.inputs["Mortar Size"].default_value = mortar
    br.inputs["Brick Width"].default_value = 1.0
    br.inputs["Row Height"].default_value = 1.0
    nt.links.new(vec, br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    if bump:
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = bump
        nt.links.new(br.outputs["Fac"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], b.inputs["Normal"])
    return m


M = {
    "floor": pattern(mat("Floor tile", (0.3, 0.31, 0.33), 0.55), 1 / 0.6, (0.32, 0.33, 0.35), (0.3, 0.31, 0.33), 0.012, (0.08, 0.08, 0.09), 0.2),
    "perf": pattern(mat("Perforated tile", (0.25, 0.42, 0.62), 0.4, 0.3), 30, (0.2, 0.32, 0.45), (0.2, 0.32, 0.45), 0.25, (0.03, 0.04, 0.05), 0.3),
    "wall": mat("Wall", (0.32, 0.34, 0.37), 0.85),
    "rack": mat("Rack body", (0.03, 0.035, 0.04), 0.35, 0.6),
    "door": pattern(mat("Rack door mesh", (0.06, 0.07, 0.08), 0.3, 0.8), 60, (0.07, 0.08, 0.09), (0.06, 0.07, 0.08), 0.35, (0.005, 0.005, 0.006), 0.4, vertical=True),
    "glass": mat("Containment panel", (0.7, 0.8, 0.9), 0.05, 0.0, alpha=0.12),
    "rod": mat("Threaded rod", (0.5, 0.5, 0.52), 0.4, 1.0),
    "plate": mat("Sign plate", (0.05, 0.06, 0.08), 0.5),
    "led_g": mat("LED green", (0.1, 1, 0.3), 0.3, emit=(0.1, 1, 0.3), strength=30.0),
    "led_b": mat("LED blue", (0.2, 0.5, 1), 0.3, emit=(0.2, 0.5, 1), strength=30.0),
    "frame": mat("Containment frame", (0.75, 0.76, 0.78), 0.3, 0.9),
    "crah": mat("Cooling unit", (0.9, 0.9, 0.88), 0.5),
    "tray_fiber": mat("Fiber tray", (0.95, 0.75, 0.05), 0.5),
    "tray_power": mat("Ladder tray", (0.6, 0.62, 0.65), 0.4, 0.9),
    "label": mat("Label", (1, 1, 1), 0.5, emit=(1, 1, 1), strength=2.0),
    "alarm": mat("Alarm beacon", (1, 0.1, 0.05), 0.3, emit=(1, 0.1, 0.05), strength=25.0),
    "maint": mat("Maintenance beacon", (1, 0.7, 0.05), 0.3, emit=(1, 0.7, 0.05), strength=20.0),
    "warn": mat("Feed imbalance", (1, 0.45, 0.0), 0.3, emit=(1, 0.45, 0.0), strength=12.0),
    "budget": mat("Over power budget", (1, 0.1, 0.8), 0.3, emit=(1, 0.1, 0.8), strength=20.0),
}
STAGE_COLOR = {
    "installed": (0.04, 0.75, 0.18),
    "delivered": (0.08, 0.35, 1.0),
    "on_the_way": (0.7, 0.74, 0.82),
    "late": (1.0, 0.04, 0.02),
    "submittal_open": (1.0, 0.5, 0.0),
}
# Low emission keeps the hues saturated under AgX; strong emission washes them to white.
STAGE_MAT = {k: mat(f"Stage {k}", c, 0.3, emit=c, strength=1.2) for k, c in STAGE_COLOR.items()}
GHOST_MAT = {k: mat(f"Ghost {k}", c, 0.2, emit=c, strength=0.25, alpha=0.14) for k, c in STAGE_COLOR.items()}
STATUS = args.color_by == "status"

collections = {}


def coll(name):
    if name not in collections:
        c = bpy.data.collections.new(name)
        scene.collection.children.link(c)
        collections[name] = c
    return collections[name]


def box(name, size, loc, material, collection):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(scale=True)
    o.data.materials.append(material)
    for c in o.users_collection:
        c.objects.unlink(o)
    coll(collection).objects.link(o)
    return o


def text(name, body, loc, rot, size, collection):
    bpy.ops.object.text_add(location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.data.body = body
    o.data.size = size
    o.data.align_x = "CENTER"
    o.data.extrude = 0.005
    o.data.materials.append(M["label"])
    for c in o.users_collection:
        c.objects.unlink(o)
    coll(collection).objects.link(o)
    return o


def heat(kw, lo=1.0, hi=18.0):
    """Blue at low draw, green, yellow, red at high draw."""
    t = max(0.0, min(1.0, (kw - lo) / (hi - lo)))
    stops = [(0.0, (0.1, 0.4, 1.0)), (0.35, (0.1, 0.9, 0.5)), (0.65, (1.0, 0.85, 0.1)), (1.0, (1.0, 0.15, 0.05))]
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0)
            return tuple(c0[i] + (c1[i] - c0[i]) * k for i in range(3))
    return stops[-1][1]


# ---------------------------------------------------------------------------
# Building

# Floor: one slab plus perforated tiles in each cold aisle.
box("Raised floor", (hall_w, hall_d, 0.05), (hall_w / 2, hall_d / 2, -0.025), M["floor"], "Floor")
cold_aisles = []
yy = 0.0
cold_aisles.append((yy, COLD_AISLE))
for i, row in enumerate(rows):
    if i % 2 == 1:
        start = row_y[row] + RACK_D / 2
        cold_aisles.append((start, COLD_AISLE))
for (y0, depth) in cold_aisles:
    for p in range(per_row):
        x = X0 + RACK_W * p + RACK_W / 2
        box(f"Perf tile {y0:.1f}-{p}", (TILE * 0.96, depth * 0.96, 0.01), (x, y0 + depth / 2, 0.006), M["perf"], "Floor")

# Walls (three, so the camera can look in from the open side).
box("Wall north", (hall_w, 0.2, WALL_H), (hall_w / 2, hall_d + 0.1, WALL_H / 2), M["wall"], "Building")
box("Wall west", (0.2, hall_d, WALL_H), (-0.1, hall_d / 2, WALL_H / 2), M["wall"], "Building")
box("Wall east", (0.2, hall_d, WALL_H), (hall_w + 0.1, hall_d / 2, WALL_H / 2), M["wall"], "Building")

# Cooling units on the west and east walls, one facing each aisle.
crah_y = [y0 + d / 2 for (y0, d) in cold_aisles]
for i, cy in enumerate(crah_y):
    for side, cx, gx in (("W", 0.6, 1.06), ("E", hall_w - 0.6, hall_w - 1.06)):
        box(f"CRAH {side}{i + 1}", (0.9, 2.4, 1.95), (cx, cy, 0.975), M["crah"], "Cooling")
        box(f"CRAH grille {side}{i + 1}", (0.02, 2.1, 0.9), (gx, cy, 1.35), M["door"], "Cooling")

# Ceiling slab: shown in eye level shots, hidden in overhead ones.
ceiling = box("Ceiling", (hall_w, hall_d, 0.2), (hall_w / 2, hall_d / 2, WALL_H + 0.1), M["wall"], "Building")

# Racks.
rack_objs = {}
for r in racks:
    row, p = r["row"], r["position"]
    x = X0 + RACK_W * (p - 1) + RACK_W / 2
    yc = row_y[row]
    face = row_facing[row]
    on_site = r["delivery"] == "delivered"
    ghost = STATUS and not on_site  # not on site yet: drawn as a tinted outline where it will go
    body = box(f"Rack {r['rack_id']}", (RACK_W * 0.97, RACK_D, RACK_H), (x, yc, RACK_H / 2),
               GHOST_MAT[r["stage"]] if ghost else M["rack"], f"Row {row}")
    if STATUS:
        box(f"Stage cap {r['rack_id']}", (RACK_W * 0.9, RACK_D * 0.9, 0.012), (x, yc, RACK_H + 0.007), STAGE_MAT[r["stage"]], f"Row {row}")
    # Front door, slightly proud of the body on the cold aisle side.
    door_y = yc + face * (RACK_D / 2 + 0.01)
    if not ghost:
        box(f"Door {r['rack_id']}", (RACK_W * 0.93, 0.02, RACK_H * 0.96), (x, door_y, RACK_H / 2), M["door"], f"Row {row}")
    # Status strip colored by power draw.
    if STATUS:
        strip, strip_h = STAGE_MAT[r["stage"]], 0.18
    else:
        strip, strip_h = mat(f"Load {r['rack_id']}", heat(r["kw"]), 0.3, emit=heat(r["kw"]), strength=5.0), 0.07
    box(f"Load strip {r['rack_id']}", (RACK_W * 0.85, 0.014, strip_h), (x, door_y + face * 0.012, RACK_H - 0.06 - strip_h / 2), strip, f"Row {row}")
    # Server activity LEDs behind the door mesh, more of them the more U are in use.
    rnd = random.Random(r["rack_id"])
    for k in range(0 if ghost else max(2, r["u_used"] // 5)):
        lz = rnd.uniform(0.15, RACK_H - 0.25)
        lx = x + rnd.uniform(-RACK_W * 0.35, RACK_W * 0.35)
        box(f"LED {r['rack_id']}-{k}", (0.012, 0.004, 0.012), (lx, door_y + face * 0.012, lz), M["led_g"] if rnd.random() < 0.8 else M["led_b"], f"Row {row}")
    # Beacons on top for alarms, maintenance and unbalanced feeds.
    imbalance = abs(r["pdu_a_kw"] - r["pdu_b_kw"]) / max(r["kw"], 0.1)
    beacon = None
    if STATUS:
        beacon = M["budget"] if r["over_budget"] == "yes" else None
    elif r["status"] == "alarm":
        beacon = M["alarm"]
    elif r["status"] == "maintenance":
        beacon = M["maint"]
    elif imbalance > 0.3:
        beacon = M["warn"]
    if beacon:
        bpy.ops.mesh.primitive_cylinder_add(radius=0.07, depth=0.12, location=(x, yc, RACK_H + 0.06))
        b = bpy.context.active_object
        b.name = f"Beacon {r['rack_id']}"
        b.data.materials.append(beacon)
        for c in b.users_collection:
            c.objects.unlink(b)
        coll(f"Row {row}").objects.link(b)
    r["imbalance"] = round(imbalance, 2)
    r["x"], r["y"] = round(x, 2), round(yc, 2)
    r["faces"] = "south" if face < 0 else "north"
    rack_objs[r["rack_id"]] = body

# Hot aisle containment: roof and end doors over each hot aisle (between row pairs).
for i in range(0, len(rows) - 1, 2):
    a, b = rows[i], rows[i + 1]
    y0 = row_y[a] + RACK_D / 2
    y1 = row_y[b] - RACK_D / 2
    cx = X0 + per_row * RACK_W / 2
    cy = (y0 + y1) / 2
    length = per_row * RACK_W
    box(f"Containment roof {a}{b}", (length, y1 - y0, 0.02), (cx, cy, RACK_H + 0.01), M["glass"], "Containment")
    for end, ex in (("W", X0 - 0.01), ("E", X0 + length + 0.01)):
        box(f"Containment door {a}{b} {end}", (0.03, y1 - y0, RACK_H), (ex, cy, RACK_H / 2), M["glass"], "Containment")
        box(f"Door frame {a}{b} {end}", (0.05, y1 - y0, 0.05), (ex, cy, RACK_H), M["frame"], "Containment")

# Overhead cable trays above each row: yellow fiber tray and a steel ladder tray for power.
for row in rows:
    yc = row_y[row]
    cx = X0 + per_row * RACK_W / 2
    length = per_row * RACK_W + 1.0
    box(f"Fiber tray {row}", (length, 0.3, 0.1), (cx, yc - 0.25, RACK_H + 0.55), M["tray_fiber"], "Cable trays")
    box(f"Power tray {row}", (length, 0.45, 0.06), (cx, yc + 0.25, RACK_H + 0.85), M["tray_power"], "Cable trays")
    # Threaded rods hang both trays from the slab every 1.8 m.
    hx = X0 - 0.3
    while hx <= X0 + per_row * RACK_W + 0.4:
        for dy, z0 in ((-0.25, RACK_H + 0.55), (0.25, RACK_H + 0.85)):
            for side in (-1, 1):
                rod_len = WALL_H - z0
                bpy.ops.mesh.primitive_cylinder_add(radius=0.008, depth=rod_len, vertices=8, location=(hx, yc + dy + side * (0.17 if dy < 0 else 0.24), z0 + rod_len / 2))
                rod = bpy.context.active_object
                rod.data.materials.append(M["rod"])
                for c in rod.users_collection:
                    c.objects.unlink(rod)
                coll("Cable trays").objects.link(rod)
        hx += 1.8
    # Row sign on a dark plate above the west end, readable from the open south side.
    sx = X0 + 0.6
    box(f"Sign plate {row}", (0.9, 0.02, 0.34), (sx, yc, RACK_H + 0.28), M["plate"], "Labels")
    text(f"Label row {row}", f"ROW {row}", (sx, yc - 0.02, RACK_H + 0.18), (math.radians(90), 0, 0), 0.24, "Labels")

# ---------------------------------------------------------------------------
# Light, camera, render

bpy.ops.object.light_add(type="AREA", location=(hall_w / 2, hall_d / 2, WALL_H - 0.1))
key = bpy.context.active_object
key.data.size = max(hall_w, hall_d)
key.data.energy = 1800
for i in range(3):
    bpy.ops.object.light_add(type="AREA", location=(X0 + per_row * RACK_W * (i + 0.5) / 3, hall_d / 2, WALL_H - 0.2))
    l = bpy.context.active_object
    l.data.shape = "RECTANGLE"
    l.data.size, l.data.size_y = 0.3, hall_d * 0.9
    l.data.energy = 700
    l.data.color = (0.92, 0.96, 1.0)

world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.02, 0.025, 0.035, 1)

bpy.ops.object.camera_add()
cam = bpy.context.active_object
cam.data.lens = 22
scene.camera = cam
target = bpy.data.objects.new("Camera target", None)
scene.collection.objects.link(target)
track = cam.constraints.new("TRACK_TO")
track.target = target
track.track_axis = "TRACK_NEGATIVE_Z"
track.up_axis = "UP_Y"

engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in {e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items} else "BLENDER_EEVEE"
scene.render.engine = engine
scene.render.resolution_x = args.res
scene.render.resolution_y = int(args.res * 9 / 16)
scene.render.fps = 24
try:
    scene.eevee.taa_render_samples = 32
    scene.eevee.use_raytracing = True
except AttributeError:
    pass
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"

# Hero still: three quarter view from the open south side, high.
cam.location = (hall_w * 0.95, -4.5, 6.5)
target.location = (hall_w * 0.45, hall_d * 0.55, 0.6)
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = os.path.join(args.out, "hall-hero.png")
ceiling.hide_render = True
bpy.ops.render.render(write_still=True)
ceiling.hide_render = False

# Aisle still: eye height in the cold aisle between rows B and C, looking down the row.
aisle_cy = (row_y[rows[1]] + RACK_D / 2 + COLD_AISLE / 2) if len(rows) > 2 else COLD_AISLE / 2
cam.location = (X0 + per_row * RACK_W + 1.2, aisle_cy - 0.2, 1.55)
target.location = (X0, aisle_cy + 0.1, 1.2)
scene.render.filepath = os.path.join(args.out, "hall-aisle.png")
bpy.ops.render.render(write_still=True)

# Plan view (status mode): straight down, no ceiling or trays, so every rack's stage reads at once.
if STATUS:
    cam.constraints.remove(track)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = max(hall_w, hall_d * 16 / 9) * 1.04
    cam.location = (hall_w / 2, hall_d / 2, 20)
    cam.rotation_euler = (0, 0, 0)
    trays = collections.get("Cable trays")
    if trays:
        trays.hide_render = True
    ceiling.hide_render = True
    scene.render.filepath = os.path.join(args.out, "hall-plan.png")
    bpy.ops.render.render(write_still=True)
    ceiling.hide_render = False
    if trays:
        trays.hide_render = False
    cam.data.type = "PERSP"
    track = cam.constraints.new("TRACK_TO")
    track.target = target
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

# Flythrough: in along the first cold aisle at eye height, then up and over the hall.
if args.video:
    n = args.frames
    aisle_y = cold_aisles[1][0] + COLD_AISLE / 2 if len(cold_aisles) > 1 else COLD_AISLE / 2
    keys = [
        (1, (X0 - 2.0, aisle_y, 1.6), (X0 + 3, aisle_y, 1.2)),
        (int(n * 0.4), (X0 + per_row * RACK_W - 1.0, aisle_y, 1.6), (X0 + per_row * RACK_W + 2, aisle_y, 1.0)),
        # Out past the rack ends into the east walkway, then straight up there, clear of trays.
        (int(n * 0.52), (X0 + per_row * RACK_W + 1.4, aisle_y, 1.7), (X0 + per_row * RACK_W + 1.4, hall_d * 0.6, 1.2)),
        (int(n * 0.72), (X0 + per_row * RACK_W + 1.4, aisle_y - 0.5, 4.8), (hall_w * 0.45, hall_d * 0.5, 0.8)),
        (n, (hall_w * 0.5, -5.0, 8.5), (hall_w * 0.5, hall_d * 0.5, 0.5)),
    ]
    for f, loc, tgt in keys:
        scene.frame_set(f)
        cam.location = loc
        target.location = tgt
        cam.keyframe_insert("location")
        target.keyframe_insert("location")
    for obj in (cam, target):
        if obj.animation_data and obj.animation_data.action:
            for fc in getattr(obj.animation_data.action, "fcurves", []):
                for kp in fc.keyframe_points:
                    kp.interpolation = "BEZIER"
    # Ceiling on while the camera is in the aisle, off once it climbs over the racks.
    for f, hidden in ((1, False), (int(n * 0.68), False), (int(n * 0.68) + 1, True)):
        scene.frame_set(f)
        ceiling.hide_render = hidden
        ceiling.keyframe_insert("hide_render")
    scene.frame_start, scene.frame_end = 1, n
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.filepath = os.path.join(args.out, "hall-flythrough.mp4")
    bpy.ops.render.render(animation=True)

# ---------------------------------------------------------------------------
# Data for a local model, and a web 3D file

summary = {
    "hall": {"width_m": round(hall_w, 1), "depth_m": round(hall_d, 1), "rows": rows, "racks_per_row": per_row},
    "totals": {
        "racks": len(racks),
        "it_load_kw": round(sum(r["kw"] for r in racks), 1),
        "alarms": [r["rack_id"] for r in racks if r["status"] == "alarm"],
        "maintenance": [r["rack_id"] for r in racks if r["status"] == "maintenance"],
        "unbalanced_feeds": [r["rack_id"] for r in racks if r["imbalance"] > 0.3],
        "as_of": AS_OF.isoformat(),
        "late": [r["rack_id"] for r in racks if r["late"] == "yes"],
        "awaiting_delivery": [r["rack_id"] for r in racks if r["delivery"] != "delivered"],
        "submittals_open": [r["rack_id"] for r in racks if r["submittal"] != "approved"],
        "over_budget": [r["rack_id"] for r in racks if r["over_budget"] == "yes"],
        "by_stage": {k: sum(1 for r in racks if r["stage"] == k) for k in STAGE_COLOR},
    },
    "rows": {
        row: {
            "kw": round(sum(r["kw"] for r in racks if r["row"] == row), 1),
            "faces": "south" if row_facing[row] < 0 else "north",
        }
        for row in rows
    },
    "racks": racks,
}
with open(os.path.join(args.out, "hall.json"), "w") as f:
    json.dump(summary, f, indent=1)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(args.out, "hall.blend"))
bpy.data.objects.remove(ceiling)  # the web viewer looks in from above
bpy.ops.export_scene.gltf(filepath=os.path.join(args.out, "hall.glb"), export_format="GLB", export_apply=True, use_selection=False, export_cameras=False, export_lights=False)
print("DC_TWIN_DONE", json.dumps(summary["totals"]))
