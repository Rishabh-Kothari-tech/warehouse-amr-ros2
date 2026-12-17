"""Operations front-end: the agent (ROS topic interface) + the web dashboard on http://localhost:8765.
Start after the simulation, navigation and warehouse_tasks. robots:=amr1,amr2,amr3 for the fleet."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def setup(context):
    robots = [r.strip() for r in LaunchConfiguration('robots').perform(context).split(',') if r.strip()] or ['']
    return [
        Node(package='amr_agent', executable='agent_node', output='screen',
             parameters=[{'use_sim_time': True, 'backend': LaunchConfiguration('backend')}]),
        Node(package='amr_dashboard', executable='dashboard', output='screen',
             parameters=[{'use_sim_time': True, 'port': LaunchConfiguration('port'), 'robots': robots}]),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('backend', default_value='auto'),
        DeclareLaunchArgument('port', default_value='8765'),
        DeclareLaunchArgument('robots', default_value=''),
        OpaqueFunction(function=setup),
    ])
