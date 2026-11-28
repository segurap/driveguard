import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from ci import verify_pr_evidence as verifier


def write_run(results, name, stamp, verdict="pass", revision=None, started_at=None):
    run = results / f"{stamp}_{name}"
    run.mkdir(parents=True)
    (run / "scenario.yaml").write_text(f"name: {name}\n")
    (run / "result.json").write_text(json.dumps({
        "run_id": run.name, "scenario": name, "mode": "launch", "verdict": verdict,
        "started_at": started_at,
        "versions": {"driveguard": revision, "autoware": "abcdef0"},
    }))
    (run / "logs").mkdir()
    for process in ("autoware", "awsim"):
        (run / "logs" / f"{process}.log").write_text("started\n")
    return run


@pytest.mark.parametrize("name,missing", [("awsim.log", True), ("autoware.log", False)])
def test_passing_unreferenced_nested_launch_requires_process_logs(tmp_path, name, missing):
    source = Path(verifier.__file__).resolve().parents[1] / "results/driveguard_config_compare"
    collection = tmp_path / source.name
    shutil.copytree(source, collection)
    extra = write_run(collection / "run-evidence/extra/baseline", "baseline", "20261128T160000Z")
    errors, _, _ = verifier.verify_evidence_directory(collection)
    assert errors == []

    log = extra / "logs" / name
    if missing:
        log.unlink()
    else:
        log.write_bytes(b"")

    errors, _, _ = verifier.verify_evidence_directory(collection)
    assert len(errors) == 1
    assert extra.name in errors[0] and f"Passing evidence requires a non-empty {name}." in errors[0]


def test_latest_does_not_fall_back_to_older_pass(tmp_path, monkeypatch, capsys):
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    for name in ("baseline", "fault"):
        (scenarios / f"{name}.yaml").write_text(f"name: {name}\n")
    results = tmp_path / "results"
    write_run(results, "baseline", "20261112-120000")
    nested = results / "driveguard_config_compare/run-evidence/stack/baseline"
    latest = write_run(nested, "baseline", "20261113T120000Z", "fail_timeout")
    monkeypatch.setattr(sys, "argv", [
        "verifier", "--latest", "--scenarios-dir", str(scenarios), "--results-dir", str(results),
    ])
    assert verifier.main() == 1
    report = capsys.readouterr().out
    assert "Missing simulation evidence for fault." in report
    assert latest.name in report
    assert "The latest run must have a passing verdict." in report


def test_fresh_evidence_requires_new_run_on_or_after_pr_opening_date(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(verifier, "REPO_ROOT", tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    runtime = tmp_path / "integration/patch"
    runtime.parent.mkdir()
    runtime.write_text("original\n")
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    (scenarios / "baseline.yaml").write_text("name: baseline\n")
    git("add", ".")
    git("commit", "-qm", "Original runtime")
    original = git("rev-parse", "HEAD")
    runtime.write_text("updated\n")
    git("commit", "-qam", "Updated runtime")
    results = tmp_path / "results"
    stale = write_run(
        results, "baseline", "20261112-150000", revision=original, started_at="2026-11-12T15:00:00-08:00",
    )
    fresh = write_run(
        results, "baseline", "20261112-170000", revision=original, started_at="2026-11-12T17:00:00-08:00",
    )
    git("add", ".")
    git("commit", "-qm", "Commit evidence")

    info = {"mode": "launch", "scenario": "baseline"}
    added = {(run / "result.json").relative_to(tmp_path).as_posix() for run in (stale, fresh)}
    cutoff = date(2026, 11, 13)
    assert verifier.fresh_evidence_errors(fresh, info, set(), cutoff)
    assert verifier.fresh_evidence_errors(stale, info, added, cutoff)
    assert verifier.fresh_evidence_errors(fresh, {"mode": "attach"}, added, cutoff)
    assert verifier.fresh_evidence_errors(fresh, info, added, cutoff) == []
    result_path = fresh / "result.json"
    result = json.loads(result_path.read_text())
    result["started_at"] = "2026-11-13T01:00:00"
    result_path.write_text(json.dumps(result))
    assert verifier.fresh_evidence_errors(fresh, info, added, cutoff) == [
        "Fresh evidence must record started_at with a time zone.",
    ]
    git("restore", str(result_path))

    monkeypatch.setattr(sys, "argv", [
        "verifier", "--pr-base", original, "--pr-opened-at", "2026-11-13T18:00:00Z",
        "--scenarios-dir", str(scenarios), "--results-dir", str(results),
    ])
    assert verifier.main() == 0
    assert "Minimum run date: 2026-11-13 UTC" in capsys.readouterr().out
