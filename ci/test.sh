#!/usr/bin/env bash
# DriveGuard CI: Non-GPU Test Runner
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TEST_DIR="$REPO_ROOT/driveguard_scenario_runner/test"

# Auto-activate local .venv if present
if [ "${DRIVEGUARD_SKIP_VENV:-0}" != 1 ] && [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

echo "=== [CI: Non-GPU Test Execution] ==="
echo "Test directory: $TEST_DIR"

# Source ROS 2 if available
if [ -f "/opt/ros/humble/setup.bash" ]; then
    echo "-> Sourcing /opt/ros/humble/setup.bash..."
    # shellcheck disable=SC1091
    source /opt/ros/humble/setup.bash
fi

if [ -n "${DRIVEGUARD_AUTOWARE_SETUP:-}" ]; then
    if [ ! -r "$DRIVEGUARD_AUTOWARE_SETUP" ]; then
        echo "Cannot read Autoware setup: $DRIVEGUARD_AUTOWARE_SETUP" >&2
        exit 1
    fi
    echo "-> Sourcing $DRIVEGUARD_AUTOWARE_SETUP..."
    # shellcheck disable=SC1090
    source "$DRIVEGUARD_AUTOWARE_SETUP"
elif [ -f "$HOME/autoware/install/setup.bash" ]; then
    echo "-> Sourcing $HOME/autoware/install/setup.bash..."
    # shellcheck disable=SC1091
    source "$HOME/autoware/install/setup.bash"
elif [ -f "/home/dev/autoware/install/setup.bash" ]; then
    echo "-> Sourcing /home/dev/autoware/install/setup.bash..."
    # shellcheck disable=SC1091
    source "/home/dev/autoware/install/setup.bash"
fi

# Set PYTHONPATH so driveguard modules and tests are resolvable
export PYTHONPATH="$REPO_ROOT/driveguard_scenario_runner:$TEST_DIR:$REPO_ROOT:$PYTHONPATH"

UNIT_ONLY=false
FAKE_STACK_ONLY=false
REQUIRE_ALL=false
REQUIRE_TOOLS=false
MEASURE_COVERAGE=false
while [ "$#" -gt 0 ]; do
    case "$1" in
        --unit-only)
            UNIT_ONLY=true
            ;;
        --all)
            REQUIRE_ALL=true
            ;;
        --coverage)
            MEASURE_COVERAGE=true
            ;;
        --require-tools)
            REQUIRE_TOOLS=true
            ;;
        --fake-stack-only)
            FAKE_STACK_ONLY=true
            ;;
        --)
            shift
            break
            ;;
        *)
            echo "Unknown test option: $1"
            exit 2
            ;;
    esac
    shift
done

if { [ "$REQUIRE_ALL" = true ] && { [ "$UNIT_ONLY" = true ] || [ "$FAKE_STACK_ONLY" = true ]; }; } ||
    { [ "$UNIT_ONLY" = true ] && [ "$FAKE_STACK_ONLY" = true ]; }; then
    echo "Choose one of --all, --unit-only, or --fake-stack-only."
    exit 2
fi

# Import generated message classes so missing transitive ROS dependencies are visible.
ROS_AVAILABLE=false
if [ "$UNIT_ONLY" != true ]; then
    if ros_import_error=$(python3 -c 'import rclpy
from autoware_adapi_v1_msgs.msg import OperationModeState
from autoware_perception_msgs.msg import TrafficLightGroupArray
from autoware_vehicle_msgs.msg import VelocityReport' 2>&1); then
        ROS_AVAILABLE=true
        echo "-> ROS 2 (rclpy) and Autoware message packages detected."
    elif [ "$REQUIRE_ALL" = true ] || [ "$FAKE_STACK_ONLY" = true ]; then
        echo "Could not import the ROS 2 and Autoware dependencies:" >&2
        printf '%s\n' "$ros_import_error" >&2
        echo "On a Humble host, run bash ci/setup_env.sh to use system Python packages." >&2
        exit 1
    else
        echo "-> ROS 2 or Autoware message imports failed. Running non-ROS tests."
    fi
fi

TEST_PATHS=("$TEST_DIR" "$REPO_ROOT/driveguard_config_compare/tests" "$REPO_ROOT/ci/tests")
ROS_TESTS=(
    "$TEST_DIR/test_runner_fake_stack.py"
    "$TEST_DIR/test_faults.py"
    "$TEST_DIR/test_scheduled_relay_unit.py"
)

# These suites use built-in pytest fixtures. ROS overlays can expose unrelated
# entry-point plugins whose system dependencies are outside the project venv.
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

if ! python3 -m pytest --version >/dev/null; then
    echo "Install requirements-dev.txt before running the test suite."
    exit 1
fi

PYTEST=(python3 -m pytest)
if [ "$MEASURE_COVERAGE" = true ]; then
    PYTEST=(python3 -m coverage run --branch
        --source="$REPO_ROOT/driveguard_scenario_runner/driveguard_scenario_runner,$REPO_ROOT/driveguard_config_compare"
        --omit="*/tests/*" -m pytest)
fi

if [ "$FAKE_STACK_ONLY" = true ]; then
    "${PYTEST[@]}" "${ROS_TESTS[@]}" -v "$@"
    exit 0
fi

if [ "$UNIT_ONLY" = true ] || [ "$ROS_AVAILABLE" != true ]; then
    for test_file in "${ROS_TESTS[@]}"; do
        TEST_PATHS+=("--ignore=$test_file")
    done
fi

if [ "$REQUIRE_ALL" = true ] || [ "$REQUIRE_TOOLS" = true ]; then
    for command in ffmpeg ffprobe; do
        if ! command -v "$command" >/dev/null; then
            echo "The recording clip test requires $command."
            exit 1
        fi
    done
fi
if [ "$REQUIRE_TOOLS" = true ] && ! command -v pwsh >/dev/null; then
    echo "The Windows recording wrapper test requires pwsh."
    exit 1
fi

"${PYTEST[@]}" "${TEST_PATHS[@]}" -v "$@"
if command -v pwsh >/dev/null; then
    pwsh -NoProfile -File "$REPO_ROOT/driveguard_config_compare/tests/test_RecordedPodRun.ps1"
else
    echo "Skipping the Windows recording wrapper test because PowerShell is unavailable."
fi
