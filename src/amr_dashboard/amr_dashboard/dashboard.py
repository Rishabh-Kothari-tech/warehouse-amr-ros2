"""Live operations dashboard for the warehouse AMR: http://localhost:8765

  - live map: SLAM map, stations, every robot's pose and heading, Nav2 global plans, recent trails
  - robot cards: state, battery, cargo, current mission (one per robot in a fleet)
  - shelf camera: the last pick check, with the detector's boxes and the verdict
  - command box: plain-English requests, published to /agent/command (needs agent_node)
  - event feed: agent intents, tool calls, mission progress, replies
  - KPIs from the agent decision log: missions, success rate, distance, mission time, agent latency,
    route-optimiser savings

Standard library HTTP server, no web framework. Binds to 127.0.0.1 only.
"""
import json
import math
import struct
import threading
import time
import zlib
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import rclpy
import yaml
from nav_msgs.msg import Path as NavPath
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import String

from amr_dashboard.page import PAGE
from amr_interfaces.srv import ListStations

DECISION_LOG = Path.home() / '.ros' / 'amr_agent' / 'decisions.jsonl'


def pgm_to_png(pgm_path: Path) -> bytes:
    """Minimal PGM (P5, 8-bit) -> grayscale PNG encoder, so no imaging library is needed."""
    data = pgm_path.read_bytes()
    parts, idx = [], 0
    while len(parts) < 4:  # magic, width, height, maxval (skip comments)
        while data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b'#':
            idx = data.index(b'\n', idx) + 1
            continue
        end = idx
        while not data[end:end + 1].isspace():
            end += 1
        parts.append(data[idx:end])
        idx = end
    w, h = int(parts[1]), int(parts[2])
    pixels = data[idx + 1: idx + 1 + w * h]
    raw = b''.join(b'\x00' + pixels[r * w:(r + 1) * w] for r in range(h))

    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def compute_kpis(log_path: Path = DECISION_LOG) -> dict:
    missions = ok = 0
    dist = dur = latency = planned = naive = 0.0
    n_lat = n_plan = 0
    if log_path.is_file():
        for line in log_path.read_text().splitlines()[-500:]:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            ex = [t['output'] for t in e.get('trace', []) if t.get('tool') == 'execute_mission'
                  and isinstance(t.get('output'), dict) and 'success' in t['output']]
            for o in ex:
                missions += 1
                ok += bool(o.get('success'))
                dist += float(o.get('distance_m', 0) or 0)
                dur += float(o.get('duration_s', 0) or 0)
            if ex:
                latency += max(0.0, float(e.get('seconds', 0)) - sum(float(o.get('duration_s', 0) or 0) for o in ex))
                n_lat += 1
            for t in e.get('trace', []):
                o = t.get('output')
                if t.get('tool') == 'plan_orders' and isinstance(o, dict) and o.get('naive_distance_m'):
                    planned += float(o['planned_distance_m'])
                    naive += float(o['naive_distance_m'])
                    n_plan += 1
    return {'missions': missions, 'success_rate': round(100 * ok / missions) if missions else None,
            'distance_m': round(dist, 1), 'avg_mission_s': round(dur / missions) if missions else None,
            'avg_agent_latency_s': round(latency / n_lat, 1) if n_lat else None,
            'route_saving_pct': round(100 * (1 - planned / naive)) if naive else None, 'plans': n_plan}


class Dashboard(Node):
    def __init__(self):
        super().__init__('amr_dashboard')
        self.declare_parameter('port', 8765)
        self.declare_parameter('map_yaml', str(Path.home() / 'warehouse_amr_ws/maps/warehouse_map_v4.yaml'))
        self.declare_parameter('robots', [''])
        self.lock = threading.Lock()
        self.status, self.stations = {}, []
        self.names = [n for n in self.get_parameter('robots').value if n] or ['']
        self.plans = {self._label(n): [] for n in self.names}
        self.trails = {self._label(n): deque(maxlen=400) for n in self.names}
        self.vision, self.camera_jpg = {}, {}
        self._last_msgs = {}
        self.events = deque(maxlen=80)
        self.kpis, self._kpi_t = {}, 0.0
        self._load_map(Path(self.get_parameter('map_yaml').value))
        self.cmd_pub = self.create_publisher(String, '/agent/command', 10)
        self.create_subscription(String, '/warehouse/status', self._on_status, 10)
        self.create_subscription(String, '/agent/events', self._on_event, 50)
        self.create_subscription(String, '/agent/response', self._on_response, 10)
        for ns in self.names:
            pre, label = (f'/{ns}' if ns else ''), self._label(ns)
            self.create_subscription(NavPath, f'{pre}/plan', lambda m, r=label: self._on_plan(r, m), 5)
            self.create_subscription(String, f'{pre}/perception/last', lambda m, r=label: self._on_vision(r, m), 10)
            self.create_subscription(CompressedImage, f'{pre}/perception/annotated',
                                     lambda m, r=label: self._on_camera(r, m), 2)
        self._stations_client = self.create_client(ListStations, '/warehouse/list_stations')
        self.create_timer(2.0, self._fetch_stations)

    @staticmethod
    def _label(ns):
        return ns or 'amr'

    # ---- data ------------------------------------------------------------
    def _load_map(self, yaml_path: Path):
        meta = yaml.safe_load(yaml_path.read_text())
        img = (yaml_path.parent / meta['image']).resolve()
        self.map_png = pgm_to_png(img)
        head = self.map_png[16:24]
        w, h = struct.unpack('>II', head)
        self.map_meta = {'width': w, 'height': h, 'resolution': meta['resolution'],
                         'origin': meta['origin'][:2], 'name': yaml_path.stem}

    def _fetch_stations(self):
        if self.stations or not self._stations_client.service_is_ready():
            return
        fut = self._stations_client.call_async(ListStations.Request())
        fut.add_done_callback(lambda f: self._set_stations(f.result()))

    def _set_stations(self, res):
        with self.lock:
            self.stations = [{'name': s.name, 'type': s.type, 'x': s.x, 'y': s.y, 'items': list(s.items)}
                             for s in res.stations]

    def _event(self, kind, text):
        with self.lock:
            self.events.appendleft({'t': time.strftime('%H:%M:%S'), 'kind': kind, 'text': text})

    def _robots_of(self, st):
        return st.get('robots') or [dict(st, name=st.get('name', 'amr'))]

    def _on_status(self, msg):
        st = json.loads(msg.data)
        new_msgs = []
        with self.lock:
            self.status = st
            for r in self._robots_of(st):
                name = r.get('name', 'amr')
                trail = self.trails.setdefault(name, deque(maxlen=400))
                if r.get('x') is not None and (not trail or math.hypot(r['x'] - trail[-1][0], r['y'] - trail[-1][1]) > 0.05):
                    trail.append((round(r['x'], 2), round(r['y'], 2)))
                if r.get('last_message') and self._last_msgs.get(name) != r['last_message']:
                    self._last_msgs[name] = r['last_message']
                    new_msgs.append((name, r['last_message']))
        fleet = len(self._robots_of(st)) > 1
        for name, text in new_msgs:
            self._event('robot', f'[{name}] {text}' if fleet else text)

    def _on_event(self, msg):
        e = json.loads(msg.data)
        t = e.get('type')
        if t == 'intent':
            i = e['intent']
            self._event('intent', f'{i.get("intent")} {", ".join(i.get("items", []))} '
                                  f'{("→ " + i["destination"]) if i.get("destination") else ""}'.strip())
        elif t == 'verifier':
            self._event('verifier', f'corrected: {", ".join(e.get("rejected", []))}')
        elif t == 'tool_call' and e.get('name') in ('plan_orders', 'execute_mission', 'cancel_mission'):
            self._event('tool', e['name'])
        elif t == 'tool_result' and e.get('name') == 'plan_orders' and isinstance(e.get('output'), dict):
            self._event('plan', e['output'].get('message', ''))

    def _on_response(self, msg):
        r = json.loads(msg.data)
        self._event('reply', r.get('reply', ''))
        self._kpi_t = 0.0  # refresh KPIs

    def _on_plan(self, robot, msg):
        pts = [(round(p.pose.position.x, 2), round(p.pose.position.y, 2)) for p in msg.poses[::3]]
        with self.lock:
            self.plans[robot] = pts

    def _on_vision(self, robot, msg):
        v = json.loads(msg.data)
        v['robot'], v['t'] = robot, time.strftime('%H:%M:%S')
        with self.lock:
            self.vision[robot] = v
            self.vision['_latest'] = robot
        verdict = 'seen' if v.get('found') else 'NOT on the shelf'
        self._event('vision', f'[{robot}] {v.get("item")} at {v.get("station")}: {verdict} '
                              f'({v.get("confidence", 0):.2f}, {v.get("latency_ms", 0):.0f} ms)')

    def _on_camera(self, robot, msg):
        with self.lock:
            self.camera_jpg[robot] = bytes(msg.data)

    def state(self):
        if time.monotonic() - self._kpi_t > 5.0:
            self.kpis, self._kpi_t = compute_kpis(), time.monotonic()
        with self.lock:
            robots = self._robots_of(self.status) if self.status else []
            latest = self.vision.get('_latest')
            return {'status': self.status, 'robots': robots, 'stations': self.stations,
                    'plans': {k: v for k, v in self.plans.items()},
                    'trails': {k: list(v)[-200:] for k, v in self.trails.items()},
                    'vision': self.vision.get(latest) if latest else None,
                    'events': list(self.events)[:40], 'kpis': self.kpis,
                    'map': self.map_meta, 'server_time': time.strftime('%H:%M:%S')}

    def camera(self, robot):
        with self.lock:
            if robot == 'latest':
                robot = self.vision.get('_latest')
            return self.camera_jpg.get(robot)

    def command(self, text):
        text = text.strip()[:300]
        if text:
            self.cmd_pub.publish(String(data=text))
            self._event('you', text)
        return bool(text)


def make_handler(dash: Dashboard):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ('/', '/index.html'):
                self._send(200, PAGE.encode(), 'text/html; charset=utf-8')
            elif self.path.startswith('/api/state'):
                self._send(200, json.dumps(dash.state()).encode(), 'application/json')
            elif self.path.startswith('/map.png'):
                self._send(200, dash.map_png, 'image/png')
            elif self.path.startswith('/camera/'):
                jpg = dash.camera(self.path.split('/')[2].split('.')[0].split('?')[0])
                self._send(200, jpg, 'image/jpeg') if jpg else self._send(404, b'no image yet', 'text/plain')
            else:
                self._send(404, b'not found', 'text/plain')

        def do_POST(self):
            if self.path != '/api/command':
                return self._send(404, b'not found', 'text/plain')
            n = min(int(self.headers.get('Content-Length', 0)), 4096)
            try:
                text = json.loads(self.rfile.read(n) or b'{}').get('text', '')
            except json.JSONDecodeError:
                return self._send(400, b'bad json', 'text/plain')
            self._send(200, json.dumps({'accepted': dash.command(text)}).encode(), 'application/json')
    return Handler


def main():
    rclpy.init()
    node = Dashboard()
    node.set_parameters([rclpy.parameter.Parameter('use_sim_time', value=True)])
    port = int(node.get_parameter('port').value)
    server = ThreadingHTTPServer(('127.0.0.1', port), make_handler(node))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    node.get_logger().info(f'AMR dashboard on http://localhost:{port}')
    ex = MultiThreadedExecutor(num_threads=3)
    ex.add_node(node)
    try:
        ex.spin()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
