"""Synthetic training data for the SKU detector, generated inside Webots.

A webots_ros2_driver Python plugin for the "DatasetRig" robot in warehouse_dataset.wbt: a floating supervisor
camera with exactly the AMR's camera settings. Every few simulation steps it

  1. randomises the scene (domain randomisation): which SKU sits in which rack column, missing totes,
     tote position/yaw jitter, sun direction and intensity, background light level;
  2. moves itself to a random viewpoint in front of a random rack, in the range of poses the robot camera sees
     at a pick face (distance, sideways offset, height, yaw, pitch);
  3. saves the camera image and the YOLO labels taken from the camera's Recognition node: Webots knows exactly
     which tote is where in the image, so every box is labelled for free.

Output: <out_dir>/images/*.jpg, <out_dir>/labels/*.txt (YOLO: class cx cy w h, normalised), classes.txt.
Plugin properties (from the URDF <plugin> block): out_dir, count, seed, skus (comma separated).
"""
import math
import os
import random

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - only needed inside the simulation
    cv2 = None


def axis_angle(yaw, pitch):
    """Webots axis-angle rotation for R = Rz(yaw) * Ry(pitch)."""
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    r = [[cy * cp, -sy, cy * sp], [sy * cp, cy, sy * sp], [-sp, 0.0, cp]]
    ang = math.acos(max(-1.0, min(1.0, (r[0][0] + r[1][1] + r[2][2] - 1) / 2)))
    ax = [r[2][1] - r[1][2], r[0][2] - r[2][0], r[1][0] - r[0][1]]
    n = math.sqrt(sum(a * a for a in ax))
    if n < 1e-9:
        return [0.0, 0.0, 1.0, 0.0]
    return [ax[0] / n, ax[1] / n, ax[2] / n, ang]


def visible_box(seg_rgb, color, min_pixels=60):
    """Box around the pixels of one object in the segmentation image (exact visibility), or None."""
    target = np.array([round(c * 255) for c in color], np.int16)
    mask = np.all(np.abs(seg_rgb.astype(np.int16) - target) <= 2, axis=2)
    n = int(mask.sum())
    if n < min_pixels:
        return None, n
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1), n


def yolo_box(cx, cy, w, h, img_w, img_h, min_px=10, min_visible=0.35):
    """Clip a recognition box to the image; None if it is too small or mostly outside the frame."""
    x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(img_w, x1), min(img_h, y1)
    vw, vh = cx1 - cx0, cy1 - cy0
    if vw < min_px or vh < min_px or w <= 0 or h <= 0 or (vw * vh) / (w * h) < min_visible:
        return None
    return ((cx0 + cx1) / 2 / img_w, (cy0 + cy1) / 2 / img_h, vw / img_w, vh / img_h)


class DatasetRig:
    SETTLE_STEPS = 3

    def init(self, webots_node, properties):
        self.robot = webots_node.robot
        ts = int(self.robot.getBasicTimeStep())
        self.cam = self.robot.getDevice('front_camera')
        self.cam.enable(ts)
        self.cam.recognitionEnable(ts)
        self.cam.enableRecognitionSegmentation()
        self.w, self.h = self.cam.getWidth(), self.cam.getHeight()
        self.out = os.path.expanduser(properties.get('out_dir', '~/amr_dataset/train'))
        self.count = int(properties.get('count', '3000'))
        self.rng = random.Random(int(properties.get('seed', '1')))
        self.skus = [s.strip() for s in properties.get('skus', '').split(',') if s.strip()]
        os.makedirs(os.path.join(self.out, 'images'), exist_ok=True)
        os.makedirs(os.path.join(self.out, 'labels'), exist_ok=True)
        with open(os.path.join(self.out, 'classes.txt'), 'w') as f:
            f.write('\n'.join(self.skus) + '\n')

        me = self.robot.getSelf()
        self.my_t, self.my_r = me.getField('translation'), me.getField('rotation')
        self.sun = self.robot.getFromDef('RIG_SUN')
        self.bg = self.robot.getFromDef('RIG_BG_LIGHT')
        # Totes: DEF T_<rack>_<col>_<level>. Remember every slot pose so totes can be shuffled between slots.
        self.racks = {}
        for row in 'ABC':
            for bay in '12':
                rack = f'rack_{row}{bay}'
                slots, totes = [], []
                for col in range(3):
                    for lv in range(3):
                        node = self.robot.getFromDef(f'T_{rack}_{col}_{lv}')
                        if node is None:
                            continue
                        t = node.getField('translation').getSFVec3f()
                        slots.append((col, lv, t))
                        totes.append(node)
                if slots:
                    xs = [t[0] for _, _, t in slots]
                    self.racks[rack] = {'slots': slots, 'totes': totes, 'x': sum(xs) / len(xs), 'y': slots[0][2][1]}
        self.saved, self.wait, self.frame_ok = 0, 0, False
        self.done_file = os.path.join(self.out, 'DONE')
        print(f'[dataset_rig] {len(self.racks)} racks, writing {self.count} images to {self.out}', flush=True)

    # ------------------------------------------------------------------ scene randomisation
    def _randomise(self):
        r = self.rng
        for rack in self.racks.values():
            # Shuffle SKU columns as whole columns (a real rack keeps one SKU per bay), drop ~15% of totes.
            by_col = {}
            for node, (col, lv, _t) in zip(rack['totes'], rack['slots']):
                by_col.setdefault(col, []).append((lv, node))
            perm = list(by_col)
            r.shuffle(perm)
            slot_pos = {(c, lv): t for c, lv, t in rack['slots']}
            for new_col, old_col in zip(sorted(by_col), perm):
                for lv, node in by_col[old_col]:
                    x, y, z = slot_pos.get((new_col, lv), slot_pos[(old_col, lv)])
                    if r.random() < 0.15:
                        z = -5.0
                    node.getField('translation').setSFVec3f([x + r.uniform(-0.08, 0.08), y + r.uniform(-0.04, 0.04), z])
                    node.getField('rotation').setSFRotation([0, 0, 1, r.uniform(-0.15, 0.15)])
        if self.sun:
            self.sun.getField('intensity').setSFFloat(r.uniform(0.1, 1.3))
            self.sun.getField('direction').setSFVec3f([r.uniform(-1, 1), r.uniform(-1, 1), -1.0])
        if self.bg:
            f = self.bg.getField('luminosity')
            if f:
                f.setSFFloat(r.uniform(0.5, 1.5))
        # Viewpoint in the envelope of the robot camera at a pick face (racks are viewed from the south).
        rack = r.choice(list(self.racks.values()))
        x = rack['x'] + r.uniform(-1.1, 1.1)
        y = rack['y'] - r.uniform(0.75, 1.7)
        z = r.uniform(0.55, 1.0)
        yaw = math.pi / 2 + r.uniform(-0.5, 0.5)
        pitch = r.uniform(-0.35, 0.1)
        self.my_t.setSFVec3f([x, y, z])
        self.my_r.setSFRotation(axis_angle(yaw, pitch))

    # ------------------------------------------------------------------ capture
    def _capture(self):
        raw = self.cam.getImage()
        if not raw:
            return False
        img = np.frombuffer(raw, np.uint8).reshape(self.h, self.w, 4)[:, :, :3]
        lines = []
        objs = self.cam.getRecognitionObjects()
        seg_raw = self.cam.getRecognitionSegmentationImage()
        seg = np.frombuffer(seg_raw, np.uint8).reshape(self.h, self.w, 4)[:, :, 2::-1] if seg_raw else None
        kept = 0
        for o in objs:
            model = o.getModel()
            model = model.decode() if isinstance(model, bytes) else model
            if model not in self.skus:
                continue
            if seg is not None and o.getNumberOfColors() > 0:
                # Box = visible pixels only; a tote must show >=60 px and >=20% of its projected box.
                box_px, n = visible_box(seg, o.getColors()[:3])
                (bw, bh) = o.getSizeOnImage()
                if box_px is None or n < 0.2 * max(1, bw * bh):
                    continue
                x0, y0, x1, y1 = box_px
                box = ((x0 + x1) / 2 / self.w, (y0 + y1) / 2 / self.h, (x1 - x0) / self.w, (y1 - y0) / self.h)
            else:
                (cx, cy), (bw, bh) = o.getPositionOnImage(), o.getSizeOnImage()
                box = yolo_box(cx, cy, bw, bh, self.w, self.h)
                if not box:
                    continue
            kept += 1
            lines.append(f'{self.skus.index(model)} ' + ' '.join(f'{v:.6f}' for v in box))
        if self.saved < 3:
            print(f'[dataset_rig] frame {self.saved}: {len(objs)} recognised, {kept} visible', flush=True)
        name = f'{self.saved:05d}'
        cv2.imwrite(os.path.join(self.out, 'images', name + '.jpg'), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        with open(os.path.join(self.out, 'labels', name + '.txt'), 'w') as f:
            f.write('\n'.join(lines) + ('\n' if lines else ''))
        self.saved += 1
        if self.saved % 200 == 0:
            print(f'[dataset_rig] {self.saved}/{self.count}', flush=True)
        return True

    def step(self):
        if self.saved >= self.count:
            if not os.path.exists(self.done_file):
                open(self.done_file, 'w').write(f'{self.saved}\n')
                print(f'[dataset_rig] done: {self.saved} images', flush=True)
            return
        if self.wait == 0:
            self._randomise()
            self.wait = self.SETTLE_STEPS
            return
        self.wait -= 1
        if self.wait == 0:
            self._capture()
