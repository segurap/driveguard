#!/usr/bin/env bash
# DriveGuard CI: Non-GPU Test Runner
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TEST_DIR="$REPO_ROOT/driveguard_scenario_runner/test"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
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

if [ -f "$HOME/autoware/install/setup.bash" ]; then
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
for arg in "$@"; do
    case "$arg" in
        --unit-only)
            UNIT_ONLY=true
            ;;
        --fake-stack-only)
            FAKE_STACK_ONLY=true
            ;;
    esac
done

# Check if rclpy and autoware messages are available
ROS_AVAILABLE=false
if python3 -c "import rclpy, autoware_adapi_v1_msgs" >/dev/null 2>&1; then
    ROS_AVAILABLE=true
    echo "-> ROS 2 (rclpy) and Autoware message packages detected."
else
    echo "-> ROS 2 or Autoware messages not present (fake-stack tests require both)."
fi

# Check if pytest is available
PYTEST_CMD=""
if command -v pytest >/dev/null 2>&1; then
    PYTEST_CMD="pytest"
elif python3 -m pytest --version >/dev/null 2>&1; then
    PYTEST_CMD="python3 -m pytest"
fi

if [ -n "$PYTEST_CMD" ]; then
    echo "-> Using pytest: $($PYTEST_CMD --version 2>&1 | head -n 1)"

    if [ "$FAKE_STACK_ONLY" = true ]; then
        if [ "$ROS_AVAILABLE" = true ]; then
            echo "-> Running FakeAutoware integration tests only..."
            $PYTEST_CMD "$TEST_DIR/test_runner_fake_stack.py" \
                        "$TEST_DIR/test_faults.py" \
                        "$TEST_DIR/test_scheduled_relay_unit.py" -v
        else
            echo "❌ Cannot run fake-stack tests: ROS 2 or Autoware message packages not found."
            exit 1
        fi
    elif [ "$ROS_AVAILABLE" = true ] && [ "$UNIT_ONLY" = false ]; then
        echo "-> Running all tests (unit tests and FakeAutoware integration tests)..."
        $PYTEST_CMD "$TEST_DIR" -v
    else
        echo "-> Running unit tests only (skipping tests that require ROS 2 / FakeAutoware)..."
        $PYTEST_CMD "$TEST_DIR" "$REPO_ROOT/driveguard_config_compare/tests/test_evidence_gate.py" -v \
            --ignore="$TEST_DIR/test_runner_fake_stack.py" \
            --ignore="$TEST_DIR/test_faults.py" \
            --ignore="$TEST_DIR/test_scheduled_relay_unit.py"
        if [ "$ROS_AVAILABLE" = false ]; then
            echo "ℹ️  Fake stack integration tests were skipped because ROS 2 or Autoware messages are not installed in this environment."
            echo "   Run inside driveguard-dev container for 100% test coverage."
        fi
    fi
else
    echo "-> pytest not found in current environment."
    echo "   Running available Python standard library unittest tests..."
    python3 -m unittest -v test_fault_policy
    echo "ℹ️  Install pytest ('pip install pytest') to run the full parametrized test suite."
fi

echo "✅ Test execution completed."
exit 0
