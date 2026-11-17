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

# Descriptive metadata for the two committed profiles. Component references
# come from driveguard-env's corresponding source lockfiles, not runtime probes.
CONFIGURATION_DESCRIPTIONS = {
    'c2005594240cc60d7e143f4ddbbb5d266a8ee019': {
        'label': 'Autoware snapshot c200559',
        'role': 'Reference team configuration',
        'release': 'Pinned reference snapshot: Core 1.9.0, Universe 0.52.1, Launch 0.52.0; no overall release tag asserted',
        'core': '1.9.0 (f25f83c632c1984ec276c894c41857d4abc0dad8)',
        'universe': '0.52.1 (02a589200c1af644ca4b4cb3ed98695b4b62118b)',
        'launch': '0.52.0 (f942598d44b5769353167c76b784323d5c14c8c7)',
        'pins': 'driveguard-env/pins.env',
        'lockfile': 'driveguard-env/autoware.lock.repos',
    },
    '5b27e88e84683deb4afaf0aa917f80082a608871': {
        'label': 'Autoware 1.8.0',
        'role': 'Second configuration, based on an older Autoware release',
        'release': 'Autoware 1.8.0',
        'core': '1.8.0', 'universe': '0.51.0', 'launch': '0.51.0',
        'pins': 'driveguard-env/pins-b.env',
        'lockfile': 'driveguard-env/autoware-b.lock.repos',
    },
}


def configuration_description(stack):
    actual = stack.get('autoware_commit') or ''
    expected = (stack.get('full') or {}).get('expected_commit') or actual
    for commit, description in CONFIGURATION_DESCRIPTIONS.items():
        if len(actual) >= 7 and commit.startswith(actual) and len(expected) >= 7 and commit.startswith(expected):
            return {'commit': commit, **description}
    return {'commit': actual or 'Not recorded', 'role': 'Autoware configuration recorded by this run',
            'release': 'Unregistered snapshot; no release/component versions inferred',
            'core': 'Not identified', 'universe': 'Not identified', 'launch': 'Not identified',
            'pins': 'See original run metadata', 'lockfile': 'Not identified'}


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
    descriptions = {side: configuration_description(runs[side]['stack']) for side in ('a', 'b')}
    labels = {side: descriptions[side].get('label', runs[side]['stack'].get('name') or side.upper()) for side in ('a', 'b')}
    lines = [
        "# Configuration comparison",
        "",
        f"Generated: {comparison['generated_at']}",
        f"Comparable: **{'yes' if comparison['comparable'] else 'NO'}**",
        "",
        f"| | {labels['a']} | {labels['b']} |",
        "| --- | --- | --- |",
        f"| Run | `{_format(runs['a']['run_id'])}` | `{_format(runs['b']['run_id'])}` |",
        f"| Stack | {_format(runs['a']['stack']['name'])} | {_format(runs['b']['stack']['name'])} |",
        f"| Autoware commit | {_format(runs['a']['stack']['autoware_commit'])} "
        f"| {_format(runs['b']['stack']['autoware_commit'])} |",
        f"| Verdict | {_format(runs['a']['verdict'])} | {_format(runs['b']['verdict'])} |",
        f"| Reason | {_format(runs['a']['reason'])} | {_format(runs['b']['reason'])} |",
        "",
    ]
    lines += ['## Autoware configurations', '',
              'A and B are two source configurations of the Autoware autonomy stack. '
              'For the registered pair, A is the project reference and B is the older release selected as the second configuration. '
              'The labels do not imply a performance ranking.', '',
              f'| Description | {labels["a"]} | {labels["b"]} |', '| --- | --- | --- |']
    for key, label in (('role', 'Role'), ('release', 'Release description'),
                       ('commit', 'Top-level source commit'), ('core', 'Declared Core source ref'),
                       ('universe', 'Declared Universe source ref'), ('launch', 'Declared Launch source ref'),
                       ('pins', 'Environment pin file'), ('lockfile', 'Component lockfile')):
        lines.append(f'| {label} | {descriptions["a"][key]} | {descriptions["b"][key]} |')
    lines += ['', 'Top-level identity comes from the run record. Declared component refs above '
              'describe the associated environment lockfiles; the run did not independently '
              'hash every installed component. Core, Universe, and Launch have their own version '
              'numbers. A component tags were verified against official upstream refs on 2026-11-16; '
              'the top-level A commit had no exact tag match. Applied patches and manual runtime edits must be reviewed separately '
              'in the accompanying evidence notes.', '']
    if comparison["metrics"]:
        lines += ["## Metrics", "", "Difference is the second configuration minus the first (B - A). Positive does not necessarily mean worse; these are descriptive differences, not causal performance rankings.", "", f"| Metric | Unit | {labels['a']} | {labels['b']} | Difference (B - A) |", "| --- | --- | --- | --- | --- |"]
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
