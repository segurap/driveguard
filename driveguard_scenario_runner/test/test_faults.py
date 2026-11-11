from rclpy.serialization import serialize_message
from sensor_msgs.msg import PointCloud2

from driveguard_scenario_runner.faults import cdr_stamp_s


def test_stamp_read_from_serialized_cloud():
    cloud = PointCloud2()
    cloud.header.stamp.sec, cloud.header.stamp.nanosec = 1234, 500_000_000
    cloud.header.frame_id = "velodyne_top"
    cloud.data = bytes(1000)
    assert cdr_stamp_s(serialize_message(cloud)) == 1234.5
