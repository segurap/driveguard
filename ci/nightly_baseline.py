"""Publish a fault matrix from retained simulation runs and a Python coverage report."""

import argparse
from datetime import datetime, timezone
from itertools import combinations, product
import json
import math
from pathlib import Path

from driveguard_config_compare.prepare_comparison import startup_phases
from driveguard_scenario_runner.compare import (
    BLOCKING,
    ComparisonError,
    build_comparison,
    check_equivalence,
    configuration_description,
    load_run,
    render_markdown,
    stack_identity,
)

PASSING = {"pass", "PASSED"}
DRIVE_TIME = "drive_sim_time_s"
STOP_TIME = "time_to_stop_s"
METRIC_LABELS = {DRIVE_TIME: "Sim drive time", STOP_TIME: "Stop after fault"}
GNSS_SCORECARD_METRICS = (
    ("dropped", "messages"),
    ("delayed", "messages"),
    ("released_delayed", "messages"),
    ("first_release_delay_s", "s"),
    ("effect_to_normal_s", "s"),
    ("removal_to_normal_s", "s"),
    ("mrm_changes_during_effect_to_normal", "changes"),
)


def run_time(result):
    """Use the recorded timestamp, falling back to the timestamp in the run ID."""
    if result.get("started_at"):
        stamp = datetime.fromisoformat(result["started_at"])
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc)
    stamp = result["run_id"].partition("_")[0]
    pattern = "%Y%m%dT%H%M%SZ" if stamp.endswith("Z") else "%Y%m%d-%H%M%S"
    return datetime.strptime(stamp, pattern).replace(tzinfo=timezone.utc)


def variant_key(result):
    stack = stack_identity(result)
    name = stack["name"]
    if not isinstance(name, str) or not name.strip():
        return None
    commit = stack["autoware_commit"]
    expected = (result.get("stack") or {}).get("expected_commit")
    if commit and expected and expected.startswith(commit):
        commit = expected
    return name, commit or "unknown"


def collect_runs(results_dir):
    histories = {}
    problems = []
    for result_path in sorted(results_dir.rglob("result.json")):
        try:
            run = load_run(result_path.parent)
            result = run["result"]
            if not isinstance(result, dict) or not isinstance(run["scenario"], dict):
                raise ValueError("result and scenario must be mappings")
            variant = variant_key(result)
            if variant is None:
                continue
            if result["run_id"] != result_path.parent.name or result["scenario"] != run["scenario"]["name"]:
                raise ValueError("run ID or scenario disagrees with retained evidence")
            stamp = run_time(result)
            key = (result["scenario"], *variant)
            histories.setdefault(key, {})[result["run_id"]] = (stamp, run)
        except (ComparisonError, KeyError, TypeError, ValueError, AttributeError) as error:
            problems.append(f"{result_path}: {error}")
    return {
        key: sorted(runs.values(), key=lambda entry: (entry[0], entry[1]["dir"]), reverse=True)
        for key, runs in histories.items()
    }, problems


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def performance_metric(run):
    if stop_after_fault(run["result"], run["scenario"])["status"] != "not_applicable":
        return STOP_TIME
    return DRIVE_TIME


def run_snapshot(entry, metric):
    stamp, run = entry
    result = run["result"]
    section = "fault_score" if metric == STOP_TIME else "metrics"
    metrics = result.get(section)
    versions = result.get("versions")
    value = metrics.get(metric) if isinstance(metrics, dict) else None
    return {
        "run_id": result["run_id"], "started_at": stamp.isoformat(), "outcome": result.get("verdict"),
        "seconds": value if finite_number(value) and value >= 0 else None,
        "driveguard_commit": versions.get("driveguard") if isinstance(versions, dict) else None,
        "evidence": str(Path(run["dir"]) / "result.json"),
    }


def matching_run_conditions(a, b):
    """Apply the comparator's checks to runs already grouped under the same variant."""
    try:
        return not any(f["severity"] == BLOCKING and f["field"] != "stack" for f in check_equivalence(a, b))
    except ComparisonError:
        return False


def velocity_audits(results_dir, problems):
    audits = {}
    for path in sorted((results_dir / "driveguard_config_compare").glob("*/velocity-audits/*/summary.json")):
        try:
            audit = json.loads(path.read_text(encoding="utf-8"))
            audits[audit["run_id"]] = (audit, str(path))
        except (OSError, ValueError, KeyError, TypeError) as error:
            problems.append(f"{path}: {error}")
    return audits


def moving_stop_audit(result, audits):
    audit, path = audits.get(result["run_id"], ({}, None))
    sample = audit.get("last_pre_fault_sample") or {}
    age = sample.get("relative_s")
    speed = sample.get("speed_mps")
    score = result.get("fault_score") or {}
    threshold = score.get("stopped_speed_mps")
    onset = score.get("fault_start_sim_s")
    if (finite_number(age) and -0.25 <= age < 0 and finite_number(speed) and finite_number(threshold)
            and speed > threshold and audit.get("stop_threshold_mps") == threshold and finite_number(onset)
            and audit.get("fault_onset_sim_s") == onset
            and audit.get("scored_time_to_stop_s") == score.get("time_to_stop_s")):
        return path
    return None


def summarize_run_history(scenario, variant, entries, audits):
    name, commit = variant
    reference = entries[0][1]
    metric = performance_metric(reference)
    latest = run_snapshot(entries[0], metric)
    prior = run_snapshot(entries[1], metric) if len(entries) > 1 else None
    delta = None
    if (prior and latest["outcome"] in PASSING and prior["outcome"] in PASSING
            and latest["seconds"] is not None and prior["seconds"] is not None
            and matching_run_conditions(reference, entries[1][1])):
        delta = round(latest["seconds"] - prior["seconds"], 3)

    candidates = []
    for entry in entries:
        candidate = run_snapshot(entry, metric)
        run = entry[1]
        if (candidate["outcome"] not in PASSING or candidate["seconds"] is None
                or not matching_run_conditions(reference, run)):
            continue
        if metric == STOP_TIME:
            path = moving_stop_audit(run["result"], audits)
            if path is None:
                continue
            candidate["velocity_audit"] = path
        candidates.append(candidate)

    return {
        "scenario": scenario, "variant": name, "autoware_commit": commit, "metric": metric,
        "latest": latest, "prior": prior, "latest_minus_prior_s": delta,
        "best": min(candidates, key=lambda run: run["seconds"], default=None),
    }


def stop_after_fault(result, scenario):
    score = result.get("fault_score") or {}
    if score.get("time_to_stop_s") is not None:
        return {"status": "measured", "seconds": score["time_to_stop_s"]}
    if score.get("max_time_to_stop_s") is not None:
        status = "no_stop" if "time_to_stop_s" in score else "not_recorded"
    elif any(fault.get("max_time_to_stop_s") is not None for fault in scenario.get("faults") or []):
        status = "not_recorded"
    else:
        status = "not_applicable"
    return {"status": status, "seconds": None}


def gnss_observations(result):
    """Derive relay timing and recorded MRM changes using the saved simulation clock."""
    fault = result.get("fault") or {}
    if fault.get("type") != "gnss_loss" and (fault.get("type"), fault.get("target")) != ("message_delay", "gnss"):
        return None

    def sim_time(event):
        value = event.get("sim_s") if isinstance(event, dict) else None
        return value if finite_number(value) else None

    def elapsed(start, end):
        if start is None or end is None or end < start:
            return None
        return round(end - start, 3)

    first_effect = sim_time(fault.get("first_effect"))
    first_normal = sim_time(fault.get("first_normal_after_removal"))
    effect_to_normal = elapsed(first_effect, first_normal)
    events = (result.get("diagnostics") or {}).get("mrm_events") or []
    event_times = [time for event in events if (time := sim_time(event)) is not None]
    # The adapter records the initial state and subsequent state/behavior changes.
    # Require an initial state at or before fault onset to count changes across the full interval.
    mrm_changes = None
    if effect_to_normal is not None and event_times and event_times[0] <= first_effect:
        mrm_changes = sum(first_effect <= time <= first_normal for time in event_times[1:])

    return {
        "dropped": fault.get("dropped"),
        "delayed": fault.get("delayed"),
        "released_delayed": fault.get("released_delayed"),
        "first_release_delay_s": elapsed(first_effect, sim_time(fault.get("first_release"))),
        "effect_to_normal_s": effect_to_normal,
        "removal_to_normal_s": elapsed(sim_time(fault.get("removal")), first_normal),
        "mrm_changes_during_effect_to_normal": mrm_changes,
    }


def row_for(scenario, variant, entry):
    name, commit = variant
    row = {
        "scenario": scenario, "variant": name, "autoware_commit": commit, "outcome": "missing",
        "stop_after_fault": {"status": "no_run", "seconds": None},
    }
    if entry is None:
        return row

    stamp, run = entry
    path = Path(run["dir"])
    result = run["result"]
    runner_log = path / "recording-metadata/runner.log"
    retained_paths = (
        "result.json", "scenario.yaml", "ci-status.json", "logs/autoware.log", "logs/awsim.log",
        "recording-metadata/runner.log", "recording-metadata/request.json",
        "recording-metadata/events.json", "recording-metadata/status.json",
    )
    row.update({
        "outcome": result.get("verdict") or "unknown",
        "summary": result.get("reason"),
        "started_at": stamp.isoformat(),
        "run_id": result["run_id"],
        "mode": result.get("mode"),
        "seeds": result.get("seeds") or run["scenario"].get("seeds") or {
            "scenario": result.get("seed", run["scenario"].get("seed")),
            "awsim_traffic": "unseeded where documented; otherwise not recorded",
        },
        "versions": result.get("versions"),
        "stack": result.get("stack"),
        "configuration": configuration_description(stack_identity(result) | {"full": result.get("stack")}),
        "timing": {
            "wall_time_s": result.get("wall_time_s"),
            **(startup_phases(runner_log) if runner_log.is_file() else {}),
        },
        "metrics": result.get("metrics"),
        "diagnostics": result.get("diagnostics"),
        "observations": result.get("observations"),
        "scenario_definition": run["scenario"],
        "fault": result.get("fault"),
        "fault_score": result.get("fault_score"),
        "stop_after_fault": stop_after_fault(result, run["scenario"]),
        "evidence": {item: str(path / item) for item in retained_paths if (path / item).is_file()},
    })
    gnss = gnss_observations(result)
    if gnss is not None:
        row["gnss_observations"] = gnss
    return row


def add_gnss_scorecard_metrics(comparison, a, b):
    if a is None or b is None or not comparison["comparable"]:
        return
    if not all(run["valid"] for run in comparison["runs"].values()):
        return
    for key, unit in GNSS_SCORECARD_METRICS:
        va, vb = a.get(key), b.get(key)
        if finite_number(va) and finite_number(vb):
            comparison["metrics"].append({
                "metric": f"gnss_{key}", "unit": unit, "a": va, "b": vb, "b_minus_a": round(vb - va, 3),
            })
    comparison["caveats"].append(
        "GNSS relay timing is measured on the simulator clock. MRM counts reflect recorded state or "
        "behavior changes during the relay interval. Vehicle stopping and localization accuracy require "
        "separate speed and pose evidence."
    )


def build_latest_scorecard(a_entries, b_entries):
    newest = (a_entries[0], b_entries[0])
    comparison = build_comparison(*(entry[1] for entry in newest))
    selected = newest
    if not comparison["comparable"] or not all(run["valid"] for run in comparison["runs"].values()):
        alternatives = sorted(
            product(a_entries, b_entries),
            key=lambda pair: tuple(sorted((pair[0][0], pair[1][0]), reverse=True)),
            reverse=True,
        )
        for a, b in alternatives[1:]:
            try:
                candidate = build_comparison(a[1], b[1])
            except ComparisonError:
                continue
            if candidate["comparable"] and all(run["valid"] for run in candidate["runs"].values()):
                comparison, selected = candidate, (a, b)
                break
    for side, (stamp, _) in zip(("a", "b"), selected):
        comparison["runs"][side]["started_at"] = stamp.isoformat()
    comparison["used_prior_run"] = selected != newest
    comparison["primary_metric"] = performance_metric(selected[0][1])
    if comparison["used_prior_run"]:
        comparison["caveats"].append(
            "The report selected an earlier eligible run. The fault matrix shows the latest run."
        )
    add_gnss_scorecard_metrics(comparison, *(gnss_observations(entry[1]["result"]) for entry in selected))
    return comparison


def coverage_summary(coverage):
    if coverage is None:
        return "unavailable"
    totals = coverage["totals"]
    statements = totals["num_statements"]
    covered = totals["covered_lines"]
    summary = f"**{100 * covered / max(statements, 1):.1f}% statement coverage** ({covered}/{statements})"
    if totals.get("num_branches"):
        branches = totals["num_branches"]
        covered = totals["covered_branches"]
        summary += f", **{100 * covered / branches:.1f}% branch coverage** ({covered}/{branches})"
    return summary


def history_snapshot_text(snapshot):
    if snapshot is None:
        return "—"
    value = snapshot["seconds"]
    stamp = snapshot["started_at"].removesuffix("+00:00").replace("T", " ")
    metric = "no measurement" if value is None else f"{value:g} s"
    run_id_stamp = snapshot["run_id"].partition("_")[0]
    return f"{stamp}, {snapshot['outcome']}, {metric}<br>Run `{run_id_stamp}`"


def history_summary(history):
    lines = [
        "", "## Latest, prior, and best retained runs", "",
        "| Scenario | Variant | Metric | Latest (UTC) | Prior (UTC) | Latest − prior (s) | Best retained (UTC) |",
        "| --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for row in history:
        delta = row["latest_minus_prior_s"]
        best = row["best"]
        best_label = "No verified stop from motion" if row["metric"] == STOP_TIME else "No matching pass"
        values = (
            row["scenario"], f"{row['variant']} ({row['autoware_commit'][:12]})", METRIC_LABELS[row["metric"]],
            history_snapshot_text(row["latest"]), history_snapshot_text(row["prior"]),
            "—" if delta is None else f"{delta:+g}", history_snapshot_text(best) if best else best_label,
        )
        lines.append("| " + " | ".join(value.replace("|", r"\|") for value in values) + " |")
    return lines + [
        "", "Best retained is the lowest measured time among passing runs for the same Autoware configuration "
        "under settings matching the latest run. Stop-time records require audited motion before fault onset. "
        "Latest − prior requires two passing runs with matching settings. The JSON report includes full run IDs, "
        "evidence paths, and DriveGuard revisions. Times and rankings describe the retained trials.",
    ]


def scorecard_summary(comparisons):
    lines = [
        "| Scenario | Metric | A run date (UTC) and value | B run date (UTC) and value | B − A (s) | Evaluation |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for pair in comparisons:
        key = pair["primary_metric"]
        metric = next((row for row in pair["metrics"] if row["metric"] == key), {})
        runs = [f"{variant}, {pair['runs'][side]['started_at'][:10]}"
                + (f", {metric[side]:g} s" if finite_number(metric.get(side)) else "")
                for side, variant in zip(("a", "b"), pair["variants"])]
        if not pair["comparable"]:
            status = "Incomparable"
        elif not finite_number(metric.get("b_minus_a")):
            status = "No paired measurement for this metric"
        else:
            status = "Comparable"
        notes = [status]
        if pair["used_prior_run"]:
            notes.append("earlier eligible run")
        if any(finding["field"] == "versions.driveguard" for finding in pair["findings"]):
            notes.append("different DriveGuard revisions")
        notes.append(f"`{pair['scorecard']}`")
        delta = metric.get("b_minus_a")
        values = (pair["scenario"], METRIC_LABELS[key], *runs,
                  f"{delta:+g}" if finite_number(delta) else "—", ", ".join(notes))
        lines.append("| " + " | ".join(value.replace("|", r"\|") for value in values) + " |")
    return lines


def render_summary(report):
    lines = [
        "# Nightly Autoware baseline",
        "",
        f"Reporting commit: `{report['commit']}`",
        "Simulation source: retained results.",
        "",
        "## Observations",
        "",
    ]
    rows = report["matrix"]
    passed = sum(row["outcome"] in PASSING for row in rows)
    missing = sum(row["outcome"] == "missing" for row in rows)
    lines.append(f"- {passed} passing, {len(rows) - passed - missing} other recorded outcomes, {missing} missing.")
    evaluable = sum(bool(pair["metrics"]) for pair in report["comparisons"])
    lines.append(f"- {evaluable} scorecard pairs with comparable metrics.")
    for row in rows:
        if row.get("summary") and row["outcome"] not in PASSING:
            lines.append(f"- {row['scenario']} / {row['variant']}: {row['summary']}")
    for issue in report["problems"]:
        lines.append(f"- Evidence issue: {issue}")
    lines += ["", "## Python coverage", ""]
    outcomes = report["test_outcomes"]
    label = (
        "Combined test coverage"
        if report["fake_coverage"] is not None and all(outcome == "success" for outcome in outcomes.values())
        else "Available test coverage (partial)"
    )
    lines.append(f"- {label}: {coverage_summary(report['coverage'])}")
    lines.append(f"- Fake Autoware tests only: {coverage_summary(report['fake_coverage'])}")
    for suite, outcome in report["test_outcomes"].items():
        lines.append(f"- {suite} test step: {outcome}")
    lines += [
        "", "## Simulation fault matrix", "",
        "| Scenario | Variant | Outcome | Recorded (UTC) | Sim drive (s) | Stop after fault | Run ID |",
        "| --- | --- | --- | --- | ---: | --- | --- |",
    ]
    stop_labels = {
        "not_applicable": "N/A",
        "no_run": "No run",
        "not_recorded": "Not recorded",
        "no_stop": "No stop observed",
    }
    for row in rows:
        stop = row["stop_after_fault"]
        stop_display = f"{stop['seconds']:g} s" if stop["status"] == "measured" else stop_labels[stop["status"]]
        values = (
            row["scenario"], f"{row['variant']} ({row['autoware_commit'][:12]})", row["outcome"],
            row.get("started_at"), (row.get("metrics") or {}).get("drive_sim_time_s"),
            stop_display, row.get("run_id"),
        )
        cells = ["—" if value is None else str(value).replace("|", r"\|").replace("\n", " ") for value in values]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "", "N/A means the scenario has no stop criterion. Not recorded means the stop scorer produced no result.",
    ]
    if report["run_history"]:
        lines.extend(history_summary(report["run_history"]))
    gnss_rows = [row for row in rows if "gnss_observations" in row]
    if gnss_rows:
        lines += [
            "", "## GNSS relay and fallback observations", "",
            "| Scenario | Variant | Dropped | Delayed / released | First delayed release (s) | "
            "First effect to normal forwarding (s) | Removal to normal forwarding (s) | MRM changes |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in gnss_rows:
            info = row["gnss_observations"]
            display = {key: "—" if value is None else str(value) for key, value in info.items()}
            first_release = "N/A" if row["fault"]["type"] == "gnss_loss" else display["first_release_delay_s"]
            values = (
                row["scenario"], f"{row['variant']} ({row['autoware_commit'][:12]})", display["dropped"],
                f"{display['delayed']} / {display['released_delayed']}", first_release, display["effect_to_normal_s"],
                display["removal_to_normal_s"], display["mrm_changes_during_effect_to_normal"],
            )
            lines.append("| " + " | ".join(value.replace("|", r"\|") for value in values) + " |")
        lines += [
            "", "Release time starts at the first affected message. MRM changes count recorded Autoware state or "
            "behavior changes from the first affected message through the first normal forwarding. Measuring a "
            "vehicle stop or localization error requires synchronized speed and pose traces.",
        ]
    gnss_scenarios = {row["scenario"] for row in gnss_rows}
    missing_gnss = [row for row in rows if row["scenario"] in gnss_scenarios and row["outcome"] == "missing"]
    if report["comparisons"] or missing_gnss:
        lines += ["", "## Performance scorecards", ""]
        if report["comparisons"]:
            lines.extend(scorecard_summary(report["comparisons"]))
            lines += ["", "The table shows the primary metric for each A/B pair. The scorecard files include the "
                      "full metrics, run IDs, and comparability findings.", ""]
        for row in missing_gnss:
            lines.append(f"- {row['scenario']} · awaiting a retained run for {row['variant']} "
                         f"({row['autoware_commit'][:12]}).")
    if report["retained_reports"]:
        lines += ["", "## Retained observations and audits", ""]
        lines.extend(f"- `{path}`" for path in report["retained_reports"])
    lines += [
        "", "The report artifact contains the detailed JSON matrix, raw coverage JSON, and Markdown scorecards.",
        "Unseeded traffic and other comparability findings are retained with each scorecard.", "",
    ]
    return "\n".join(lines)


def read_coverage(path):
    return json.loads(path.read_text()) if path and path.is_file() else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--coverage-json", type=Path)
    parser.add_argument("--fake-coverage-json", type=Path)
    parser.add_argument("--offline-outcome", default="not reported")
    parser.add_argument("--fake-outcome", default="not reported")
    args = parser.parse_args()
    histories, problems = collect_runs(args.results_dir)
    scenarios = sorted({key[0] for key in histories})
    variants = sorted({key[1:] for key in histories})
    audits = velocity_audits(args.results_dir, problems)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": args.commit,
        "coverage": read_coverage(args.coverage_json),
        "fake_coverage": read_coverage(args.fake_coverage_json),
        "test_outcomes": {"Non-ROS": args.offline_outcome, "Fake Autoware": args.fake_outcome},
        "matrix": [],
        "run_history": [],
        "comparisons": [],
        "problems": problems,
        "retained_reports": [
            str(path) for path in sorted((args.results_dir / "driveguard_config_compare").rglob("*.md"))
            if "run-evidence" not in path.relative_to(args.results_dir).parts
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for scenario in scenarios:
        available = []
        for variant in variants:
            entries = histories.get((scenario, *variant))
            report["matrix"].append(row_for(scenario, variant, entries[0] if entries else None))
            if entries:
                report["run_history"].append(summarize_run_history(scenario, variant, entries, audits))
                available.append((variant, entries))
        for (a_variant, a), (b_variant, b) in combinations(available, 2):
            try:
                comparison = build_latest_scorecard(a, b)
            except ComparisonError as error:
                problems.append(f"{scenario}, {a_variant} vs {b_variant}: {error}")
                continue
            stem = f"scorecard-{len(report['comparisons']) + 1:02d}"
            (args.output_dir / f"{stem}.md").write_text(render_markdown(comparison), encoding="utf-8")
            report["comparisons"].append(comparison | {
                "scenario": scenario,
                "variants": [f"{name} ({commit[:12]})" for name, commit in (a_variant, b_variant)],
                "scorecard": f"{stem}.md",
            })
    if not histories:
        problems.append("No usable simulation results were found.")
    (args.output_dir / "baseline.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "baseline.md").write_text(render_summary(report), encoding="utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
