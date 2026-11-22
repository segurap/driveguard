"""Exercise relay lifecycle without requiring a ROS installation."""
import importlib
import sys
import types

import pytest

from driveguard_scenario_runner.scenario import Fault


@pytest.fixture
def faults(monkeypatch):
    names = ["rclpy", "rclpy.callback_groups", "rclpy.qos", "sensor_msgs", "sensor_msgs.msg",
             "geometry_msgs", "geometry_msgs.msg", "rosgraph_msgs", "rosgraph_msgs.msg"]
    for name in names:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["rclpy.callback_groups"].MutuallyExclusiveCallbackGroup = type("Group", (), {})
    sys.modules["rclpy.qos"].qos_profile_sensor_data = object()
    sys.modules["rclpy.qos"].QoSProfile = lambda **kwargs: types.SimpleNamespace(**kwargs)
    sys.modules["rclpy.qos"].ReliabilityPolicy = types.SimpleNamespace(BEST_EFFORT=1, RELIABLE=2)
    sys.modules["rclpy.qos"].QoSCompatibility = types.SimpleNamespace(ERROR="error")
    sys.modules["rclpy.qos"].qos_check_compatible = lambda *_: ("ok", "")
    for module, name in (("sensor_msgs.msg", "PointCloud2"), ("geometry_msgs.msg", "PoseWithCovarianceStamped"),
                         ("rosgraph_msgs.msg", "Clock")):
        setattr(sys.modules[module], name, type(name, (), {}))
    monkeypatch.delitem(sys.modules, "driveguard_scenario_runner.faults", raising=False)
    return importlib.import_module("driveguard_scenario_runner.faults")


class Endpoint:
    def __init__(self, name):
        self.node_namespace, self.node_name = "/", name
        self.topic_type = "geometry_msgs/msg/PoseWithCovarianceStamped"
        self.qos_profile = object()


class Node:
    def __init__(self):
        self.messages = []
        self.readers = {}
        self.writers = {}
        self.destroyed = []

    def get_name(self): return "runner"
    def get_namespace(self): return "/"

    def create_publisher(self, message_type, topic, qos):
        self.publisher_qos = qos
        return types.SimpleNamespace(publish=self.messages.append)

    def create_subscription(self, *args, **kwargs): return object()
    def destroy_subscription(self, sub): self.destroyed.append(sub)
    def destroy_publisher(self, pub): self.destroyed.append(pub)
    def get_subscriptions_info_by_topic(self, topic): return self.readers.get(topic, [])
    def get_publishers_info_by_topic(self, topic): return self.writers.get(topic, [])


def clock(t):
    return types.SimpleNamespace(clock=types.SimpleNamespace(sec=int(t), nanosec=int((t % 1) * 1e9)))


def make_relay(faults, fault):
    node = Node()
    relay = faults.ScheduledRelay(node, fault)
    node.readers[relay.raw_topic] = [Endpoint("runner")]
    node.readers[relay.output_topic] = [Endpoint("stack")]
    node.writers[relay.raw_topic] = [Endpoint("simulator")]
    node.readers[relay.output_topic][0].topic_type = relay.expected_type
    node.writers[relay.raw_topic][0].topic_type = relay.expected_type
    node.writers[relay.output_topic] = [Endpoint("runner")]
    relay._on_clock(clock(10))
    relay.check_wiring()
    relay.arm(10)
    return node, relay


def test_gnss_loss_and_cleanup(faults):
    node, relay = make_relay(faults, Fault("gnss_loss", 1, 2))
    relay._on_message(b"before")
    relay._on_clock(clock(11))
    relay._on_message(b"lost")
    relay._on_clock(clock(13))
    relay._on_message(b"after")
    relay.close()
    relay.close()
    assert node.messages == [b"before", b"after"]
    assert relay.report()["first_effect"]["sim_s"] == 11
    assert relay.report()["removal"]["sim_s"] == 13
    assert len(node.destroyed) == 3


def test_delay_release_and_early_cleanup(faults):
    node, relay = make_relay(faults, Fault("message_delay", 0, 2, target="gnss", delay_s=2))
    relay._on_message(b"delayed")
    relay._on_clock(clock(11))
    assert not node.messages
    relay._on_clock(clock(12))
    assert node.messages == [b"delayed"]
    assert relay.report()["released_delayed"] == 1
    relay.close()
    node, relay = make_relay(faults, Fault("message_delay", 0, 2, target="lidar", delay_s=5))
    relay._on_message(b"discard")
    relay.close()
    assert relay.report()["discarded"] == 1
    assert relay.report()["removal_reason"] == "cleanup"


def test_wiring_and_async_errors_fail_closed(faults):
    node, relay = make_relay(faults, Fault("gnss_loss", 0, 2))
    node.readers[relay.raw_topic].append(Endpoint("bypass"))
    with pytest.raises(faults.FaultError, match="bypass"):
        relay.check_wiring()
    relay._on_clock(clock(9))
    with pytest.raises(faults.FaultError, match="backwards"):
        relay.progress()
    relay.close()


def test_incompatible_qos_fails_closed(faults, monkeypatch):
    node, relay = make_relay(faults, Fault("gnss_loss", 0, 2))
    monkeypatch.setattr(sys.modules["rclpy.qos"], "qos_check_compatible", lambda *_: ("error", "incompatible"))
    with pytest.raises(faults.FaultError, match="incompatible input QoS"):
        relay.check_wiring()
    relay.close()


def test_wiring_checks_discovered_relay_qos_and_reports_output_error(faults, monkeypatch):
    node, relay = make_relay(faults, Fault("gnss_loss", 0, 2))
    calls = []

    def check(offered, requested):
        calls.append((offered, requested))
        return ("error", "reliability mismatch") if len(calls) == 2 else ("ok", "")
    monkeypatch.setattr(sys.modules["rclpy.qos"], "qos_check_compatible", check)
    with pytest.raises(faults.FaultError, match="output QoS.*reliability mismatch"):
        relay.check_wiring()
    assert calls[0] == (node.writers[relay.raw_topic][0].qos_profile,
                        node.readers[relay.raw_topic][0].qos_profile)
    assert calls[1] == (node.writers[relay.output_topic][0].qos_profile,
                        node.readers[relay.output_topic][0].qos_profile)
    relay.close()


def test_gnss_output_is_reliable_while_lidar_retains_sensor_qos(faults):
    gnss_node, gnss = make_relay(faults, Fault("gnss_loss", 0, 2))
    assert gnss_node.publisher_qos.reliability == sys.modules["rclpy.qos"].ReliabilityPolicy.RELIABLE
    gnss.close()
    lidar_node, lidar = make_relay(faults, Fault("message_delay", 0, 2, target="lidar", delay_s=1))
    assert lidar_node.publisher_qos is sys.modules["rclpy.qos"].qos_profile_sensor_data
    lidar.close()


def test_lidar_report_preserves_exact_window_and_drop_boundaries(faults):
    import struct

    def scan(sec, nanosec):
        return struct.pack("<4xiI", sec, nanosec)

    node = Node()
    relay = faults.LidarDropout(node, Fault("lidar_dropout", 0, 1, 1))
    relay.arm(100.0004)
    before, at_start = scan(100, 300_000), scan(100, 400_000)
    just_before_end, at_end = scan(101, 399_000), scan(101, 400_000)
    for message in (before, at_start, just_before_end, at_end):
        relay.on_scan(message)
    report = relay.report()
    assert report["window_sim_s"] == [100.0004, 101.0004]
    assert report["dropped_sim_s"] == [100.0004, 101.000399]
    assert report["dropped"] == 2
    assert node.messages == [before, at_end]
