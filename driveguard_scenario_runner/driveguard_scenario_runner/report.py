"""Display a saved DriveGuard run and optionally export its Markdown report."""

import argparse
import json
from pathlib import Path
import sys

from .compare import METRIC_ROWS, write_atomically
from .monitor import OUTCOMES, Verdict


def render(result, run_dir):
    sections = {}
    for section in ("metrics", "fault_score"):
        values = result.get(section)
        if values is not None and not isinstance(values, dict):
            raise ValueError(f"{section} must be a JSON object or null")
        sections[section] = values or {}

    verdict = result.get("verdict")
    outcome = result.get("outcome")
    if not outcome:
        try:
            outcome = OUTCOMES[Verdict(verdict)].value
        except ValueError:
            outcome = "Not recorded"

    unavailable = []
    lines = [
        "# DriveGuard run report",
        "",
        f"- Run ID: {result['run_id']}",
        f"- Scenario: {result.get('scenario') or 'Not recorded'}",
        f"- Mode: {result.get('mode') or 'Not recorded'}",
        f"- Outcome: {outcome}",
        f"- Verdict: {verdict or 'Not recorded'}",
        f"- Explanation: {result.get('reason') or 'No explanation recorded.'}",
        f"- Result evidence: `{run_dir / 'result.json'}`",
        "",
        "## Metrics",
        "",
        "| Metric | Value | Unit |",
        "| --- | --- | --- |",
    ]
    for section, key, unit in METRIC_ROWS:
        value = sections[section].get(key)
        if value is not None:
            lines.append(f"| {key} | {value} | {unit} |")
        elif section == "metrics" or sections["fault_score"].get("max_time_to_stop_s") is not None:
            unavailable.append(key)
    if lines[-1] == "| --- | --- | --- |":
        lines[-2:] = ["No metric values were recorded."]
    if unavailable:
        lines += ["", "## Unavailable metrics", ""]
        lines += [f"- `{key}` (No value was recorded for this run.)" for key in unavailable]

    abort = result.get("abort")
    if abort is not None:
        if not isinstance(abort, dict):
            raise ValueError("abort must be a JSON object or null")
        lines += ["", "## Operator abort", "", "```json", json.dumps(abort, indent=2), "```"]

    lines += ["", "## Recorded configuration", "", "```json"]
    lines.append(json.dumps({key: result.get(key) for key in ("stack", "versions", "fault")}, indent=2))
    lines += ["```", ""]
    scenario = run_dir / "scenario.yaml"
    if scenario.is_file():
        lines += ["## Scenario settings", "", f"Evidence: `{scenario}`", "", "```yaml",
                  scenario.read_text(encoding="utf-8").rstrip(), "```", ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="directory containing result.json")
    parser.add_argument("--output-dir", type=Path, help="directory for run-report.md")
    args = parser.parse_args(argv)
    try:
        result = json.loads((args.run_dir / "result.json").read_text(encoding="utf-8"))
        if not isinstance(result, dict) or not result.get("run_id"):
            raise ValueError("result.json must contain a run ID")
        report = render(result, args.run_dir)
    except FileNotFoundError as exc:
        print(f"No matching result available: {exc.filename}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"Cannot read run evidence: {exc}", file=sys.stderr)
        return 2

    print(report, end="")
    if args.output_dir is not None:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            write_atomically(args.output_dir / "run-report.md", report)
        except OSError as exc:
            print(f"Cannot export run report: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
