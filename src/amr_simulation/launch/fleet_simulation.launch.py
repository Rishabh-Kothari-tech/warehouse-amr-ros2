"""Webots warehouse with a fleet of robots (amr1..amrN), each in its own ROS namespace.

Per robot `amrK`:
  * Webots robot node "amrK" (warehouse_fleet.wbt), driven by its own webots_ros2 driver in namespace /amrK
  * ros2_control: /amrK/controller_manager, diffdrive_controller -> /amrK/odom, takes TwistStamped on /amrK/cmd_vel
  * sensors: /amrK/scan (frame amrK/amr_lidar), /amrK/camera/image_color (frame amrK/camera_link)
  * robot_state_publisher with frame_prefix "amrK/", so every robot's frames live in ONE global /tf tree
    (map -> amrK/odom -> amrK/base_footprint -> ...), which is what lets each robot see the others.

The per-robot URDF and controller files are generated at launch into /tmp from the single-robot ones.
"""
import os
import tempfile

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import EmitEvent, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch_ros.actions import Node
from webots_ros2_driver.wait_for_controller_connection import WaitForControllerConnection
from webots_ros2_driver.webots_controller import WebotsController
from webots_ros2_driver.webots_launcher import WebotsLauncher


def fleet_names():
    stations = os.path.join(get_package_share_directory('amr_tasks'), 'config', 'stations.yaml')
    with open(stations) as f:
        return [r['name'] for r in yaml.safe_load(f).get('fleet', [])]


def robot_files(pkg, ns, tmp):
    """Namespaced copies of the driver URDF (sensor topics/frames) and of the controller config."""
    with open(os.path.join(pkg, 'resource', 'warehouse_amr_webots.urdf')) as f:
        urdf = f.read()
    driver_urdf = (urdf.replace('<topicName>/scan</topicName>', f'<topicName>/{ns}/scan</topicName>')
                       .replace('<frameName>amr_lidar</frameName>', f'<frameName>{ns}/amr_lidar</frameName>')
                       .replace('<topicName>/camera</topicName>', f'<topicName>/{ns}/camera</topicName>')
                       .replace('<frameName>camera_link</frameName>', f'<frameName>{ns}/camera_link</frameName>'))
    urdf_path = os.path.join(tmp, f'{ns}_webots.urdf')
    with open(urdf_path, 'w') as f:
        f.write(driver_urdf)
    with open(os.path.join(pkg, 'resource', 'controllers.yaml')) as f:
        ctrl = yaml.safe_load(f)
    # Fully qualified node names. diff_drive_controller prefixes its TF frames with the namespace by default
    # (tf_frame_prefix_enable), so odom/base_footprint become amrK/odom and amrK/base_footprint.
    ctrl_path = os.path.join(tmp, f'{ns}_controllers.yaml')
    with open(ctrl_path, 'w') as f:
        yaml.safe_dump({f'/{ns}/{node}': params for node, params in ctrl.items()}, f)
    return urdf, urdf_path, ctrl_path


def generate_launch_description():
    pkg = get_package_share_directory('amr_simulation')
    tmp = tempfile.mkdtemp(prefix='amr_fleet_')
    webots = WebotsLauncher(world=os.path.join(pkg, 'worlds', 'warehouse_fleet.wbt'), ros2_supervisor=True)
    actions = [webots, webots._supervisor]

    for ns in fleet_names():
        urdf, urdf_path, ctrl_path = robot_files(pkg, ns, tmp)
        rsp = Node(package='robot_state_publisher', executable='robot_state_publisher', namespace=ns,
                   output='screen',
                   parameters=[{'robot_description': urdf, 'frame_prefix': f'{ns}/', 'use_sim_time': True}])
        driver = WebotsController(
            robot_name=ns, namespace=ns,
            parameters=[{'robot_description': urdf_path, 'use_sim_time': True, 'set_robot_state_publisher': False},
                        ctrl_path],
            remappings=[(f'/{ns}/diffdrive_controller/cmd_vel', f'/{ns}/cmd_vel'),
                        (f'/{ns}/diffdrive_controller/odom', f'/{ns}/odom')],
            respawn=True)
        spawners = [Node(package='controller_manager', executable='spawner', namespace=ns, output='screen',
                         arguments=[name, '--controller-manager', f'/{ns}/controller_manager',
                                    '--controller-manager-timeout', '50'])
                    for name in ('joint_state_broadcaster', 'diffdrive_controller')]
        actions += [rsp, driver, WaitForControllerConnection(target_driver=driver, nodes_to_start=spawners)]

    actions.append(RegisterEventHandler(OnProcessExit(target_action=webots, on_exit=[EmitEvent(event=Shutdown())])))
    return LaunchDescription(actions)
