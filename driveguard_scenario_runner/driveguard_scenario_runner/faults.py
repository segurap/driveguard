"""LiDAR dropout: relays awsim's lidar to autoware and drops the scans during the fault."""

import struct
import threading

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2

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

    def on_scan(self, data):
        stamp = cdr_stamp_s(data)
        with self.lock:
            if self.start_s is not None and self.start_s <= stamp < self.end_s:
                self.dropped += 1
                if self.first_dropped_s is None:
                    self.first_dropped_s = stamp
                self.last_dropped_s = stamp
                return
            if self.end_s is not None and stamp >= self.end_s:
                self.ended = True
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
                window = [round(self.start_s, 3), round(self.end_s, 3)]
            dropped_window = None
            if self.first_dropped_s is not None:
                dropped_window = [round(self.first_dropped_s, 3), round(self.last_dropped_s, 3)]
            return {
                "type": self.fault.type,
                "start_after_s": self.fault.start_after_s,
                "duration_s": self.fault.duration_s,
                "max_time_to_stop_s": self.fault.max_time_to_stop_s,
                "window_sim_s": window,
                "dropped_sim_s": dropped_window,
                "dropped": self.dropped,
                "forwarded": self.forwarded,
            }
