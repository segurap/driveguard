import json

import pytest

from driveguard_scenario_runner import compare

SCENARIO = "name: s\ngoal: {x: 100, y: 0}\ndrive_timeout_s: 600\n"

PINS = {
    "AWSIM_URL": "https://example/awsim.zip",
    "AWSIM_SHA256": "aaa",
    "MAP_URL": "https://example/map.zip",
    "MAP_SHA256": "bbb",
}


def make_run(tmp_path, name, stack, verdict="pass", scenario=SCENARIO, pins=PINS,
             fault=None, fault_score=None, metrics=None, driveguard="abc1234"):
    run_dir = tmp_path / name
    run_dir.mkdir()
    result = {
        "run_id": name,
        "scenario": "s",
        "mode": "launch",
        "versions": {"driveguard": driveguard, "autoware": stack["autoware_commit"], "pins": pins},
        "stack": stack,
        "verdict": verdict,
        "reason": None if verdict == "pass" else verdict,
        "metrics": metrics or {"drive_sim_time_s": 140.0, "distance_traveled_m": 415.0,
                               "max_speed_mps": 4.2, "final_distance_to_goal_m": 0.9},
        "fault": fault,
        "fault_score": fault_score,
    }
    (run_dir / "result.json").write_text(json.dumps(result))
    (run_dir / "scenario.yaml").write_text(scenario)
    return run_dir


STACK_A = {"name": "autoware-a", "autoware_commit": "c200559"}
STACK_B = {"name": "autoware-b", "autoware_commit": "deadbee"}


def run_main(tmp_path, dir_a, dir_b):
    out = tmp_path / "out"
    code = compare.main([str(dir_a), str(dir_b), "--output-dir", str(out)])
    comparison = json.loads((out / "comparison.json").read_text())
    markdown = (out / "comparison.md").read_text()
    return code, comparison, markdown


def test_equivalent_runs_compare_cleanly(tmp_path):
    a = make_run(tmp_path, "a", STACK_A, metrics={"drive_sim_time_s": 140.0, "distance_traveled_m": 415.0,
                                                  "max_speed_mps": 4.2, "final_distance_to_goal_m": 0.9})
    b = make_run(tmp_path, "b", STACK_B, metrics={"drive_sim_time_s": 150.5, "distance_traveled_m": 414.0,
                                                  "max_speed_mps": 4.0, "final_distance_to_goal_m": 1.2})
    code, comparison, markdown = run_main(tmp_path, a, b)
    assert code == 0
    assert comparison["comparable"] is True
    assert not [f for f in comparison["findings"] if f["severity"] == "blocking"]
    drive_time = next(m for m in comparison["metrics"] if m["metric"] == "drive_sim_time_s")
    assert drive_time == {"metric": "drive_sim_time_s", "unit": "s", "a": 140.0, "b": 150.5, "b_minus_a": 10.5}
    assert "autoware-a" in markdown and "autoware-b" in markdown
    assert any("not seeded" in c for c in comparison["caveats"])


def test_fault_metrics_are_compared(tmp_path):
    fault = {"type": "lidar_dropout", "start_after_s": 30, "duration_s": 10, "max_time_to_stop_s": 10}
    a = make_run(
        tmp_path, "a", STACK_A, fault=fault,
        fault_score={"time_to_stop_s": 3.7, "distance_after_fault_m": 11.0},
    )
    b = make_run(
        tmp_path, "b", STACK_B, fault=fault,
        fault_score={"time_to_stop_s": 5.2, "distance_after_fault_m": 16.5},
    )
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 0
    stop = next(m for m in comparison["metrics"] if m["metric"] == "time_to_stop_s")
    assert stop["b_minus_a"] == pytest.approx(1.5)


def test_different_scenarios_are_not_comparable(tmp_path):
    a = make_run(tmp_path, "a", STACK_A)
    b = make_run(tmp_path, "b", STACK_B, scenario=SCENARIO.replace("drive_timeout_s: 600", "drive_timeout_s: 300"))
    code, comparison, markdown = run_main(tmp_path, a, b)
    assert code == 2
    assert comparison["comparable"] is False
    blocking = [f for f in comparison["findings"] if f["severity"] == "blocking"]
    assert any("drive_timeout_s" in f["message"] for f in blocking)
    assert comparison["metrics"] == []
    assert "NO" in markdown


def test_different_fault_parameters_are_not_comparable(tmp_path):
    fault = {"type": "lidar_dropout", "start_after_s": 30, "duration_s": 10, "max_time_to_stop_s": 10}
    a = make_run(tmp_path, "a", STACK_A, fault=fault)
    b = make_run(tmp_path, "b", STACK_B, fault={**fault, "duration_s": 20})
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 2
    assert any(f["field"] == "fault.duration_s" for f in comparison["findings"] if f["severity"] == "blocking")


def test_different_simulator_pins_are_not_comparable(tmp_path):
    a = make_run(tmp_path, "a", STACK_A)
    b = make_run(tmp_path, "b", STACK_B, pins={**PINS, "AWSIM_SHA256": "ccc"})
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 2
    assert any(f["field"] == "pins.AWSIM_SHA256" for f in comparison["findings"] if f["severity"] == "blocking")


def test_same_stack_is_not_a_configuration_comparison(tmp_path):
    a = make_run(tmp_path, "a", STACK_A)
    b = make_run(tmp_path, "b", STACK_A)
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 2
    assert any("same stack configuration" in f["message"] for f in comparison["findings"])


@pytest.mark.parametrize("verdict", ["error", "aborted", "no_sim_data"])
def test_invalid_run_is_excluded_from_metrics_but_reported(tmp_path, verdict):
    a = make_run(tmp_path, "a", STACK_A)
    b = make_run(tmp_path, "b", STACK_B, verdict=verdict)
    code, comparison, markdown = run_main(tmp_path, a, b)
    assert code == 0  # conditions are equivalent; validity is reported separately
    assert comparison["comparable"] is True
    assert comparison["runs"]["b"]["valid"] is False
    assert comparison["runs"]["b"]["verdict"] == verdict
    assert comparison["metrics"] == []
    assert any(f["field"] == "verdict.b" for f in comparison["findings"])
    assert "No metric comparison" in markdown
    assert f"| Verdict | pass | {verdict} |" in markdown


def test_export_explains_metrics_missing_from_both_runs(tmp_path):
    a = make_run(tmp_path, "a", STACK_A, metrics={"drive_sim_time_s": 140, "max_speed_mps": 4})
    b = make_run(tmp_path, "b", STACK_B, metrics={"drive_sim_time_s": 150})

    code, report, markdown = run_main(tmp_path, a, b)

    assert code == 0
    assert report["comparable"]
    assert all(run["valid"] for run in report["runs"].values())
    metrics = {row["metric"]: row for row in report["metrics"]}
    assert metrics["drive_sim_time_s"]["b_minus_a"] == 10
    assert metrics["max_speed_mps"]["b"] is None
    assert metrics["max_speed_mps"]["b_minus_a"] is None
    assert set(metrics) == {"drive_sim_time_s", "max_speed_mps"}
    reason = "No value was recorded in either run."
    assert report["unavailable_metrics"] == [
        {"metric": "distance_traveled_m", "reason": reason},
        {"metric": "final_distance_to_goal_m", "reason": reason},
    ]
    assert "| max_speed_mps | m/s | 4 | n/a | n/a |" in markdown
    assert "## Unavailable metrics" in markdown
    assert f"- `distance_traveled_m` ({reason})" in markdown


def test_different_driveguard_revisions_warn_but_compare(tmp_path):
    a = make_run(tmp_path, "a", STACK_A, driveguard="abc1234")
    b = make_run(tmp_path, "b", STACK_B, driveguard="fff9999")
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 0
    warning = next(f for f in comparison["findings"] if f["field"] == "versions.driveguard")
    assert warning["severity"] == "warning"


def test_missing_result_file_is_an_error(tmp_path):
    a = make_run(tmp_path, "a", STACK_A)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert compare.main([str(a), str(empty), "--output-dir", str(tmp_path / "out2")]) == 2


def test_legacy_run_without_stack_block_uses_versions_autoware(tmp_path):
    a = make_run(tmp_path, "a", STACK_A)
    b = make_run(tmp_path, "b", STACK_B)
    result = json.loads((b / "result.json").read_text())
    del result["stack"]
    (b / "result.json").write_text(json.dumps(result))
    code, comparison, _ = run_main(tmp_path, a, b)
    assert code == 0
    assert comparison["runs"]["b"]["stack"]["autoware_commit"] == "deadbee"


@pytest.mark.parametrize('missing', [None, {}, {key: '' for key in PINS}])
def test_both_runs_missing_simulator_identity_are_blocked(tmp_path, missing):
    a = make_run(tmp_path, 'a', STACK_A, pins=missing)
    b = make_run(tmp_path, 'b', STACK_B, pins=missing)
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 2
    assert not report['comparable']
    assert not report['runs']['a']['valid'] and not report['runs']['b']['valid']
    assert report['metrics'] == []


def test_one_unknown_stack_is_blocked_even_when_the_other_is_known(tmp_path):
    a = make_run(tmp_path, 'a', STACK_A)
    b = make_run(tmp_path, 'b', STACK_B)
    result = json.loads((b/'result.json').read_text())
    result['stack'] = {'name': 'some-label'}
    result['versions'].pop('autoware')
    (b/'result.json').write_text(json.dumps(result))
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 2 and not report['comparable']
    assert not report['runs']['b']['valid']
    assert report['metrics'] == []


@pytest.mark.parametrize('verdict', [None, '', 'unknown', 'PASSED', 'fail_typo'])
def test_missing_or_unsupported_verdict_is_invalid_and_blocked(tmp_path, verdict):
    a = make_run(tmp_path, 'a', STACK_A)
    b = make_run(tmp_path, 'b', STACK_B, verdict=verdict)
    result = json.loads((b/'result.json').read_text())
    if verdict is None:
        result.pop('verdict')
    (b/'result.json').write_text(json.dumps(result))
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 2 and not report['comparable']
    assert not report['runs']['b']['valid'] and report['metrics'] == []


@pytest.mark.parametrize('verdict', sorted(compare.SCORED_VERDICTS))
def test_supported_scored_outcomes_can_be_compared(tmp_path, verdict):
    a = make_run(tmp_path, 'a', STACK_A)
    b = make_run(tmp_path, 'b', STACK_B, verdict=verdict)
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 0 and report['runs']['b']['valid']
    assert report['metrics']


def test_relabeling_the_same_source_does_not_make_a_different_stack(tmp_path):
    a = make_run(tmp_path, 'a', STACK_A)
    b = make_run(tmp_path, 'b', dict(STACK_A, name='another-label', autoware_commit='c2005594240cc60d'))
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 2 and not report['comparable'] and not report['metrics']


@pytest.mark.parametrize('mode', [None, '', 'unknown'])
def test_matching_unknown_execution_modes_are_blocked(tmp_path, mode):
    a = make_run(tmp_path, 'a', STACK_A)
    b = make_run(tmp_path, 'b', STACK_B)
    for directory in (a, b):
        result = json.loads((directory/'result.json').read_text())
        result['mode'] = mode
        (directory/'result.json').write_text(json.dumps(result))
    code, report, _ = run_main(tmp_path, a, b)
    assert code == 2 and not report['comparable'] and not report['metrics']
