#!/usr/bin/env python3
"""Verify submitted simulation evidence according to DriveGuard CI designs.

Validates:
1. Presence of required files (result.json, scenario.yaml, logs/autoware.log, logs/awsim.log).
2. Non-empty log and artifact files.
3. Schema and values of result.json.
4. Agreement between run_id, directory name, and scenario name.
5. Scenario-aware log error scanning (catching crashes, core dumps, unhandled exceptions during run).
"""

import argparse
from datetime import datetime, timezone
import json
import re
import subprocess
import sys
from pathlib import Path

# Valid verdicts from runner.py Verdict enum and design document
VALID_VERDICTS = {
    "pass",
    "fail_timeout",
    "fail_stuck",
    "fail_off_goal",
    "fail_route_lost",
    "fail_no_stop",
    "no_sim_data",
    "aborted",
    "error",
    # Uppercase aliases from design document
    "PASSED",
    "FAILED",
    "INVALID",
    "NOT_READY",
}

# Timestamp patterns:
# 1. Design doc Section 3 UTC format: YYYYMMDDTHHMMSSZ
# 2. Existing runner format: YYYYMMDD-HHMMSS
UTC_TIMESTAMP_PATTERN = re.compile(r"^\d{8}T\d{6}Z$")
RUNNER_TIMESTAMP_PATTERN = re.compile(r"^\d{8}-\d{6}$")

# Fatal error patterns in logs that indicate an uncontrolled process crash during run
FATAL_LOG_PATTERNS = [
    (re.compile(r"Segmentation fault", re.IGNORECASE), "Segmentation fault"),
    (re.compile(r"core dumped", re.IGNORECASE), "Core dumped"),
    (re.compile(r"Fatal Python error", re.IGNORECASE), "Fatal Python error"),
    (re.compile(r"CUDA out of memory", re.IGNORECASE), "CUDA Out of Memory"),
    (re.compile(r"terminate called after throwing an instance", re.IGNORECASE), "Unhandled C++ exception"),
    (re.compile(r"Traceback \(most recent call last\):"), "Unhandled Python traceback"),
]

SHUTDOWN_SIGNAL_PATTERN = re.compile(r"signal_handler\(SIGINT/SIGTERM\)|sending signal 'SIGINT'|Shutting down Autoware")


def extract_scenario_name(scenario_path: Path) -> str:
    """Extract the scenario name without requiring external YAML libraries."""
    for line in scenario_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("name:") and not line.startswith("#"):
            return line.split(":", 1)[1].strip().strip("'\"")
    return ""


def scan_log_file(log_path: Path) -> list:
    """Scan a process log for fatal crashes and critical anomalies.

    Distinguishes between crashes during active drive vs teardown artifacts on SIGINT.
    Returns list of dicts: {"file": str, "line": int, "desc": str, "text": str, "in_shutdown": bool}
    """
    findings = []
    if not log_path.exists():
        return findings

    in_shutdown = False
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            for line_no, line in enumerate(f, start=1):
                if SHUTDOWN_SIGNAL_PATTERN.search(line):
                    in_shutdown = True
                for pattern, desc in FATAL_LOG_PATTERNS:
                    if pattern.search(line):
                        findings.append({
                            "file": log_path.name,
                            "line": line_no,
                            "desc": desc,
                            "text": line.strip()[:140],
                            "in_shutdown": in_shutdown,
                        })
    except OSError as e:
        findings.append({
            "file": log_path.name,
            "line": 0,
            "desc": "Read Error",
            "text": f"Failed to read log file: {e}",
            "in_shutdown": False,
        })
    return findings


def verify_run_directory(run_dir: Path, strict_timestamps: bool = False) -> tuple:
    """Verify an individual run evidence directory.

    Returns:
        (errors: list, warnings: list, info: dict)
    """
    errors = []
    warnings = []
    info = {"run_id": run_dir.name, "path": str(run_dir)}

    if not run_dir.is_dir():
        return [f"Not a directory: {run_dir}"], [], info

    # 1. Check required files
    result_path = run_dir / "result.json"
    scenario_path = run_dir / "scenario.yaml"
    logs_dir = run_dir / "logs"

    if not result_path.exists():
        errors.append(f"Missing required file: {result_path}")
    if not scenario_path.exists():
        errors.append(f"Missing required file: {scenario_path}")
    if not logs_dir.is_dir():
        errors.append(f"Missing required logs directory: {logs_dir}")

    # Check for empty files
    for req_file in (result_path, scenario_path):
        if req_file.exists() and req_file.stat().st_size == 0:
            errors.append(f"File is empty: {req_file}")

    # Check logs
    autoware_log = logs_dir / "autoware.log"
    awsim_log = logs_dir / "awsim.log"

    for log_file in (autoware_log, awsim_log):
        if not log_file.exists():
            warnings.append(f"Expected process log not found: {log_file}")
        elif log_file.stat().st_size == 0:
            warnings.append(f"Log file is empty: {log_file}")

    # 2. Check result.json schema and consistency
    if result_path.exists() and result_path.stat().st_size > 0:
        try:
            with open(result_path, "r", encoding="utf-8") as f:
                result_data = json.load(f)
        except Exception as e:
            errors.append(f"Failed to parse result.json as valid JSON: {e}")
            result_data = None

        if isinstance(result_data, dict):
            # Check required fields
            required_keys = ["run_id", "scenario", "verdict", "mode"]
            for k in required_keys:
                if k not in result_data:
                    errors.append(f"result.json missing required key '{k}'")

            run_id = result_data.get("run_id", "")
            scenario_name = result_data.get("scenario", "")
            verdict = result_data.get("verdict", "")
            mode = result_data.get("mode", "")

            info["scenario"] = scenario_name
            info["verdict"] = verdict
            info["mode"] = mode

            # Agreement with directory name
            if run_id != run_dir.name:
                errors.append(
                    f"run_id mismatch: result.json has '{run_id}' but directory is '{run_dir.name}'"
                )

            # Check verdict
            if verdict not in VALID_VERDICTS:
                errors.append(f"Unrecognized verdict '{verdict}' in result.json")

            # Check mode
            if mode not in ("launch", "attach"):
                warnings.append(f"Unrecognized execution mode '{mode}' in result.json")

            # Timestamp format check
            parts = run_dir.name.split("_", 1)
            ts_str = parts[0]
            if UTC_TIMESTAMP_PATTERN.match(ts_str):
                info["timestamp_format"] = "UTC (YYYYMMDDTHHMMSSZ)"
            elif RUNNER_TIMESTAMP_PATTERN.match(ts_str):
                info["timestamp_format"] = "Local (YYYYMMDD-HHMMSS)"
                msg = (
                    f"Timestamp '{ts_str}' uses local time format. "
                    "DriveGuard CI design Section 3 recommends UTC format (YYYYMMDDTHHMMSSZ)."
                )
                if strict_timestamps:
                    errors.append(msg)
                else:
                    warnings.append(msg)
            else:
                warnings.append(f"Run directory timestamp '{ts_str}' does not match standard formats")

            # Agreement with scenario.yaml
            if scenario_path.exists() and scenario_path.stat().st_size > 0:
                yaml_scenario = extract_scenario_name(scenario_path)
                if yaml_scenario and yaml_scenario != scenario_name:
                    errors.append(
                        f"Scenario name mismatch: result.json has '{scenario_name}' but "
                        f"scenario.yaml defines '{yaml_scenario}'"
                    )

            # Check readiness.json if present
            readiness_path = run_dir / "readiness.json"
            if readiness_path.exists():
                try:
                    with open(readiness_path, "r", encoding="utf-8") as f:
                        readiness_data = json.load(f)
                    info["readiness"] = readiness_data.get("status", "UNKNOWN")
                except Exception as e:
                    warnings.append(f"Malformed readiness.json: {e}")

    # 3. Log scanning for crashes
    if logs_dir.is_dir():
        for log_file in (autoware_log, awsim_log):
            log_findings = scan_log_file(log_file)
            for finding in log_findings:
                msg = f"{finding['file']}:{finding['line']}: {finding['desc']} -> {finding['text']}"
                if finding["in_shutdown"]:
                    # Teardown artifacts are noted as findings for reviewer awareness
                    warnings.append(f"Teardown exception: {msg}")
                else:
                    # Active drive crashes before shutdown
                    if info.get("verdict") in ("pass", "PASSED"):
                        errors.append(f"Crash during active drive: {msg}")
                    else:
                        warnings.append(f"Process error logged: {msg}")

    return errors, warnings, info


def required_process_log_errors(run_dir):
    errors = []
    for name in ("autoware.log", "awsim.log"):
        log = run_dir / "logs" / name
        if not log.is_file() or log.stat().st_size == 0:
            errors.append(f"Passing evidence requires a non-empty {name}.")
    return errors


def verify_nested_run_directory(path, strict_timestamps=False):
    errors, warnings, info = verify_run_directory(path, strict_timestamps)
    if info.get("mode") == "launch" and info.get("verdict") in ("pass", "PASSED"):
        errors.extend(required_process_log_errors(path))
    return errors, warnings, info


def verify_evidence_directory(path, strict_timestamps=False):
    if path.name != "driveguard_config_compare":
        return verify_run_directory(path, strict_timestamps)

    repo = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(repo), str(repo / "driveguard_scenario_runner")]
    try:
        from driveguard_config_compare.evidence_gate import verify_collection
    except ImportError as exc:
        return [f"Comparison evidence validator unavailable: {exc}"], [], {"path": str(path)}
    return verify_collection(path, verify_nested_run_directory, strict_timestamps)


REPO_ROOT = Path(__file__).resolve().parents[1]
SIMULATION_PATHS = (
    "driveguard_scenario_runner/driveguard_scenario_runner/",
    "driveguard_scenario_runner/scenarios/",
    "driveguard_scenario_runner/run.sh",
    "driveguard_scenario_runner/package.xml",
    "driveguard_scenario_runner/setup.py",
    "driveguard_scenario_runner/setup.cfg",
    "integration/",
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO_ROOT, text=True).strip()


def latest_scenario_runs(results_dir, scenarios_dir):
    scenarios = [extract_scenario_name(path) for path in sorted(scenarios_dir.glob("*.yaml"))]
    if not scenarios or "" in scenarios or len(scenarios) != len(set(scenarios)):
        raise ValueError(f"Expected scenario YAML files with unique names in {scenarios_dir}")
    candidates = {name: [] for name in scenarios}
    comparison_runs = results_dir / "driveguard_config_compare" / "run-evidence"
    for path in (*results_dir.glob("*"), *comparison_runs.glob("*/*/*")):
        timestamp, _, scenario = path.name.partition("_")
        if not path.is_dir() or scenario not in candidates:
            continue
        if UTC_TIMESTAMP_PATTERN.fullmatch(timestamp):
            time = datetime.strptime(timestamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        elif RUNNER_TIMESTAMP_PATTERN.fullmatch(timestamp):
            time = datetime.strptime(timestamp, "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
        else:
            continue
        try:
            result = json.loads((path / "result.json").read_text(encoding="utf-8"))
            started_at = datetime.fromisoformat(result["started_at"])
            if started_at.tzinfo is not None:
                time = started_at
        except (OSError, ValueError, TypeError, KeyError):
            pass  # Keep incomplete runs eligible so a broken newest run fails validation.
        candidates[scenario].append((time, path))
    return {
        name: max(runs)[1] if runs else None for name, runs in candidates.items()
    }


def utc_date(timestamp):
    time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if time.utcoffset() is None:
        raise ValueError("timestamp has no time zone")
    return time.astimezone(timezone.utc).date()


def fresh_evidence_errors(run_dir, info, added_results, opened_date):
    result_path = (run_dir / "result.json").resolve()
    if not result_path.is_relative_to(REPO_ROOT):
        return ["Fresh evidence must be inside the repository."]
    path = result_path.relative_to(REPO_ROOT).as_posix()
    if path not in added_results:
        return ["Add a new passing run for this scenario to the PR."]
    if info.get("mode") != "launch":
        return ["Fresh PR evidence must use launch mode."]
    result_path = run_dir / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    versions = result.get("versions")
    if not isinstance(versions, dict):
        return ["Fresh evidence must record the DriveGuard and Autoware Git revisions."]
    autoware_revision = versions.get("autoware")
    if not isinstance(autoware_revision, str) or not re.fullmatch(r"[0-9a-f]{7,40}", autoware_revision):
        return ["Fresh evidence must record the Autoware Git revision."]
    revision = versions.get("driveguard")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{7,40}", revision):
        return ["Fresh evidence must record the DriveGuard Git revision."]
    started_at = result.get("started_at")
    try:
        run_date = utc_date(started_at) if isinstance(started_at, str) else None
    except ValueError:
        run_date = None
    if run_date is None:
        return ["Fresh evidence must record started_at with a time zone."]
    if run_date < opened_date:
        return [f"Run this scenario on or after the PR opening date ({opened_date} UTC)."]
    return []


def main():
    parser = argparse.ArgumentParser(
        description="Verify submitted simulation evidence against DriveGuard quality gates."
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=Path("results"),
        help="Path to results directory (default: results)",
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="Path to a specific run directory to check",
    )
    parser.add_argument(
        "--strict-timestamps",
        action="store_true",
        help="Enforce UTC timestamp format (YYYYMMDDTHHMMSSZ) strictly as an error",
    )
    parser.add_argument("--latest", action="store_true", help="Require the newest result for every scenario to pass")
    parser.add_argument("--pr-base", help="Require fresh evidence if simulation files differ from this base commit")
    parser.add_argument("--pr-opened-at", help="PR opening timestamp with time zone")
    parser.add_argument("--scenarios-dir", type=Path, default=REPO_ROOT / "driveguard_scenario_runner/scenarios")
    args = parser.parse_args()
    if args.run_dir and (args.latest or args.pr_base):
        parser.error("--run-dir cannot be combined with --latest or --pr-base")

    if args.pr_opened_at and not args.pr_base:
        parser.error("--pr-opened-at requires --pr-base")

    latest = args.latest or args.pr_base is not None
    require_fresh = args.pr_base is not None and bool(
        git("diff", "--name-only", args.pr_base, "HEAD", "--", *SIMULATION_PATHS)
    )
    added_results = set()
    opened_date = None
    if require_fresh:
        if not args.pr_opened_at:
            parser.error("--pr-opened-at is required when simulation files changed")
        try:
            opened_date = utc_date(args.pr_opened_at)
        except ValueError:
            parser.error("--pr-opened-at must be an ISO 8601 timestamp with a time zone")
        print("Simulation files changed. Requiring fresh launch evidence for every scenario.")
        print(f"Minimum run date: {opened_date} UTC")
        added_results = set(
            git("diff", "--diff-filter=A", "--name-only", args.pr_base, "HEAD", "--", "results/").splitlines()
        )

    target_dirs = []
    missing = []
    if latest:
        for name, run in latest_scenario_runs(args.results_dir, args.scenarios_dir).items():
            if run is None:
                missing.append(name)
                print(f"Missing simulation evidence for {name}.")
            else:
                target_dirs.append(run)
    elif args.run_dir:
        target_dirs.append(args.run_dir)
    elif args.results_dir.is_dir():
        for path in sorted(args.results_dir.iterdir()):
            if not path.is_dir():
                continue
            timestamp = path.name.split("_", 1)[0]
            if (path.name == "driveguard_config_compare"
                    or UTC_TIMESTAMP_PATTERN.fullmatch(timestamp)
                    or RUNNER_TIMESTAMP_PATTERN.fullmatch(timestamp)
                    or any((path / artifact).exists() for artifact in ("result.json", "scenario.yaml", "logs"))):
                target_dirs.append(path)

    regression_dirs = set(target_dirs) if latest else set()
    if latest:
        collection = args.results_dir / "driveguard_config_compare"
        if collection.exists():
            target_dirs.append(collection)
    if not args.run_dir:
        qualification = args.results_dir / "qualification"
        if qualification.is_dir():
            target_dirs.extend(sorted(path for path in qualification.iterdir() if path.is_dir()))

    if not target_dirs:
        print(f"No run directories found to verify in '{args.results_dir}'.")
        return 1 if missing else 0

    print(f"Found {len(target_dirs)} simulation run(s) to verify.\n" + "=" * 60)

    total_errors = len(missing)
    total_warnings = 0

    for run_dir in target_dirs:
        print(f"\nVerifying run: {run_dir.name}")
        errors, warnings, info = verify_evidence_directory(
            run_dir, strict_timestamps=args.strict_timestamps
        )

        if run_dir in regression_dirs:
            expected = run_dir.name.partition("_")[2]
            if info.get("scenario") != expected:
                errors.append(f"Expected evidence for scenario {expected}.")
            if info.get("verdict") not in ("pass", "PASSED"):
                errors.append("The latest run must have a passing verdict.")
            errors.extend(required_process_log_errors(run_dir))
        if require_fresh and run_dir in regression_dirs and not errors:
            errors.extend(fresh_evidence_errors(run_dir, info, added_results, opened_date))

        print(f"  Scenario: {info.get('scenario', 'UNKNOWN')}")
        print(f"  Verdict:  {info.get('verdict', 'UNKNOWN')}")
        print(f"  Mode:     {info.get('mode', 'UNKNOWN')}")
        if "runs_checked" in info:
            print(f"  Nested evidence: {info['runs_checked']} runs, {info['reports_checked']} comparisons")
        if "timestamp_format" in info:
            print(f"  Format:   {info['timestamp_format']}")

        if errors:
            print("  ERRORS:")
            for err in errors:
                print(f"    - ❌ {err}")
        if warnings:
            print("  WARNINGS / FINDINGS:")
            for warn in warnings:
                print(f"    - ⚠️ {warn}")

        if not errors and not warnings:
            print("  ✅ Evidence verified cleanly (all checks passed)")

        total_errors += len(errors)
        total_warnings += len(warnings)

    print("\n" + "=" * 60)
    print(f"Summary: {len(target_dirs)} run(s) checked, {total_errors} error(s), {total_warnings} warning(s)")

    if total_errors > 0:
        print("❌ Evidence verification FAILED.")
        return 1

    print("✅ Evidence verification PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
