"""Per-robot perception: look at the shelf before picking.

In the robot's namespace (e.g. /amr2):
  service  perception/verify_pick  (amr_interfaces/VerifyPick)  run the SKU detector on a fresh camera frame and
                                                                say whether the requested item is on the shelf
  topic    perception/annotated    (sensor_msgs/CompressedImage) the frame with boxes, after every check
  topic    perception/last         (std_msgs/String, JSON)       the last check, for the dashboard and logs

Ground truth: the Webots camera also publishes which totes are really in view (camera/recognitions/webots). Each
check logs the detector's answer next to that ground truth, so live accuracy can be measured, not assumed.
"""
import json
import threading
import time

import numpy as np
import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CompressedImage, Image
from std_msgs.msg import String

from amr_interfaces.srv import VerifyPick
from amr_perception.detector import SkuDetector, draw

try:
    from webots_ros2_msgs.msg import CameraRecognitionObjects
except ImportError:  # ground truth is optional
    CameraRecognitionObjects = None


class PerceptionNode(Node):
    def __init__(self):
        super().__init__('perception')
        share = get_package_share_directory('amr_perception')
        self.declare_parameter('model_path', share + '/models/sku_detector.onnx')
        self.declare_parameter('stations_file', get_package_share_directory('amr_tasks') + '/config/stations.yaml')
        self.declare_parameter('confidence', 0.45)
        self.declare_parameter('fresh_frame_timeout_s', 2.0)
        with open(self.get_parameter('stations_file').value) as f:
            self.skus = yaml.safe_load(f)['skus']
        self.conf = float(self.get_parameter('confidence').value)
        self.detector = SkuDetector(self.get_parameter('model_path').value, self.skus, conf=self.conf)
        self.cb = ReentrantCallbackGroup()
        self.lock = threading.Lock()
        self.frame, self.frame_t = None, 0.0
        self.truth, self.truth_t = [], 0.0
        self.create_subscription(Image, 'camera/image_color', self._on_image, qos_profile_sensor_data,
                                 callback_group=self.cb)
        if CameraRecognitionObjects is not None:
            self.create_subscription(CameraRecognitionObjects, 'camera/recognitions/webots', self._on_truth,
                                     qos_profile_sensor_data, callback_group=self.cb)
        self.annotated = self.create_publisher(CompressedImage, 'perception/annotated', 2)
        self.last = self.create_publisher(String, 'perception/last', 10)
        self.create_service(VerifyPick, 'perception/verify_pick', self._verify, callback_group=self.cb)
        self.get_logger().info(f'Perception ready: {len(self.skus)} SKUs, confidence >= {self.conf}')

    def _on_image(self, msg: Image):
        ch = 4 if msg.encoding in ('bgra8', 'rgba8') else 3
        img = np.frombuffer(msg.data, np.uint8).reshape(msg.height, msg.width, ch)[:, :, :3]
        if msg.encoding.startswith('rgb'):
            img = img[:, :, ::-1]
        with self.lock:
            self.frame, self.frame_t = img.copy(), time.monotonic()

    def _on_truth(self, msg):
        models = sorted({o.model for o in msg.objects if o.model in self.skus})
        with self.lock:
            self.truth, self.truth_t = models, time.monotonic()

    def _verify(self, req, res):
        t0 = time.monotonic()
        deadline = t0 + float(self.get_parameter('fresh_frame_timeout_s').value)
        frame = None
        while time.monotonic() < deadline:  # wait for a frame taken after the robot stopped
            with self.lock:
                if self.frame is not None and self.frame_t >= t0:
                    frame = self.frame
                    break
            time.sleep(0.02)
        if frame is None:
            with self.lock:
                frame = self.frame
        if frame is None:
            res.found, res.message = False, 'no camera image'
            res.latency_ms = float((time.monotonic() - t0) * 1000)
            return res
        dets = self.detector(frame)
        hits = [d for d in dets if d.sku == req.item]
        res.seen = sorted({d.sku for d in dets})
        res.found = bool(hits)
        res.confidence = float(hits[0].confidence) if hits else 0.0
        res.latency_ms = float((time.monotonic() - t0) * 1000)
        res.message = (f'{req.item} seen at {req.station} ({res.confidence:.2f})' if hits else
                       f'{req.item} NOT seen at {req.station}; camera sees: {", ".join(res.seen) or "nothing it knows"}')
        with self.lock:
            truth = list(self.truth) if time.monotonic() - self.truth_t < 2.0 else None
        record = {'robot': self.get_namespace().strip('/'), 'station': req.station, 'item': req.item, 'found': res.found, 'confidence': round(res.confidence, 3),
                  'seen': res.seen, 'latency_ms': round(res.latency_ms, 1),
                  'truth_present': (req.item in truth) if truth is not None else None, 'truth_seen': truth}
        self.last.publish(String(data=json.dumps(record)))
        self.get_logger().info(json.dumps(record))
        try:
            import cv2
            ok, jpg = cv2.imencode('.jpg', draw(frame, dets, req.item), [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                msg = CompressedImage(format='jpeg', data=jpg.tobytes())
                msg.header.stamp = self.get_clock().now().to_msg()
                self.annotated.publish(msg)
        except Exception as exc:  # annotation is best effort
            self.get_logger().warn(f'annotation failed: {exc}')
        return res


def main():
    rclpy.init()
    node = PerceptionNode()
    ex = MultiThreadedExecutor(num_threads=3)
    ex.add_node(node)
    try:
        ex.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
