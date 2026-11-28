#!/usr/bin/env bash
# DriveGuard: Automated Autoware Evidence Runner
# Executes scenario(s) in Autoware mode, halts at the first failure,
# validates output artifacts, and prints the formatted PR evidence block.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNNER_SCRIPT="$REPO_ROOT/driveguard_scenario_runner/run.sh"
SCENARIOS_DIR="$REPO_ROOT/driveguard_scenario_runner/scenarios"

DEFAULT_SCENARIO="$SCENARIOS_DIR/shinjuku_spawn_to_lanelet136.yaml"
TARGET_SCENARIOS=()
EXTRA_ARGS=()
RUN_ALL=false
ATTACH=false
RESULTS_DIR="$REPO_ROOT/results"
RECORD_CAMERA_DIR=""
EXPORT_REPORT=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --all)
            RUN_ALL=true
            shift
            ;;
        --scenario|--results-dir|--record-camera)
            if [ "$#" -lt 2 ]; then
                echo "Missing value for $1" >&2
                exit 2
            fi
            case "$1" in
                --scenario) TARGET_SCENARIOS+=("$2") ;;
                --results-dir) RESULTS_DIR="$2" ;;
                --record-camera) RECORD_CAMERA_DIR="${2:?Recording output directory is required}" ;;
            esac
            shift 2
            ;;
        --attach)
            ATTACH=true
            EXTRA_ARGS+=("$1")
            shift
            ;;
        --export-report)
            EXPORT_REPORT=true
            shift
            ;;
        --results-dir=*)
            RESULTS_DIR="${1#*=}"
            shift
            ;;
        --help|-h)
            echo "Usage: ./ci/run_autoware.sh [options] [runner options]"
            echo ""
            echo "Executes Autoware simulation scenario(s) and halts at the first failure."
            echo ""
            echo "Options:"
            echo "  --scenario <path>   Run a specific scenario YAML"
            echo "  --all               Run all baseline and fault scenarios (default)"
            echo "  --results-dir <dir> Where to save evidence (default: repository results/)"
            echo "  --record-camera <dir> Save an optional ROS camera MP4 and logs separately"
            echo "  --export-report     Write run-report.md alongside each verified result"
            echo "  --rviz              Show RViz visualization"
            echo "  --attach            Use already running AWSIM and Autoware instances"
            echo "  --help, -h          Show this help message"
            echo "  DRIVEGUARD_AUTOWARE_SETUP selects an alternate Autoware install/setup.bash."
            echo ""
            echo "Examples:"
            echo "  ./ci/run_autoware.sh"
            echo "  ./ci/run_autoware.sh --scenario driveguard_scenario_runner/scenarios/shinjuku_gnss_loss.yaml"
            echo "  ./ci/run_autoware.sh --all"
            exit 0
            ;;
        *)
            EXTRA_ARGS+=("$1")
            shift
            ;;
    esac
done

if [ "$RUN_ALL" = true ] && [ "${#TARGET_SCENARIOS[@]}" -ne 0 ]; then
    echo "Choose either --all or one or more --scenario options." >&2
    exit 2
fi
if [ "${#TARGET_SCENARIOS[@]}" -eq 0 ]; then
    TARGET_SCENARIOS=("$DEFAULT_SCENARIO")
    for scenario in "$SCENARIOS_DIR"/*.yaml; do
        if [ "$scenario" != "$DEFAULT_SCENARIO" ]; then
            TARGET_SCENARIOS+=("$scenario")
        fi
    done
fi
for scenario in "${TARGET_SCENARIOS[@]}"; do
    if [ ! -f "$scenario" ]; then
        echo "Scenario file not found: $scenario" >&2
        exit 2
    fi
done

# Use the recorder's per-user lock so CI and recorded launches cannot overlap.
for tool in python3 flock; do
    if ! command -v "$tool" >/dev/null; then
        echo "Missing prerequisite: $tool" >&2
        exit 1
    fi
done
lock_path="$(python3 -c 'import os, tempfile; print(os.path.join(tempfile.gettempdir(), f"driveguard-recorded-run-{os.getuid()}.lock"))')"
exec 9>>"$lock_path"
if ! flock -n 9; then
    echo "Another DriveGuard simulation is active. Inspect it before starting this suite." >&2
    exit 1
fi

if [ "$ATTACH" = false ]; then
    for tool in nvidia-smi xdpyinfo pgrep; do
        if ! command -v "$tool" >/dev/null; then
            echo "Missing launch prerequisite: $tool" >&2
            exit 1
        fi
    done
    export DISPLAY="${DISPLAY:-:0}"
    if ! nvidia-smi -L >/dev/null; then
        echo "No NVIDIA GPU is visible on this host." >&2
        exit 1
    fi
    if ! xdpyinfo -display "$DISPLAY" >/dev/null; then
        echo "Cannot connect to GPU display $DISPLAY." >&2
        exit 1
    fi
    process_status=0
    pgrep -af '[A]WSIM-Demo-Lightweight.x86_64|[e]2e_simulator.launch.xml' || process_status=$?
    if [ "$process_status" -ne 1 ]; then
        echo "Simulator or stack processes exist, or the process check failed." >&2
        exit 1
    fi
fi

if [ -n "$RECORD_CAMERA_DIR" ]; then
    camera_recorder="${DRIVEGUARD_CAMERA_RECORDER:-$HOME/driveguard-env/scripts/record_ros_camera.py}"
    if [ ! -r "$camera_recorder" ] || ! command -v ffprobe >/dev/null; then
        echo "Camera recording requires ffprobe and a readable recorder at $camera_recorder." >&2
        exit 1
    fi
    mkdir -p -- "$RECORD_CAMERA_DIR"
fi

"$SCRIPT_DIR/test.sh" --all

# Build this checkout in isolation so the recorded revision matches the runner in use.
workspace="$(mktemp -d)"
staging=""
trap 'rm -rf -- "$workspace"; if [ -n "$staging" ]; then rmdir -- "$staging" 2>/dev/null || true; fi' EXIT
source /opt/ros/humble/setup.bash
COLCON_WS="$workspace" "$SCRIPT_DIR/build.sh"
test -f "$workspace/install/setup.bash"
export DRIVEGUARD_WS="$workspace"
mkdir -p -- "$RESULTS_DIR"
staging="$(mktemp -d "$RESULTS_DIR/.autoware-run.XXXXXX")"

echo "================================================================="
echo "       🚗 DriveGuard: Autoware Simulation Evidence Runner"
echo "================================================================="
echo "Total scenarios scheduled: ${#TARGET_SCENARIOS[@]}"
echo "Mode: Stop-at-first-failure enabled"
echo ""

write_status() {
    python3 - "$status_path" "$scen_name" "$started_at" "$1" "$2" "$runner_status" <<'PYTHON'
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
scenario, started_at, state, detail, runner_exit = sys.argv[2:]
pending = path.with_suffix(".tmp")
pending.write_text(json.dumps({
    "scenario": scenario,
    "started_at": started_at,
    "updated_at": datetime.now(timezone.utc).isoformat(),
    "state": state,
    "detail": detail,
    "runner_exit": int(runner_exit) if state != "running" else None,
}, indent=2) + "\n")
pending.replace(path)
PYTHON
}

GENERATED_RUNS=()

for idx in "${!TARGET_SCENARIOS[@]}"; do
    scenario="${TARGET_SCENARIOS[$idx]}"
    scen_name="$(basename "$scenario" .yaml)"
    scen_num=$((idx + 1))

    echo "-----------------------------------------------------------------"
    echo "▶️ [$scen_num/${#TARGET_SCENARIOS[@]}] Running Scenario: $scen_name"
    echo "   Path: $scenario"
    started_at="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    echo "   Time: $started_at"
    echo "-----------------------------------------------------------------"

    # Isolate each invocation, then retain its evidence even if the drive fails.
    evidence_dir="$staging"
    runner_status=0
    status_path="$staging/.ci-status.json"
    write_status running "Scenario in progress."
    runner=(bash "$RUNNER_SCRIPT" "${EXTRA_ARGS[@]}" --results-dir "$evidence_dir")
    if [ -n "$RECORD_CAMERA_DIR" ]; then
        recording_dir="$(mktemp -d "$RECORD_CAMERA_DIR/$scen_name.XXXXXX")"
        echo "   Camera capture: $recording_dir (follow runner.log for progress)"
        runner=(env "PYTHONPATH=$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}" python3 -m ci.record_autoware
            "$recording_dir" "$evidence_dir" "$workspace" "$camera_recorder" "${runner[@]}")
    fi
    SCENARIO="$scenario" "${runner[@]}" || runner_status=$?
    runs=("$evidence_dir"/*)
    if [ "${#runs[@]}" -ne 1 ] || [ ! -d "${runs[0]}" ]; then
        write_status failed "Expected one new run directory."
        echo "Expected one new run directory for $scen_name (runner status: $runner_status). See $status_path." >&2
        exit 1
    fi
    new_run="$RESULTS_DIR/$(basename "${runs[0]}")"
    if ! python3 - "${runs[0]}" "$new_run" <<'PYTHON'
import os
from pathlib import Path
import sys

source, destination = map(Path, sys.argv[1:])
destination.mkdir()
try:
    os.replace(source, destination)
except OSError:
    destination.rmdir()
    raise
PYTHON
    then
        write_status failed "Could not publish evidence."
        echo "Could not publish evidence at $new_run. New run remains at ${runs[0]}." >&2
        exit 1
    fi
    mv -- "$status_path" "$new_run/ci-status.json"
    status_path="$new_run/ci-status.json"
    if [ "$runner_status" -ne 0 ]; then
        write_status failed "Scenario runner exited unsuccessfully."
        echo "Scenario $scen_name failed with exit code $runner_status. Evidence: $new_run" >&2
        exit "$runner_status"
    fi

    # Check verdict inside result.json
    if ! verdict=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("verdict", "unknown"))' \
        "$new_run/result.json"); then
        write_status failed "Could not read the scenario verdict."
        exit 1
    fi
    echo "   Recorded verdict: $verdict"
    if [ "$verdict" != "pass" ] && [ "$verdict" != "PASSED" ]; then
        write_status failed "Scenario verdict: $verdict."
        echo "❌ FAILURE: Scenario '$scen_name' completed with non-passing verdict: '$verdict'."
        echo "🛑 Halting immediately to avoid wasting GPU execution time."
        exit 1
    fi

    # Verify run evidence structure and logs
    echo "   Verifying simulation evidence..."
    if ! python3 "$SCRIPT_DIR/verify_pr_evidence.py" --run-dir "$new_run"; then
        write_status failed "Evidence validation failed."
        echo "❌ FAILURE: Evidence validation failed for $new_run."
        exit 1
    fi

    if [ "$EXPORT_REPORT" = true ]; then
        if ! (
            # shellcheck disable=SC1090,SC1091
            source "${DRIVEGUARD_AUTOWARE_SETUP:-$HOME/autoware/install/setup.bash}" &&
                source "$workspace/install/setup.bash" &&
                ros2 run driveguard_scenario_runner report_run "$new_run" --output-dir "$new_run" >/dev/null
        ); then
            write_status failed "Report export failed."
            echo "Report export failed. Evidence: $new_run" >&2
            exit 1
        fi
        echo "   Report: $new_run/run-report.md"
    fi

    write_status complete "Scenario passed and evidence was verified."
    GENERATED_RUNS+=("$new_run")
    echo "✅ Scenario '$scen_name' passed and evidence verified."
    echo ""
done

echo "================================================================="
echo "🎉 ALL SCHEDULED SCENARIO(S) COMPLETED AND VERIFIED SUCCESSFULLY!"
echo "================================================================="
echo ""
echo "📋 PR Evidence Summary Block (Copy & paste into your GitHub PR description):"
echo "-----------------------------------------------------------------"

for run_path in "${GENERATED_RUNS[@]}"; do
    python3 - "$run_path" "$REPO_ROOT" <<'PYTHON'
import json
from pathlib import Path
import sys

path = Path(sys.argv[1]).resolve()
repo = Path(sys.argv[2])
result = json.loads((path / "result.json").read_text())
display_path = path.relative_to(repo) if path.is_relative_to(repo) else path
print(f"""```text
Simulation evidence
Run: {display_path}/
Scenario: {result["scenario"]}
Stack: autoware
Stack configuration: {result.get("stack", {}).get("name", "default")}
Verdict: {result["verdict"]}
Mode: {result["mode"]}
```""")
PYTHON
done

echo "-----------------------------------------------------------------"
echo "Done."
exit 0
