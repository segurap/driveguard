import json
import subprocess
import sys

from ci import verify_pr_evidence as verifier


def write_run(results, name, stamp, verdict="pass", revision=None):
    run = results / f"{stamp}_{name}"
    run.mkdir(parents=True)
    (run / "scenario.yaml").write_text(f"name: {name}\n")
    (run / "result.json").write_text(json.dumps({
        "run_id": run.name, "scenario": name, "mode": "launch", "verdict": verdict,
        "versions": {"driveguard": revision, "autoware": "abcdef0"},
    }))
    (run / "logs").mkdir()
    for process in ("autoware", "awsim"):
        (run / "logs" / f"{process}.log").write_text("started\n")
    return run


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


def test_fresh_evidence_requires_a_new_run_at_matching_runtime_revision(tmp_path, monkeypatch, capsys):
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
    matching = git("rev-parse", "HEAD")
    results = tmp_path / "results"
    stale = write_run(results, "baseline", "20261112-120000", revision=original)
    fresh = write_run(results, "baseline", "20261113T120000Z", revision=matching)
    git("add", ".")
    git("commit", "-qm", "Commit evidence")

    info = {"mode": "launch", "scenario": "baseline"}
    added = {(run / "result.json").relative_to(tmp_path).as_posix() for run in (stale, fresh)}
    assert verifier.fresh_evidence_errors(fresh, info, set())
    assert verifier.fresh_evidence_errors(stale, info, added)
    assert verifier.fresh_evidence_errors(fresh, {"mode": "attach"}, added)
    assert verifier.fresh_evidence_errors(fresh, info, added) == []

    monkeypatch.setattr(sys, "argv", [
        "verifier", "--pr-base", original, "--scenarios-dir", str(scenarios), "--results-dir", str(results),
    ])
    assert verifier.main() == 0
    assert "Requiring fresh launch evidence" in capsys.readouterr().out
