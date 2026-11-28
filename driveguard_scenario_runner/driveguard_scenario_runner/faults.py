"""LiDAR dropout: relays awsim's lidar to autoware and drops the scans during the fault."""

import struct
import threading

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2

CLOCK_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
# The pinned Autoware GNSS pose initializer requests reliable delivery.
GNSS_OUTPUT_QOS = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)

LIDAR_RAW_TOPIC = "/sensing/lidar/top/pointcloud_raw_ex"  # what awsim publishes
LIDAR_INJECTED_NAME = "pointcloud_raw_ex_driveguard"  # what autoware reads with the 0002 patch
LIDAR_INJECTED_TOPIC = "/sensing/lidar/top/" + LIDAR_INJECTED_NAME


class FaultError(RuntimeError):
    pass


def cdr_stamp_s(data):
    # skip the 4 byte CDR header, then header.stamp is sec (int32) + nanosec (uint32)
    sec, nanosec = struct.unpack_from("<iI", data, 4)
    return sec + nanosec * 1e-9


class LidarDropout:
    def __init__(self, node, fault):
        self.node = node
        self.fault = fault
        self.start_s = None  # sim time, set by arm()
        self.end_s = None
        self.dropped = 0
        self.forwarded = 0
        self.first_dropped_s = None  # sim stamps of the first and last dropped scan, when the fault really happened
        self.last_dropped_s = None
        self.restored_s = None  # sim stamp of the first scan forwarded again after the window
        self.ended = False
        self.lock = threading.Lock()

        self.pub = node.create_publisher(PointCloud2, LIDAR_INJECTED_TOPIC, qos_profile_sensor_data)
        # raw=True gives us the serialized bytes, deserializing every cloud in python is too slow
        node.create_subscription(
            PointCloud2,
            LIDAR_RAW_TOPIC,
            self.on_scan,
            qos_profile_sensor_data,
            callback_group=MutuallyExclusiveCallbackGroup(),
            raw=True,
        )

    def arm(self, engage_sim_s):
        with self.lock:
            self.start_s = engage_sim_s + self.fault.start_after_s
            self.end_s = self.start_s + self.fault.duration_s

    def deactivate(self):
        with self.lock:
            self.ended = True

    def on_scan(self, data):
        stamp = cdr_stamp_s(data)
        with self.lock:
            if not self.ended and self.start_s is not None and self.start_s <= stamp < self.end_s:
                self.dropped += 1
                if self.first_dropped_s is None:
                    self.first_dropped_s = stamp
                self.last_dropped_s = stamp
                return
            if self.end_s is not None and stamp >= self.end_s:
                self.ended = True
            if self.ended and self.start_s is not None and self.restored_s is None:
                self.restored_s = stamp
            self.forwarded += 1
        self.pub.publish(data)

    def progress(self):
        # on_scan runs on the executor thread, the runner reads these from its own thread
        with self.lock:
            return self.dropped, self.ended

    def check_wiring(self):
        # anything still reading awsim's topic directly would keep getting lidar during the fault
        me = self.node.get_name()
        readers = [i.node_name for i in self.node.get_subscriptions_info_by_topic(LIDAR_RAW_TOPIC)]
        others = [name for name in readers if name != me]
        if others:
            raise FaultError(f"{', '.join(others)} still reads {LIDAR_RAW_TOPIC}, is the 0002 patch applied?")

    def report(self):
        with self.lock:
            window = None
            if self.start_s is not None:
                window = [self.start_s, self.end_s]
            dropped_window = None
            injection_error_s = None
            if self.first_dropped_s is not None:
                dropped_window = [self.first_dropped_s, self.last_dropped_s]
                # always under one scan period (0.1 s at 10hz) unless scans go missing, its alignment not relay delay
                injection_error_s = round(self.first_dropped_s - self.start_s, 3)
            return {
                "type": self.fault.type,
                "start_after_s": self.fault.start_after_s,
                "duration_s": self.fault.duration_s,
                "max_time_to_stop_s": self.fault.max_time_to_stop_s,
                "window_sim_s": window,
                "dropped_sim_s": dropped_window,
                "injection_error_s": injection_error_s,
                "restored_sim_s": self.restored_s,
                "dropped": self.dropped,
                "forwarded": self.forwarded,
            }


# These names are a contract with the stack's launch/remapping configuration.
GNSS_RAW_TOPIC = "/sensing/gnss/pose_with_covariance"
GNSS_INJECTED_TOPIC = "/sensing/gnss/pose_with_covariance_driveguard"


class ScheduledRelay:
    """Relay a supported sensor topic through a clock-driven fault policy.

    GNSS uses PoseWithCovarianceStamped and LiDAR uses PointCloud2. The stack must
    consume the corresponding injected topic; graph checks reject missing readers,
    raw-topic bypasses and incompatible QoS. This is not a generic ROS topic proxy.
    """

    def __init__(self, node, fault):
        import time
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from rosgraph_msgs.msg import Clock
        from .fault_policy import FaultPolicy

        self.node, self.fault = node, fault
        self.target = "gnss" if fault.type == "gnss_loss" else fault.target
        self.raw_topic, self.output_topic, message_type = (
            (GNSS_RAW_TOPIC, GNSS_INJECTED_TOPIC, PoseWithCovarianceStamped)
            if self.target == "gnss" else (LIDAR_RAW_TOPIC, LIDAR_INJECTED_TOPIC, PointCloud2)
        )
        self.expected_type = (
            "geometry_msgs/msg/PoseWithCovarianceStamped" if self.target == "gnss" else "sensor_msgs/msg/PointCloud2"
        )
        self.policy = FaultPolicy(fault.type, fault.start_after_s, fault.duration_s,
                                  fault.delay_s or 0.0, fault.max_pending)
        self.lock = threading.RLock()
        self.clock_s = None
        self.error = None
        self.closed = False
        self.time = time
        # Input and output are separate DDS connections: a best-effort input
        # can feed a reliable output requested by the GNSS consumer.
        output_qos = GNSS_OUTPUT_QOS if self.target == "gnss" else qos_profile_sensor_data
        self.pub = node.create_publisher(message_type, self.output_topic, output_qos)
        self.sub = node.create_subscription(message_type, self.raw_topic, self._on_message,
                                            qos_profile_sensor_data, raw=True)
        self.clock_sub = node.create_subscription(Clock, "/clock", self._on_clock, CLOCK_QOS)

    def _call(self, callback):
        with self.lock:
            if self.closed or self.error:
                return
            try:
                # Serialize publishes with policy transitions to preserve delivery order.
                for message in callback():
                    self.pub.publish(message)
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"

    def _on_clock(self, msg):
        def update():
            self.clock_s = msg.clock.sec + msg.clock.nanosec * 1e-9
            if self.policy.closed:
                return []
            return self.policy.tick(self.clock_s, self.time.monotonic())
        self._call(update)

    def _on_message(self, data):
        def process():
            if self.clock_s is None or self.policy.closed:
                # Before /clock arrives, forward for stack startup; do not arm yet.
                return [data]
            return self.policy.process(data, self.clock_s, self.time.monotonic())
        self._call(process)

    def arm(self, _engage_sim_s):
        with self.lock:
            self._raise_error()
            if self.clock_s is None:
                raise FaultError("cannot arm fault without a live /clock")
            self.policy.arm(self.clock_s)

    def _raise_error(self):
        if self.error:
            raise FaultError(f"fault relay failed: {self.error}")

    def progress(self):
        with self.lock:
            self._raise_error()
            report = self.policy.report()
            return report["dropped"] + report["delayed"], report["removal"] is not None

    def check_wiring(self):
        with self.lock:
            self._raise_error()
            if self.clock_s is None:
                raise FaultError("fault relay has not received /clock")
        me = (self.node.get_namespace(), self.node.get_name())
        raw = self.node.get_subscriptions_info_by_topic(self.raw_topic)
        others = [i.node_name for i in raw if (i.node_namespace, i.node_name) != me]
        if others:
            raise FaultError(f"{', '.join(others)} still reads {self.raw_topic}; stack bypasses relay")
        raw_writers = self.node.get_publishers_info_by_topic(self.raw_topic)
        if not raw_writers:
            raise FaultError(f"no publisher on {self.raw_topic}")
        readers = [i for i in self.node.get_subscriptions_info_by_topic(self.output_topic)
                   if (i.node_namespace, i.node_name) != me]
        if not readers:
            raise FaultError(f"no stack subscriber on {self.output_topic}; configure stack remapping")
        output_writers = self.node.get_publishers_info_by_topic(self.output_topic)
        writers = [i for i in output_writers if (i.node_namespace, i.node_name) != me]
        if writers:
            raise FaultError(f"unexpected publisher on {self.output_topic}")
        relay_readers = [i for i in raw if (i.node_namespace, i.node_name) == me]
        relay_writers = [i for i in output_writers if (i.node_namespace, i.node_name) == me]
        if not relay_readers or not relay_writers:
            raise FaultError("fault relay endpoints are not visible in the ROS graph")
        from rclpy.qos import qos_check_compatible, QoSCompatibility
        for endpoint in raw_writers + readers:
            if endpoint.topic_type != self.expected_type:
                raise FaultError(f"unexpected message type on fault target: {endpoint.topic_type}")
        for endpoint in raw_writers:
            compatibility, reason = qos_check_compatible(endpoint.qos_profile, relay_readers[0].qos_profile)
            if compatibility == QoSCompatibility.ERROR:
                raise FaultError(f"incompatible input QoS on {self.raw_topic}: {reason}")
        for endpoint in readers:
            compatibility, reason = qos_check_compatible(relay_writers[0].qos_profile, endpoint.qos_profile)
            if compatibility == QoSCompatibility.ERROR:
                raise FaultError(f"incompatible output QoS on {self.output_topic}: {reason}")

    def deactivate(self):
        with self.lock:
            self.policy.close(self.clock_s, self.time.monotonic())

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.policy.close(self.clock_s, self.time.monotonic())
        self.node.destroy_subscription(self.sub)
        self.node.destroy_subscription(self.clock_sub)
        self.node.destroy_publisher(self.pub)

    def report(self):
        with self.lock:
            report = self.policy.report()
            report.update({"target": self.target, "input_topic": self.raw_topic,
                           "output_topic": self.output_topic, "start_after_s": self.fault.start_after_s,
                           "duration_s": self.fault.duration_s, "delay_s": self.fault.delay_s,
                           "max_time_to_stop_s": self.fault.max_time_to_stop_s, "error": self.error})
            return report
