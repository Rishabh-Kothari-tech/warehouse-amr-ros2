"""Replace the Viewpoint of a Webots world. usage: patch_viewpoint.py world.wbt track|overview"""
import math, re, sys
path, mode = sys.argv[1], sys.argv[2]
def look(p, t):
    dx, dy, dz = t[0]-p[0], t[1]-p[1], t[2]-p[2]
    yaw, pitch = math.atan2(dy, dx), math.atan2(-dz, math.hypot(dx, dy))
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    R = [[cy*cp, -sy, cy*sp], [sy*cp, cy, sy*sp], [-sp, 0, cp]]
    ang = math.acos(max(-1, min(1, (R[0][0]+R[1][1]+R[2][2]-1)/2)))
    ax = [R[2][1]-R[1][2], R[0][2]-R[2][0], R[1][0]-R[0][1]]; n = math.sqrt(sum(a*a for a in ax)) or 1
    return '%.4f %.4f %.4f %.4f' % (ax[0]/n, ax[1]/n, ax[2]/n, ang)
if mode == 'track':   # third-person chase camera that keeps its offset to the robot
    p = (-0.9, -1.8, 6.2)
    vp = 'Viewpoint {\n  orientation %s\n  position %.2f %.2f %.2f\n  follow "WarehouseAMR"\n  followType "Tracking Shot"\n  followSmoothness 0.6\n}\n' % ((look(p, (0, 0, 0.25)),) + p)
else:                 # whole warehouse, slightly closer than the default
    p = (0.0, -10.0, 12.5)
    vp = 'Viewpoint {\n  orientation %s\n  position %.2f %.2f %.2f\n}\n' % ((look(p, (0, 0.3, 0)),) + p)
s = open(path).read()
s, n = re.subn(r'Viewpoint \{.*?\n\}\n', vp, s, count=1, flags=re.S)
assert n == 1, 'no Viewpoint found'
open(path, 'w').write(s)
print('viewpoint', mode, 'written')
