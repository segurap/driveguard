"""End-to-end runner tests against FakeAutoware (no GPU, AWSIM or Autoware needed)."""

import json
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor

sys.path.insert(0, str(Path(__file__).parent))
from fake_autoware import FakeAutoware  # noqa: E402

from driveguard_scenario_runner import runner  # noqa: E402
from driveguard_scenario_runner import abort  # noqa: E402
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
    # sigterm goes through rclpy's own handler too and that shuts this context down, plain shutdown() then raises
    # 'rcl_shutdown already called'
    rclpy.try_shutdown(context=context)


@pytest.fixture
def local_time_not_utc():
    # the container clock is UTC, so without this a run ID in local time would look right
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "EST+5"  # posix form, 5 h behind UTC with no DST, works without tzdata
    time.tzset()
    yield
    if old_tz is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = old_tz
    time.tzset()


def run(tmp_path, scenario_text=SCENARIO, extra_args=()):
    scenario = tmp_path / "fake_straight.yaml"
    scenario.write_text(scenario_text)
    code = runner.main([str(scenario), "--attach", "--results-dir", str(tmp_path / "results"),
                        "--awsim-timeout", "10", *extra_args])
    (run_dir,) = (tmp_path / "results").iterdir()
    return code, json.loads((run_dir / "result.json").read_text()), run_dir


@pytest.mark.parametrize("fake_stack", [
    {"operator_stop": "stopped", "speed_mps": 5},
    {"operator_stop": "timed_out", "speed_mps": 5},
    {"operator_stop": "interface_unavailable", "speed_mps": 5},
], indirect=True)
def test_operator_abort_records_stop_outcome(fake_stack, tmp_path, monkeypatch):
    original_update = runner.DriveMonitor.update

    def interrupt_while_moving(self, wall_s, route_status, ego):
        if ego and ego.speed_mps > 0.1 and "autonomous" in fake_stack.calls:
            runner.signal.raise_signal(runner.signal.SIGINT)
        return original_update(self, wall_s, route_status, ego)

    monkeypatch.setattr(runner.DriveMonitor, "update", interrupt_while_moving)
    code, result, _ = run(tmp_path, SCENARIO + "stopped_hold_s: 0.2\n",
                          ("--abort-stop-timeout", "2"))

    assert code == 2
    assert result["verdict"] == "aborted"
    assert result["abort"]["requested_at"]
    assert result["abort"]["outcome"] == fake_stack.operator_stop
    assert ("operator_stop" in fake_stack.calls) == (fake_stack.operator_stop != "interface_unavailable")


def test_abort_command_reports_no_active_run(monkeypatch, capsys):
    monkeypatch.setenv("ROS_DOMAIN_ID", str(100 + os.getpid() % 100))

    assert abort.main(["no-active-run-test"]) == 2
    assert "No active run to abort in this ROS domain" in capsys.readouterr().err


def test_operator_abort_before_engagement_reports_no_active_drive(fake_stack, tmp_path, monkeypatch, capsys):
    def interrupt_before_engagement(adapter, goal):
        runner.signal.raise_signal(runner.signal.SIGINT)

    monkeypatch.setattr(runner.AutowareAdapter, "set_goal", interrupt_before_engagement)
    code, result, _ = run(tmp_path)

    assert code == 2
    assert result["verdict"] == "aborted"
    assert result["abort"]["outcome"] == "not_engaged"
    assert "No active drive to abort" in result["abort"]["reason"]
    assert "No active drive to abort" in capsys.readouterr().out
    assert "stop_requested_at" not in result["abort"]
    assert "autonomous" not in fake_stack.calls
    assert "operator_stop" not in fake_stack.calls


def test_drive_to_goal_passes(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 0, result
    assert result["verdict"] == "pass"
    assert result["outcome"] == "passed"
    assert fake_stack.calls == ["initialize", "set_route", "traffic_signals", "autonomous"]
    # Timing of the ROS callbacks and monitor polling affects the integrated distance.
    # test_monitor.py checks the exact integral with controlled samples.
    assert result["metrics"]["distance_traveled_m"] > 0
    assert result["metrics"]["final_distance_to_goal_m"] < 1.0


def test_run_id_is_a_utc_timestamp_and_scenario_name(fake_stack, tmp_path, local_time_not_utc):
    before = datetime.now(timezone.utc).replace(microsecond=0)
    _, result, run_dir = run(tmp_path)
    after = datetime.now(timezone.utc)
    assert run_dir.name == result["run_id"]
    stamp, name = result["run_id"].split("_", 1)
    assert name == "fake_straight"
    assert before <= datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) <= after


@pytest.mark.parametrize("fake_stack", [{"reject_route": True}], indirect=True)
def test_rejected_route_is_a_setup_error(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 2
    assert result["verdict"] == "error"
    assert result["outcome"] == "invalid"
    assert "fake planner failure" in result["reason"]


@pytest.mark.parametrize("fake_stack", [{"speed_mps": 1.0}], indirect=True)
def test_interrupted_run_is_aborted(fake_stack, tmp_path):
    # At 1 m/s the fake vehicle is still driving when SIGTERM arrives.
    done = threading.Event()

    def interrupt_once_engaged():
        # wait for engage, dont guess how long setup takes
        while not done.wait(0.1):
            if "autonomous" in fake_stack.calls:
                os.kill(os.getpid(), signal.SIGTERM)
                return

    interrupt = threading.Thread(target=interrupt_once_engaged, daemon=True)
    interrupt.start()
    try:
        code, result, _ = run(tmp_path)
    finally:
        done.set()
        interrupt.join(timeout=5)
    assert code == 2
    assert result["verdict"] == "aborted"
    assert result["outcome"] == "aborted"
    assert fake_stack.calls == ["initialize", "set_route", "traffic_signals", "autonomous", "operator_stop"]


@pytest.mark.parametrize("fake_stack", [{"never_move": True}], indirect=True)
def test_vehicle_that_never_moves_is_stuck(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 1
    assert result["verdict"] == "fail_stuck"
    assert result["outcome"] == "failed"


@pytest.mark.parametrize("fake_stack", [{"never_move": True}], indirect=True)
def test_drive_timeout_is_saved_in_result(fake_stack, tmp_path):
    scenario = SCENARIO.replace("drive_timeout_s: 20", "drive_timeout_s: 0.5")

    code, result, _ = run(tmp_path, scenario)

    assert code == 1, result
    assert result["verdict"] == "fail_timeout"
    assert result["reason"] == "fail_timeout"
    assert result["metrics"]["max_speed_mps"] == 0


def test_result_write_failure_reports_error_and_cleans_up(fake_stack, tmp_path, monkeypatch, capsys):
    original_write = runner.write_atomically
    original_stop = runner.Awsim.stop
    stopped = []

    def block_result_path(path, text):
        path.mkdir()
        original_write(path, text)

    def record_stop(sim):
        original_stop(sim)
        stopped.append(True)

    monkeypatch.setattr(runner, "write_atomically", block_result_path)
    monkeypatch.setattr(runner.Awsim, "stop", record_stop)
    scenario = tmp_path / "scenario.yaml"
    scenario.write_text(SCENARIO)
    results = tmp_path / "results"

    assert runner.main([str(scenario), "--attach", "--results-dir", str(results)]) == 2
    output = capsys.readouterr()
    assert "Cannot save run result" in output.err
    assert "Result:" not in output.out and "Verdict: PASS" not in output.out
    assert stopped == [True]
    (run_dir,) = results.iterdir()
    assert (run_dir / "scenario.yaml").is_file()
    assert not (run_dir / "result.json").is_file()
    assert not list(run_dir.glob("result.json?*"))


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
    assert end - 0.100001 <= last_dropped < end
    assert 0 <= fault["injection_error_s"] < 0.1  # first scan at or after the planned start, scans every 0.1 s
    assert end <= fault["restored_sim_s"] < end + 0.1  # next 10hz scan after the window


def test_operator_abort_during_active_lidar_dropout(fake_stack, tmp_path, monkeypatch):
    original_progress = runner.LidarDropout.progress

    def interrupt_after_drop(relay):
        dropped, ended = original_progress(relay)
        if dropped and not ended:
            signal.raise_signal(signal.SIGINT)
        return dropped, ended

    monkeypatch.setattr(runner.LidarDropout, "progress", interrupt_after_drop)
    scenario = LIDAR_DROPOUT.replace("duration_s: 1.0", "duration_s: 10.0")
    code, result, _ = run(tmp_path, scenario, ("--abort-stop-timeout", "2"))

    assert code == 2
    assert result["verdict"] == "aborted"
    assert result["abort"]["outcome"] == "stopped"
    assert "operator_stop" in fake_stack.calls
    fault = result["fault"]
    start, end = fault["window_sim_s"]
    first, last = fault["dropped_sim_s"]
    assert start <= first <= last < fault["restored_sim_s"] < end
    assert fault["injection_error_s"] == pytest.approx(first - start, abs=0.001)


def test_lidar_dropout_where_the_stack_stops_passes(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 0, result
    assert result["verdict"] == "pass"
    score = result["fault_score"]
    assert score["fault_start_sim_s"] == result["fault"]["dropped_sim_s"][0]
    assert 0.2 <= score["time_to_stop_s"] <= 0.6
    # The monitor samples at 10 Hz; its first post-fault speed can vary with
    # executor scheduling. Check a positive, physically bounded distance.
    assert 0 < score["distance_after_fault_m"] <= 35
    assert score["drive_result"] == "pass"
    # the fake goes to mrm when its last scan (about fault - 0.1) is more than 0.3 s old, so 0.2-0.25 s after the
    # fault on its 0.05 s steps, and succeeded one step later
    assert score["fallback_engaged"] is True
    assert 0.15 <= score["time_to_fallback_s"] <= 0.3
    assert score["fallback_succeeded_sim_s"] == pytest.approx(score["fallback_started_sim_s"] + 0.05, abs=0.01)


@pytest.mark.parametrize("fake_stack", [{"stop_without_lidar": False}], indirect=True)
def test_lidar_dropout_where_the_stack_keeps_driving_fails(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)
    assert code == 1
    assert result["verdict"] == "fail_no_stop"
    assert result["outcome"] == "failed"
    assert result["reason"] == "never stopped after the fault"
    assert result["fault_score"]["time_to_stop_s"] is None
    assert result["fault_score"]["drive_result"] == "pass"  # it still reached the goal
    assert result["fault_score"]["fallback_engaged"] is False
    assert result["fault_score"]["time_to_fallback_s"] is None


@pytest.mark.parametrize("fake_stack", [{"publish_sim_state": False}], indirect=True)
def test_arrival_with_no_sim_data_is_invalid(fake_stack, tmp_path):
    code, result, _ = run(tmp_path)
    assert code == 2
    assert result["verdict"] == "no_sim_data"
    assert result["outcome"] == "invalid"
    # it did drive, there's just no evidence
    assert fake_stack.calls == ["initialize", "set_route", "traffic_signals", "autonomous"]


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
    assert result["outcome"] == "invalid"  # the fault test we asked for never happened
    assert "before the fault started" in result["reason"]
    assert result["fault"]["dropped"] == 0


@pytest.mark.parametrize("fake_stack", [{"traffic_light_delay_s": 1.0}], indirect=True)
def test_required_traffic_lights_arrive_before_engage(fake_stack, tmp_path):
    code, result, _ = run(tmp_path, SCENARIO)
    assert code == 0, result
    assert fake_stack.calls == ["initialize", "set_route", "traffic_signals", "autonomous"]


def test_missing_lidar_timing_evidence_is_saved_as_error(fake_stack, tmp_path, monkeypatch):
    original_arm = runner.arm_fault

    def arm_without_velocity_timestamp(dropout, sim):
        monkeypatch.setattr(sim, "sim_time_s", lambda: None)
        original_arm(dropout, sim, timeout_s=0)

    monkeypatch.setattr(runner, "arm_fault", arm_without_velocity_timestamp)
    code, result, _ = run(tmp_path, LIDAR_DROPOUT)

    assert code == 2, result
    assert result["verdict"] == "error"
    assert "no simulator velocity timestamp" in result["reason"]
    assert result["metrics"] == {}
    assert result.get("fault_score") is None
    assert result["fault"]["dropped"] == 0


@pytest.mark.parametrize("fake_stack", [{"traffic_light_delay_s": None},
                                        {"traffic_light_delay_s": None, "publish_traffic_before_route": True}],
                         indirect=True)
def test_missing_or_retained_traffic_lights_never_engage(fake_stack, tmp_path):
    scenario_text = SCENARIO.replace("stack_ready_timeout_s: 20", "stack_ready_timeout_s: 2")
    code, result, _ = run(tmp_path, scenario_text)
    assert code == 2, result
    assert result["verdict"] == "error"
    assert "traffic-light output" in result["reason"]
    assert "autonomous" not in fake_stack.calls
    assert result["metrics"] == {}


@pytest.mark.parametrize("fault", [
    "{type: gnss_loss, start_after_s: 0.1, duration_s: 1.5}",
    "{type: message_delay, target: gnss, start_after_s: 0.1, duration_s: 1.5, delay_s: 0.2}",
])
def test_gnss_fault_completes_and_cleans_up(fake_stack, tmp_path, fault):
    scenario = SCENARIO + "faults:\n  - " + fault + "\n"
    code, result, _ = run(tmp_path, scenario)
    assert code == 0, result
    assert result["fault"]["first_effect"] is not None
    assert result["fault"]["removal_reason"] == "scheduled"
    assert result["fault"]["closed"] is True
    assert result["fault"]["dropped"] + result["fault"]["delayed"] > 0


def test_operator_abort_deactivates_active_fault_before_stop(fake_stack, tmp_path, monkeypatch):
    original_progress = runner.ScheduledRelay.progress
    original_request_stop = runner.AutowareAdapter.request_stop
    active_relay = None

    def interrupt_active_fault(relay):
        nonlocal active_relay
        dropped, ended = original_progress(relay)
        if dropped > 0 and not ended:
            active_relay = relay
            runner.signal.raise_signal(runner.signal.SIGINT)
        return dropped, ended

    def check_deactivation_then_request_stop(adapter, timeout_s):
        assert active_relay is not None
        fault = active_relay.report()
        assert fault["closed"] and fault["pending"] == 0
        assert fault["removal_reason"] == "cleanup"
        assert not active_relay.closed  # The relay still forwards sensor messages.
        original_request_stop(adapter, timeout_s)

    monkeypatch.setattr(runner.ScheduledRelay, "progress", interrupt_active_fault)
    monkeypatch.setattr(runner.AutowareAdapter, "request_stop", check_deactivation_then_request_stop)
    scenario = (SCENARIO + "stopped_hold_s: 0.2\nfaults:\n"
                "  - {type: gnss_loss, start_after_s: 0.1, duration_s: 20}\n")
    code, result, _ = run(tmp_path, scenario, ("--abort-stop-timeout", "2"))

    assert code == 2 and result["verdict"] == "aborted", result
    assert result["abort"]["outcome"] == "stopped", result
    assert "operator_stop" in fake_stack.calls
    fault = result["fault"]
    assert fault["first_effect"] is not None and fault["dropped"] > 0
    assert fault["removal"]["sim_s"] < fault["window_sim_s"][1]


@pytest.mark.parametrize("fake_stack,expected", [
    ({"speed_mps": 15.0, "stop_without_gnss": True}, "pass"),
    ({"speed_mps": 15.0, "stop_without_gnss": False}, "fail_no_stop"),
], indirect=["fake_stack"])
@pytest.mark.parametrize("fault", [
    "{type: gnss_loss, start_after_s: 0.5, duration_s: 1.5, max_time_to_stop_s: 1.2}",
    "{type: message_delay, target: gnss, start_after_s: 0.5, duration_s: 1.5, delay_s: 0.8, max_time_to_stop_s: 1.2}",
])
def test_scheduled_gnss_fault_scores_response_and_recovers(fake_stack, tmp_path, fault, expected):
    scenario = SCENARIO + "stopped_hold_s: 0.3\nfaults:\n  - " + fault + "\n"
    code, result, _ = run(tmp_path, scenario)
    assert result["verdict"] == expected, result
    assert code == (0 if expected == "pass" else 1)
    evidence = result["fault"]
    start, end = evidence["window_sim_s"]
    assert end - start == pytest.approx(1.5)
    assert start <= evidence["first_effect"]["sim_s"] < end
    assert evidence["removal_reason"] == "scheduled"
    assert evidence["removal"]["sim_s"] >= end
    assert evidence["closed"] and evidence["pending"] == 0
    assert any(stamp < start for stamp, _ in fake_stack.gnss_receipts)
    assert any(stamp >= end for stamp, _ in fake_stack.gnss_receipts)
    # The relay schedules from its latest /clock callback; header stamps come
    # from another topic and may straddle either edge due to callback ordering.
    # Check the interior independently of that boundary uncertainty.
    margin = 0.2
    if evidence["type"] == "gnss_loss":
        assert evidence["dropped"] > 0
        assert not any(start + margin <= stamp < end - margin for stamp, _ in fake_stack.gnss_receipts)
    else:
        delayed = [(stamp, receipt) for stamp, receipt in fake_stack.gnss_receipts
                   if start + margin <= stamp < end - margin]
        assert delayed and all(receipt - stamp >= 0.7 for stamp, receipt in delayed)
        assert evidence["released_delayed"] > 0
    if expected == "pass":
        assert result["fault_score"]["time_to_stop_s"] <= 1.2
        assert any(t > end + 1 and speed > 0.1 for t, speed in fake_stack.speed_history)
    else:
        assert result["fault_score"]["time_to_stop_s"] is None


@pytest.mark.parametrize("fake_stack,expected", [
    ({"speed_mps": 15.0, "stop_without_lidar": True}, "pass"),
    ({"speed_mps": 15.0, "stop_without_lidar": False}, "fail_no_stop"),
], indirect=["fake_stack"])
def test_lidar_delay_scores_response_and_recovers(fake_stack, tmp_path, expected):
    scenario = (SCENARIO + "stopped_hold_s: 0.3\nfaults:\n"
                "  - {type: message_delay, target: lidar, start_after_s: 0.5, duration_s: 1.5, "
                "delay_s: 0.8, max_time_to_stop_s: 1.2}\n")
    code, result, _ = run(tmp_path, scenario)
    assert result["verdict"] == expected, result
    assert code == (0 if expected == "pass" else 1)
    evidence = result["fault"]
    start, end = evidence["window_sim_s"]
    assert end - start == pytest.approx(1.5)
    assert start <= evidence["first_effect"]["sim_s"] < end
    assert evidence["removal_reason"] == "scheduled"
    assert evidence["closed"] and evidence["pending"] == 0
    assert evidence["released_delayed"] > 0
    assert any(t < start for t in fake_stack.lidar_received)
    assert any(t >= end for t in fake_stack.lidar_received)
    if expected == "pass":
        assert result["fault_score"]["time_to_stop_s"] <= 1.2
        assert any(t > end + 1 and speed > 0.1 for t, speed in fake_stack.speed_history)
    else:
        assert result["fault_score"]["time_to_stop_s"] is None
