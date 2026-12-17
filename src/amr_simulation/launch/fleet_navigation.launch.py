"""Localization and Nav2 for every robot of the fleet, with one shared map.

  * one map_server publishing /map
  * per robot amrK, one component container in namespace /amrK holding AMCL and the Nav2 servers
    (controller, planner, behaviors, velocity smoother, collision monitor, BT navigator) plus their lifecycle
    managers. Composition keeps three full stacks inside the laptop's WSL memory budget.

Each robot's parameters are the single-robot nav2_params.yaml with frames and topics rewritten for its namespace
(amrK/base_footprint, amrK/odom, /amrK/scan, ...) and AMCL's initial pose set to its parking bay. Robots see each
other as obstacles through their own LiDARs, and Nav2 plans around them.
"""
import copy
import math
import os
import tempfile

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import ComposableNodeContainer, Node
from launch_ros.descriptions import ComposableNode

FRAME_KEYS_BASE = {'base_frame_id', 'robot_base_frame', 'base_frame'}
FRAME_KEYS_ODOM = {'odom_frame_id', 'odom_frame', 'global_frame', 'local_frame'}
NAV_NODES = [  # (name, package, plugin, remappings)
    ('controller_server', 'nav2_controller', 'nav2_controller::ControllerServer', [('cmd_vel', 'cmd_vel_nav')]),
    ('planner_server', 'nav2_planner', 'nav2_planner::PlannerServer', []),
    ('behavior_server', 'nav2_behaviors', 'behavior_server::BehaviorServer', [('cmd_vel', 'cmd_vel_nav')]),
    ('velocity_smoother', 'nav2_velocity_smoother', 'nav2_velocity_smoother::VelocitySmoother',
     [('cmd_vel', 'cmd_vel_nav')]),
    ('collision_monitor', 'nav2_collision_monitor', 'nav2_collision_monitor::CollisionMonitor', []),
    ('bt_navigator', 'nav2_bt_navigator', 'nav2_bt_navigator::BtNavigator', []),
]


def namespaced_params(params, ns):
    """Rewrite frames and absolute topics of a Nav2 parameter tree for robot namespace `ns`."""
    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v)
                elif isinstance(v, str):
                    if k in FRAME_KEYS_BASE and v in ('base_footprint', 'base_link'):
                        node[k] = f'{ns}/{v}'
                    elif k in FRAME_KEYS_ODOM and v == 'odom':
                        node[k] = f'{ns}/odom'
                    elif (k.endswith('topic') or k == 'topic') and v.startswith('/') and v != '/map':
                        node[k] = f'/{ns}{v}'
        elif isinstance(node, list):
            for v in node:
                walk(v)
    out = copy.deepcopy(params)
    walk(out)
    return out


def fleet(stations_file):
    with open(stations_file) as f:
        cfg = yaml.safe_load(f)
    poses = {s['name']: s for s in cfg['stations']}
    return [(r['name'], poses[r['home']]) for r in cfg.get('fleet', [])]


def launch_setup(context):
    nav2_params = LaunchConfiguration('params_file').perform(context)
    map_yaml = LaunchConfiguration('map').perform(context)
    stations_file = os.path.join(get_package_share_directory('amr_tasks'), 'config', 'stations.yaml')
    with open(nav2_params) as f:
        base = yaml.safe_load(f)
    tmp = tempfile.mkdtemp(prefix='amr_fleet_nav_')

    actions = [
        Node(package='nav2_map_server', executable='map_server', name='map_server', output='screen',
             parameters=[{'yaml_filename': map_yaml, 'use_sim_time': True, 'topic_name': 'map',
                          'frame_id': 'map'}]),
        Node(package='nav2_lifecycle_manager', executable='lifecycle_manager', name='lifecycle_manager_map',
             output='screen', parameters=[{'use_sim_time': True, 'autostart': True, 'node_names': ['map_server']}]),
    ]
    for ns, home in fleet(stations_file):
        p = namespaced_params(base, ns)
        p.pop('map_server', None)
        p.pop('waypoint_follower', None)
        p.pop('lifecycle_manager', None)
        amcl = p['amcl']['ros__parameters']
        amcl['initial_pose'] = {'x': float(home['x']), 'y': float(home['y']), 'z': 0.0,
                                'yaw': math.radians(float(home.get('yaw_deg', 0.0)))}
        amcl['map_topic'] = '/map'
        p['global_costmap']['global_costmap']['ros__parameters']['static_layer']['map_topic'] = '/map'
        params_path = os.path.join(tmp, f'{ns}_nav2.yaml')
        with open(params_path, 'w') as f:
            yaml.safe_dump({ns: p}, f)

        nodes = [ComposableNode(package='nav2_amcl', plugin='nav2_amcl::AmclNode', name='amcl', namespace=ns,
                                parameters=[params_path, {'use_sim_time': True}])]
        for name, package, plugin, remaps in NAV_NODES:
            nodes.append(ComposableNode(package=package, plugin=plugin, name=name, namespace=ns,
                                        parameters=[params_path, {'use_sim_time': True}], remappings=remaps))
        nodes += [
            ComposableNode(package='nav2_lifecycle_manager', plugin='nav2_lifecycle_manager::LifecycleManager',
                           name='lifecycle_manager_localization', namespace=ns,
                           parameters=[{'use_sim_time': True, 'autostart': True, 'node_names': ['amcl']}]),
            ComposableNode(package='nav2_lifecycle_manager', plugin='nav2_lifecycle_manager::LifecycleManager',
                           name='lifecycle_manager_navigation', namespace=ns,
                           parameters=[{'use_sim_time': True, 'autostart': True, 'bond_timeout': 10.0,
                                        'node_names': [n for n, *_ in NAV_NODES]}]),
        ]
        actions.append(ComposableNodeContainer(
            name='nav2_container', namespace=ns, package='rclcpp_components',
            executable='component_container_isolated', output='screen',
            parameters=[params_path, {'use_sim_time': True}], composable_node_descriptions=nodes))
    return actions


def generate_launch_description():
    pkg = get_package_share_directory('amr_simulation')
    return LaunchDescription([
        DeclareLaunchArgument('params_file', default_value=os.path.join(pkg, 'config', 'nav2_params.yaml')),
        DeclareLaunchArgument('map', default_value=os.path.expanduser('~/warehouse_amr_ws/maps/warehouse_map_v4.yaml')),
        OpaqueFunction(function=launch_setup),
    ])
