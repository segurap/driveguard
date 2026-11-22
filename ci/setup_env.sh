#!/usr/bin/env bash
# DriveGuard: Set up local virtual environment using uv
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "=== [DriveGuard: Local Environment Setup] ==="
echo "Target directory: $REPO_ROOT/.venv"

# Ensure ~/.local/bin is in PATH if uv was installed there
if [ -d "$HOME/.local/bin" ] && [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    export PATH="$HOME/.local/bin:$PATH"
fi

# Detect uv
if command -v uv >/dev/null 2>&1; then
    echo "-> Found uv ($(uv --version))"
    echo "-> Creating local .venv using uv..."
    (cd "$REPO_ROOT" && uv venv)

    echo "-> Installing dependencies into local .venv using uv pip..."
    (cd "$REPO_ROOT" && uv pip install -r requirements-dev.txt)
    echo "✅ Local environment ready with uv."
elif python3 -m venv --help >/dev/null 2>&1; then
    echo "-> uv not found on PATH. Falling back to python3 -m venv..."
    (cd "$REPO_ROOT" && python3 -m venv .venv)
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
    echo "-> Installing dependencies into local .venv using pip..."
    pip install -r "$REPO_ROOT/requirements-dev.txt"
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
echo "ℹ️  Note: ROS 2 is not installed locally by this script. Local mode runs"
echo "   pure unit tests, linting, and evidence verification on any OS."
echo "   For ROS 2 and FakeAutoware integration tests, use the 'driveguard-dev'"
echo "   container (from ../driveguard-env) or GitHub Actions."
