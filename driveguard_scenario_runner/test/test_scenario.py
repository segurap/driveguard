import math
from pathlib import Path

import pytest

from driveguard_scenario_runner.scenario import Fault, Pose2D, ScenarioError, load_scenario

SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"


@pytest.mark.parametrize("path", sorted(SCENARIOS.glob("*.yaml")), ids=lambda p: p.name)
def test_shipped_scenarios_load(path):
    scenario = load_scenario(path)
    assert scenario.name == path.stem


def test_unknown_key_is_rejected(tmp_path):
    f = tmp_path / "bad.yaml"
    f.write_text("name: s\ngoal: {x: 1, y: 2}\ndrive_timout_s: 10\n")
    with pytest.raises(ScenarioError):
        load_scenario(f)


def test_traffic_light_requirement_rejects_quoted_boolean(tmp_path):
    f = tmp_path / "bad.yaml"
    f.write_text('name: s\ngoal: {x: 1, y: 2}\nrequire_traffic_lights: "false"\n')
    with pytest.raises(ScenarioError, match="require_traffic_lights"):
        load_scenario(f)


@pytest.mark.parametrize("yaw", [0.0, 0.5966, -2.55, math.pi])
def test_quaternion_round_trips_yaw(yaw):
    qx, qy, qz, qw = Pose2D(0, 0, yaw=yaw).quaternion()
    assert (qx, qy) == (0.0, 0.0)
    assert math.isclose(qx**2 + qy**2 + qz**2 + qw**2, 1.0)
    assert math.isclose(math.atan2(2 * qw * qz, 1 - 2 * qz**2), math.atan2(math.sin(yaw), math.cos(yaw)), abs_tol=1e-9)


def test_fault_is_parsed(tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text(
        "name: s\ngoal: {x: 1, y: 2}\nfaults:\n"
        "  - {type: lidar_dropout, start_after_s: 30, duration_s: 10, max_time_to_stop_s: 5}\n"
    )
    assert load_scenario(f).faults == (Fault("lidar_dropout", 30.0, 10.0, 5.0),)


@pytest.mark.parametrize(
    "fault",
    [
        "{type: camera_dropout, start_after_s: 30, duration_s: 10, max_time_to_stop_s: 5}",  # unknown type
        "{type: lidar_dropout, start_after_s: 30, duration_s: 0, max_time_to_stop_s: 5}",
        "{type: lidar_dropout, start_after_s: 30, duration: 10, max_time_to_stop_s: 5}",  # typo'd key
        "{type: lidar_dropout, start_after_s: 30, duration_s: 10}",  # no pass/fail limit
        "{type: lidar_dropout, start_after_s: 30, duration_s: 10, max_time_to_stop_s: 0}",
    ],
)
def test_bad_fault_is_rejected(tmp_path, fault):
    f = tmp_path / "s.yaml"
    f.write_text(f"name: s\ngoal: {{x: 1, y: 2}}\nfaults:\n  - {fault}\n")
    with pytest.raises(ScenarioError):
        load_scenario(f)


@pytest.mark.parametrize("fault", [
    "{type: gnss_loss, start_after_s: 2, duration_s: 3}",
    "{type: message_delay, target: lidar, start_after_s: 2, duration_s: 3, delay_s: 0.5}",
    "{type: message_delay, target: gnss, start_after_s: 2, duration_s: 3, delay_s: 1, max_pending: 20}",
])
def test_new_faults_parse(tmp_path, fault):
    f = tmp_path / "s.yaml"
    f.write_text(f"name: s\ngoal: {{x: 1, y: 2}}\nfaults:\n  - {fault}\n")
    assert len(load_scenario(f).faults) == 1


@pytest.mark.parametrize("fault", [
    "{type: gnss_loss, start_after_s: .nan, duration_s: 3}",
    "{type: gnss_loss, start_after_s: 0, duration_s: .inf}",
    "{type: gnss_loss, start_after_s: 0, duration_s: 3, target: lidar}",
    "{type: message_delay, start_after_s: 0, duration_s: 3, delay_s: 1}",
    "{type: message_delay, target: gnss, start_after_s: 0, duration_s: 3, delay_s: 0}",
    "{type: message_delay, target: gnss, start_after_s: 0, duration_s: 3, delay_s: 1, max_pending: 0}",
])
def test_new_fault_invalid_config_rejected(tmp_path, fault):
    f = tmp_path / "s.yaml"
    f.write_text(f"name: s\ngoal: {{x: 1, y: 2}}\nfaults:\n  - {fault}\n")
    with pytest.raises(ScenarioError):
        load_scenario(f)


@pytest.mark.parametrize("name", ["shinjuku_lidar_dropout", "shinjuku_gnss_loss", "shinjuku_gnss_delay"])
def test_shinjuku_fault_scenarios_match_baseline_readiness(name):
    baseline = load_scenario(SCENARIOS / "shinjuku_spawn_to_lanelet136.yaml")
    fault_scenario = load_scenario(SCENARIOS / f"{name}.yaml")
    assert fault_scenario.require_traffic_lights is True
    assert fault_scenario.stack_ready_timeout_s == baseline.stack_ready_timeout_s


def test_traffic_light_readiness_defaults_to_true_and_can_be_disabled(tmp_path):
    scenario = tmp_path / "scenario.yaml"
    scenario.write_text("name: s\ngoal: {x: 1, y: 2}\n")
    assert load_scenario(scenario).require_traffic_lights is True
    scenario.write_text("name: s\ngoal: {x: 1, y: 2}\nrequire_traffic_lights: false\n")
    assert load_scenario(scenario).require_traffic_lights is False
