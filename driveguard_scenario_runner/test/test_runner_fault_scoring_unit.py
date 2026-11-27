"""Runner fault scoring with real fault policies and no ROS installation."""
import importlib.util
from pathlib import Path
import sys
import types

import pytest

from driveguard_scenario_runner.adapter import EgoState, FallbackState
from driveguard_scenario_runner.fault_policy import FaultPolicy
from driveguard_scenario_runner.scenario import Fault, Pose2D, Scenario

# a stack that never reports its own fallback, these tests are about the fault evidence
NO_FALLBACK_STACK = types.SimpleNamespace(fallback_events=list)


@pytest.fixture
def runner(monkeypatch):
    def module(name, **attributes):
        value = types.ModuleType(name)
        value.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, value)
        return value

    module("rclpy")
    module("rclpy.executors", MultiThreadedExecutor=object)
    module("driveguard_scenario_runner.autoware_adapter", DEFAULT_AUTOWARE_DIR=Path("/tmp"), AutowareAdapter=object)
    module("driveguard_scenario_runner.awsim", Awsim=object, SimulatorError=type("SimulatorError", (Exception,), {}))
    module("driveguard_scenario_runner.faults", GNSS_INJECTED_TOPIC="gnss", LIDAR_INJECTED_NAME="lidar",
           FaultError=type("FaultError", (Exception,), {}), LidarDropout=type("LidarDropout", (), {}),
           ScheduledRelay=type("ScheduledRelay", (), {}))
    path = Path(__file__).resolve().parents[1] / "driveguard_scenario_runner" / "runner.py"
    spec = importlib.util.spec_from_file_location("driveguard_scenario_runner._runner_test", path)
    runner_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner_module)
    return runner_module


@pytest.mark.parametrize("updates, expected", [
    ({1: (1, 0), 2: (4, 0)}, "timed_out"),
    ({1: (1, 0), 2: (1.5, 0), 3: (2, 0), 13: (2.5, 0), 14: (3, 0)}, "timed_out"),
    ({1: (1, 0), 2: (4, 0), 3: (4.5, 0), 4: (5, 0), 5: (5.5, 0), 6: (6, 0)}, "stopped"),
])
def test_abort_stop_requires_continuous_velocity_updates(runner, monkeypatch, updates, expected):
    poll = 0
    sample = (0, 5)

    def sleep(_duration):
        nonlocal poll, sample
        poll += 1
        sample = updates.get(poll, sample)

    monkeypatch.setattr(runner, "time", types.SimpleNamespace(
        monotonic=lambda: poll / 10, sleep=sleep,
    ))
    sim = types.SimpleNamespace(speed_sample=lambda: sample)
    scenario = Scenario("test", Pose2D(0, 0), stopped_hold_s=2)

    assert runner.observe_abort_stop(sim, scenario, timeout_s=3) == expected


def evidence_for(kind, complete=True):
    policy = FaultPolicy(kind, 1, 2, delay_s=1 if kind == "message_delay" else 0)
    policy.arm(0)
    assert policy.process(b"before", 0, 100) == [b"before"]
    assert policy.process(b"affected", 1, 101) == []
    if complete:
        released = policy.tick(3, 103)
        assert released == ([b"affected"] if kind == "message_delay" else [])
        assert policy.process(b"recovered", 3, 103) == [b"recovered"]
    return policy.report()


@pytest.mark.parametrize("kind", ["gnss_loss", "message_delay"])
@pytest.mark.parametrize("stops,expected", [(True, "pass"), (False, "fail_no_stop")])
def test_runner_scores_new_fault_after_removal(runner, kind, stops, expected):
    fault = Fault(kind, 1, 2, max_time_to_stop_s=2,
                  target="gnss" if kind == "message_delay" else None,
                  delay_s=1 if kind == "message_delay" else None)
    relay = types.SimpleNamespace(fault=fault, report=lambda: evidence_for(kind))
    speeds = [5, 5, 0, 0, 5] if stops else [5, 5, 5, 5, 5]
    samples = [EgoState(float(t), 0, 0, speed, float(t)) for t, speed in enumerate(speeds)]
    monitor = types.SimpleNamespace(samples=samples)
    scenario = Scenario("test", Pose2D(0, 0), stopped_hold_s=1)
    result = {"verdict": "pass", "reason": None}
    runner.score_fault_run(result, scenario, relay, monitor, NO_FALLBACK_STACK, runner.Verdict.PASS)
    assert result["verdict"] == expected
    assert result["fault_score"]["time_to_stop_s"] == (1 if stops else None)


def test_runner_times_fallback_from_first_affected_gnss_message(runner):
    # planned start is 1.0 but the first gnss message in the window only arrives at 1.4 (1 hz fixes)
    policy = FaultPolicy("gnss_loss", 1, 2)
    policy.arm(0)
    policy.process(b"affected", 1.4, 101.4)
    policy.tick(3, 103)
    policy.process(b"recovered", 3, 103)
    relay = types.SimpleNamespace(fault=Fault("gnss_loss", 1, 2, max_time_to_stop_s=2), report=policy.report)
    stack = types.SimpleNamespace(
        fallback_events=lambda: [(1.6, FallbackState.OPERATING), (2.5, FallbackState.SUCCEEDED),
                                 (4.0, FallbackState.NORMAL)])
    monitor = types.SimpleNamespace(samples=[EgoState(float(t), 0, 0, 0, float(t)) for t in range(5)])
    result = {"verdict": "pass", "reason": None}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0), stopped_hold_s=1), relay, monitor, stack,
                           runner.Verdict.PASS)
    score = result["fault_score"]
    assert score["fault_start_sim_s"] == 1.4
    assert score["time_to_fallback_s"] == 0.2  # 1.6 - 1.4, not 0.6 from the planned start
    assert score["fallback_succeeded_sim_s"] == 2.5


@pytest.mark.parametrize("kind", ["gnss_loss", "message_delay"])
def test_runner_rejects_fault_that_did_not_finish(runner, kind):
    relay = types.SimpleNamespace(fault=Fault(kind, 1, 2), report=lambda: evidence_for(kind, complete=False))
    result = {"verdict": "pass", "reason": None}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0)), relay,
                           types.SimpleNamespace(samples=[]), NO_FALLBACK_STACK, runner.Verdict.PASS)
    assert result["verdict"] == "error"
    assert "before fault removal" in result["reason"]


def test_fault_run_without_sim_data_stays_invalid(runner):
    # the fault happened but awsim sent no speed or position, an empty sample list isnt "never stopped"
    fault = Fault("gnss_loss", 1, 2, max_time_to_stop_s=2)
    relay = types.SimpleNamespace(fault=fault, report=lambda: evidence_for("gnss_loss"))
    result = {"verdict": "no_sim_data", "reason": "no_sim_data"}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0)), relay,
                           types.SimpleNamespace(samples=[]), NO_FALLBACK_STACK, runner.Verdict.NO_SIM_DATA)
    assert result["verdict"] == "no_sim_data"
    assert "fault_score" not in result


def test_runner_preserves_drive_failure_without_stop_criterion(runner):
    relay = types.SimpleNamespace(fault=Fault("gnss_loss", 1, 2), report=lambda: evidence_for("gnss_loss"))
    result = {"verdict": "fail_stuck", "reason": "fail_stuck"}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0)), relay,
                           types.SimpleNamespace(samples=[]), NO_FALLBACK_STACK, runner.Verdict.FAIL_STUCK)
    assert result["verdict"] == "fail_stuck"
    assert result["fault_score"]["drive_result"] == "fail_stuck"


@pytest.mark.parametrize("bad_wiring", [False, True])
@pytest.mark.parametrize("traffic_required", [True, False])
# an error the relay thread hit, only seen when the runner checks after closing it: the verdict turns to error after
# the drive passed, so the outcome has to be worked out after that check
@pytest.mark.parametrize("relay_error", [None, "delay queue overflow"])
def test_runner_main_closes_relay_on_success_and_setup_error(
        runner, monkeypatch, tmp_path, bad_wiring, traffic_required, relay_error):
    events = []

    class Relay:
        last = None

        def __init__(self, node, fault):
            self.fault, self.error = fault, None
            Relay.last = self
            events.append("relay created")

        def check_wiring(self):
            events.append("wiring checked")
            if bad_wiring:
                raise runner.FaultError("bypass")

        def arm(self, sim_s): events.append("armed")
        def progress(self): return 1, True

        def close(self):
            events.append("closed")
            self.error = relay_error

        def report(self):
            result = evidence_for("gnss_loss")
            result["closed"] = "closed" in events
            return result

    class Simulator:
        def __init__(self, *args, **kwargs): pass
        def start(self): pass
        def wait_until_publishing(self, timeout): pass
        def ego_state(self): return EgoState(4, 0, 0, 1, 4)
        def stop(self): events.append("sim stopped")

    class Stack:
        def __init__(self, *args, **kwargs): pass
        def start(self): pass
        def wait_until_ready(self, *args): pass
        def set_goal(self, goal): pass
        def wait_for_traffic_lights(self, timeout_s): events.append("traffic lights ready")

        def engage(self, timeout_s):
            assert ("traffic lights ready" in events) == traffic_required
            events.append("engaged")

        def route_status(self): return runner.RouteStatus.ARRIVED
        def diagnostics(self): return {}
        def stop(self): events.append("stack stopped")

    class Monitor:
        def __init__(self, scenario, start_wall_s):
            self.start_wall_s = start_wall_s
            self.samples = []

        def update(self, wall, route, ego): return runner.Verdict.PASS
        def metrics(self): return {}

    class Executor:
        def add_node(self, node): pass
        def spin(self): pass
        def shutdown(self): events.append("executor stopped")

    node = types.SimpleNamespace(destroy_node=lambda: events.append("node destroyed"))
    runner.rclpy.init = lambda: None
    runner.rclpy.create_node = lambda name: node
    runner.rclpy.try_shutdown = lambda: None
    monkeypatch.setattr(runner, "ScheduledRelay", Relay)
    monkeypatch.setattr(runner, "Awsim", Simulator)
    monkeypatch.setattr(runner, "AutowareAdapter", Stack)
    monkeypatch.setattr(runner, "DriveMonitor", Monitor)
    monkeypatch.setattr(runner, "MultiThreadedExecutor", Executor)
    monkeypatch.setattr(runner, "versions", lambda *args: {})
    monkeypatch.setattr(runner.signal, "signal", lambda *args: None)
    monkeypatch.setattr(runner.time, "sleep", lambda *args: None)
    path = tmp_path / "scenario.yaml"
    path.write_text("name: test\ngoal: {x: 1, y: 1}\n"
                    + ("" if traffic_required else "require_traffic_lights: false\n")
                    + "faults:\n  - {type: gnss_loss, start_after_s: 1, duration_s: 2}\n")
    exit_code = runner.main([str(path), "--attach", "--results-dir", str(tmp_path / "results")])
    import json
    result = json.loads(next((tmp_path / "results").iterdir()).joinpath("result.json").read_text())
    invalid = bad_wiring or relay_error is not None
    assert exit_code == (2 if invalid else 0)
    assert result["verdict"] == ("error" if invalid else "pass")
    assert result["outcome"] == ("invalid" if invalid else "passed")
    assert result["fault"]["closed"]
    assert result["stack"]["name"] == "autoware-a"
    assert events.index("executor stopped") < events.index("closed") < events.index("stack stopped")


@pytest.mark.parametrize('actual,match', [('deadbee', False), (None, None)])
def test_runner_rejects_commit_mismatch_before_launch(runner, monkeypatch, tmp_path, actual, match):
    config = tmp_path / "stack.yaml"
    config.write_text("name: test-a\nautoware_dir: /opt/autoware\nexpected_autoware_commit: c200559\n")
    monkeypatch.setattr(runner, "versions", lambda *args: {})
    monkeypatch.setattr(runner, "git_commit", lambda path: actual)
    scenario = tmp_path / "s.yaml"
    scenario.write_text("name: s\ngoal: {x: 1, y: 1}\n")
    code = runner.main([str(scenario), "--results-dir", str(tmp_path / "results"), "--stack-config", str(config)])
    assert code == 2
    import json
    result = json.loads(next((tmp_path / "results").iterdir()).joinpath("result.json").read_text())
    assert result["verdict"] == "error"
    assert "expected c200559" in result["reason"]
    assert result["stack"]["name"] == "test-a"
    assert result["stack"]["autoware_commit"] == actual
    assert result["stack"]["expected_commit"] == "c200559"
    assert result["stack"]["commit_match"] is match


def test_runner_rejects_unknown_stack_config(runner, tmp_path):
    scenario = tmp_path / "s.yaml"
    scenario.write_text("name: s\ngoal: {x: 1, y: 1}\n")
    code = runner.main([str(scenario), "--results-dir", str(tmp_path / "results"),
                        "--stack-config", "no-such-config"])
    assert code == 2
    assert not (tmp_path / "results").exists()


def test_runner_rejects_missed_fault(runner):
    policy = FaultPolicy("gnss_loss", 10, 2)
    policy.arm(0)
    policy.tick(2, 100)
    relay = types.SimpleNamespace(fault=Fault("gnss_loss", 10, 2), report=policy.report)
    result = {"verdict": "pass", "reason": None}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0)), relay,
                           types.SimpleNamespace(samples=[]), NO_FALLBACK_STACK, runner.Verdict.PASS)
    assert result["verdict"] == "error"
    assert "before the fault started" in result["reason"]


def test_lidar_arming_waits_for_velocity_timestamp_without_ego_state(runner, monkeypatch):
    timestamps = iter([None, 12.5])
    sim = types.SimpleNamespace(sim_time_s=lambda: next(timestamps))
    times = []
    dropout = types.SimpleNamespace(arm=times.append)
    monkeypatch.setattr(runner.time, "sleep", lambda _: None)
    runner.arm_fault(dropout, sim)
    assert times == [12.5]


def test_lidar_arming_reports_missing_velocity_timestamp(runner):
    sim = types.SimpleNamespace(sim_time_s=lambda: None)
    with pytest.raises(runner.SimulatorError, match="no simulator velocity timestamp"):
        runner.arm_fault(types.SimpleNamespace(), sim, timeout_s=0)


def test_legacy_lidar_scoring_still_uses_first_dropped_scan(runner):
    relay = types.SimpleNamespace(fault=Fault("lidar_dropout", 1, 2, 2),
                                  report=lambda: {"dropped_sim_s": [1.0, 2.0]})
    speeds = [5, 5, 0, 0, 5]
    monitor = types.SimpleNamespace(samples=[EgoState(float(t), 0, 0, speed, float(t))
                                             for t, speed in enumerate(speeds)])
    result = {"verdict": "pass", "reason": None}
    runner.score_fault_run(result, Scenario("test", Pose2D(0, 0), stopped_hold_s=1), relay,
                           monitor, NO_FALLBACK_STACK, runner.Verdict.PASS)
    assert result["verdict"] == "pass"
    assert result["fault_score"]["fault_start_sim_s"] == 1
    assert result["fault_score"]["time_to_stop_s"] == 1
