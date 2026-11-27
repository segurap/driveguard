import math
import time

from autoware_adapi_v1_msgs.msg import (
    LocalizationInitializationState,
    MrmState,
    OperationModeState,
    RouteState,
)
from autoware_adapi_v1_msgs.srv import ChangeOperationMode, ClearRoute, InitializeLocalization, SetRoutePoints
from autoware_vehicle_msgs.msg import VelocityReport
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import PointCloud2
from autoware_perception_msgs.msg import TrafficLightGroupArray

from driveguard_scenario_runner.autoware_adapter import API_QOS
from driveguard_scenario_runner.awsim import GNSS_POSE_TOPIC, READY_TOPIC, VELOCITY_TOPIC
from driveguard_scenario_runner.faults import (
    CLOCK_QOS, LIDAR_INJECTED_TOPIC, LIDAR_RAW_TOPIC, GNSS_RAW_TOPIC, GNSS_INJECTED_TOPIC,
)

# speed changes at this rate rather than jumping, so the runner's 10 Hz speed samples integrate to the distance driven
ACCEL_MPS2 = 100.0


class FakeAutoware(Node):
    def __init__(
        self,
        context=None,
        speed_mps: float = 50.0,
        reject_route: bool = False,
        never_move: bool = False,
        lidar_from: str = LIDAR_INJECTED_TOPIC,
        stop_without_lidar: bool = True,
        stop_without_gnss: bool = False,
        gnss_stale_s: float = 0.35,
        traffic_light_delay_s=0.0,
        publish_traffic_before_route: bool = False,
        operator_stop: str = "stopped",
        publish_sim_state: bool = True,
    ):
        super().__init__("fake_autoware", context=context)
        self.speed = 0.0 if never_move else speed_mps
        self.operator_stop = operator_stop
        self.reject_route = reject_route
        self.stop_without_lidar = stop_without_lidar
        self.stop_without_gnss = stop_without_gnss
        self.gnss_stale_s = gnss_stale_s
        self.publish_sim_state = publish_sim_state  # false: awsim never sends speed or position
        self.x, self.y = 0.0, 0.0
        self.current_speed = 0.0
        self.goal = None
        self.sim_time = 100.0
        self.calls = []
        self.lidar_received = []  # stamps of the scans that got to the "stack" through lidar_from
        self.step_count = 0
        self.traffic_light_delay_s = traffic_light_delay_s
        self.publish_traffic_before_route = publish_traffic_before_route
        self.route_set_at = None
        self.mrm_state = MrmState.NORMAL
        self.traffic_after_route_published = False
        self.traffic_pub = self.create_publisher(
            TrafficLightGroupArray, "/perception/traffic_light_recognition/traffic_signals", API_QOS
        )

        self.create_publisher(PointCloud2, READY_TOPIC, 1)
        self.loc_pub = self.create_publisher(
            LocalizationInitializationState, "/api/localization/initialization_state", API_QOS
        )
        self.route_pub = self.create_publisher(RouteState, "/api/routing/state", API_QOS)
        self.mode_pub = self.create_publisher(OperationModeState, "/api/operation_mode/state", API_QOS)
        self.mrm_pub = self.create_publisher(MrmState, "/api/fail_safe/mrm_state", API_QOS)
        self.velocity_pub = self.create_publisher(VelocityReport, VELOCITY_TOPIC, 10)
        self.gnss_pub = self.create_publisher(PoseStamped, GNSS_POSE_TOPIC, 10)
        self.gnss_fault_pub = self.create_publisher(PoseWithCovarianceStamped, GNSS_RAW_TOPIC, qos_profile_sensor_data)
        self.clock_pub = self.create_publisher(Clock, "/clock", CLOCK_QOS)
        self.gnss_received = []
        self.gnss_receipts = []
        self.speed_history = []
        self.create_subscription(PoseWithCovarianceStamped, GNSS_INJECTED_TOPIC, self.on_gnss,
                                 QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
        self.lidar_pub = self.create_publisher(PointCloud2, LIDAR_RAW_TOPIC, qos_profile_sensor_data)
        self.create_subscription(PointCloud2, lidar_from, self.on_lidar, qos_profile_sensor_data)

        self.create_service(InitializeLocalization, "/api/localization/initialize", self.on_initialize)
        self.create_service(SetRoutePoints, "/api/routing/set_route_points", self.on_set_route)
        self.create_service(ClearRoute, "/api/routing/clear_route", self.on_clear_route)
        self.create_service(ChangeOperationMode, "/api/operation_mode/change_to_autonomous", self.on_autonomous)
        if operator_stop != "interface_unavailable":
            self.create_service(ChangeOperationMode, "/api/operation_mode/change_to_stop", self.on_operator_stop)

        self.publish_localization(LocalizationInitializationState.UNINITIALIZED)
        self.publish_route(RouteState.UNSET)
        self.publish_mode(OperationModeState.STOP, available=False)
        self.create_timer(0.05, self.step)  # 20hz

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
        self.route_set_at = time.monotonic()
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

    def on_operator_stop(self, request, response):
        self.calls.append("operator_stop")
        if self.operator_stop == "stopped":
            self.publish_mode(OperationModeState.STOP, available=True)
        response.status.success = True
        return response

    def on_lidar(self, msg):
        self.lidar_received.append(msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9)

    def on_gnss(self, msg):
        stamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
        self.gnss_received.append(stamp)
        self.gnss_receipts.append((stamp, self.sim_time))

    def step(self):
        if self.route_set_at is None and self.publish_traffic_before_route:
            # Retain a pre-route sample to ensure the readiness subscriber ignores it.
            self.traffic_pub.publish(TrafficLightGroupArray())
        elif (self.route_set_at is not None and self.traffic_light_delay_s is not None
              and time.monotonic() - self.route_set_at >= self.traffic_light_delay_s):
            if not self.traffic_after_route_published:
                self.calls.append("traffic_signals")
                self.traffic_after_route_published = True
            self.traffic_pub.publish(TrafficLightGroupArray())
        dt = 0.05
        self.sim_time += dt
        speed = 0.0
        # like autoware's emergency stop: stand still while lidar has stopped coming in, drive on when it's back
        lidar_lost = False
        if self.stop_without_lidar and self.lidar_received:
            if self.sim_time - self.lidar_received[-1] > 0.3:
                lidar_lost = True
        driving = self.mode == OperationModeState.AUTONOMOUS and self.route_state == RouteState.SET and self.goal
        gnss_lost = (self.stop_without_gnss and self.gnss_received and
                     self.sim_time - self.gnss_received[-1] > self.gnss_stale_s)
        if driving and not lidar_lost and not gnss_lost:
            dx, dy = self.goal[0] - self.x, self.goal[1] - self.y
            remaining = math.hypot(dx, dy)
            target = min(self.speed, math.sqrt(2 * ACCEL_MPS2 * remaining))  # brake to stop at the goal
            if target > self.current_speed:
                self.current_speed = min(target, self.current_speed + ACCEL_MPS2 * dt)
            else:
                self.current_speed = max(target, self.current_speed - ACCEL_MPS2 * dt)
            travel = min(remaining, self.current_speed * dt)
            if remaining > 0:
                self.x += dx / remaining * travel
                self.y += dy / remaining * travel
            speed = travel / dt
            if math.hypot(self.goal[0] - self.x, self.goal[1] - self.y) < 0.5:
                self.publish_route(RouteState.ARRIVED)
        else:
            self.current_speed = 0.0  # stops at once, like an emergency stop
        self.speed_history.append((self.sim_time, speed))
        velocity = VelocityReport()
        velocity.header.stamp.sec = int(self.sim_time)
        velocity.header.stamp.nanosec = int((self.sim_time % 1) * 1e9)
        velocity.longitudinal_velocity = speed
        if self.publish_sim_state:
            self.velocity_pub.publish(velocity)
        self.clock_pub.publish(Clock(clock=velocity.header.stamp))

        # mrm the way autoware reports it: operating when lidar goes, succeeded once stopped (the next step, this car
        # stops at once), normal again when lidar is back. sent every step, the adapter only keeps changes
        if lidar_lost:
            self.mrm_state = MrmState.MRM_OPERATING if self.mrm_state == MrmState.NORMAL else MrmState.MRM_SUCCEEDED
        else:
            self.mrm_state = MrmState.NORMAL
        behavior = MrmState.NONE if self.mrm_state == MrmState.NORMAL else MrmState.EMERGENCY_STOP
        self.mrm_pub.publish(MrmState(stamp=velocity.header.stamp, state=self.mrm_state, behavior=behavior))

        self.step_count += 1
        if self.publish_sim_state and self.step_count % 20 == 1:  # gnss at 1hz like awsim, starting on the first step
            gnss = PoseStamped()
            gnss.header.stamp = velocity.header.stamp
            gnss.header.frame_id = "map"
            gnss.pose.position.x, gnss.pose.position.y = self.x, self.y
            self.gnss_pub.publish(gnss)
        if self.step_count % 2 == 0:  # fault-target GNSS at 10 Hz for deterministic recovery tests
            injected_gnss = PoseWithCovarianceStamped()
            injected_gnss.header.stamp = velocity.header.stamp
            injected_gnss.header.frame_id = "map"
            injected_gnss.pose.pose.position.x = self.x
            injected_gnss.pose.pose.position.y = self.y
            self.gnss_fault_pub.publish(injected_gnss)
        if self.step_count % 2 == 0:  # lidar at 10hz like awsim
            cloud = PointCloud2()
            cloud.header.stamp = velocity.header.stamp
            cloud.header.frame_id = "velodyne_top"
            self.lidar_pub.publish(cloud)
