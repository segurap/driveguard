#!/usr/bin/env bash
# DriveGuard: Set up local virtual environment using uv
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "=== [DriveGuard: Local Environment Setup] ==="
echo "Target directory: $REPO_ROOT/.venv"

# Some copy methods drop Unix execute bits. Setup itself can be run with bash.
chmod u+x "$SCRIPT_DIR"/*.sh

# Ensure ~/.local/bin is in PATH if uv was installed there
if [ -d "$HOME/.local/bin" ] && [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    export PATH="$HOME/.local/bin:$PATH"
fi

# Provision Python tools without importing packages from an active ROS overlay.
unset PYTHONPATH PYTHONHOME

if [ -f /opt/ros/humble/setup.bash ]; then
    echo "-> ROS 2 Humble detected. Creating a venv with the system Python and ROS dependencies."
    /usr/bin/python3 -m venv --system-site-packages "$REPO_ROOT/.venv"
    "$REPO_ROOT/.venv/bin/python" -m pip install -r "$REPO_ROOT/requirements-dev.txt"
    autoware_ws="${DRIVEGUARD_AUTOWARE_WS:-$HOME/autoware}"
    if [ -n "${DRIVEGUARD_AUTOWARE_WS:-}" ] || [ -f "$autoware_ws/install/setup.bash" ]; then
        autoware_ws="$(cd "$autoware_ws" && pwd)"
        (cd "$REPO_ROOT" && /usr/bin/python3 -m integration.setup_autoware_faults --workspace "$autoware_ws")
    fi
    echo "✅ ROS-compatible local environment ready."
elif command -v uv >/dev/null 2>&1; then
    echo "-> Found uv ($(uv --version))"
    echo "-> Creating local .venv using uv..."
    (cd "$REPO_ROOT" && uv venv)

    echo "-> Installing dependencies into local .venv using uv pip..."
    (cd "$REPO_ROOT" && uv pip install --python .venv/bin/python -r requirements-dev.txt)
    echo "✅ Local environment ready with uv."
elif python3 -m venv --help >/dev/null 2>&1; then
    echo "-> uv not found on PATH. Falling back to python3 -m venv..."
    (cd "$REPO_ROOT" && python3 -m venv .venv)
    echo "-> Installing dependencies into local .venv using pip..."
    "$REPO_ROOT/.venv/bin/python" -m pip install -r "$REPO_ROOT/requirements-dev.txt"
    echo "✅ Local environment ready with python3 venv."
    echo "💡 Tip: Install 'uv' for 10-100x faster package operations: curl -LsSf https://astral.sh/uv/install.sh | sh"
else
    echo "❌ Neither uv nor python3 venv is available."
    exit 1
fi

echo ""
echo "To activate your local environment in your current shell, run:"
echo "    source .venv/bin/activate"
echo ""
echo "To run quality gates using your local environment, run:"
echo "    ./ci/run_ci.sh"
echo ""
echo "With ROS 2 Humble and Autoware available, run ./ci/run_fake.sh."
echo "On other hosts, use ./ci/run_ci.sh --unit-only for non-ROS checks."
