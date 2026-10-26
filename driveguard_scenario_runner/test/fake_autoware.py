import math

from autoware_adapi_v1_msgs.msg import (
    LocalizationInitializationState,
    OperationModeState,
    RouteState,
    VehicleKinematics,
)
from autoware_adapi_v1_msgs.srv import ChangeOperationMode, ClearRoute, InitializeLocalization, SetRoutePoints
from rclpy.node import Node
from sensor_msgs.msg import PointCloud2

from driveguard_scenario_runner.autoware_adapter import API_QOS, REALTIME_QOS
from driveguard_scenario_runner.awsim import READY_TOPIC


class FakeAutoware(Node):
    def __init__(self, context=None, speed_mps: float = 50.0, reject_route: bool = False, never_move: bool = False):
        super().__init__("fake_autoware", context=context)
        self.speed = 0.0 if never_move else speed_mps
        self.reject_route = reject_route
        self.x, self.y = 0.0, 0.0
        self.goal = None
        self.sim_time = 100.0
        self.calls = []

        self.create_publisher(PointCloud2, READY_TOPIC, 1)
        self.loc_pub = self.create_publisher(
            LocalizationInitializationState, "/api/localization/initialization_state", API_QOS
        )
        self.route_pub = self.create_publisher(RouteState, "/api/routing/state", API_QOS)
        self.mode_pub = self.create_publisher(OperationModeState, "/api/operation_mode/state", API_QOS)
        self.kin_pub = self.create_publisher(VehicleKinematics, "/api/vehicle/kinematics", REALTIME_QOS)

        self.create_service(InitializeLocalization, "/api/localization/initialize", self.on_initialize)
        self.create_service(SetRoutePoints, "/api/routing/set_route_points", self.on_set_route)
        self.create_service(ClearRoute, "/api/routing/clear_route", self.on_clear_route)
        self.create_service(ChangeOperationMode, "/api/operation_mode/change_to_autonomous", self.on_autonomous)

        self.publish_localization(LocalizationInitializationState.UNINITIALIZED)
        self.publish_route(RouteState.UNSET)
        self.publish_mode(OperationModeState.STOP, available=False)
        self.create_timer(0.05, self.step)  # 20hz, close to what autoware publishes kinematics at

    def publish_localization(self, state):
        self.loc_pub.publish(LocalizationInitializationState(state=state))

    def publish_route(self, state):
        self.route_state = state
        self.route_pub.publish(RouteState(state=state))

    def publish_mode(self, mode, available):
        self.mode = mode
        self.mode_pub.publish(
            OperationModeState(mode=mode, is_autonomous_mode_available=available, is_autoware_control_enabled=True)
        )

    def on_initialize(self, request, response):
        self.calls.append("initialize")
        pose = request.pose[0].pose.pose.position
        self.x, self.y = pose.x, pose.y
        self.publish_localization(LocalizationInitializationState.INITIALIZED)
        response.status.success = True
        return response

    def on_set_route(self, request, response):
        self.calls.append("set_route")
        if self.reject_route:
            response.status.success = False
            response.status.code = SetRoutePoints.Response.ERROR_PLANNER_FAILED
            response.status.message = "fake planner failure"
            return response
        self.goal = (request.goal.position.x, request.goal.position.y)
        self.publish_route(RouteState.SET)
        self.publish_mode(OperationModeState.STOP, available=True)
        response.status.success = True
        return response

    def on_clear_route(self, request, response):
        self.calls.append("clear_route")
        self.publish_route(RouteState.UNSET)
        response.status.success = True
        return response

    def on_autonomous(self, request, response):
        self.calls.append("autonomous")
        self.publish_mode(OperationModeState.AUTONOMOUS, available=True)
        response.status.success = True
        return response

    def step(self):
        dt = 0.05
        self.sim_time += dt
        speed = 0.0
        if self.mode == OperationModeState.AUTONOMOUS and self.route_state == RouteState.SET and self.goal:
            dx, dy = self.goal[0] - self.x, self.goal[1] - self.y
            remaining = math.hypot(dx, dy)
            travel = min(remaining, self.speed * dt)
            if remaining > 0:
                self.x += dx / remaining * travel
                self.y += dy / remaining * travel
            speed = travel / dt
            if math.hypot(self.goal[0] - self.x, self.goal[1] - self.y) < 0.5:
                self.publish_route(RouteState.ARRIVED)
        msg = VehicleKinematics()
        msg.pose.header.stamp.sec = int(self.sim_time)
        msg.pose.header.stamp.nanosec = int((self.sim_time % 1) * 1e9)
        msg.pose.pose.pose.position.x, msg.pose.pose.pose.position.y = self.x, self.y
        msg.twist.twist.twist.linear.x = speed
        self.kin_pub.publish(msg)
