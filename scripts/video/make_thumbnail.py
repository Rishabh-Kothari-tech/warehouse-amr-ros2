"""Make the video thumbnail from a frame of the chase-camera run (reuses the overlay code in compose_overview.py)."""
from pathlib import Path
src = (Path(__file__).with_name('compose_overview.py')).read_text().split('def ease(k)')[0]
exec(src)
from PIL import Image, ImageDraw
import subprocess, io
raw = subprocess.run(['ffmpeg','-loglevel','error','-ss','52','-i',f'{V}/shotA.mkv','-frames:v','1','-vf','crop=1170:658:369:115,scale=2400:1350:flags=lanczos','-f','image2pipe','-vcodec','png','-'],capture_output=True).stdout
fr = Image.open(io.BytesIO(raw)).convert('RGBA')
bg = Image.new('RGBA', (W, H), INK + (255,))
bg.paste(fr.crop((0, 120, W - 380, 120 + H)), (380, 0))
grad = Image.new('L', (W, H)); gd = ImageDraw.Draw(grad)
for x in range(W):
    k = 1 if x < 960 else max(0, (1440 - x) / 480)
    gd.line([(x, 0), (x, H)], fill=int(255 * (k * k * (3 - 2 * k))))
shade = Image.new('RGBA', (W, H), INK + (255,)); shade.putalpha(grad)
img = Image.alpha_composite(bg, shade); d = ImageDraw.Draw(img)
T1, T2 = font(104, 'bold'), font(34, 'semi')
d.text((96, 120), 'WAREHOUSE AMR  ·  AGENTIC AI', font=font(26, 'mono'), fill=AMBER)
d.text((96, 170), 'I typed one sentence.', font=T1, fill=WHITE)
d.text((96, 290), 'The robot did the rest.', font=T1, fill=AMBER)
txt = '“I need bolts and bearings at the packing station”'
w = d.textlength(txt, font=T2) + 64
panel(img, (96, 455, 96 + w, 455 + 84), alpha=235); d = ImageDraw.Draw(img)
d.text((128, 497), txt, font=T2, fill=WHITE, anchor='lm')
d.text((96, 585), 'On-device LLM  →  verified plan  →  optimised route  →  Nav2', font=font(30, 'reg'), fill=(200, 206, 214))
d.text((96, 632), 'ROS 2 Jazzy · Nav2 · SLAM · Webots · Qwen 2.5 3B', font=font(26, 'mono'), fill=MUTED)
trail = []; t = 5.0
while t <= 51.6:
    x, y, _ = pose(t)
    if not trail or math.hypot(x - trail[-1][0], y - trail[-1][1]) > 0.05: trail.append((x, y))
    t += 0.1
s = 0.6
mi = map_inset(51.6, trail).resize((int(MAPW * s), int(MAPH * s)), Image.LANCZOS)
mw, mh = mi.size
lab = 'ROUTE DRIVEN · 11.2 m in 49 s'
pw = max(mw + 24, int(d.textlength(lab, font=F_LBL)) + 44)
bx, by = 96, H - 56 - mh - 58
panel(img, (bx, by, bx + pw, H - 56), alpha=235); d = ImageDraw.Draw(img)
d.text((bx + 20, by + 14), lab, font=F_LBL, fill=MUTED)
img.alpha_composite(mi, (bx + (pw - mw) // 2, by + 46))
img.convert('RGB').save(f'{V}/warehouse_amr_thumbnail.jpg', quality=92)
print('saved')
