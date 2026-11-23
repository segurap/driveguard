import json
import sys

from ci import nightly_baseline


def test_nightly_selects_latest_per_variant_and_reports_fake_coverage(tmp_path, monkeypatch):
    results = tmp_path / "results"
    archive = results / "driveguard_config_compare" / "run-evidence"
    for parent, stamp, profile, commit, verdict in (
        (results, "20261112-010000", "stack-a", "aabbccd", "pass"),
        (archive / "stack-a" / "baseline", "20261113-010000", "stack-a", "aabbccd", "fail_timeout"),
        (archive / "stack-b" / "baseline", "20261112-010000", "stack-b", "ddeeff0", "pass"),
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
    assert report["comparisons"][0]["comparable"] is False
    assert not report["comparisons"][0]["metrics"]
    summary = (output / "baseline.md").read_text()
    assert "Fake Autoware tests only: **75.0% statement coverage**" in summary
    assert "**50.0% branch coverage**" in summary
