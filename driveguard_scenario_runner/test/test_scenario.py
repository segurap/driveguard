import math
from pathlib import Path

import pytest

from driveguard_scenario_runner.scenario import Pose2D, ScenarioError, load_scenario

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
