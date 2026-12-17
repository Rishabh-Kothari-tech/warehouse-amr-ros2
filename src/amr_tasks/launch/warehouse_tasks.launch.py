"""Warehouse task layer. Start after the simulation and navigation are up.

    ros2 launch amr_tasks warehouse_tasks.launch.py                       # one robot (root namespace)
    ros2 launch amr_tasks warehouse_tasks.launch.py robots:=amr1,amr2,amr3  # fleet
    verify_picks:=false turns the camera check off.
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def setup(context):
    robots = [r.strip() for r in LaunchConfiguration('robots').perform(context).split(',') if r.strip()] or ['']
    verify = LaunchConfiguration('verify_picks').perform(context).lower() in ('1', 'true', 'yes')
    return [Node(package='amr_tasks', executable='warehouse_manager', name='warehouse_manager', output='screen',
                 parameters=[{'use_sim_time': True, 'robots': robots, 'verify_picks': verify}])]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('robots', default_value=''),
        DeclareLaunchArgument('verify_picks', default_value='true'),
        OpaqueFunction(function=setup),
    ])
