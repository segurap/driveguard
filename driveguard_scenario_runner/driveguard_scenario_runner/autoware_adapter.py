import time
from pathlib import Path
from typing import Optional

from autoware_adapi_v1_msgs.msg import (
    LocalizationInitializationState,
    OperationModeState,
    RouteState,
    VehicleKinematics,
)
from autoware_adapi_v1_msgs.srv import (
    ChangeOperationMode,
    ClearRoute,
    InitializeLocalization,
    SetRoutePoints,
)
from geometry_msgs.msg import Pose, PoseWithCovarianceStamped
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from .adapter import AdapterError, EgoState, RouteStatus, StackAdapter
from .processes import ManagedProcess
from .scenario import Pose2D

DEFAULT_AUTOWARE_DIR = Path.home() / "autoware"
DEFAULT_MAP_DIR = Path.home() / "autoware_map/Shinjuku-Map/map"

API_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)

_ROUTE_STATUS = {
    RouteState.UNSET: RouteStatus.UNSET,
    RouteState.SET: RouteStatus.SET,
    RouteState.ARRIVED: RouteStatus.ARRIVED,
    RouteState.CHANGING: RouteStatus.SET,
}


def _to_pose(p: Pose2D) -> Pose:
    pose = Pose()
    pose.position.x, pose.position.y, pose.position.z = p.x, p.y, p.z
    q = p.quaternion()
    pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w = q
    return pose


class AutowareAdapter(StackAdapter):
    def __init__(self, node: Node, log_dir: Path, launch: bool = True, rviz: bool = False):
        self.node = node
        self._localization = None
        self._route = None
        self._mode = None
        self._kinematics = None

        self.process = None
        if launch:
            self.process = ManagedProcess(
                [
                    "ros2",
                    "launch",
                    "autoware_launch",
                    "e2e_simulator.launch.xml",
                    "vehicle_model:=sample_vehicle",
                    "sensor_model:=awsim_sensor_kit",
                    f"map_path:={DEFAULT_MAP_DIR}",
                    "launch_vehicle_interface:=true",
                    f"rviz:={'true' if rviz else 'false'}",
                ],
                log_dir / "autoware.log",
                cwd=DEFAULT_AUTOWARE_DIR,
            )

        node.create_subscription(
            LocalizationInitializationState, "/api/localization/initialization_state", self._on_localization, API_QOS
        )
        node.create_subscription(RouteState, "/api/routing/state", self._on_route, API_QOS)
        node.create_subscription(OperationModeState, "/api/operation_mode/state", self._on_mode, API_QOS)
        node.create_subscription(VehicleKinematics, "/api/vehicle/kinematics", self._on_kinematics, API_QOS)

        self._initialize = node.create_client(InitializeLocalization, "/api/localization/initialize")
        self._set_route = node.create_client(SetRoutePoints, "/api/routing/set_route_points")
        self._clear_route = node.create_client(ClearRoute, "/api/routing/clear_route")
        self._autonomous = node.create_client(ChangeOperationMode, "/api/operation_mode/change_to_autonomous")

    def _on_localization(self, msg): self._localization = msg
    def _on_route(self, msg): self._route = msg
    def _on_mode(self, msg): self._mode = msg
    def _on_kinematics(self, msg): self._kinematics = msg

    def start(self) -> None:
        if self.process is not None:
            self.process.start()

    def wait_until_ready(self, timeout_s: float, initial_pose: Optional[Pose2D]) -> None:
        raise NotImplementedError

    def set_goal(self, goal: Pose2D) -> None:
        raise NotImplementedError

    def engage(self, timeout_s: float) -> None:
        raise NotImplementedError

    def route_status(self) -> RouteStatus:
        msg = self._route
        return RouteStatus.UNKNOWN if msg is None else _ROUTE_STATUS.get(msg.state, RouteStatus.UNKNOWN)

    def ego_state(self) -> Optional[EgoState]:
        msg = self._kinematics
        if msg is None:
            return None
        stamp = msg.pose.header.stamp
        p = msg.pose.pose.pose.position
        v = msg.twist.twist.twist.linear
        return EgoState(sim_time_s=stamp.sec + stamp.nanosec * 1e-9, x=p.x, y=p.y, speed_mps=abs(v.x))

    def stop(self) -> None:
        if self.process is not None:
            self.process.stop()
