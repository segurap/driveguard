import json

import pytest

from driveguard_scenario_runner import report


def test_report_distinguishes_outcome_verdict_and_observed_abort(tmp_path):
    result = {
        "run_id": "example",
        "outcome": "aborted",
        "verdict": "aborted",
        "abort": {"outcome": "stopped"},
    }
    markdown = report.render(result, tmp_path)
    assert "- Outcome: aborted" in markdown
    assert "- Verdict: aborted" in markdown
    assert '## Operator abort\n\n```json\n{\n  "outcome": "stopped"' in markdown
    result.update(outcome="invalid", verdict="no_sim_data", abort=None)
    markdown = report.render(result, tmp_path)
    assert "- Outcome: invalid" in markdown
    assert "- Verdict: no_sim_data" in markdown
    assert "## Operator abort" not in markdown


@pytest.mark.parametrize("verdict,outcome", [
    ("pass", "passed"),
    ("fail_stuck", "failed"),
    ("no_sim_data", "invalid"),
    ("aborted", "aborted"),
    ("future_verdict", "Not recorded"),
])
def test_report_maps_archived_verdict_to_outcome(tmp_path, verdict, outcome):
    markdown = report.render({"run_id": "archived", "verdict": verdict}, tmp_path)
    assert f"- Outcome: {outcome}\n" in markdown
    assert f"- Verdict: {verdict}\n" in markdown


def test_report_preserves_explicit_outcome(tmp_path):
    markdown = report.render({"run_id": "recorded", "verdict": "pass", "outcome": "invalid"}, tmp_path)
    assert "- Outcome: invalid\n" in markdown


def test_report_explains_unavailable_metrics(tmp_path, capsys):
    result = {"run_id": "example", "metrics": {"max_speed_mps": 4}}
    (tmp_path / "result.json").write_text(json.dumps(result), encoding="utf-8")
    output = tmp_path / "report"

    assert report.main([str(tmp_path), "--output-dir", str(output)]) == 0

    markdown = (output / "run-report.md").read_text(encoding="utf-8")
    assert markdown == capsys.readouterr().out
    assert "| max_speed_mps | 4 | m/s |" in markdown
    assert "- `distance_traveled_m` (No value was recorded for this run.)" in markdown
    assert "time_to_stop_s" not in markdown


@pytest.mark.parametrize("section", ["metrics", "fault_score"])
@pytest.mark.parametrize("value", [[], "invalid"])
def test_report_rejects_non_object_metric_sections(tmp_path, capsys, section, value):
    source = tmp_path / "result.json"
    original = json.dumps({"run_id": "example", section: value})
    source.write_text(original, encoding="utf-8")
    output = tmp_path / "report"

    assert report.main([str(tmp_path), "--output-dir", str(output)]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"Cannot read run evidence: {section} must be a JSON object or null" in captured.err
    assert not output.exists()
    assert source.read_text(encoding="utf-8") == original
