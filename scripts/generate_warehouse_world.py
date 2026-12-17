#!/usr/bin/env python3
"""Generate the Webots warehouse world and the matching station file from ONE layout definition.

    python3 scripts/generate_warehouse_world.py

Writes three worlds and the matching station file:
  src/amr_simulation/worlds/warehouse.wbt          one robot at the origin (the original setup)
  src/amr_simulation/worlds/warehouse_fleet.wbt    three robots on parking bays (amr1..amr3)
  src/amr_simulation/worlds/warehouse_dataset.wbt  no AMRs, a supervisor camera rig for synthetic training data
  src/amr_simulation/worlds/textures/sku_*.png     printed tote labels, one per SKU
  src/amr_tasks/config/stations.yaml World frame = map frame: the robot spawns at the origin
facing +x, and SLAM/AMCL put the map origin at the spawn pose.

Layout (metres), 12 x 10 m building, walls at x = +-6, y = +-5:

    y=5  ┌──────────────────────────────────────────────┐
         │  [ rack_A1 ]      [ rack_A2 ]       ▣ pillar │
         │   aisle A (y=2.6)                  packing ■ │
         │  [ rack_B1 ]      [ rack_B2 ]                │
         │   aisle B (y=0)   ● robot spawn              │
         │  [ rack_C1 ]      [ rack_C2 ]                │
         │ ⚡   south cross area (y=-3.4)      shipping ■│
    y=-5 └──────────────────────────────────────────────┘
        x=-6   W bays x[-4.4,-1.6]  E bays x[0,2.8]     x=6
"""
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORLDS = ROOT / 'src/amr_simulation/worlds'
WORLD = WORLDS / 'warehouse.wbt'
TEXTURES = WORLDS / 'textures'
STATIONS = ROOT / 'src/amr_tasks/config/stations.yaml'

HALF_X, HALF_Y, WALL_T, WALL_H = 6.0, 5.0, 0.15, 1.2
RACK_LEN, RACK_DEPTH, RACK_H = 2.8, 0.8, 1.8
BAYS_X = {'1': -3.0, '2': 1.4}                    # west / east bay centres
ROWS_Y = {'A': 3.9, 'B': 1.3, 'C': -1.3}          # rack row centres -> aisles at y = 2.6, 0.0 and south area
PICK_Y = {'A': 2.6, 'B': 0.0, 'C': -2.6}          # robot pick pose: aisle centre, facing the rack (north)
INVENTORY = {
    'rack_A1': ['bolts_m8', 'nuts_m8', 'washers_m8'],
    'rack_A2': ['bearings_6204', 'oil_seals', 'circlips'],
    'rack_B1': ['cable_ties', 'wiring_harness', 'connectors'],
    'rack_B2': ['motor_controller', 'hall_sensors', 'bms_board'],
    'rack_C1': ['brake_pads', 'disc_rotors', 'brake_fluid'],
    'rack_C2': ['battery_cells', 'cell_holders', 'nickel_strips'],
}
# (name, type, pose x, y, yaw_deg, fixture centre x, y, size x, y, z, colour)
FIXTURES = [
    ('packing_station', 'packing', 4.0, 2.6, 0, 5.3, 2.6, 0.8, 1.4, 0.9, (0.15, 0.6, 0.3)),
    ('shipping_dock', 'shipping', 4.0, -3.4, 0, 5.3, -3.4, 0.8, 1.4, 0.9, (0.2, 0.45, 0.75)),
    ('charging_dock', 'charger', -4.7, -3.4, 180, -5.7, -3.4, 0.3, 0.6, 0.5, (0.95, 0.8, 0.1)),
]
PILLARS = [(3.6, 4.2), (-2.4, -4.1)]


def box_solid(name, x, y, sx, sy, sz, rgb, z0=0.0, rough=0.7):
    r, g, b = rgb
    return f'''Solid {{
  translation {x:.3f} {y:.3f} {z0 + sz / 2:.3f}
  children [
    Shape {{
      appearance PBRAppearance {{ baseColor {r} {g} {b} roughness {rough} metalness 0 }}
      geometry Box {{ size {sx:.3f} {sy:.3f} {sz:.3f} }}
    }}
  ]
  name "{name}"
  boundingObject Box {{ size {sx:.3f} {sy:.3f} {sz:.3f} }}
}}
'''


def rack(name, x, y):
    """Collision box for the whole rack, plus visual uprights and shelf beams."""
    beams = ''.join(f'''    Pose {{ translation 0 0 {h - RACK_H / 2:.2f} children [ Shape {{ appearance PBRAppearance {{ baseColor 0.9 0.45 0.1 roughness 0.5 }} geometry Box {{ size {RACK_LEN:.2f} {RACK_DEPTH + 0.02:.2f} 0.05 }} }} ] }}
''' for h in (0.35, 0.9, 1.45, 1.78))
    uprights = ''.join(f'''    Pose {{ translation {dx:.2f} {dy:.2f} 0 children [ Shape {{ appearance PBRAppearance {{ baseColor 0.1 0.25 0.6 roughness 0.4 }} geometry Box {{ size 0.08 0.08 {RACK_H:.2f} }} }} ] }}
''' for dx in (-RACK_LEN / 2 + 0.04, 0, RACK_LEN / 2 - 0.04) for dy in (-RACK_DEPTH / 2 + 0.04, RACK_DEPTH / 2 - 0.04))
    # Floor-level pallet loads: a solid face from 0 to 0.45 m. Webots' LiDAR ray-casts against visible geometry,
    # and at the scanner height (0.27 m) an empty rack is only thin uprights, so SLAM mapped racks as dots and
    # Nav2 would plan through them. Real racked warehouses have the same 2D-LiDAR blind spot.
    pallets = f'''    Pose {{ translation 0 0 {0.225 - RACK_H / 2:.3f} children [ Shape {{ appearance PBRAppearance {{ baseColor 0.6 0.45 0.28 roughness 0.9 }} geometry Box {{ size {RACK_LEN - 0.06:.2f} {RACK_DEPTH - 0.04:.2f} 0.45 }} }} ] }}
'''
    return f'''Solid {{
  translation {x:.3f} {y:.3f} {RACK_H / 2:.3f}
  children [
{pallets}{beams}{uprights}  ]
  name "{name}"
  boundingObject Box {{ size {RACK_LEN:.2f} {RACK_DEPTH:.2f} {RACK_H:.2f} }}
}}
'''


def floor_patch(x, y, sx, sy, rgb):
    r, g, b = rgb
    return f'''Pose {{
  translation {x:.3f} {y:.3f} 0.002
  children [ Shape {{ appearance PBRAppearance {{ baseColor {r} {g} {b} roughness 1 }} geometry Plane {{ size {sx:.2f} {sy:.2f} }} }} ]
}}
'''


def viewpoint():
    # camera at (0, -10.5, 13) looking at (0, 0.5, 0): yaw +90 deg then pitch down
    pitch, yaw = math.atan2(13, 11.0), math.pi / 2
    # rotation R = Rz(yaw) * Ry(pitch) as axis-angle
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    R = [[cy * cp, -sy, cy * sp], [sy * cp, cy, sy * sp], [-sp, 0, cp]]
    ang = math.acos(max(-1, min(1, (R[0][0] + R[1][1] + R[2][2] - 1) / 2)))
    ax = [R[2][1] - R[1][2], R[0][2] - R[2][0], R[1][0] - R[0][1]]
    n = math.sqrt(sum(a * a for a in ax))
    ax = [a / n for a in ax]
    return f'''Viewpoint {{
  orientation {ax[0]:.4f} {ax[1]:.4f} {ax[2]:.4f} {ang:.4f}
  position 0 -10.5 13
}}
'''


# ---------------------------------------------------------------- products (perception)
SKUS = [sku for rack_items in INVENTORY.values() for sku in rack_items]      # class ids = this order
COLUMNS_DX = (-0.9, 0.0, 0.9)          # tote columns along a rack; column i holds INVENTORY[rack][i]
LEVELS_Z = (0.35, 0.9, 1.45)            # shelf beam heights; totes stand on them
TOTE = (0.50, 0.40, 0.30)               # tote size x (along rack), y (depth), z
# Stock that the inventory file lists but that is physically missing: the camera check should catch it.
STOCKOUTS = {'circlips'}
RACK_TINT = {'rack_A1': (0.30, 0.42, 0.58), 'rack_A2': (0.55, 0.33, 0.30), 'rack_B1': (0.28, 0.50, 0.36),
             'rack_B2': (0.45, 0.36, 0.58), 'rack_C1': (0.62, 0.50, 0.22), 'rack_C2': (0.25, 0.52, 0.56)}
# Parking bays for the fleet, east of the racks, facing west into the aisles.
PARKING = [('parking_1', 4.5, 1.0, 180), ('parking_2', 4.5, 0.0, 180), ('parking_3', 4.5, -1.0, 180)]
FLEET = [('amr1', (0.10, 0.30, 0.80)), ('amr2', (0.05, 0.55, 0.50)), ('amr3', (0.50, 0.28, 0.70))]
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'


def hash_sku(sku):
    h = 2166136261
    for ch in sku.encode():
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return h


def sku_texture(sku, tint, col):
    """512x512 tote texture: coloured plastic with a white label card, pictogram, SKU name and barcode."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new('RGB', (512, 512), tuple(int(c * 255) for c in tint))
    d = ImageDraw.Draw(im)
    for y in range(0, 512, 64):  # moulded ribs
        d.line([(0, y), (512, y)], fill=tuple(int(c * 215) for c in tint), width=6)
    d.rounded_rectangle((56, 120, 456, 392), 18, fill=(246, 246, 240), outline=(40, 40, 40), width=6)
    ink = (25, 25, 25)
    if col == 0:
        d.ellipse((82, 158, 202, 278), fill=ink)
    elif col == 1:
        d.polygon([(142, 158), (202, 278), (82, 278)], fill=ink)
    else:
        d.rectangle((92, 168, 192, 268), fill=ink)
    words = sku.upper().split('_')
    d.text((222, 170), words[0][:9], font=ImageFont.truetype(FONT, 40), fill=ink)
    d.text((222, 222), ' '.join(words[1:])[:10], font=ImageFont.truetype(FONT, 30), fill=ink)
    h = hash_sku(sku)
    for i in range(34):  # barcode stripe, unique per SKU
        if (h >> (i % 30)) & 1:
            d.rectangle((84 + i * 11, 300, 84 + i * 11 + 6, 372), fill=ink)
    return im


def tote(rack_name, col, level, sku, x, y, z, defs):
    sx, sy, sz = TOTE
    i = (list(INVENTORY).index(rack_name) * 9 + col * 3 + level)   # unique per tote: segmentation colour
    r, g, b = (40 + (i % 6) * 40) / 255, (30 + ((i // 6) % 9) * 25) / 255, (60 + (i * 7) % 150) / 255
    def_name = f'DEF T_{rack_name}_{col}_{level} ' if defs else ''
    return (f'{def_name}Solid {{\n'
            f'  translation {x:.3f} {y:.3f} {z:.3f}\n'
            f'  children [\n'
            f'    Shape {{\n'
            f'      appearance PBRAppearance {{ baseColorMap ImageTexture {{ url [ "textures/sku_{sku}.png" ] }} '
            f'roughness 0.8 metalness 0 }}\n'
            f'      geometry Box {{ size {sx:.2f} {sy:.2f} {sz:.2f} }}\n'
            f'    }}\n'
            f'  ]\n'
            f'  name "tote_{rack_name}_{col}_{level}"\n'
            f'  model "{sku}"\n'
            f'  boundingObject Box {{ size {sx:.2f} {sy:.2f} {sz:.2f} }}\n'
            f'  recognitionColors [ {r:.3f} {g:.3f} {b:.3f} ]\n'
            f'}}\n')


def products(defs=False, stockouts=STOCKOUTS):
    out = []
    for row, ry in ROWS_Y.items():
        for bay, bx in BAYS_X.items():
            rack_name = f'rack_{row}{bay}'
            for col, sku in enumerate(INVENTORY[rack_name]):
                if sku in stockouts:
                    continue
                for lv, h in enumerate(LEVELS_Z):
                    out.append(tote(rack_name, col, lv, sku, bx + COLUMNS_DX[col], ry,
                                    h + 0.025 + TOTE[2] / 2, defs))
    return ''.join(out)


# ---------------------------------------------------------------- robots
ROBOT_TEMPLATE = '''Robot {
  translation @X@ @Y@ 0.12
  rotation 0 0 1 @YAW@
  name "@NAME@"
  controller "<extern>"
  children [
    Shape {
      appearance PBRAppearance { baseColor @RGB@ roughness 0.6 metalness 0.1 }
      geometry Box { size 0.50 0.36 0.20 }
    }
    HingeJoint {
      jointParameters HingeJointParameters { anchor 0 0.20 -0.045 axis 0 1 0 }
      device [ RotationalMotor { name "left_wheel_joint" maxTorque 20 } PositionSensor { name "left_wheel_sensor" } ]
      endPoint Solid {
        translation 0 0.20 -0.045
        rotation 1 0 0 1.5708
        children [ Shape { appearance PBRAppearance { baseColor 0.08 0.08 0.08 roughness 1 } geometry Cylinder { radius 0.075 height 0.04 } } ]
        name "left_wheel"
        boundingObject Cylinder { radius 0.075 height 0.04 }
        physics Physics { mass 0.8 }
      }
    }
    HingeJoint {
      jointParameters HingeJointParameters { anchor 0 -0.20 -0.045 axis 0 1 0 }
      device [ RotationalMotor { name "right_wheel_joint" maxTorque 20 } PositionSensor { name "right_wheel_sensor" } ]
      endPoint Solid {
        translation 0 -0.20 -0.045
        rotation 1 0 0 1.5708
        children [ Shape { appearance PBRAppearance { baseColor 0.08 0.08 0.08 roughness 1 } geometry Cylinder { radius 0.075 height 0.04 } } ]
        name "right_wheel"
        boundingObject Cylinder { radius 0.075 height 0.04 }
        physics Physics { mass 0.8 }
      }
    }
    # Passive ball casters (front and rear): frictionless contact via contactMaterial "caster".
    Pose { translation 0.20 0 -0.09 children [ Shape { appearance PBRAppearance { baseColor 0.6 0.6 0.6 roughness 0.5 } geometry Sphere { radius 0.03 } } ] }
    Pose { translation -0.20 0 -0.09 children [ Shape { appearance PBRAppearance { baseColor 0.6 0.6 0.6 roughness 0.5 } geometry Sphere { radius 0.03 } } ] }
    # 2D LiDAR at 0.27 m. minRange 0.2 ignores the robot's own camera mast just behind it.
    Lidar {
      translation 0.15 0 0.15
      name "amr_lidar"
      horizontalResolution 360
      fieldOfView 6.28318
      numberOfLayers 1
      near 0.2
      minRange 0.2
      maxRange 8
      noise 0
    }
    # Camera mast behind the LiDAR; camera at 0.72 m looking forward and slightly up at the shelves.
    Pose { translation 0.06 0 0.35 children [ Shape { appearance PBRAppearance { baseColor 0.2 0.2 0.22 roughness 0.6 } geometry Box { size 0.03 0.03 0.50 } } ] }
    Pose { translation 0.10 0 0.60 children [ Shape { appearance PBRAppearance { baseColor 0.15 0.15 0.15 roughness 0.4 } geometry Box { size 0.08 0.10 0.05 } } ] }
    Camera {
      translation 0.15 0 0.60
      rotation 0 1 0 -0.14
      name "front_camera"
      fieldOfView 2.0
      width 640
      height 480
      near 0.05
      recognition Recognition { maxRange 8 occlusion 0 frameThickness 0 }
    }
  ]
  contactMaterial "caster"
  boundingObject Group {
    children [
      Box { size 0.50 0.36 0.20 }
      Pose { translation 0.20 0 -0.09 children [ Sphere { radius 0.03 } ] }
      Pose { translation -0.20 0 -0.09 children [ Sphere { radius 0.03 } ] }
    ]
  }
  physics Physics { mass 15 }
}
'''

DATASET_RIG = '''DEF DATASET_RIG Robot {
  translation 0 0 0.72
  name "DatasetRig"
  controller "<extern>"
  supervisor TRUE
  children [
    Camera {
      name "front_camera"
      fieldOfView 2.0
      width 640
      height 480
      near 0.05
      recognition Recognition { maxRange 8 occlusion 0 frameThickness 0 segmentation TRUE }
    }
  ]
}
DEF RIG_SUN DirectionalLight { direction 0.3 0.4 -1 intensity 0.6 castShadows FALSE }
'''


def robot_node(name, x, y, yaw_deg, rgb):
    return (ROBOT_TEMPLATE.replace('@X@', f'{x:.3f}').replace('@Y@', f'{y:.3f}')
            .replace('@YAW@', f'{math.radians(yaw_deg):.4f}').replace('@NAME@', name)
            .replace('@RGB@', ' '.join(f'{c:.2f}' for c in rgb)))


def header(title, light_def=''):
    return ('#VRML_SIM R2025a utf8\n\n'
            'EXTERNPROTO "https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/objects/backgrounds/'
            'protos/TexturedBackground.proto"\n'
            'EXTERNPROTO "https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/objects/backgrounds/'
            'protos/TexturedBackgroundLight.proto"\n\n'
            'WorldInfo {\n'
            f'  title "{title}"\n'
            '  basicTimeStep 20\n'
            '  contactProperties [\n'
            '    # Frictionless contact for the passive ball casters (default floor vs "caster")\n'
            '    ContactProperties {\n'
            '      material2 "caster"\n'
            '      coulombFriction [ 0 ]\n'
            '    }\n'
            '  ]\n'
            '}\n\n' + viewpoint() + '\nTexturedBackground {\n}\n\n'
            + light_def + 'TexturedBackgroundLight {\n}\n\n')


def building():
    parts = ['# ---------------- building ----------------\n',
             box_solid('warehouse_floor', 0, 0, 2 * HALF_X + 1, 2 * HALF_Y + 1, 0.1, (0.62, 0.63, 0.6), z0=-0.1,
                       rough=1)]
    for name, x, y, sx, sy in [('wall_north', 0, HALF_Y, 2 * HALF_X + WALL_T, WALL_T),
                               ('wall_south', 0, -HALF_Y, 2 * HALF_X + WALL_T, WALL_T),
                               ('wall_east', HALF_X, 0, WALL_T, 2 * HALF_Y),
                               ('wall_west', -HALF_X, 0, WALL_T, 2 * HALF_Y)]:
        parts.append(box_solid(name, x, y, sx, sy, WALL_H, (0.82, 0.82, 0.78), rough=0.9))
    for i, (x, y) in enumerate(PILLARS, 1):
        parts.append(box_solid(f'pillar_{i}', x, y, 0.35, 0.35, 3.0, (0.75, 0.75, 0.75)))
    parts.append('\n# ---------------- racking ----------------\n')
    for row, ry in ROWS_Y.items():
        for bay, bx in BAYS_X.items():
            parts.append(rack(f'rack_{row}{bay}', bx, ry))
    parts.append('\n# ---------------- stations ----------------\n')
    for name, _t, px, py, _yaw, fx, fy, sx, sy, sz, rgb in FIXTURES:
        parts.append(box_solid(name + '_fixture', fx, fy, sx, sy, sz, rgb))
        parts.append(floor_patch(px, py, 0.9, 0.9, tuple(min(1, c + 0.25) for c in rgb)))
    for row in ROWS_Y:  # pick-face floor markings
        for bx in BAYS_X.values():
            parts.append(floor_patch(bx, PICK_Y[row], 0.7, 0.5, (0.95, 0.75, 0.2)))
    for _n, px, py, _yaw in PARKING:  # parking bay markings
        parts.append(floor_patch(px, py, 0.8, 0.6, (0.85, 0.85, 0.88)))
    return ''.join(parts)


def main():
    TEXTURES.mkdir(parents=True, exist_ok=True)
    for rack_name, items in INVENTORY.items():
        for col, sku in enumerate(items):
            sku_texture(sku, RACK_TINT[rack_name], col).save(TEXTURES / f'sku_{sku}.png')
    base = building()
    shelves = '\n# ---------------- products (recognisable totes) ----------------\n'
    (WORLDS / 'warehouse.wbt').write_text(
        header('IITGN Warehouse AMR Simulation - racked warehouse') + base + shelves + products()
        + '\n# Warehouse AMR\n' + robot_node('WarehouseAMR', 0, 0, 0, FLEET[0][1]))
    fleet = ''.join(robot_node(n, px, py, yaw, rgb) for (n, rgb), (_p, px, py, yaw) in zip(FLEET, PARKING))
    (WORLDS / 'warehouse_fleet.wbt').write_text(
        header('IITGN Warehouse AMR Simulation - fleet of three') + base + shelves + products()
        + '\n# Fleet\n' + fleet)
    (WORLDS / 'warehouse_dataset.wbt').write_text(
        header('IITGN Warehouse - synthetic data rig', 'DEF RIG_BG_LIGHT ') + base + shelves
        + products(defs=True, stockouts=set()) + '\n# Synthetic data rig\n' + DATASET_RIG)

    lines = ['# GENERATED by scripts/generate_warehouse_world.py - edit the layout there, not here.',
             '# Warehouse stations in the `map` frame (= world frame; single-robot spawn at the origin).',
             '# Rack poses are the pick faces: aisle centre in front of the bay, facing the rack.',
             'capacity: 2', 'stations:', '  - {name: home, type: home, x: 0.0, y: 0.0, yaw_deg: 0}']
    for row in ROWS_Y:
        for bay, bx in BAYS_X.items():
            n = f'rack_{row}{bay}'
            lines.append(f'  - {{name: {n}, type: shelf, x: {bx:.1f}, y: {PICK_Y[row]:.1f}, yaw_deg: 90, '
                         f'items: [{", ".join(INVENTORY[n])}]}}')
    for name, typ, px, py, yaw, *_ in FIXTURES:
        lines.append(f'  - {{name: {name}, type: {typ}, x: {px:.1f}, y: {py:.1f}, yaw_deg: {yaw}}}')
    for name, px, py, yaw in PARKING:
        lines.append(f'  - {{name: {name}, type: parking, x: {px:.1f}, y: {py:.1f}, yaw_deg: {yaw}}}')
    lines += ['# Fleet: robot namespace -> parking bay it starts on and returns to.', 'fleet:']
    lines += [f'  - {{name: {n}, home: {p[0]}}}' for (n, _), p in zip(FLEET, PARKING)]
    lines += ['# Perception classes (detector class id = list index).', 'skus: [' + ', '.join(SKUS) + ']']
    STATIONS.write_text('\n'.join(lines) + '\n')
    print(f'wrote 3 worlds, {len(SKUS)} textures and {STATIONS.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
