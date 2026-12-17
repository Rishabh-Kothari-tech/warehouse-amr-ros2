"""Warehouse task layer for one AMR or a fleet.

Sits between Nav2 and higher-level planners (the AI agent, a WMS, a human). Exposes:

  action  /warehouse/execute_mission  (amr_interfaces/ExecuteMission)
  service /warehouse/list_stations    (amr_interfaces/ListStations)
  service /warehouse/get_status       (amr_interfaces/GetRobotStatus)
  service /warehouse/plan_orders      (amr_interfaces/PlanOrders)
  topic   /warehouse/status           (std_msgs/String, JSON, 1 Hz)
  topic   /warehouse/station_markers  (visualization_msgs/MarkerArray, for RViz)

Robots: parameter `robots` lists ROS namespaces (fleet, e.g. ["amr1", "amr2", "amr3"]); empty means one
robot in the root namespace (the original single-robot setup). Each robot has its own Nav2
(/<ns>/navigate_to_pose), odometry, battery model, cargo manifest and state.

A mission is a list of (station, action, item, robot) steps. Steps of different robots run in parallel; the
steps of one robot run in order. For each step the robot drives to the station with Nav2 and then performs
the action. Pick/drop are simulated with a dwell time and a cargo manifest; charging on a battery model that
drains with distance driven. Every step is validated before any robot moves, so an upstream planner (including
an LLM) cannot command an unknown station, an item that is not stocked there, an over-capacity load, or a
long trip on a critical battery.

Pick verification: before a pick, the robot's camera checks that the item is physically on the shelf
(/<ns>/perception/verify_pick). If it is not, the pick and the matching drop are skipped and the stock
discrepancy is reported, instead of the robot pretending to deliver something it does not carry.
"""
import json
import math
import threading
import time
from typing import Dict, List, Optional

import rclpy
import yaml
from action_msgs.msg import GoalStatus
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped
from nav2_msgs.action import ComputePathToPose, NavigateToPose
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener
from visualization_msgs.msg import Marker, MarkerArray

from amr_interfaces.action import ExecuteMission
from amr_interfaces.msg import MissionStep, Station
from amr_interfaces.srv import GetRobotStatus, ListStations, PlanOrders, VerifyPick
from amr_tasks.scheduler import Order, fleet_plan, naive_plan, optimal_plan

ACTIONS = ('goto', 'pick', 'drop', 'charge')
BUSY = ('navigating', 'picking', 'dropping', 'charging', 'verifying', 'returning')
STATION_COLORS = {'shelf': (0.85, 0.45, 0.1), 'packing': (0.1, 0.7, 0.3), 'shipping': (0.2, 0.45, 0.85),
                  'charger': (0.95, 0.85, 0.1), 'home': (0.3, 0.5, 0.95), 'parking': (0.6, 0.6, 0.65)}


def yaw_to_quat(yaw):
    return 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)


def quat_to_yaw(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def validate_steps(steps, stations, capacity, carrying) -> Optional[str]:
    """Check one robot's step sequence. Pure function (unit-tested)."""
    carrying = list(carrying)
    for i, s in enumerate(steps, 1):
        if s.station not in stations:
            return f'step {i}: unknown station "{s.station}" (known: {", ".join(stations)})'
        if s.action not in ACTIONS:
            return f'step {i}: unknown action "{s.action}" (use {", ".join(ACTIONS)})'
        st = stations[s.station]
        if s.action == 'pick':
            if s.item not in st['items']:
                return (f'step {i}: "{s.item}" is not stocked at {s.station} '
                        f'(stocked: {", ".join(st["items"]) or "nothing"})')
            if len(carrying) >= capacity:
                return f'step {i}: over capacity ({capacity} items)'
            carrying.append(s.item)
        elif s.action == 'drop':
            if s.item not in carrying:
                return f'step {i}: cannot drop "{s.item}", robot would not be carrying it'
            carrying.remove(s.item)
        elif s.action == 'charge' and st['type'] != 'charger':
            return f'step {i}: {s.station} is not a charging station'
    return None


class Robot:
    """State and ROS endpoints of one robot."""

    def __init__(self, node, ns: str, home: str, battery: float):
        self.ns, self.home = ns, home
        self.name = ns or 'amr'
        pre = f'/{ns}' if ns else ''
        self.frame = f'{ns}/base_footprint' if ns else 'base_footprint'
        self.battery, self.state, self.mission_id, self.last_message = battery, 'idle', '', 'ready'
        self.carrying: List[str] = []
        self.odometer, self._last_xy = 0.0, None
        self.discrepancies: List[str] = []
        self.nav = ActionClient(node, NavigateToPose, f'{pre}/navigate_to_pose', callback_group=node.cb)
        self.planner = ActionClient(node, ComputePathToPose, f'{pre}/compute_path_to_pose', callback_group=node.cb)
        self.verify = node.create_client(VerifyPick, f'{pre}/perception/verify_pick', callback_group=node.cb)
        node.create_subscription(Odometry, f'{pre}/odom', self._on_odom, 20, callback_group=node.cb)
        self.node = node

    def _on_odom(self, msg: Odometry):
        p = msg.pose.pose.position
        if self._last_xy is not None:
            d = math.hypot(p.x - self._last_xy[0], p.y - self._last_xy[1])
            if d < 0.5:  # ignore jumps (sim reset)
                with self.node.lock:
                    self.odometer += d
                    self.battery = max(0.0, self.battery - d * self.node.drain)
        self._last_xy = (p.x, p.y)

    def busy(self):
        return self.state in BUSY


class WarehouseManager(Node):

    def __init__(self):
        super().__init__('warehouse_manager')
        default_stations = get_package_share_directory('amr_tasks') + '/config/stations.yaml'
        self.declare_parameter('stations_file', default_stations)
        self.declare_parameter('robots', [''])
        self.declare_parameter('initial_battery_pct', 100.0)
        self.declare_parameter('battery_drain_pct_per_m', 1.5)
        self.declare_parameter('charge_rate_pct_per_s', 8.0)
        self.declare_parameter('critical_battery_pct', 10.0)
        self.declare_parameter('dwell_s', 1.5)
        self.declare_parameter('arrive_tolerance_m', 0.25)
        self.declare_parameter('nav_attempts', 2)
        self.declare_parameter('verify_picks', True)
        self.declare_parameter('return_home', True)

        self.cb = ReentrantCallbackGroup()
        self.lock = threading.Lock()
        self._load_stations(self.get_parameter('stations_file').value)
        self.drain = float(self.get_parameter('battery_drain_pct_per_m').value)
        self.charge_rate = float(self.get_parameter('charge_rate_pct_per_s').value)
        self.critical = float(self.get_parameter('critical_battery_pct').value)
        self.dwell = float(self.get_parameter('dwell_s').value)
        self.arrive_tol = float(self.get_parameter('arrive_tolerance_m').value)
        self.verify_picks = bool(self.get_parameter('verify_picks').value)
        self._path_cache: Dict[tuple, float] = {}

        names = [n for n in self.get_parameter('robots').value if n] or ['']
        battery = float(self.get_parameter('initial_battery_pct').value)
        homes = {r['name']: r['home'] for r in self.fleet_cfg}
        self.robots: Dict[str, Robot] = {}
        for ns in names:
            r = Robot(self, ns, homes.get(ns, 'home'), battery)
            self.robots[r.name] = r
        self.fleet = len(self.robots) > 1

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.create_service(ListStations, '/warehouse/list_stations', self._srv_list, callback_group=self.cb)
        self.create_service(GetRobotStatus, '/warehouse/get_status', self._srv_status, callback_group=self.cb)
        self.create_service(PlanOrders, '/warehouse/plan_orders', self._srv_plan, callback_group=self.cb)
        self.mission_server = ActionServer(
            self, ExecuteMission, '/warehouse/execute_mission', execute_callback=self._execute,
            goal_callback=self._on_goal, cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=self.cb)
        self.status_pub = self.create_publisher(String, '/warehouse/status', 10)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.marker_pub = self.create_publisher(MarkerArray, '/warehouse/station_markers', latched)
        self.create_timer(1.0, self._publish_status, callback_group=self.cb)
        self._publish_markers()
        self.get_logger().info(f'Warehouse manager ready: {len(self.stations)} stations, capacity {self.capacity}, '
                               f'robots: {", ".join(self.robots)}')

    # ------------------------------------------------------------------ setup / state
    def _load_stations(self, path):
        with open(path) as f:
            cfg = yaml.safe_load(f)
        self.capacity = int(cfg.get('capacity', 2))
        self.fleet_cfg = cfg.get('fleet', [])
        self.stations: Dict[str, dict] = {}
        for s in cfg['stations']:
            self.stations[s['name']] = {'name': s['name'], 'type': s['type'], 'x': float(s['x']),
                                        'y': float(s['y']), 'yaw': math.radians(float(s.get('yaw_deg', 0.0))),
                                        'items': list(s.get('items', []))}

    def robot_pose(self, robot: Robot):
        try:
            t = self.tf_buffer.lookup_transform('map', robot.frame, rclpy.time.Time())
        except Exception:
            return None
        return t.transform.translation.x, t.transform.translation.y, quat_to_yaw(t.transform.rotation)

    def nearest_station(self, pose):
        if pose is None:
            return ''
        name, d = min(((n, math.hypot(s['x'] - pose[0], s['y'] - pose[1])) for n, s in self.stations.items()),
                      key=lambda t: t[1])
        return name if d <= self.arrive_tol * 2 else f'near {name} ({d:.1f} m)'

    def _robot_dict(self, r: Robot):
        pose = self.robot_pose(r)
        with self.lock:
            return {'name': r.name, 'x': pose[0] if pose else None, 'y': pose[1] if pose else None,
                    'yaw_deg': math.degrees(pose[2]) if pose else None,
                    'battery_pct': round(r.battery, 1), 'state': r.state, 'mission': r.mission_id,
                    'carrying': list(r.carrying), 'capacity': self.capacity,
                    'nearest_station': self.nearest_station(pose), 'odometer_m': round(r.odometer, 2),
                    'last_message': r.last_message, 'home': r.home}

    def _status_dict(self):
        robots = [self._robot_dict(r) for r in self.robots.values()]
        out = dict(robots[0])   # top level = first robot, as before (dashboard / agent compatibility)
        if self.fleet:
            out['robots'] = robots
            out['fleet'] = True
            out['state'] = 'busy' if any(r['state'] in BUSY for r in robots) else robots[0]['state']
        return out

    def _publish_status(self):
        self.status_pub.publish(String(data=json.dumps(self._status_dict())))

    def _publish_markers(self):
        arr = MarkerArray()
        for i, s in enumerate(self.stations.values()):
            r, g, b = STATION_COLORS.get(s['type'], (0.7, 0.7, 0.7))
            for k, kind in enumerate((Marker.CYLINDER, Marker.TEXT_VIEW_FACING)):
                m = Marker()
                m.header.frame_id = 'map'
                m.ns, m.id, m.type, m.action = 'stations', i * 2 + k, kind, Marker.ADD
                m.pose.position.x, m.pose.position.y = s['x'], s['y']
                m.pose.orientation.w = 1.0
                m.color.r, m.color.g, m.color.b, m.color.a = r, g, b, 0.6 if kind == Marker.CYLINDER else 1.0
                if kind == Marker.CYLINDER:
                    m.scale.x = m.scale.y = 0.3
                    m.scale.z = 0.02
                else:
                    m.pose.position.z, m.scale.z, m.text = 0.4, 0.22, s['name']
                arr.markers.append(m)
        self.marker_pub.publish(arr)

    # ------------------------------------------------------------------ services
    def _srv_list(self, _req, res):
        for s in self.stations.values():
            res.stations.append(Station(name=s['name'], type=s['type'], x=s['x'], y=s['y'], yaw=s['yaw'],
                                        items=s['items']))
        return res

    def _srv_status(self, _req, res):
        st = self._status_dict()
        res.x = st['x'] or 0.0
        res.y = st['y'] or 0.0
        res.yaw = math.radians(st['yaw_deg'] or 0.0)
        res.battery_pct = float(st['battery_pct'])
        res.state, res.nearest_station, res.current_mission = st['state'], st['nearest_station'], st['mission']
        res.carrying, res.capacity, res.odometer_m = st['carrying'], self.capacity, st['odometer_m']
        res.last_message = st['last_message']
        res.fleet_json = json.dumps(st['robots']) if self.fleet else ''
        return res

    def _pose_msg(self, x, y, yaw):
        p = PoseStamped()
        p.header.frame_id = 'map'
        p.header.stamp = self.get_clock().now().to_msg()
        p.pose.position.x, p.pose.position.y = x, y
        _, _, p.pose.orientation.z, p.pose.orientation.w = yaw_to_quat(yaw)
        return p

    @staticmethod
    def _wait(future, timeout_s):
        end = time.monotonic() + timeout_s
        while not future.done():
            if time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True

    def _path_length(self, a, b, poses, planner):
        """Length of the Nav2 global plan from location a to b (station pairs cached, symmetric)."""
        if a == b:
            return 0.0
        key = tuple(sorted((a, b)))
        cacheable = not any(k.startswith('@') for k in key)
        if cacheable and key in self._path_cache:
            return self._path_cache[key]
        (ax, ay, ayaw), (bx, by, byaw) = poses[a], poses[b]
        euclid = math.hypot(bx - ax, by - ay)
        if not planner.wait_for_server(timeout_sec=2.0):
            return euclid * 1.3
        goal = ComputePathToPose.Goal()
        goal.start, goal.goal, goal.use_start = self._pose_msg(ax, ay, ayaw), self._pose_msg(bx, by, byaw), True
        fut = planner.send_goal_async(goal)
        if not self._wait(fut, 5.0) or not fut.result().accepted:
            return euclid * 1.3
        rf = fut.result().get_result_async()
        if not self._wait(rf, 10.0) or not rf.result().result.path.poses:
            return euclid * 1.3
        pts = [(p.pose.position.x, p.pose.position.y) for p in rf.result().result.path.poses]
        length = sum(math.hypot(x2 - x1, y2 - y1) for (x1, y1), (x2, y2) in zip(pts, pts[1:]))
        if cacheable:
            self._path_cache[key] = length
        return length

    def _srv_plan(self, req, res):
        orders = [Order(o.order_id or f'order_{i + 1}', o.item, o.pickup, o.dropoff) for i, o in enumerate(req.orders)]
        errors = []
        for o in orders:
            for st in (o.pickup, o.dropoff):
                if st not in self.stations:
                    errors.append(f'unknown station "{st}"')
            if o.pickup in self.stations and o.item and o.item not in self.stations[o.pickup]['items']:
                errors.append(f'"{o.item}" is not stocked at {o.pickup}')
        for st in (req.start_station, req.end_station):
            if st and st not in self.stations:
                errors.append(f'unknown station "{st}"')
        if errors:
            res.success, res.message = False, '; '.join(sorted(set(errors)))
            return res
        poses = {n: (s['x'], s['y'], s['yaw']) for n, s in self.stations.items()}
        end = req.end_station or None

        # Which robots can take work: idle, localized, battery above critical.
        starts, planners = {}, {}
        for r in self.robots.values():
            if r.busy() or r.battery <= self.critical:
                continue
            if req.start_station:
                starts[r.name] = req.start_station
            else:
                pose = self.robot_pose(r)
                if pose is None:
                    continue
                poses[f'@{r.name}'] = pose
                starts[r.name] = f'@{r.name}'
            planners[r.name] = r.planner
        if not starts:
            res.success = False
            res.message = 'no robot available (all busy, not localized, or battery critical)'
            return res
        any_planner = next(iter(planners.values()))

        def dist(a, b):
            owner = a[1:] if a.startswith('@') else (b[1:] if b.startswith('@') else None)
            return self._path_length(a, b, poses, planners.get(owner, any_planner))

        if not self.fleet:
            name = next(iter(starts))
            steps, cost, method = optimal_plan(orders, starts[name], end, dist, capacity=self.capacity)
            _, naive = naive_plan(orders, starts[name], end, dist)
            res.steps = [MissionStep(station=s.station, action=s.action, item=s.item) for s in steps]
            res.planned_distance_m, res.naive_distance_m, res.makespan_m, res.success = cost, naive, cost, True
            saving = (1 - cost / naive) * 100 if naive > 0 else 0.0
            res.message = (f'{len(orders)} orders, {len(steps)} steps via {method} on Nav2 path lengths: '
                           f'{cost:.1f} m vs {naive:.1f} m one-at-a-time ({saving:.0f}% shorter)')
            self.get_logger().info(res.message)
            return res

        plans, makespan, total, method = fleet_plan(orders, starts, end, dist, capacity=self.capacity)
        # Baseline for comparison: the first available robot doing every order one at a time.
        first = next(iter(starts))
        _, naive = naive_plan(orders, starts[first], end, dist)
        for robot, (steps, _cost) in plans.items():
            res.steps += [MissionStep(station=s.station, action=s.action, item=s.item, robot=robot) for s in steps]
        res.planned_distance_m, res.naive_distance_m, res.makespan_m, res.success = total, naive, makespan, True
        split = ', '.join(f'{r}: {sum(1 for s in st if s.action == "pick")} orders, {c:.1f} m'
                          for r, (st, c) in plans.items())
        saving = (1 - makespan / naive) * 100 if naive > 0 else 0.0
        res.message = (f'{len(orders)} orders over {len(plans)} of {len(starts)} free robots via {method} '
                       f'[{split}]: done after {makespan:.1f} m of driving vs {naive:.1f} m for one robot '
                       f'one-at-a-time ({saving:.0f}% sooner)')
        self.get_logger().info(res.message)
        return res

    # ------------------------------------------------------------------ missions
    def _on_goal(self, goal):
        named = {s.robot for s in goal.steps if s.robot}
        for n in named:
            if n not in self.robots:
                return GoalResponse.ACCEPT  # rejected with a clear message in _execute
            if self.robots[n].busy():
                self.get_logger().warn(f'Rejecting mission: {n} busy')
                return GoalResponse.REJECT
        if not named and all(r.busy() for r in self.robots.values()):
            self.get_logger().warn('Rejecting mission: all robots busy')
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def validate(self, steps, robot: Robot) -> Optional[str]:
        return validate_steps(steps, self.stations, self.capacity, robot.carrying)

    def _choose_robot(self, steps) -> Optional[Robot]:
        """Robot for steps that name none: one robot -> it; fleet -> the free robot nearest the first stop
        (for a charge mission: the free robot with the lowest battery)."""
        free = [r for r in self.robots.values() if not r.busy()]
        if not free:
            return None
        if len(free) == 1 or not steps:
            return free[0]
        if all(s.action in ('charge', 'goto') for s in steps) and any(s.action == 'charge' for s in steps):
            return min(free, key=lambda r: r.battery)
        st = self.stations.get(steps[0].station)
        if st is None:
            return free[0]

        def d(r):
            p = self.robot_pose(r)
            return math.hypot(p[0] - st['x'], p[1] - st['y']) if p else 1e9
        return min(free, key=d)

    def _set(self, robot: Robot, state, msg=None):
        with self.lock:
            robot.state = state
            if msg:
                robot.last_message = msg
        if msg:
            self.get_logger().info(f'[{robot.name}] {msg}')

    def _navigate(self, robot, gh, station) -> str:
        """Drive to a station, retrying a failed Nav2 goal. Returns 'ok', 'canceled' or an error message."""
        attempts = int(self.get_parameter('nav_attempts').value)
        outcome = ''
        for attempt in range(1, attempts + 1):
            outcome = self._navigate_once(robot, gh, station)
            if outcome in ('ok', 'canceled'):
                return outcome
            if attempt < attempts:
                self._set(robot, 'navigating', f'{outcome}; retrying ({attempt + 1}/{attempts})')
                time.sleep(1.0)
        return outcome

    def _navigate_once(self, robot, gh, station) -> str:
        pose = self.robot_pose(robot)
        if pose and math.hypot(pose[0] - station['x'], pose[1] - station['y']) < self.arrive_tol:
            return 'ok'
        if not robot.nav.wait_for_server(timeout_sec=5.0):
            return f'{robot.name}: Nav2 navigate_to_pose server not available'
        goal = NavigateToPose.Goal()
        goal.pose = self._pose_msg(station['x'], station['y'], station['yaw'])
        fut = robot.nav.send_goal_async(goal)
        if not self._wait(fut, 10.0) or not fut.result().accepted:
            return f'{robot.name}: Nav2 rejected the goal'
        nav_gh = fut.result()
        rf = nav_gh.get_result_async()
        while not rf.done():
            if gh is not None and gh.is_cancel_requested:
                nav_gh.cancel_goal_async()
                return 'canceled'
            time.sleep(0.1)
        status = rf.result().status
        return ('ok' if status == GoalStatus.STATUS_SUCCEEDED
                else f'{robot.name}: navigation to {station["name"]} failed (status {status})')

    def _verify(self, robot: Robot, station: str, item: str):
        """Ask the robot's camera whether `item` is on the shelf. (ok, message); ok=None when not checked."""
        if not self.verify_picks or not robot.verify.wait_for_service(timeout_sec=0.5):
            return None, 'not verified (no perception)'
        fut = robot.verify.call_async(VerifyPick.Request(station=station, item=item))
        if not self._wait(fut, 8.0) or fut.result() is None:
            return None, 'not verified (perception timeout)'
        r = fut.result()
        return bool(r.found), r.message

    def _run_robot(self, robot: Robot, steps, gh, progress, done_evt, outcome):
        """Execute one robot's steps in order (own thread). Writes outcome[robot.name] = (success, msg, done)."""
        n_done, skipped = 0, set()
        try:
            for i, step in enumerate(steps):
                if gh.is_cancel_requested:
                    outcome[robot.name] = (False, 'canceled', n_done)
                    return
                if step.action == 'drop' and step.item in skipped:
                    n_done += 1
                    progress(robot, step, 'skipped')
                    continue
                st = self.stations[step.station]
                if robot.battery <= self.critical and st['type'] != 'charger':
                    outcome[robot.name] = (False, f'battery critical ({robot.battery:.0f}%) before step {i + 1}', n_done)
                    self._set(robot, 'error')
                    return
                self._set(robot, 'navigating', f'step {i + 1}/{len(steps)}: driving to {step.station}')
                progress(robot, step, 'navigating')
                nav = self._navigate(robot, gh, st)
                if nav == 'canceled':
                    outcome[robot.name] = (False, 'canceled', n_done)
                    return
                if nav != 'ok':
                    outcome[robot.name] = (False, nav, n_done)
                    self._set(robot, 'error', nav)
                    return
                if step.action == 'pick':
                    self._set(robot, 'verifying', f'checking the shelf for {step.item} at {step.station}')
                    progress(robot, step, 'verifying')
                    ok, msg = self._verify(robot, step.station, step.item)
                    if ok is False:
                        skipped.add(step.item)
                        with self.lock:
                            robot.discrepancies.append(f'{step.item} missing at {step.station}')
                        self._set(robot, 'verifying', f'STOCK DISCREPANCY: {msg}; skipping this item')
                        n_done += 1
                        progress(robot, step, 'missing')
                        continue
                if step.action in ('pick', 'drop'):
                    self._set(robot, 'picking' if step.action == 'pick' else 'dropping',
                              f'step {i + 1}/{len(steps)}: {step.action} {step.item} at {step.station}')
                    progress(robot, step, robot.state)
                    time.sleep(self.dwell)
                    with self.lock:
                        if step.action == 'pick':
                            robot.carrying.append(step.item)
                        else:
                            robot.carrying.remove(step.item)
                elif step.action == 'charge':
                    self._set(robot, 'charging', f'charging at {step.station} from {robot.battery:.0f}%')
                    while robot.battery < 100.0:
                        if gh.is_cancel_requested:
                            outcome[robot.name] = (False, 'canceled while charging', n_done)
                            return
                        time.sleep(0.5)
                        with self.lock:
                            robot.battery = min(100.0, robot.battery + self.charge_rate * 0.5)
                        progress(robot, step, 'charging')
                n_done += 1
                progress(robot, step, 'done')
            missing = ', '.join(sorted(skipped))
            outcome[robot.name] = (True, f'{n_done} steps' + (f'; NOT delivered (not on shelf): {missing}' if missing else ''),
                                   n_done)
        finally:
            done_evt.set()
            ok = outcome.get(robot.name, (False,))[0]
            home = self.stations.get(robot.home)
            if ok and self.fleet and bool(self.get_parameter('return_home').value) and home:
                self._set(robot, 'returning', f'returning to {robot.home}')
                self._navigate(robot, None, home)
            with self.lock:
                robot.mission_id = ''
                if robot.state != 'error':
                    robot.state, robot.last_message = 'idle', robot.last_message
            if robot.state != 'error':
                self._set(robot, 'idle')

    def _execute(self, gh):
        steps, t0 = list(gh.request.steps), time.monotonic()
        result = ExecuteMission.Result()
        mission_id = gh.request.mission_id or f'mission_{int(time.time())}'

        # Group steps per robot (in order); steps without a robot go to one chosen robot.
        groups: Dict[str, List[MissionStep]] = {}
        unnamed = [s for s in steps if not s.robot]
        chosen = self._choose_robot(unnamed) if unnamed else None
        for s in steps:
            name = s.robot or (chosen.name if chosen else '')
            groups.setdefault(name, []).append(s)
        err = None
        if unnamed and chosen is None:
            err = 'no free robot'
        for name, seq in groups.items():
            if err:
                break
            if name not in self.robots:
                err = f'unknown robot "{name}" (fleet: {", ".join(self.robots)})'
            elif self.robots[name].busy():
                err = f'{name} is busy'
            else:
                e = self.validate(seq, self.robots[name])
                if e:
                    err = f'{name}: {e}' if self.fleet else e
        if err:
            gh.abort()
            result.success, result.message = False, f'Mission rejected: {err}'
            return result

        odo0 = {n: self.robots[n].odometer for n in groups}
        total = len(steps)
        counter = {'done': 0}

        def progress(robot, step, state):
            with self.lock:
                if state in ('done', 'skipped', 'missing'):
                    counter['done'] += 1
                k = counter['done']
            fb = ExecuteMission.Feedback()
            fb.step_index, fb.total_steps, fb.station, fb.action = min(total, k + 1), total, step.station, step.action
            fb.state, fb.battery_pct, fb.robot = state, float(robot.battery), robot.name if self.fleet else ''
            gh.publish_feedback(fb)

        events, outcome = {}, {}
        for name, seq in groups.items():
            r = self.robots[name]
            with self.lock:
                r.mission_id = mission_id
            self._set(r, 'navigating', f'{mission_id}: starting {len(seq)} steps')
            events[name] = threading.Event()
            threading.Thread(target=self._run_robot, args=(r, seq, gh, progress, events[name], outcome),
                             daemon=True).start()
        for e in events.values():
            e.wait()

        ok = all(outcome.get(n, (False,))[0] for n in groups)
        done = sum(outcome.get(n, (False, '', 0))[2] for n in groups)
        details = [f'{n}: {"ok" if outcome[n][0] else "FAILED"} - {outcome[n][1]}' for n in groups if n in outcome]
        result.steps_completed, result.details = done, '\n'.join(details)
        result.distance_m = sum(self.robots[n].odometer - odo0[n] for n in groups)
        result.duration_s = time.monotonic() - t0
        result.battery_pct = float(min(self.robots[n].battery for n in groups))
        canceled = gh.is_cancel_requested
        if self.fleet:
            result.message = f'{mission_id} {"complete" if ok else "failed"}: ' + '; '.join(details)
        else:
            name = next(iter(groups))
            result.message = (f'{mission_id} complete: {outcome[name][1]}' if ok else
                              f'{outcome.get(name, (False, "failed"))[1]}')
        result.success = ok
        if canceled:
            gh.canceled()
        elif ok:
            gh.succeed()
        else:
            gh.abort()
        return result


def main():
    rclpy.init()
    node = WarehouseManager()
    executor = MultiThreadedExecutor(num_threads=10)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
