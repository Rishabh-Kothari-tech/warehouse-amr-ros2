"""SKU detector: a YOLO model exported to ONNX, run with ONNX Runtime on the CPU.

Pure Python + numpy (+ onnxruntime / OpenCV at run time), no ROS, so it is unit-tested anywhere. Running on the
CPU keeps the laptop GPU free for the on-device LLM; a verification is one square inference per pick (input size taken from the model).
"""
from dataclasses import dataclass
from typing import List, Sequence

import numpy as np


@dataclass
class Detection:
    sku: str
    confidence: float
    box: tuple  # x0, y0, x1, y1 in image pixels


def letterbox(img, size=640):
    """Resize keeping aspect ratio and pad to size x size. Returns padded image, scale, (pad_x, pad_y)."""
    import cv2
    h, w = img.shape[:2]
    s = size / max(h, w)
    nh, nw = int(round(h * s)), int(round(w * s))
    out = np.full((size, size, 3), 114, np.uint8)
    px, py = (size - nw) // 2, (size - nh) // 2
    out[py:py + nh, px:px + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    return out, s, (px, py)


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> List[int]:
    """Plain greedy non-maximum suppression on x0,y0,x1,y1 boxes."""
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx0 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy0 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx1 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy1 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.clip(xx1 - xx0, 0, None) * np.clip(yy1 - yy0, 0, None)
        area_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1])
        area_o = (boxes[order[1:], 2] - boxes[order[1:], 0]) * (boxes[order[1:], 3] - boxes[order[1:], 1])
        order = order[1:][inter / (area_i + area_o - inter + 1e-9) < iou]
    return keep


def decode(output: np.ndarray, classes: Sequence[str], scale: float, pad, conf: float = 0.4,
           iou: float = 0.5, img_shape=None) -> List[Detection]:
    """Decode a YOLOv8/YOLO11 head output of shape (1, 4 + nc, N): cx, cy, w, h then class scores."""
    pred = output[0].T  # (N, 4 + nc)
    scores = pred[:, 4:]
    cls = scores.argmax(1)
    best = scores[np.arange(len(cls)), cls]
    m = best >= conf
    if not m.any():
        return []
    xywh, cls, best = pred[m, :4], cls[m], best[m]
    px, py = pad
    boxes = np.stack([(xywh[:, 0] - xywh[:, 2] / 2 - px) / scale, (xywh[:, 1] - xywh[:, 3] / 2 - py) / scale,
                      (xywh[:, 0] + xywh[:, 2] / 2 - px) / scale, (xywh[:, 1] + xywh[:, 3] / 2 - py) / scale], 1)
    if img_shape is not None:
        h, w = img_shape[:2]
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h)
    dets = []
    for c in np.unique(cls):  # class-wise NMS
        idx = np.where(cls == c)[0]
        for k in nms(boxes[idx], best[idx], iou):
            j = idx[k]
            dets.append(Detection(classes[int(c)], float(best[j]), tuple(float(v) for v in boxes[j])))
    dets.sort(key=lambda d: -d.confidence)
    return dets


class SkuDetector:
    def __init__(self, model_path: str, classes: Sequence[str], conf: float = 0.4, iou: float = 0.5, size: int = 640):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(model_path, sess_options=opts, providers=['CPUExecutionProvider'])
        inp = self.session.get_inputs()[0]
        self.input = inp.name
        if isinstance(inp.shape[-1], int):  # a static export carries its own input size
            size = inp.shape[-1]
        self.classes, self.conf, self.iou, self.size = list(classes), conf, iou, size

    def __call__(self, bgr: np.ndarray) -> List[Detection]:
        img, s, pad = letterbox(bgr, self.size)
        x = img[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.session.run(None, {self.input: np.ascontiguousarray(x)})[0]
        return decode(out, self.classes, s, pad, self.conf, self.iou, bgr.shape)


def draw(bgr: np.ndarray, dets: List[Detection], target: str = '') -> np.ndarray:
    """Annotated copy of the frame: the target SKU in green, others in amber."""
    import cv2
    out = bgr.copy()
    for d in dets:
        x0, y0, x1, y1 = (int(v) for v in d.box)
        col = (90, 200, 90) if d.sku == target else (59, 169, 242)
        cv2.rectangle(out, (x0, y0), (x1, y1), col, 2, cv2.LINE_AA)
        label = f'{d.sku} {d.confidence:.2f}'
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.rectangle(out, (x0, max(0, y0 - th - 6)), (x0 + tw + 6, y0), col, -1)
        cv2.putText(out, label, (x0 + 3, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (20, 20, 20), 1, cv2.LINE_AA)
    return out
