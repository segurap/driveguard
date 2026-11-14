"""Compare two runs from the two supported stack configurations (FR-13, FR-14).

Usage: compare_runs <run_dir_a> <run_dir_b> [--output-dir DIR]

Checks that the two runs were executed under equivalent test conditions, flags
mismatched or non-comparable conditions, and writes a machine-readable
comparison.json plus a human-readable comparison.md scorecard.

Exit codes: 0 = comparison produced and conditions are equivalent,
2 = conditions are not comparable or a run directory could not be read.
Run validity (UC-04 A2): runs with verdict error/aborted stay in the report but
are excluded from the metric comparison.
"""
import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import yaml

BLOCKING = "blocking"
WARNING = "warning"
INFO = "info"

# Simulator/map identity must match for runs to be comparable (FR-13).
SIM_PIN_KEYS = ("AWSIM_URL", "AWSIM_SHA256", "MAP_URL", "MAP_SHA256")
INVALID_VERDICTS = ("error", "aborted")

METRIC_ROWS = (
    # (result section, key, unit)
    ("metrics", "drive_sim_time_s", "s"),
    ("metrics", "distance_traveled_m", "m"),
    ("metrics", "max_speed_mps", "m/s"),
    ("metrics", "final_distance_to_goal_m", "m"),
    ("fault_score", "time_to_stop_s", "s"),
    ("fault_score", "distance_after_fault_m", "m"),
)

UNSEEDED_TRAFFIC_CAVEAT = (
    "AWSIM traffic is not seeded, so other vehicles differ between runs; "
    "single-run metric differences include that noise."
)


class ComparisonError(RuntimeError):
    pass


def load_run(run_dir) -> dict:
    run_dir = Path(run_dir)
    try:
        result = json.loads((run_dir / "result.json").read_text())
        scenario = yaml.safe_load((run_dir / "scenario.yaml").read_text())
    except (OSError, ValueError, yaml.YAMLError) as e:
        raise ComparisonError(f"{run_dir}: {type(e).__name__}: {e}") from e
    return {"dir": str(run_dir), "result": result, "scenario": scenario}


def _finding(severity, field, a, b, message) -> dict:
    return {"severity": severity, "field": field, "a": a, "b": b, "message": message}


def stack_identity(result) -> dict:
    stack = result.get("stack") or {}
    return {
        "name": stack.get("name"),
        "autoware_commit": stack.get("autoware_commit") or (result.get("versions") or {}).get("autoware"),
    }


def check_equivalence(a, b) -> list:
    """Equivalence findings between two loaded runs; blocking ones prevent comparison."""
    findings = []
    ra, rb = a["result"], b["result"]

    if a["scenario"] != b["scenario"]:
        different = sorted(
            key for key in set(a["scenario"]) | set(b["scenario"])
            if a["scenario"].get(key) != b["scenario"].get(key)
        )
        findings.append(_finding(BLOCKING, "scenario", a["scenario"].get("name"), b["scenario"].get("name"),
                                 f"scenario definitions differ in: {', '.join(different)}"))
    if ra.get("mode") != rb.get("mode"):
        findings.append(_finding(BLOCKING, "mode", ra.get("mode"), rb.get("mode"),
                                 "one run launched the stack and the other attached"))

    pins_a = (ra.get("versions") or {}).get("pins") or {}
    pins_b = (rb.get("versions") or {}).get("pins") or {}
    for key in SIM_PIN_KEYS:
        if pins_a.get(key) != pins_b.get(key):
            findings.append(_finding(BLOCKING, f"pins.{key}", pins_a.get(key), pins_b.get(key),
                                     "simulator/map pin differs"))

    fault_a = (ra.get("fault") or {})
    fault_b = (rb.get("fault") or {})
    for key in ("type", "target", "start_after_s", "duration_s", "delay_s", "max_time_to_stop_s"):
        if fault_a.get(key) != fault_b.get(key):
            findings.append(_finding(BLOCKING, f"fault.{key}", fault_a.get(key), fault_b.get(key),
                                     "fault configuration differs"))

    sa, sb = stack_identity(ra), stack_identity(rb)
    if sa["autoware_commit"] is None and sb["autoware_commit"] is None and (
            sa["name"] is None or sb["name"] is None):
        findings.append(_finding(BLOCKING, "stack", sa, sb,
                                 "cannot identify the stack configuration of each run"))
    elif sa == sb:
        findings.append(_finding(BLOCKING, "stack", sa, sb,
                                 "both runs used the same stack configuration; not a configuration comparison"))

    da = (ra.get("versions") or {}).get("driveguard")
    db = (rb.get("versions") or {}).get("driveguard")
    if da != db:
        findings.append(_finding(WARNING, "versions.driveguard", da, db,
                                 "runs were produced by different DriveGuard revisions"))
    for run, result in (("a", ra), ("b", rb)):
        if result.get("verdict") in INVALID_VERDICTS:
            findings.append(_finding(WARNING, f"verdict.{run}", result.get("verdict"), result.get("reason"),
                                     f"run {run} is {result.get('verdict')} and is excluded from metric comparison"))
    return findings


def metric_rows(ra, rb) -> list:
    rows = []
    for section, key, unit in METRIC_ROWS:
        va = (ra.get(section) or {}).get(key)
        vb = (rb.get(section) or {}).get(key)
        if va is None and vb is None:
            continue
        delta = round(vb - va, 3) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else None
        rows.append({"metric": key, "unit": unit, "a": va, "b": vb, "b_minus_a": delta})
    return rows


def build_comparison(a, b) -> dict:
    ra, rb = a["result"], b["result"]
    findings = check_equivalence(a, b)
    comparable = not any(f["severity"] == BLOCKING for f in findings)
    both_valid = all(r.get("verdict") not in INVALID_VERDICTS for r in (ra, rb))
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "comparable": comparable,
        "runs": {
            key: {
                "run_id": r.get("run_id"),
                "dir": run["dir"],
                "stack": stack_identity(r) | {"full": r.get("stack")},
                "verdict": r.get("verdict"),
                "reason": r.get("reason"),
                "valid": r.get("verdict") not in INVALID_VERDICTS,
            }
            for key, run, r in (("a", a, ra), ("b", b, rb))
        },
        "findings": findings,
        "metrics": metric_rows(ra, rb) if comparable and both_valid else [],
        "caveats": [UNSEEDED_TRAFFIC_CAVEAT],
    }


def _format(value):
    return "n/a" if value is None else value


def render_markdown(comparison) -> str:
    runs = comparison["runs"]
    lines = [
        "# Configuration comparison",
        "",
        f"Generated: {comparison['generated_at']}",
        f"Comparable: **{'yes' if comparison['comparable'] else 'NO'}**",
        "",
        "| | Config A | Config B |",
        "| --- | --- | --- |",
        f"| Run | `{_format(runs['a']['run_id'])}` | `{_format(runs['b']['run_id'])}` |",
        f"| Stack | {_format(runs['a']['stack']['name'])} | {_format(runs['b']['stack']['name'])} |",
        f"| Autoware commit | {_format(runs['a']['stack']['autoware_commit'])} "
        f"| {_format(runs['b']['stack']['autoware_commit'])} |",
        f"| Verdict | {_format(runs['a']['verdict'])} | {_format(runs['b']['verdict'])} |",
        f"| Reason | {_format(runs['a']['reason'])} | {_format(runs['b']['reason'])} |",
        "",
    ]
    if comparison["metrics"]:
        lines += ["## Metrics", "", "| Metric | Unit | Config A | Config B | B - A |", "| --- | --- | --- | --- | --- |"]
        lines += [
            f"| {m['metric']} | {m['unit']} | {_format(m['a'])} | {_format(m['b'])} | {_format(m['b_minus_a'])} |"
            for m in comparison["metrics"]
        ]
        lines.append("")
    else:
        lines += ["## Metrics", "", "No metric comparison: conditions are not comparable or a run is invalid.", ""]
    if comparison["findings"]:
        lines += ["## Findings", ""]
        lines += [f"- **{f['severity']}** `{f['field']}`: {f['message']} (A: {_format(f['a'])}, B: {_format(f['b'])})"
                  for f in comparison["findings"]]
        lines.append("")
    lines += ["## Caveats", ""] + [f"- {c}" for c in comparison["caveats"]] + [""]
    return "\n".join(lines)


def write_atomically(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_a", type=Path, help="run directory for configuration A")
    parser.add_argument("run_b", type=Path, help="run directory for configuration B")
    parser.add_argument("--output-dir", type=Path, default=Path("."),
                        help="where to write comparison.json and comparison.md (default: .)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    try:
        comparison = build_comparison(load_run(args.run_a), load_run(args.run_b))
    except ComparisonError as e:
        print(f"Cannot compare: {e}", file=sys.stderr)
        return 2

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_atomically(args.output_dir / "comparison.json", json.dumps(comparison, indent=2) + "\n")
    write_atomically(args.output_dir / "comparison.md", render_markdown(comparison))
    print(f"Comparison: {args.output_dir / 'comparison.md'}")
    if not comparison["comparable"]:
        blocking = [f for f in comparison["findings"] if f["severity"] == BLOCKING]
        for f in blocking:
            print(f"NOT COMPARABLE: {f['field']}: {f['message']}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
