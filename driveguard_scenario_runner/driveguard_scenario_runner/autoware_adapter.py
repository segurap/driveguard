import time
from pathlib import Path
from typing import Optional

from autoware_adapi_v1_msgs.msg import (
    LocalizationInitializationState,
    MrmState,
    OperationModeState,
    RouteState,
)
from autoware_adapi_v1_msgs.srv import (
    ChangeOperationMode,
    ClearRoute,
    InitializeLocalization,
    SetRoutePoints,
)
from geometry_msgs.msg import Pose, PoseWithCovarianceStamped
from autoware_perception_msgs.msg import TrafficLightGroupArray
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from .adapter import AdapterError, FallbackState, RouteStatus, StackAdapter, StopInterfaceUnavailable
from .processes import ManagedProcess
from .scenario import Pose2D

DEFAULT_AUTOWARE_DIR = Path.home() / "autoware"

API_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)
REALTIME_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)

_ROUTE_STATUS = {
    RouteState.UNSET: RouteStatus.UNSET,
    RouteState.SET: RouteStatus.SET,
    RouteState.ARRIVED: RouteStatus.ARRIVED,
    RouteState.CHANGING: RouteStatus.SET,
}

# MrmState.UNKNOWN is left out, it says nothing about whether the fallback is on
_FALLBACK_STATE = {
    MrmState.NORMAL: FallbackState.NORMAL,
    MrmState.MRM_OPERATING: FallbackState.OPERATING,
    MrmState.MRM_SUCCEEDED: FallbackState.SUCCEEDED,
    MrmState.MRM_FAILED: FallbackState.FAILED,
}


def _to_pose(p: Pose2D) -> Pose:
    pose = Pose()
    pose.position.x, pose.position.y, pose.position.z = p.x, p.y, p.z
    q = p.quaternion()
    pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w = q
    return pose


class AutowareAdapter(StackAdapter):
    def __init__(self, node: Node, log_dir: Path, launch: bool = True,
                 rviz: bool = False, lidar_input=None, gnss_input=None, stack_config=None):
        self.node = node
        self._localization = None
        self._route = None
        self._mode = None
        self._mrm_events = []

        autoware_dir = DEFAULT_AUTOWARE_DIR
        launcher = Path.home() / ".local/bin/autoware_LTerm2"
        self.process = None
        if launch:
            extra_env = {}
            if stack_config is not None:
                autoware_dir = stack_config.autoware_path()
                launcher = stack_config.launcher_path()
                extra_env.update(stack_config.environment())
                # Tells the launcher which workspace to source (FR-03).
                extra_env["AUTOWARE_DIR"] = str(autoware_dir)
            cmd = [
                # Reuse the image's preflight, thread limits, and LiDAR
                # configuration workaround before it execs ros2 launch.
                str(launcher),
                f"rviz:={'true' if rviz else 'false'}",
            ]
            if lidar_input:
                # for lidar faults, see faults.py. traffic light occlusion predictor reads raw lidar too
                cmd.append(f"input_pointcloud_for_traffic_light_occlusion_predictor:=/sensing/lidar/top/{lidar_input}")
                # used by driveguard-env patches/launcher/autoware_launch/0002-driveguard-lidar-input.patch
                extra_env["DRIVEGUARD_LIDAR_INPUT"] = lidar_input
            if gnss_input:
                extra_env["DRIVEGUARD_GNSS_INPUT"] = gnss_input
            self.process = ManagedProcess(cmd, log_dir / "autoware.log", cwd=autoware_dir, extra_env=extra_env)

        node.create_subscription(
            LocalizationInitializationState, "/api/localization/initialization_state", self._on_localization, API_QOS
        )
        node.create_subscription(RouteState, "/api/routing/state", self._on_route, API_QOS)
        node.create_subscription(OperationModeState, "/api/operation_mode/state", self._on_mode, API_QOS)
        node.create_subscription(MrmState, "/api/fail_safe/mrm_state", self._on_mrm, API_QOS)

        self._initialize = node.create_client(InitializeLocalization, "/api/localization/initialize")
        self._set_route = node.create_client(SetRoutePoints, "/api/routing/set_route_points")
        self._clear_route = node.create_client(ClearRoute, "/api/routing/clear_route")
        self._autonomous = node.create_client(ChangeOperationMode, "/api/operation_mode/change_to_autonomous")
        self._stop_mode = node.create_client(ChangeOperationMode, "/api/operation_mode/change_to_stop")

    def _on_localization(self, msg): self._localization = msg
    def _on_route(self, msg): self._route = msg
    def _on_mode(self, msg): self._mode = msg

    def _on_mrm(self, msg):
        # keep every change, not just the last one, or a short mrm during a fault gets lost
        if self._mrm_events:
            _, last_state, last_behavior = self._mrm_events[-1]
            if msg.state == last_state and msg.behavior == last_behavior:
                return
        self._mrm_events.append((msg.stamp.sec + msg.stamp.nanosec * 1e-9, msg.state, msg.behavior))

    def _localization_state(self):
        return None if self._localization is None else self._localization.state

    def _wait_for(self, what: str, predicate, timeout_s: float, poll_s: float = 0.5):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.process is not None and not self.process.is_running():
                raise AdapterError(f"Autoware exited with code {self.process.exit_code()} while waiting for {what}")
            if predicate():
                return
            time.sleep(poll_s)
        raise AdapterError(f"timed out after {timeout_s:.0f}s waiting for {what}")

    def _call(self, client, request, timeout_s: float = 10.0):
        if not client.wait_for_service(timeout_sec=timeout_s):
            raise AdapterError(f"service {client.srv_name} not available")
        future = client.call_async(request)
        deadline = time.monotonic() + timeout_s
        while not future.done():
            if time.monotonic() > deadline:
                raise AdapterError(f"service {client.srv_name} did not answer within {timeout_s:.0f}s")
            time.sleep(0.05)
        return future.result()

    def start(self) -> None:
        if self.process is not None:
            self.process.start()

    def wait_until_ready(self, timeout_s: float, initial_pose: Optional[Pose2D]) -> None:
        deadline = time.monotonic() + timeout_s

        def remaining():
            return max(1.0, deadline - time.monotonic())

        self._wait_for("the localization API", lambda: self._localization is not None, remaining())

        if initial_pose is not None and self._localization_state() != LocalizationInitializationState.INITIALIZED:
            request = InitializeLocalization.Request()
            stamped = PoseWithCovarianceStamped()
            stamped.header.frame_id = "map"
            stamped.pose.pose = _to_pose(initial_pose)
            stamped.pose.covariance[0] = stamped.pose.covariance[7] = 0.25
            stamped.pose.covariance[35] = 0.06853891909122467  # same as rviz 2D pose estimate
            request.pose = [stamped]

            while True:
                response = self._call(self._initialize, request, timeout_s=min(60.0, remaining()))
                if response.status.success:
                    break
                transient = ("not stopped", "align server failed")
                if not any(t in response.status.message for t in transient) or time.monotonic() + 2.0 > deadline:
                    raise AdapterError(f"localization initialization rejected: {response.status.message}")
                time.sleep(2.0)

        self._wait_for(
            "localization to initialize",
            lambda: self._localization_state() == LocalizationInitializationState.INITIALIZED,
            remaining(),
        )
        self._wait_for("the routing API", lambda: self._route is not None, remaining())

        if self.route_status() in (RouteStatus.SET, RouteStatus.ARRIVED):
            response = self._call(self._clear_route, ClearRoute.Request())
            if not response.status.success:
                raise AdapterError(f"could not clear the previous route: {response.status.message}")
            self._wait_for("the old route to clear", lambda: self.route_status() == RouteStatus.UNSET, 10.0)

    def set_goal(self, goal: Pose2D) -> None:
        request = SetRoutePoints.Request()
        request.header.frame_id = "map"
        request.header.stamp = self.node.get_clock().now().to_msg()
        request.goal = _to_pose(goal)
        # planner can take a while to come up after localization
        for _ in range(10):
            response = self._call(self._set_route, request)
            if response.status.success:
                break
            if response.status.code != SetRoutePoints.Response.ERROR_PLANNER_UNREADY:
                raise AdapterError(f"route rejected (code {response.status.code}): {response.status.message}")
            time.sleep(3.0)
        else:
            raise AdapterError("route planner still not ready after 30s")
        self._wait_for("the route to be set", lambda: self.route_status() == RouteStatus.SET, 10.0)

    def wait_for_traffic_lights(self, timeout_s: float) -> None:
        topic = "/perception/traffic_light_recognition/traffic_signals"
        received_at = None

        def on_signals(_msg):
            nonlocal received_at
            received_at = time.monotonic()

        # Subscribe only after routing. Volatile durability excludes retained
        # samples; readiness requires a new delivery rather than a discovered topic.
        # The runner destroys the node after stopping its executor. Destroying
        # the subscription here can race with a pending executor read.
        self.node.create_subscription(TrafficLightGroupArray, topic, on_signals, REALTIME_QOS)
        self._wait_for(
            f"fresh traffic-light output on {topic}",
            lambda: received_at is not None and time.monotonic() - received_at < 2.0,
            timeout_s,
        )

    def engage(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            self._wait_for(
                "autonomous mode to become available",
                lambda: self._mode is not None and self._mode.is_autonomous_mode_available,
                max(1.0, deadline - time.monotonic()),
            )
            response = self._call(self._autonomous, ChangeOperationMode.Request())
            if response.status.success:
                break
            if "not available" not in response.status.message or time.monotonic() + 2.0 > deadline:
                raise AdapterError(
                    f"autonomous mode rejected (code {response.status.code}): {response.status.message}"
                )
            time.sleep(2.0)
        self._wait_for(
            "autonomous mode",
            lambda: self._mode.mode == OperationModeState.AUTONOMOUS and not self._mode.is_in_transition,
            30.0,
        )

    def request_stop(self, timeout_s: float) -> None:
        if not self._stop_mode.service_is_ready():
            raise StopInterfaceUnavailable("operator stop interface unavailable")
        response = self._call(self._stop_mode, ChangeOperationMode.Request(), timeout_s)
        if not response.status.success:
            raise AdapterError(f"stop mode rejected: {response.status.message}")

    def route_status(self) -> RouteStatus:
        msg = self._route
        return RouteStatus.UNKNOWN if msg is None else _ROUTE_STATUS.get(msg.state, RouteStatus.UNKNOWN)

    def diagnostics(self) -> dict:
        mode = self._mode
        return {
            "operation_mode": None if mode is None else mode.mode,
            "autoware_control_enabled": None if mode is None else mode.is_autoware_control_enabled,
            "localization_state": self._localization_state(),
            # state 1 normal 2 operating 3 succeeded 4 failed, behavior 1 none 2 emergency stop 3 comfortable stop
            "mrm_events": [
                {"sim_s": round(t, 3), "state": state, "behavior": behavior}
                for t, state, behavior in self._mrm_events
            ],
        }

    def fallback_events(self) -> list:
        return [(t, _FALLBACK_STATE[state]) for t, state, _ in list(self._mrm_events) if state in _FALLBACK_STATE]

    def stop(self) -> None:
        if self.process is not None:
            self.process.stop()
