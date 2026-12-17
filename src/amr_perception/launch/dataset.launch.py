"""Generate synthetic training images: Webots dataset world + the DatasetRig plugin.

    ros2 launch amr_perception dataset.launch.py out_dir:=~/amr_dataset/train count:=3000 seed:=1
The plugin writes <out_dir>/DONE when finished; stop the launch then.
"""
import os
import tempfile

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from webots_ros2_driver.webots_controller import WebotsController
from webots_ros2_driver.webots_launcher import WebotsLauncher


def setup(context):
    out_dir = os.path.expanduser(LaunchConfiguration('out_dir').perform(context))
    count = LaunchConfiguration('count').perform(context)
    seed = LaunchConfiguration('seed').perform(context)
    with open(os.path.join(get_package_share_directory('amr_tasks'), 'config', 'stations.yaml')) as f:
        skus = yaml.safe_load(f)['skus']
    urdf = f'''<?xml version="1.0"?>
<robot name="DatasetRig">
  <webots>
    <plugin type="amr_perception.dataset_rig.DatasetRig">
      <out_dir>{out_dir}</out_dir>
      <count>{count}</count>
      <seed>{seed}</seed>
      <skus>{",".join(skus)}</skus>
    </plugin>
  </webots>
</robot>
'''
    path = os.path.join(tempfile.mkdtemp(prefix='amr_rig_'), 'dataset_rig.urdf')
    with open(path, 'w') as f:
        f.write(urdf)
    world = os.path.join(get_package_share_directory('amr_simulation'), 'worlds', 'warehouse_dataset.wbt')
    webots = WebotsLauncher(world=world, mode=LaunchConfiguration('mode').perform(context))
    rig = WebotsController(robot_name='DatasetRig', parameters=[{'robot_description': path}])
    return [webots, rig]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('out_dir', default_value='~/amr_dataset/train'),
        DeclareLaunchArgument('count', default_value='3000'),
        DeclareLaunchArgument('seed', default_value='1'),
        DeclareLaunchArgument('mode', default_value='fast'),
        OpaqueFunction(function=setup),
    ])
