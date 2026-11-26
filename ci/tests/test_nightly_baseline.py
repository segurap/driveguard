import json
import sys

import pytest

from ci import nightly_baseline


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
    assert " | N/A | " in summary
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
    output = tmp_path / "report"
    monkeypatch.setattr(sys, "argv", [
        "nightly", "--commit", "test-commit", "--results-dir", str(results), "--output-dir", str(output),
    ])

    assert nightly_baseline.main() == 0
    row = json.loads((output / "baseline.json").read_text())["matrix"][0]
    assert row["stop_after_fault"]["status"] == "not_applicable"
    assert row["gnss_observations"] == {
        "dropped": 0, "delayed": 10, "released_delayed": 10, "first_release_delay_s": 1.05,
        "effect_to_normal_s": 11.0, "removal_to_normal_s": 1.2, "mrm_changes_during_effect_to_normal": 2,
    }
    assert "| shinjuku_gnss_delay | autoware-a (c200559) | 0 | 10 / 10 | 1.05 | 11.0 | 1.2 | 2 |" in (
        output / "baseline.md"
    ).read_text()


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
