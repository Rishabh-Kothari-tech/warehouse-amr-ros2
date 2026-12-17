"""One perception node per robot. robots:=amr1,amr2,amr3 (fleet) or robots:='' (single robot, root namespace)."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def setup(context):
    names = [n for n in LaunchConfiguration('robots').perform(context).split(',') if n.strip()] or ['']
    return [Node(package='amr_perception', executable='perception_node', namespace=ns.strip(), name='perception',
                 output='screen', parameters=[{'use_sim_time': True}]) for ns in names]


def generate_launch_description():
    return LaunchDescription([DeclareLaunchArgument('robots', default_value='amr1,amr2,amr3'),
                              OpaqueFunction(function=setup)])
