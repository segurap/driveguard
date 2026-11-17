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
ALL_SCENARIOS=(
    "$SCENARIOS_DIR/shinjuku_spawn_to_lanelet136.yaml"
    "$SCENARIOS_DIR/shinjuku_lidar_dropout.yaml"
    "$SCENARIOS_DIR/shinjuku_gnss_loss.yaml"
    "$SCENARIOS_DIR/shinjuku_gnss_delay.yaml"
)

TARGET_SCENARIOS=()
EXTRA_ARGS=()
RUN_ALL=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --all)
            RUN_ALL=true
            shift
            ;;
        --scenario)
            TARGET_SCENARIOS+=("$2")
            shift 2
            ;;
        --help|-h)
            echo "Usage: ./ci/run_autoware.sh [options] [runner options]"
            echo ""
            echo "Executes Autoware simulation scenario(s) and halts at the first failure."
            echo ""
            echo "Options:"
            echo "  --scenario <path>   Run a specific scenario YAML"
            echo "  --all               Run all 4 baseline and fault scenarios in sequence"
            echo "  --rviz              Show RViz visualization"
            echo "  --attach            Use already running AWSIM and Autoware instances"
            echo "  --help, -h          Show this help message"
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

if [ "$RUN_ALL" = true ]; then
    TARGET_SCENARIOS=("${ALL_SCENARIOS[@]}")
elif [ ${#TARGET_SCENARIOS[@]} -eq 0 ]; then
    TARGET_SCENARIOS=("$DEFAULT_SCENARIO")
fi

echo "================================================================="
echo "       🚗 DriveGuard: Autoware Simulation Evidence Runner"
echo "================================================================="
echo "Total scenarios scheduled: ${#TARGET_SCENARIOS[@]}"
echo "Mode: Stop-at-first-failure enabled"
echo ""

GENERATED_RUNS=()

for idx in "${!TARGET_SCENARIOS[@]}"; do
    scenario="${TARGET_SCENARIOS[$idx]}"
    scen_name="$(basename "$scenario" .yaml)"
    scen_num=$((idx + 1))

    echo "-----------------------------------------------------------------"
    echo "▶️ [$scen_num/${#TARGET_SCENARIOS[@]}] Running Scenario: $scen_name"
    echo "   Path: $scenario"
    echo "   Time: $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    echo "-----------------------------------------------------------------"

    # Record timestamp before execution to identify new run directory
    time_before=$(date +%s)

    # Execute scenario runner; halt on error
    if ! SCENARIO="$scenario" bash "$RUNNER_SCRIPT" "${EXTRA_ARGS[@]}"; then
        echo ""
        echo "❌ FAILURE: Scenario '$scen_name' exited with non-zero status."
        echo "🛑 Halting immediately to avoid wasting GPU execution time."
        exit 1
    fi

    # Locate the newly created run directory in results/
    new_run=$(find "$REPO_ROOT/results" -mindepth 1 -maxdepth 1 -type d -name "*_${scen_name}" | while read -r d; do
        if [ "$(stat -c %Y "$d" 2>/dev/null || stat -f %m "$d" 2>/dev/null)" -ge "$((time_before - 5))" ]; then
            echo "$d"
        fi
    done | sort | tail -n 1)

    if [ -z "$new_run" ] || [ ! -f "$new_run/result.json" ]; then
        echo "❌ ERROR: Could not locate newly generated result.json for $scen_name in results/."
        exit 1
    fi

    # Check verdict inside result.json
    verdict=$(python3 -c "import json; print(json.load(open('$new_run/result.json')).get('verdict', 'unknown'))")
    echo "   Recorded verdict: $verdict"
    if [ "$verdict" != "pass" ] && [ "$verdict" != "PASSED" ]; then
        echo "❌ FAILURE: Scenario '$scen_name' completed with non-passing verdict: '$verdict'."
        echo "🛑 Halting immediately to avoid wasting GPU execution time."
        exit 1
    fi

    # Verify run evidence structure and logs
    echo "   Verifying simulation evidence..."
    if ! python3 "$SCRIPT_DIR/verify_pr_evidence.py" --run-dir "$new_run"; then
        echo "❌ FAILURE: Evidence validation failed for $new_run."
        exit 1
    fi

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
    python3 -c "
import json
d = json.load(open('$run_path/result.json'))
metrics = d.get('metrics', {})
dist = metrics.get('distance_traveled_m', 'N/A')
time_s = metrics.get('drive_sim_time_s', 'N/A')
rel_path = '$run_path'.replace('$REPO_ROOT/', '')
print(f'''\`\`\`text
Simulation evidence
Run: {rel_path}/
Scenario: {d.get('scenario')}
Stack: autoware
Stack configuration: default
Verdict: {d.get('verdict')}
Mode: {d.get('mode')}
Notes: Completed successfully without safety violations (distance: {dist} m, sim time: {time_s} s).
\`\`\`''')
"
done

echo "-----------------------------------------------------------------"
echo "Done."
exit 0
