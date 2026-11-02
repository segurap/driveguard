"""End-to-end runner tests against FakeAutoware (no GPU, AWSIM or Autoware needed)."""

import json
import os
import sys
import threading
from pathlib import Path

import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor

sys.path.insert(0, str(Path(__file__).parent))
from fake_autoware import FakeAutoware  # noqa: E402

from driveguard_scenario_runner import runner  # noqa: E402
from driveguard_scenario_runner.faults import LIDAR_RAW_TOPIC  # noqa: E402

SCENARIO = """
name: fake_straight
initial_pose: {x: 0, y: 0, yaw: 0}
goal: {x: 100, y: 0, yaw: 0}
stack_ready_timeout_s: 20
drive_timeout_s: 20
stuck_timeout_s: 3
"""

# fake car does 100 m at 50 m/s in ~2s sim time, so the fault fits in the drive. it stops ~0.3 s after lidar stops
# coming in and drives on when it's back
LIDAR_DROPOUT = SCENARIO + """
stopped_hold_s: 0.3
faults:
  - {type: lidar_dropout, start_after_s: 0.5, duration_s: 1.0, max_time_to_stop_s: 1.0}
"""


@pytest.fixture
def fake_stack(request):
    os.environ["ROS_DOMAIN_ID"] = str(100 + os.getpid() % 100)
    context = rclpy.Context()
    rclpy.init(context=context)
    node = FakeAutoware(context=context, **getattr(request, "param", {}))
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    yield node
    executor.shutdown()
    thread.join(timeout=5)
    node.destroy_node()
    rclpy.shutdown(context=context)


def run(tmp_path, scenario_text=SCENARIO):
    scenario = tmp_path / "fake_straight.yaml"
    scenario.write_text(scenario_text)
    code = runner.main([str(scenario), "--attach", "--results-dir", str(tmp_path / "results"), "--awsim-timeout", "10"])
    (run_dir,) = (tmp_path / "results").iterdir()
    return code, json.loads((run_dir / "result.json").read_text()), run_dir


def test_drive_to_goal_passes(fake_stack, tmp_path):
    code, result, run_dir = run(tmp_path)
    assert code == 0, result
    assert result["verdict"] == "pass"
    assert fake_stack.calls == ["initialize", "set_route", "autonomous"]
    assert result["metrics"]["distance_traveled_m"] == pytest.approx(100, abs=1.0)
    assert result["metrics"]["final_distance_to_goal_m"] < 1.0


@pytest.mark.parametrize("fake_stack", [{"reject_route": True}], indirect=True)
def test_rejected_route_is_a_setup_error(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 2
    assert result["verdict"] == "error"
    assert "fake planner failure" in result["reason"]


@pytest.mark.parametrize("fake_stack", [{"never_move": True}], indirect=True)
def test_vehicle_that_never_moves_is_stuck(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 1
    assert result["verdict"] == "fail_stuck"


def test_lidar_dropout_drops_scans_inside_the_window(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 0, result
    fault = result["fault"]
    start, end = fault["window_sim_s"]
    assert end - start == pytest.approx(1.0)
    assert 8 <= fault["dropped"] <= 11  # 10hz for 1s
    assert fault["forwarded"] > 0
    # the fake stack got lidar before and after the window but nothing inside it
    received = fake_stack.lidar_received
    assert [t for t in received if t < start]
    assert [t for t in received if t >= end]
    assert not [t for t in received if start <= t < end]
    first_dropped, last_dropped = fault["dropped_sim_s"]
    assert start <= first_dropped < start + 0.1
    assert end - 0.1 <= last_dropped < end


def test_lidar_dropout_where_the_stack_stops_passes(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 0, result
    assert result["verdict"] == "pass"
    score = result["fault_score"]
    assert score["fault_start_sim_s"] == result["fault"]["dropped_sim_s"][0]
    assert 0.2 <= score["time_to_stop_s"] <= 0.6
    assert 5 <= score["distance_after_fault_m"] <= 35  # 50 m/s for 0.1-0.7 s
    assert score["drive_result"] == "pass"


@pytest.mark.parametrize("fake_stack", [{"stop_without_lidar": False}], indirect=True)
def test_lidar_dropout_where_the_stack_keeps_driving_fails(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 1
    assert result["verdict"] == "fail_no_stop"
    assert result["reason"] == "never stopped after the fault"
    assert result["fault_score"]["time_to_stop_s"] is None
    assert result["fault_score"]["drive_result"] == "pass"  # it still reached the goal


@pytest.mark.parametrize("fake_stack", [{"lidar_from": LIDAR_RAW_TOPIC}], indirect=True)
def test_lidar_fault_with_stack_bypassing_the_relay_is_an_error(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 2
    assert result["verdict"] == "error"
    assert "is the 0002 patch applied" in result["reason"]


def test_fault_that_never_starts_is_an_error(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT.replace("start_after_s: 0.5", "start_after_s: 60"))
    assert code == 2
    assert result["verdict"] == "error"
    assert "before the fault started" in result["reason"]
    assert result["fault"]["dropped"] == 0


@pytest.mark.parametrize("fake_stack", [{"traffic_light_delay_s": 1.0}], indirect=True)
def test_required_traffic_lights_arrive_before_engage(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, SCENARIO + "require_traffic_lights: true\n")
    assert code == 0, result
    assert fake_stack.calls == ["initialize", "set_route", "traffic_signals", "autonomous"]


@pytest.mark.parametrize("fake_stack", [{}, {"publish_traffic_before_route": True}], indirect=True)
def test_missing_or_retained_traffic_lights_never_engage(fake_stack, tmp_path):
    scenario_text = SCENARIO.replace("stack_ready_timeout_s: 20", "stack_ready_timeout_s: 2")
    code, result, _ = run(tmp_path, scenario_text + "require_traffic_lights: true\n")
    assert code == 2, result
    assert result["verdict"] == "error"
    assert "traffic-light output" in result["reason"]
    assert "autonomous" not in fake_stack.calls
    assert result["metrics"] == {}
