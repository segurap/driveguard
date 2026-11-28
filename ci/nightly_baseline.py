"""Publish a fault matrix from retained simulation runs and a Python coverage report."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
import json
from pathlib import Path
from statistics import median
from urllib.parse import quote

from ci.nightly_metrics import CORE_TIMES_AND_DISTANCES, METRIC_GROUPS, finite_number, gnss_observations, run_metrics
from driveguard_scenario_runner.compare import (
    BLOCKING,
    ComparisonError,
    SCORED_VERDICTS,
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
    qualification = []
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
            if result_path.relative_to(results_dir).parts[0] == "qualification":
                qualification.append({
                    "scenario": result["scenario"], "variant": variant[0], "autoware_commit": variant[1],
                    "run_id": result["run_id"], "verdict": result.get("verdict"),
                    "abort": result.get("abort"), "result_path": str(result_path),
                })
                continue
            key = (result["scenario"], *variant)
            run["performance_metrics"] = run_metrics(run)
            histories.setdefault(key, {})[result["run_id"]] = (stamp, run)
        except (ComparisonError, OSError, KeyError, TypeError, ValueError, AttributeError) as error:
            problems.append(f"{result_path}: {error}")
    return {
        key: sorted(runs.values(), key=lambda entry: (entry[0], entry[1]["dir"]), reverse=True)
        for key, runs in histories.items()
    }, qualification, problems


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
        "metrics": run["performance_metrics"],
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
    prior_comparable = bool(prior and latest["outcome"] in PASSING and prior["outcome"] in PASSING
                            and matching_run_conditions(reference, entries[1][1]))
    delta = None
    if prior_comparable and latest["seconds"] is not None and prior["seconds"] is not None:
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
        "prior_comparable": prior_comparable,
        "repeatability": repeatability(reference, entries, metric),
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


def metric_spread(runs, keys):
    observations = {}
    for key in keys:
        values = [run["performance_metrics"].get(key) for run in runs
                  if run["result"].get("verdict") in SCORED_VERDICTS | PASSING]
        samples = [value for value in values if finite_number(value)]
        if not samples:
            continue
        middle = median(samples)
        low, high = min(samples), max(samples)
        relative = 100 * (high - low) / abs(middle) if middle else (0.0 if low == high else None)
        observations[key] = {"count": len(samples), "min": low, "max": high, "median": middle,
                             "relative_range_pct": relative}
    return observations


def repeatability(reference, entries, metric):
    runs = [run for _, run in entries if matching_run_conditions(reference, run)]
    keys = CORE_TIMES_AND_DISTANCES if metric == STOP_TIME else CORE_TIMES_AND_DISTANCES[:4]
    verdicts = dict(Counter(run["result"].get("verdict") or "unknown" for run in runs))

    def identity(run):
        result = run["result"]
        versions = result.get("versions") or {}
        seeds = result.get("seeds") or run["scenario"].get("seeds") or {}
        traffic_seed = seeds.get("awsim_traffic") if isinstance(seeds, dict) else None
        if not versions.get("driveguard") or not (type(traffic_seed) is int or
                                                  isinstance(traffic_seed, str) and traffic_seed.isdecimal()):
            return None
        return versions, seeds

    reference_identity = identity(reference)
    seeded = [run for run in runs if reference_identity is not None and identity(run) == reference_identity]
    formal_metrics = metric_spread(seeded, keys)
    if reference_identity is None:
        assessment = "Not assessed (matching version and traffic seed evidence required)"
    elif len(seeded) < 5:
        assessment = "Not assessed (fewer than five matching seeded runs)"
    elif any(run["result"].get("verdict") not in SCORED_VERDICTS | PASSING for run in seeded):
        assessment = "Not assessed (invalid or aborted run in the group)"
    elif len({run["result"]["verdict"] in PASSING for run in seeded}) != 1:
        assessment = "Outside target (mixed pass and fail outcomes)"
    elif any(formal_metrics.get(key, {}).get("count") != len(seeded) or
             formal_metrics[key]["relative_range_pct"] is None for key in keys):
        assessment = "Not assessed (incomplete continuous measurements)"
    elif any(value["relative_range_pct"] > 5 for value in formal_metrics.values()):
        assessment = "Outside target (relative range exceeds 5%)"
    else:
        assessment = "Within target"
    return {
        "count": len(runs), "verdicts": verdicts, "metrics": metric_spread(runs, keys),
        "formal_count": len(seeded), "formal_metrics": formal_metrics, "assessment": assessment,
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
            metric.key: run["performance_metrics"][metric.key] for metric in METRIC_GROUPS[-1][1]
            if metric.key in run["performance_metrics"]
        },
        "metrics": result.get("metrics"),
        "performance_metrics": run["performance_metrics"],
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


def build_passing_scorecard(a, b):
    comparison = build_comparison(a[1], b[1])
    for side, (stamp, _) in zip(("a", "b"), (a, b)):
        comparison["runs"][side]["started_at"] = stamp.isoformat()
    comparison["primary_metric"] = performance_metric(a[1])
    if comparable_metrics(comparison):
        values_a, values_b = (entry[1]["performance_metrics"] for entry in (a, b))
        comparison["metrics"] = []
        for _, group in METRIC_GROUPS:
            for metric in group:
                va, vb = values_a.get(metric.key), values_b.get(metric.key)
                if va is not None or vb is not None:
                    comparison["metrics"].append({
                        "metric": metric.key, "unit": metric.unit, "a": va, "b": vb,
                        "b_minus_a": metric_delta(metric, vb, va),
                    })
        comparison["caveats"].append(
            "Relay and MRM timings describe recorded events. The 100 ms injection target is provisional."
        )
    return comparison


def comparable_metrics(comparison):
    return comparison["comparable"] and all(run["valid"] for run in comparison["runs"].values())


def metric_delta(metric, newer, older):
    return round(newer - older, 3) if metric.compare and finite_number(newer) and finite_number(older) else None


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
        "", "## Latest, prior and best retained", "",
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


def table_row(values):
    return "| " + " | ".join(str(value).replace("|", r"\|").replace("\n", " ") for value in values) + " |"


def metric_text(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return f"{value:.9g}" if finite_number(value) else str(value)


def evidence_link(report, label, path):
    if not report["repository_url"]:
        return f"`{path}`"
    if Path(path).is_absolute():
        try:
            path = Path(path).relative_to(Path.cwd()).as_posix()
        except ValueError:
            return f"`{path}`"
    return f"[{label}]({report['repository_url']}/blob/{report['commit']}/{quote(Path(path).as_posix())})"


def metric_tables(snapshots, columns, delta_allowed=False, delta_label=None, delta_indices=(1, 0)):
    values = [snapshot["metrics"] if snapshot else {} for snapshot in snapshots]
    headers = ["Metric", "Unit", *columns]
    if delta_label:
        headers.append(delta_label)
    lines = []
    for group, metrics in METRIC_GROUPS:
        rows = []
        for metric in metrics:
            samples = [run.get(metric.key) for run in values]
            if all(value is None for value in samples):
                continue
            cells = [metric.label, metric.unit or "—", *(metric_text(value) for value in samples)]
            if delta_label:
                delta = None
                if delta_allowed:
                    newer, older = delta_indices
                    delta = metric_delta(metric, samples[newer], samples[older])
                cells.append(f"{delta:+g}" if delta is not None else "—")
            rows.append(table_row(cells))
        if rows:
            lines += [f"**{group}**", "", table_row(headers), table_row(["---"] * len(headers)), *rows, ""]
    return lines


def simulation_matrix(report):
    rows = report["matrix"]
    passing = sum(row["outcome"] in PASSING for row in rows)
    missing = sum(row["outcome"] == "missing" for row in rows)
    pairs = sum(comparable_metrics(pair) for pair in report["comparisons"])
    lines = [
        "## Simulation run matrix", "",
        f"- {passing} passing, {len(rows) - passing - missing} other recorded outcomes, {missing} missing.",
        f"- {pairs} comparable A/B pairs using the latest passing run on each variant.",
        "",
        "| Scenario | Variant | Latest verdict | Mode | Recorded (UTC) | Wall time (s) | Run evidence |",
        "| --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for row in rows:
        variant = f"{row['variant']} ({row['autoware_commit'][:12]})"
        result = row.get("run_id")
        if result:
            path = row["evidence"].get("result.json")
            result = evidence_link(report, result, path) if path else result
            if not report["repository_url"]:
                result = row["run_id"]
        lines.append(table_row((
            row["scenario"], variant, row["outcome"], row.get("mode") or "—", row.get("started_at") or "—",
            metric_text((row.get("timing") or {}).get("wall_time_s")), result or "—",
        )))
    notes = [f"- {row['scenario']} / {row['variant']}: {row['summary']}" for row in rows
             if row.get("summary") and row["outcome"] not in PASSING]
    notes.extend(f"- Evidence issue: {issue}" for issue in report["problems"])
    if notes:
        lines += ["", *notes]
    outcomes = report["test_outcomes"]
    label = (
        "Combined test coverage"
        if report["fake_coverage"] is not None and all(outcome == "success" for outcome in outcomes.values())
        else "Available test coverage (partial)"
    )
    lines += [
        "", "### Python test coverage", "",
        f"- {label}: {coverage_summary(report['coverage'])}",
        f"- Fake Autoware tests only: {coverage_summary(report['fake_coverage'])}",
        *(f"- {suite} test step: {outcome}" for suite, outcome in outcomes.items()), "",
    ]
    return lines


def performance_scorecards(report):
    lines = [
        "## Performance scorecard", "",
        "Each benchmark uses the most recent passing run for each variant. "
        "A dash marks an unavailable or inapplicable measurement. B − A is shown for comparable evidence "
        "and metrics where a difference is meaningful. Autoware MRM observations are supplemental.", "",
    ]
    for benchmark in report["benchmarks"]:
        variants = benchmark["variants"]
        snapshots = [row["run"] for row in variants]
        columns = [f"{row['variant']} ({row['autoware_commit'][:12]})" for row in variants]
        pairs = [pair for pair in report["comparisons"] if pair["scenario"] == benchmark["scenario"]]
        lines += [f"### {benchmark['scenario']}", ""]
        for label, snapshot in zip(columns, snapshots):
            if snapshot:
                run_link = evidence_link(report, snapshot["run_id"], snapshot["evidence"])
                if not report["repository_url"]:
                    run_link = f"`{snapshot['run_id']}`"
                lines.append(f"- **{label}** · {snapshot['started_at']} · {run_link}")
            else:
                lines.append(f"- **{label}** · no passing retained run")
        for pair in pairs:
            status = "Comparable" if comparable_metrics(pair) else "Comparison unavailable"
            lines.append(f"- {status} · full details in `{pair['scorecard']}`")
            lines.extend(f"  - {finding['message']}" for finding in pair["findings"])
        lines.append("")
        delta_allowed = len(variants) == 2 and bool(pairs) and comparable_metrics(pairs[0])
        lines.extend(metric_tables(snapshots, columns, delta_allowed, "B − A" if len(variants) == 2 else None))
    return lines


def history_details(history):
    lines = ["### Full metrics for latest, prior, and best retained", ""]
    for row in history:
        snapshots = [row[key] for key in ("latest", "prior", "best")]
        lines += [f"<details><summary>{row['scenario']} · {row['variant']} "
                  f"({row['autoware_commit'][:12]})</summary>", ""]
        lines.extend(metric_tables(
            snapshots, ("Latest", "Prior", "Best retained"), row["prior_comparable"], "Latest − prior", (0, 1),
        ))
        lines += ["</details>", ""]
    lines += [
        "### Repeatability", "",
        "Descriptive groups match the latest run's scenario and simulator settings. The stop-time spread "
        "includes recorded stops from vehicles already stationary at fault onset. The formal assessment "
        "requires at least five runs with matching recorded versions and traffic seeds, a consistent pass/fail "
        "outcome, and a relative range of at most 5% for each applicable continuous drive or stop metric.", "",
        "| Scenario | Variant | Matched runs | Verdict counts | Headline metric min–max | Seeded repeatability |",
        "| --- | --- | ---: | --- | --- | --- |",
    ]
    for row in history:
        stats = row["repeatability"]
        spread = stats["metrics"].get(row["metric"])
        span = f"{spread['min']:g}–{spread['max']:g} s (n={spread['count']})" if spread else "—"
        lines.append(table_row((
            row["scenario"], f"{row['variant']} ({row['autoware_commit'][:12]})", stats["count"],
            ", ".join(f"{name} {count}" for name, count in stats["verdicts"].items()) or "—", span,
            f"{stats['assessment']} (n={stats['formal_count']})",
        )))
    lines += ["", "The JSON report includes the sample count, minimum, maximum, median, and relative range "
              "for each applicable continuous metric.", ""]
    return lines


def render_summary(report):
    lines = [
        "# Nightly Autoware baseline", "",
        f"Reporting commit: `{report['commit']}`",
        "Simulation source: retained results.", "",
        *simulation_matrix(report),
        *performance_scorecards(report),
    ]
    if report["run_history"]:
        lines.extend(history_summary(report["run_history"]))
        lines.extend(["", *history_details(report["run_history"])])
    else:
        lines += ["## Latest, prior and best retained", "", "No retained run histories.", ""]
    if report["qualification_runs"]:
        lines += ["## Qualification runs", ""]
        for run in report["qualification_runs"]:
            link = evidence_link(report, run["run_id"], run["result_path"])
            abort = run["abort"]
            stop = f" · stop outcome: {abort['outcome']}" if isinstance(abort, dict) and abort.get("outcome") else ""
            lines.append(f"- {run['scenario']} / {run['variant']} · {run['verdict']}{stop} · {link}")
        lines.append("")
    lines += [
        "## Autoware configurations, metric definitions, and evidence audits", "",
        "The evidence guides describe the configurations, each metric and its source, and how to interpret "
        "the retained observations. The nightly artifact includes the full JSON, raw coverage, and detailed "
        "scorecard files.", "",
    ]
    for label, path in report["document_links"].items():
        lines.append(f"- {evidence_link(report, label, path)}")
    return "\n".join(lines) + "\n"


def read_coverage(path):
    return json.loads(path.read_text()) if path and path.is_file() else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--repository-url", default="", help="GitHub repository URL for evidence links")
    parser.add_argument("--coverage-json", type=Path)
    parser.add_argument("--fake-coverage-json", type=Path)
    parser.add_argument("--offline-outcome", default="not reported")
    parser.add_argument("--fake-outcome", default="not reported")
    args = parser.parse_args()
    histories, qualification, problems = collect_runs(args.results_dir)
    scenarios = sorted({key[0] for key in histories})
    variants = sorted({key[1:] for key in histories})
    audits = velocity_audits(args.results_dir, problems)
    archive = args.results_dir / "driveguard_config_compare"
    guides = {
        "Autoware configurations and retained GPU evidence": "README.md",
        "Nightly metric definitions and interpretation": "nightly-metrics.md",
        "Baseline evidence review": "baseline/review.md",
        "LiDAR dropout evidence and velocity audits": "lidar-dropout/review.md",
        "Operator notes and patch context": "operator-notes.md",
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": args.commit,
        "repository_url": args.repository_url.rstrip("/"),
        "coverage": read_coverage(args.coverage_json),
        "fake_coverage": read_coverage(args.fake_coverage_json),
        "test_outcomes": {"Non-ROS": args.offline_outcome, "Fake Autoware": args.fake_outcome},
        "matrix": [],
        "run_history": [],
        "qualification_runs": qualification,
        "benchmarks": [],
        "comparisons": [],
        "problems": problems,
        "document_links": {label: str(archive / path) for label, path in guides.items() if (archive / path).is_file()},
        "retained_reports": [
            str(path) for path in sorted((args.results_dir / "driveguard_config_compare").rglob("*.md"))
            if "run-evidence" not in path.relative_to(args.results_dir).parts
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for scenario in scenarios:
        available = []
        benchmark = {"scenario": scenario, "variants": []}
        report["benchmarks"].append(benchmark)
        for variant in variants:
            entries = histories.get((scenario, *variant))
            report["matrix"].append(row_for(scenario, variant, entries[0] if entries else None))
            if entries:
                report["run_history"].append(summarize_run_history(scenario, variant, entries, audits))
            passing = next((entry for entry in entries or [] if entry[1]["result"].get("verdict") in PASSING), None)
            name, commit = variant
            benchmark["variants"].append({
                "variant": name, "autoware_commit": commit,
                "run": run_snapshot(passing, performance_metric(passing[1])) if passing else None,
            })
            if passing:
                available.append((variant, passing))
        for (a_variant, a), (b_variant, b) in combinations(available, 2):
            try:
                comparison = build_passing_scorecard(a, b)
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
