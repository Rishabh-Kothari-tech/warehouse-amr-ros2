"""Regression test for the committed detector: one held-out render (never trained on) must still be read correctly."""
from collections import Counter
from pathlib import Path

import pytest
import yaml

cv2 = pytest.importorskip('cv2')
pytest.importorskip('onnxruntime')

from amr_perception.detector import SkuDetector  # noqa: E402

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
MODEL = HERE.parent / 'models' / 'sku_detector.onnx'


@pytest.mark.skipif(not MODEL.exists(), reason='model not committed')
def test_held_out_render_is_read_correctly():
    skus = yaml.safe_load((ROOT / 'src/amr_tasks/config/stations.yaml').read_text())['skus']
    det = SkuDetector(str(MODEL), skus, conf=0.45)
    found = Counter(d.sku for d in det(cv2.imread(str(HERE / 'data/held_out_00099.jpg'))))
    truth = Counter(skus[int(line.split()[0])] for line in (HERE / 'data/held_out_00099.txt').read_text().split('\n') if line)
    assert not (found - truth), f'false detections: {dict(found - truth)}'
    assert sum((truth & found).values()) >= 0.8 * sum(truth.values())
