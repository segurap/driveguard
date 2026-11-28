import json
import sys

import pytest

from ci import nightly_baseline, nightly_metrics


def test_nightly_selects_latest_per_variant_and_reports_fake_coverage(tmp_path, monkeypatch):
    results = tmp_path / "results"
    archive = results / "driveguard_config_compare" / "run-evidence"
    for parent, stamp, profile, commit, verdict in (
        (results, "20261112-010000", "stack-a", "aabbccd", "pass"),
        (archive / "stack-a" / "baseline", "20261113-010000", "stack-a", "aabbccd", "fail_timeout"),
        (archive / "stack-b" / "baseline", "20261112-010000", "stack-b", "ddeeff0", "pass"),
        (results, "20261114-010000", None, "aabbccd", "pass"),
    ):
        scenario = "baseline"
        run_id = f"{stamp}_{scenario}"
        run = parent / run_id
        run.mkdir(parents=True)
        (run / "scenario.yaml").write_text(f"name: {scenario}\n")
        (run / "result.json").write_text(json.dumps({
            "run_id": run_id, "scenario": scenario, "mode": "launch", "verdict": verdict,
            "stack": {"name": profile, "autoware_commit": commit},
            "metrics": {"drive_sim_time_s": 10}, "diagnostics": {"retained": True},
        }))
    coverage = tmp_path / "fake.json"
    coverage.write_text(json.dumps({
        "totals": {"covered_lines": 15, "num_statements": 20, "covered_branches": 2, "num_branches": 4},
    }))
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results),
        "--output-dir", str(output), "--fake-coverage-json", str(coverage), "--fake-outcome", "success",
    ])

    assert nightly_baseline.main() == 0
    report = json.loads((output / "baseline.json").read_text())
    assert [(row["variant"], row["outcome"]) for row in report["matrix"]] == [
        ("stack-a", "fail_timeout"), ("stack-b", "pass"),
    ]
    assert report["matrix"][0]["diagnostics"] == {"retained": True}
    assert report["matrix"][0]["stop_after_fault"] == {"status": "not_applicable", "seconds": None}
    assert len(report["comparisons"]) == 1
    assert report["comparisons"][0]["comparable"] is False
    assert not report["comparisons"][0]["metrics"]
    summary = (output / "baseline.md").read_text()
    assert [line for line in summary.splitlines() if line.startswith("## ")] == [
        "## Simulation run matrix", "## Performance scorecard", "## Latest, prior and best retained",
        "## Autoware configurations, metric definitions, and evidence audits",
    ]
    assert "unlabelled" not in summary
    assert "Fake Autoware tests only: **75.0% statement coverage**" in summary
    assert "**50.0% branch coverage**" in summary


@pytest.mark.parametrize(("score", "faults", "status", "seconds"), [
    (None, [], "not_applicable", None),
    ({"fault_start_sim_s": 10}, [{"type": "gnss_loss"}], "not_applicable", None),
    (None, [{"max_time_to_stop_s": 10}], "not_recorded", None),
    ({"max_time_to_stop_s": 10, "time_to_stop_s": None}, [], "no_stop", None),
    ({"time_to_stop_s": 0.0}, [], "measured", 0.0),
    ({"time_to_stop_s": 3.62}, [], "measured", 3.62),
])
def test_stop_after_fault_status(score, faults, status, seconds):
    assert nightly_baseline.stop_after_fault({"fault_score": score}, {"faults": faults}) == {
        "status": status, "seconds": seconds,
    }


def test_missing_run_has_no_stop_result():
    row = nightly_baseline.row_for("lidar_dropout", ("stack-b", "ddeeff0"), None)
    assert row["stop_after_fault"] == {"status": "no_run", "seconds": None}


def test_nightly_renders_gnss_observations_from_retained_simulation_times(tmp_path, monkeypatch):
    results = tmp_path / "results"
    run_id = "20261124T220036Z_shinjuku_gnss_delay"
    run = results / run_id
    run.mkdir(parents=True)
    (run / "scenario.yaml").write_text("name: shinjuku_gnss_delay\n")
    (run / "result.json").write_text(json.dumps({
        "run_id": run_id, "scenario": "shinjuku_gnss_delay", "verdict": "pass",
        "stack": {"name": "autoware-a", "autoware_commit": "c200559"},
        "fault": {
            "type": "message_delay", "target": "gnss", "dropped": 0, "delayed": 10, "released_delayed": 10,
            "first_effect": {"sim_s": 10.5, "wall_s": 900}, "first_release": {"sim_s": 11.55, "wall_s": 903},
            "removal": {"sim_s": 20.3}, "first_normal_after_removal": {"sim_s": 21.5},
        },
        "diagnostics": {"mrm_events": [{"sim_s": t} for t in (9, 10.4, 16, 21.5, 22)]},
    }))
    baseline_id = "20261124T213326Z_baseline"
    baseline = results / baseline_id
    baseline.mkdir()
    (baseline / "scenario.yaml").write_text("name: baseline\n")
    (baseline / "result.json").write_text(json.dumps({
        "run_id": baseline_id, "scenario": "baseline", "verdict": "pass",
        "stack": {"name": "autoware-b", "autoware_commit": "5b27e88"},
    }))
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])

    assert nightly_baseline.main() == 0
    matrix = json.loads((output / "baseline.json").read_text())["matrix"]
    row = next(row for row in matrix if row.get("run_id") == run_id)
    assert row["stop_after_fault"]["status"] == "not_applicable"
    assert row["gnss_observations"] == {
        "dropped": 0, "delayed": 10, "released_delayed": 10, "first_release_delay_s": 1.05,
        "effect_to_normal_s": 11.0, "removal_to_normal_s": 1.2, "mrm_changes_during_effect_to_normal": 2,
    }
    summary = (output / "baseline.md").read_text()
    assert "| First affected message to first delayed release | s | 1.05 | — | — |" in summary
    assert "**autoware-b (5b27e88)** · no passing retained run" in summary


def test_gnss_observations_distinguish_missing_evidence_from_zero_changes():
    fault = {
        "type": "gnss_loss", "dropped": 10, "first_effect": {"sim_s": 10},
        "first_normal_after_removal": {"sim_s": 20},
    }
    result = {"fault": fault}
    assert nightly_baseline.gnss_observations(result)["mrm_changes_during_effect_to_normal"] is None
    result["diagnostics"] = {"mrm_events": [{"sim_s": 9}, {"sim_s": 21}]}
    assert nightly_baseline.gnss_observations(result)["mrm_changes_during_effect_to_normal"] == 0
    del fault["first_normal_after_removal"]
    observations = nightly_baseline.gnss_observations(result)
    assert observations["dropped"] == 10
    assert observations["effect_to_normal_s"] is None
    assert observations["mrm_changes_during_effect_to_normal"] is None


@pytest.mark.parametrize(("verdict_b", "same_fault", "expected_metrics"), [
    ("pass", True, True), ("no_sim_data", True, False), ("pass", False, False),
])
def test_nightly_adds_gnss_deltas_only_to_evaluable_pairs(
        tmp_path, monkeypatch, verdict_b, same_fault, expected_metrics):
    results = tmp_path / "results"
    for name, commit, stamp, verdict, duration, normal_time in (
        ("autoware-a", "c200559", "20261124T210526Z", "pass", 10, 20.5),
        ("autoware-b", "5b27e88", "20261124T220036Z", verdict_b, 10 if same_fault else 20, 21.0),
    ):
        run_id = f"{stamp}_gnss_loss"
        run = results / run_id
        run.mkdir(parents=True)
        (run / "scenario.yaml").write_text("name: gnss_loss\n")
        (run / "result.json").write_text(json.dumps({
            "run_id": run_id, "scenario": "gnss_loss", "verdict": verdict, "mode": "launch",
            "stack": {"name": name, "autoware_commit": commit},
            "versions": {"pins": {key: "example" for key in ("AWSIM_URL", "AWSIM_SHA256", "MAP_URL", "MAP_SHA256")}},
            "metrics": {"drive_sim_time_s": 123.0},
            "fault": {
                "type": "gnss_loss", "target": "gnss", "start_after_s": 30, "duration_s": duration, "dropped": 10,
                "first_effect": {"sim_s": 10}, "removal": {"sim_s": 20},
                "first_normal_after_removal": {"sim_s": normal_time},
            },
            "diagnostics": {"mrm_events": [{"sim_s": 9}]},
        }))
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])

    assert nightly_baseline.main() == 0
    report = json.loads((output / "baseline.json").read_text())
    if verdict_b != "pass":
        assert not report["comparisons"]
        assert report["benchmarks"][0]["variants"][1]["run"] is None
        return
    pair, = report["comparisons"]
    metrics = {row["metric"]: row for row in pair["metrics"]}
    if expected_metrics:
        assert "drive_sim_time_s" in metrics
        assert metrics["gnss_removal_to_normal_s"] == {
            "metric": "gnss_removal_to_normal_s", "unit": "s", "a": 0.5, "b": 1.0, "b_minus_a": 0.5,
        }
        assert metrics["gnss_mrm_changes_during_effect_to_normal"]["b_minus_a"] == 0
        assert "gnss_first_release_delay_s" not in metrics
        assert "gnss_removal_to_normal_s" in (output / pair["scorecard"]).read_text()
    else:
        assert not metrics


def write_retained_run(results, stamp, variant="a", verdict="pass", drive_s=100, map_pin="match",
                       stop_s=None):
    scenario = "baseline" if stop_s is None else "lidar_dropout"
    run_id = f"{stamp}_{scenario}"
    directory = results / run_id
    directory.mkdir(parents=True)
    fault = None
    score = None
    yaml = f"name: {scenario}\n"
    if stop_s is not None:
        fault = {"type": "lidar_dropout", "start_after_s": 30, "duration_s": 10, "max_time_to_stop_s": 10}
        score = {"time_to_stop_s": stop_s, "fault_start_sim_s": 90, "stopped_speed_mps": 0.1}
        yaml += "faults: [{type: lidar_dropout, max_time_to_stop_s: 10}]\n"
    (directory / "scenario.yaml").write_text(yaml)
    (directory / "result.json").write_text(json.dumps({
        "run_id": run_id, "scenario": scenario, "mode": "launch", "verdict": verdict,
        "stack": {"name": f"autoware-{variant}", "autoware_commit": {"a": "c200559", "b": "5b27e88"}[variant]},
        "versions": {"pins": {"AWSIM_URL": "example", "AWSIM_SHA256": "example",
                              "MAP_URL": "example", "MAP_SHA256": map_pin}},
        "metrics": {"drive_sim_time_s": drive_s}, "fault": fault, "fault_score": score,
    }))
    return run_id


def test_scorecard_uses_latest_passing_run_and_preserves_latest_history(tmp_path, monkeypatch):
    results = tmp_path / "results"
    latest = write_retained_run(results, "20261126T010000Z", verdict="error", drive_s=30)
    prior = write_retained_run(results, "20261125T010000Z", drive_s=130)
    best = write_retained_run(results, "20261124T010000Z", drive_s=120)
    write_retained_run(results, "20261123T010000Z", drive_s=95, map_pin="different")
    b = write_retained_run(results, "20261124T020000Z", variant="b", drive_s=140)
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])
    assert nightly_baseline.main() == 0
    report = json.loads((output / "baseline.json").read_text())
    assert report["matrix"][0]["run_id"] == latest
    a_history, b_history = report["run_history"]
    assert a_history["latest"]["run_id"] == latest
    assert a_history["prior"]["run_id"] == prior
    assert a_history["latest_minus_prior_s"] is None
    assert a_history["best"]["run_id"] == best
    assert b_history["prior"] is None
    pair, = report["comparisons"]
    assert [run["run_id"] for run in pair["runs"].values()] == [prior, b]
    assert next(metric for metric in pair["metrics"] if metric["metric"] == "drive_sim_time_s")["b_minus_a"] == 10
    text = (output / "baseline.md").read_text()
    assert "2026-11-26 01:00:00, error, 30 s" in text
    assert "| Simulated drive time | s | 130 | 140 | +10 |" in text


def test_qualification_abort_does_not_replace_latest_regression(tmp_path, monkeypatch):
    results = tmp_path / "results"
    passing = write_retained_run(results, "20261128T150607Z", variant="b", stop_s=3.58)
    aborted = write_retained_run(results / "qualification", "20261128T162023Z",
                                 variant="b", verdict="aborted", stop_s=3.58)
    result_path = results / "qualification" / aborted / "result.json"
    result = json.loads(result_path.read_text())
    result_path.write_text(json.dumps(result | {"abort": {"outcome": "stopped"}}))
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])

    assert nightly_baseline.main() == 0
    report = json.loads((output / "baseline.json").read_text())
    row, = report["matrix"]
    history, = report["run_history"]
    qualification, = report["qualification_runs"]
    assert row["run_id"] == history["latest"]["run_id"] == passing
    assert history["prior"] is None
    assert qualification["run_id"] == aborted
    assert qualification["verdict"] == "aborted"
    assert qualification["abort"]["outcome"] == "stopped"
    summary, separate = (output / "baseline.md").read_text(encoding="utf-8").split("## Qualification runs")
    assert aborted not in summary
    assert aborted in separate and "stop outcome: stopped" in separate


def test_stop_record_requires_matching_pre_fault_motion_audit(tmp_path):
    results = tmp_path / "results"
    older = write_retained_run(results, "20261124T010000Z", stop_s=3.55)
    stationary = write_retained_run(results, "20261125T010000Z", stop_s=0.02)
    write_retained_run(results, "20261126T010000Z", stop_s=3.0)
    audit_base = results / "driveguard_config_compare" / "lidar-dropout" / "velocity-audits"
    for run_id, speed, stop_s in ((older, 4.09, 3.55), (stationary, 0, 0.02)):
        path = audit_base / run_id / "summary.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "run_id": run_id, "fault_onset_sim_s": 90, "scored_time_to_stop_s": stop_s, "stop_threshold_mps": 0.1,
            "last_pre_fault_sample": {"speed_mps": speed, "relative_s": -0.02},
        }))
    history, _, problems = nightly_baseline.collect_runs(results)
    audits = nightly_baseline.velocity_audits(results, problems)
    (scenario, *variant), entries = next(iter(history.items()))
    summary = nightly_baseline.summarize_run_history(scenario, variant, entries, audits)
    assert not problems
    assert summary["best"]["run_id"] == older
    assert summary["best"]["seconds"] == 3.55
    assert summary["best"]["velocity_audit"] == str(audit_base / older / "summary.json")


def test_scorecard_keeps_latest_passing_build_when_map_pins_differ(tmp_path, monkeypatch):
    results = tmp_path / "results"
    write_retained_run(results, "20261125T010000Z", drive_s=130)
    latest = write_retained_run(results, "20261126T010000Z", drive_s=115, map_pin="different")
    write_retained_run(results, "20261124T020000Z", variant="b", drive_s=140)
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])

    assert nightly_baseline.main() == 0
    report = json.loads((output / "baseline.json").read_text())
    pair, = report["comparisons"]
    assert pair["runs"]["a"]["run_id"] == latest
    assert not pair["comparable"]
    assert not pair["metrics"]
    assert "| Simulated drive time | s | 115 | 140 | — |" in (output / "baseline.md").read_text()


def test_fault_timing_separates_removal_restoration_and_stack_fallback():
    result = {
        "fault": {"type": "gnss_loss", "window_sim_s": [10.0, 20.0], "first_effect": {"sim_s": 10.2},
                  "last_effect": {"sim_s": 19.9}, "removal": {"sim_s": 20.02},
                  "first_normal_after_removal": {"sim_s": 20.5}},
        "diagnostics": {"mrm_events": [
            {"sim_s": t, "state": state} for t, state in ((9, 1), (10.5, 2), (12, 3), (13, 1), (21, 2), (23, 3))
        ]},
    }
    metrics = nightly_metrics.fault_metrics(result)
    assert metrics["injection_offset_ms"] == 200
    assert metrics["injection_timing_target"] == "outside target"
    assert metrics["removal_sim_s"] == 20.02
    assert metrics["normal_forwarding_sim_s"] == 20.5
    assert metrics["time_to_fallback_s"] == 0.3
    assert metrics["gnss_mrm_changes_during_effect_to_normal"] == 3


def test_repeatability_preserves_descriptive_spread_and_requires_seed_evidence(tmp_path):
    results = tmp_path / "results"
    for day, time in enumerate((99, 100, 101, 99, 101), start=21):
        run_id = write_retained_run(results, f"202611{day}T010000Z", drive_s=time)
        result_path = results / run_id / "result.json"
        result = json.loads(result_path.read_text())
        result["metrics"].update({"distance_traveled_m": 400, "max_speed_mps": 4, "final_distance_to_goal_m": 0.8})
        result["versions"]["driveguard"] = "abc1234"
        result["seeds"] = {"awsim_traffic": 42}
        result_path.write_text(json.dumps(result))
    histories, _, problems = nightly_baseline.collect_runs(results)
    assert not problems
    entries, = histories.values()
    assessment = nightly_baseline.repeatability(entries[0][1], entries, "drive_sim_time_s")
    assert assessment["assessment"] == "Within target"
    assert assessment["formal_count"] == 5
    assert assessment["metrics"]["drive_sim_time_s"] == {
        "count": 5, "min": 99, "max": 101, "median": 100, "relative_range_pct": 2,
    }
    entries[0][1]["result"].pop("seeds")
    assessment = nightly_baseline.repeatability(entries[0][1], entries, "drive_sim_time_s")
    assert assessment["assessment"].startswith("Not assessed")
    assert assessment["formal_count"] == 0
    assert assessment["metrics"]["drive_sim_time_s"]["count"] == 5
