import numpy as np

from amr_perception.dataset_rig import axis_angle, yolo_box
from amr_perception.detector import decode, nms


def _head(rows, nc):
    """Build a fake (1, 4 + nc, N) YOLO output from (cx, cy, w, h, cls, score) rows."""
    out = np.zeros((1, 4 + nc, len(rows)), np.float32)
    for i, (cx, cy, w, h, c, s) in enumerate(rows):
        out[0, :4, i] = (cx, cy, w, h)
        out[0, 4 + c, i] = s
    return out


def test_decode_filters_scales_and_suppresses():
    classes = ['bolts_m8', 'nuts_m8', 'circlips']
    out = _head([(320, 320, 100, 80, 0, 0.9), (322, 318, 100, 80, 0, 0.7),   # duplicate of the first
                 (100, 120, 40, 40, 1, 0.6), (500, 500, 30, 30, 2, 0.2)], 3)   # below threshold
    dets = decode(out, classes, scale=0.5, pad=(0, 80), conf=0.4)
    assert [d.sku for d in dets] == ['bolts_m8', 'nuts_m8']
    x0, y0, x1, y1 = dets[0].box
    assert abs(x0 - 540) < 1e-3 and abs(y0 - 400) < 1e-3 and abs(x1 - 740) < 1e-3 and abs(y1 - 560) < 1e-3


def test_nms_keeps_separate_boxes():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], np.float32)
    assert sorted(nms(boxes, np.array([0.9, 0.8, 0.7]), 0.5)) == [0, 2]


def test_yolo_box_clips_and_rejects():
    assert yolo_box(320, 240, 100, 50, 640, 480) == (0.5, 0.5, 100 / 640, 50 / 480)
    cx, cy, w, h = yolo_box(10, 240, 60, 60, 640, 480)          # half outside the left edge, still kept
    assert abs(cx * 640 - 20) < 1e-6 and abs(w * 640 - 40) < 1e-6
    assert yolo_box(-20, 240, 60, 60, 640, 480) is None          # mostly outside
    assert yolo_box(320, 240, 6, 6, 640, 480) is None            # too small


def test_axis_angle_identity_and_yaw():
    assert axis_angle(0.0, 0.0)[3] == 0.0
    ax = axis_angle(np.pi / 2, 0.0)
    assert abs(ax[2] - 1) < 1e-9 and abs(ax[3] - np.pi / 2) < 1e-9
