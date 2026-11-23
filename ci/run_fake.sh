#!/usr/bin/env bash
# DriveGuard: Automated Fake-Stack Evidence Runner
# Executes FakeAutoware scenario tests in a single command, stopping at the first failure.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

# Source ROS 2 if available
if [ -f "/opt/ros/humble/setup.bash" ]; then
    # shellcheck disable=SC1091
    source /opt/ros/humble/setup.bash
fi

if [ -f "$HOME/autoware/install/setup.bash" ]; then
    # shellcheck disable=SC1091
    source "$HOME/autoware/install/setup.bash"
elif [ -f "/home/dev/autoware/install/setup.bash" ]; then
    # shellcheck disable=SC1091
    source "/home/dev/autoware/install/setup.bash"
fi

echo "================================================================="
echo "       🤖 DriveGuard: Fake-Stack Scenario Runner"
echo "================================================================="
echo "Mode: Stop-at-first-failure enabled (-x)"
echo ""

# Check if ROS 2 and Autoware messages are available in current environment
if python3 -c "import rclpy, autoware_adapi_v1_msgs" >/dev/null 2>&1; then
    echo "-> Running fake-stack tests natively in current ROS 2 environment..."
    "$SCRIPT_DIR/test.sh" --fake-stack-only -- -x "$@"

    echo ""
    echo "✅ All fake-stack scenarios passed successfully!"
    exit 0
fi

# If not in ROS 2, check if Docker is available
if command -v docker >/dev/null 2>&1; then
    echo "-> ROS 2 not detected on host. Executing inside public.ecr.aws/n7n3k6p6/driveguard-env:vnc-latest..."
    echo "   Running containerized Fake Autoware scenarios..."

    docker run --rm -t \
        -v "$REPO_ROOT":/workspace \
        -w /workspace \
        public.ecr.aws/n7n3k6p6/driveguard-env:vnc-latest \
        bash -c 'DRIVEGUARD_SKIP_VENV=1 exec ./ci/test.sh --fake-stack-only -- -x "$@"' fake-stack "$@"

    echo ""
    echo "✅ All containerized fake-stack scenarios passed successfully!"
    exit 0
fi

echo "❌ ERROR: ROS 2 / Autoware message packages not found, and Docker is not available."
echo "   Install Docker or run this inside the 'driveguard-dev' container."
exit 1
