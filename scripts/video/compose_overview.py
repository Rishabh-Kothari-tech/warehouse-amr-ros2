"""Compose the README / LinkedIn overview video from screen recordings of Webots.

Inputs in $REC_DIR (default ./rec): shotA.mkv + shotA.jsonl (chase camera run, recorded with
scripts/record_demo.py) and shotC.mkv (whole-warehouse run). Output: $REC_DIR/warehouse_amr_overview.mp4.
The trim times below match the Dec 2026 recording; adjust them for a new one.
"""
import json, math, os, subprocess, bisect
from pathlib import Path
import numpy as np, yaml
from PIL import Image, ImageDraw, ImageFont, ImageFilter
W, H, FPS = 1920, 1080, 30
V = os.environ.get('REC_DIR', 'rec')
MAPS = Path(__file__).resolve().parents[2] / 'maps'
AMBER, TEAL, INK, PANEL, MUTED, WHITE, GREEN = (242,169,59), (60,197,180), (14,17,20), (18,21,25), (150,158,168), (236,239,242), (92,194,122)
def font(size, kind='reg'):
    p = {'reg': '/usr/share/fonts/opentype/inter/Inter-Regular.otf', 'semi': '/usr/share/fonts/opentype/inter/Inter-SemiBold.otf',
         'bold': '/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf', 'mono': '/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf'}[kind]
    try: return ImageFont.truetype(p, size)
    except OSError: return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', size)
F_LBL, F_TXT, F_SM, F_STEP = font(20,'mono'), font(32,'semi'), font(24,'reg'), font(24,'semi')

def frames(path, ss, t, vf):
    cmd = ['ffmpeg','-loglevel','error','-ss',str(ss),'-t',str(t),'-i',path,'-vf',vf+',format=rgb24','-f','rawvideo','-']
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    w, h = (int(x) for x in vf.split('scale=')[1].split(',')[0].split(':')[:2]) if 'scale=' in vf else (1360, 658)
    while True:
        b = p.stdout.read(w*h*3)
        if len(b) < w*h*3: break
        yield Image.frombuffer('RGB', (w, h), b)

# ---------- mission data (chase take) ----------
rows = [json.loads(l) for l in open(f'{V}/shotA.jsonl')]
meta, rows = rows[0], rows[1:]
stations = {s['name']: s for s in meta['stations']}
st = [(r['t'], r['data']) for r in rows if r['kind'] == 'status']
plans = [(r['t'], r['data']) for r in rows if r['kind'] == 'plan' and r['t'] > 5.6]
fb = [(r['t'], r['data']) for r in rows if r['kind'] == 'event' and r['data'].get('type') == 'feedback']
def pose(t):
    ts = [a for a, _ in st]; i = bisect.bisect_right(ts, t)
    if i <= 0: d = st[0][1]; return d['x'], d['y'], math.radians(d['yaw_deg'])
    if i >= len(st): d = st[-1][1]; return d['x'], d['y'], math.radians(d['yaw_deg'])
    (t0, a), (t1, b) = st[i-1], st[i]; k = (t - t0) / max(1e-6, t1 - t0)
    dy = (b['yaw_deg'] - a['yaw_deg'] + 180) % 360 - 180
    return a['x'] + k*(b['x']-a['x']), a['y'] + k*(b['y']-a['y']), math.radians(a['yaw_deg'] + k*dy)
def plan_at(t):
    c = [p for tt, p in plans if tt <= t]; return c[-1] if c else []
def step_at(t):
    c = [d for tt, d in fb if tt <= t]; return c[-1] if c else None

# ---------- map inset ----------
meta_m = yaml.safe_load(open(MAPS / 'warehouse_map_v4.yaml'))
mimg = Image.open(MAPS / meta_m['image']).convert('L')
res, ox, oy = meta_m['resolution'], meta_m['origin'][0], meta_m['origin'][1]
a = np.array(mimg); ys, xs = np.where(a < 50)
x0, x1, y0, y1 = xs.min()-6, xs.max()+6, ys.min()-6, ys.max()+6
crop = mimg.crop((x0, y0, x1, y1))
MAPW = 560; sc = MAPW / crop.width; MAPH = int(crop.height * sc)
lut = [ (30,34,40) if v > 250 else ((205,210,216) if v < 50 else (24,27,32)) for v in range(256)]
base_map = Image.new('RGB', crop.size); base_map.putdata([lut[v] for v in crop.getdata()])
base_map = base_map.resize((MAPW, MAPH), Image.NEAREST)
def w2m(x, y):
    px = (x - ox) / res - x0; py = (mimg.height - (y - oy) / res) - y0
    return px * sc, py * sc
SCOL = {'shelf': (217,119,43), 'packing': GREEN, 'shipping': (91,141,239), 'charger': (232,197,71), 'home': MUTED}
def map_inset(t, trail):
    im = base_map.copy().convert('RGBA'); d = ImageDraw.Draw(im)
    for s in stations.values():
        u, v = w2m(s['x'], s['y']); d.ellipse((u-6, v-6, u+6, v+6), fill=SCOL.get(s['type'], MUTED))
    pl = plan_at(t)
    if len(pl) > 1: d.line([w2m(x, y) for x, y in pl], fill=TEAL + (255,), width=3)
    if len(trail) > 1: d.line([w2m(x, y) for x, y in trail], fill=AMBER + (230,), width=4)
    x, y, th = pose(t); u, v = w2m(x, y); r = 13
    pts = [(u + r*math.cos(-th), v + r*math.sin(-th)), (u + r*0.7*math.cos(-th+2.5), v + r*0.7*math.sin(-th+2.5)), (u + r*0.7*math.cos(-th-2.5), v + r*0.7*math.sin(-th-2.5))]
    d.polygon(pts, fill=AMBER, outline=(255,255,255))
    return im

def panel(img, box, alpha=200, r=16):
    ov = Image.new('RGBA', img.size, (0,0,0,0)); ImageDraw.Draw(ov).rounded_rectangle(box, r, fill=PANEL + (alpha,), outline=(60,66,74,alpha), width=2)
    img.alpha_composite(ov)

ORDER = '“I need bolts and bearings at the packing station”'
def hud(img, tout, seg, segt, trail):
    img = img.convert('RGBA')
    d = ImageDraw.Draw(img)
    # order chip (typed during the opening, then kept)
    if tout >= 1.0 and seg in (1, 2):
        n = len(ORDER) if tout > 3.0 else int(len(ORDER) * (tout - 1.0) / 2.0)
        txt = ORDER[:max(1, n)]
        w = max(d.textlength(ORDER, font=F_TXT) + 56, 420)
        panel(img, (48, 44, 48 + w, 44 + 98)); d = ImageDraw.Draw(img)
        d.text((76, 58), 'OPERATOR ORDER', font=F_LBL, fill=AMBER)
        d.text((76, 86), txt, font=F_TXT, fill=WHITE)
    if seg == 2:
        tj = 9.5 + 1.5 * segt - 4.5
        # plan line
        panel(img, (48, 156, 48 + 760, 156 + 62)); d = ImageDraw.Draw(img)
        d.text((76, 174), 'ROUTE', font=F_LBL, fill=TEAL)
        d.text((160, 170), 'rack_A1  →  rack_A2  →  packing_station   31% shorter', font=F_SM, fill=WHITE)
        # step tracker
        s = step_at(tj); cur = s['step'] if s else 0
        steps = [('PICK', 'bolts_m8', 'rack_A1', 1), ('PICK', 'bearings_6204', 'rack_A2', 2), ('DROP', 'both items', 'packing_station', 3)]
        y = H - 64 - 3 * 58 - 16
        panel(img, (48, y, 48 + 560, H - 64)); d = ImageDraw.Draw(img)
        for i, (act, item, stn, k) in enumerate(steps):
            yy = y + 18 + i * 58
            done = cur > k or (k == 3 and s and s['step'] == 4 and s['state'] == 'dropping')
            active = (cur == k or (k == 3 and cur == 4)) and not done
            col = GREEN if done else (AMBER if active else MUTED)
            d.ellipse((72, yy + 8, 90, yy + 26), fill=col if (done or active) else None, outline=col, width=3)
            state = 'done' if done else ((s['state'] if s else '') if active else '')
            d.text((106, yy), f'{act}', font=F_LBL, fill=col)
            d.text((172, yy - 2), f'{item}  @ {stn}', font=F_STEP, fill=WHITE if (done or active) else MUTED)
            if state: d.text((172, yy + 26), state, font=F_LBL, fill=col)
        # map inset
        mi = map_inset(tj, trail)
        bx, by = W - 48 - MAPW - 24, H - 64 - MAPH - 24 - 34
        panel(img, (bx, by, W - 48, H - 64)); d = ImageDraw.Draw(img)
        d.text((bx + 24, by + 14), 'LIVE MAP  ·  Nav2 plan + robot trail', font=F_LBL, fill=MUTED)
        img.alpha_composite(mi, (bx + 12, by + 46))
    if seg == 3 and segt > 3.4:
        a = min(1, (segt - 3.4) / 0.4)
        panel(img, (48, 44, 48 + 470, 44 + 76), alpha=int(200 * a)); d = ImageDraw.Draw(img)
        d.text((76, 64), '✓  Delivered to packing station', font=F_TXT, fill=GREEN + (int(255 * a),))
    if seg == 3 and segt > 6.2:
        a = min(1, (segt - 6.2) / 0.5)
        l1 = 'Warehouse AMR  ·  ROS 2 Jazzy  ·  Nav2  ·  Webots  ·  on-device LLM'
        l2 = 'github.com/Rishabh-Kothari-tech/warehouse-amr-ros2'
        w = max(d.textlength(l1, font=F_SM), d.textlength(l2, font=F_SM)) + 64
        panel(img, ((W - w) / 2, H - 64 - 96, (W + w) / 2, H - 64), alpha=int(210 * a)); d = ImageDraw.Draw(img)
        d.text((W / 2, H - 64 - 66), l1, font=F_SM, fill=WHITE + (int(255 * a),), anchor='mm')
        d.text((W / 2, H - 64 - 30), l2, font=F_SM, fill=AMBER + (int(255 * a),), anchor='mm')
    return img.convert('RGB')

def zoomcrop(fr, k, w0, w1, c0, c1):
    w = w0 + (w1 - w0) * k; h = w * 9 / 16
    cx = c0[0] + (c1[0] - c0[0]) * k; cy = c0[1] + (c1[1] - c0[1]) * k
    w = min(w, 1168); h = w * 9 / 16; x = min(max(0, cx - w / 2), 1360 - w); y = max(0, min(cy - h / 2, 658 - h))
    return fr.resize((W, H), Image.LANCZOS, box=(x, y, x + w, y + h))

def ease(k): return k * k * (3 - 2 * k)
enc = subprocess.Popen(['ffmpeg','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}','-r',str(FPS),'-i','-',
    '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-shortest','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',
    '-c:a','aac','-movflags','+faststart', f'{V}/warehouse_amr_overview.mp4'], stdin=subprocess.PIPE)
CROP = 'crop=1360:658:274:115'
segs = [
    (1, frames(f'{V}/shotC.mkv', 5.0, 7.0, CROP + ',fps=30'), 7.0, lambda fr, k: zoomcrop(fr, ease(k), 1168, 800, (680, 329), (660, 340))),
    (2, frames(f'{V}/shotA.mkv', 9.5, 46.5, 'crop=1170:658:369:115,scale=1920:1080:flags=lanczos,setpts=PTS/1.5,fps=30'), 31.0, lambda fr, k: fr),
    (3, frames(f'{V}/shotC.mkv', 46.0, 6.0, CROP + ',fps=30'), 9.0, lambda fr, k: zoomcrop(fr, ease(min(1, k * 9 / 6)), 1168, 720, (680, 329), (1000, 230))),
]
tout, n = 0.0, 0
trail = []
for seg, gen, dur, tf in segs:
    nf = int(round(dur * FPS)); last = None
    for i in range(nf):
        fr = next(gen, None)
        if fr is None: fr = last
        last = fr
        segt = i / FPS; k = i / max(1, nf - 1)
        img = tf(fr, k)
        if seg == 2:
            tj = 9.5 + 1.5 * segt - 4.5; x, y, _ = pose(tj)
            if not trail or math.hypot(x - trail[-1][0], y - trail[-1][1]) > 0.05: trail.append((x, y))
        img = hud(img, tout, seg, segt, trail)
        fade = min(1, i / 8, (nf - 1 - i) / 8) if seg != 3 else min(1, i / 8)
        if seg == 3 and i > nf - 12: fade = min(fade, (nf - 1 - i) / 12)
        if fade < 1: img = Image.blend(Image.new('RGB', (W, H), INK), img, max(0, fade))
        enc.stdin.write(img.tobytes()); tout += 1 / FPS; n += 1
enc.stdin.close(); enc.wait(); print('frames', n, 'seconds', round(tout, 1))
