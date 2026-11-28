#!/usr/bin/env bash
# DriveGuard CI: Non-GPU Package Build Runner
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PACKAGE_DIR="$REPO_ROOT/driveguard_scenario_runner"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

echo "=== [CI: Package Build] ==="
echo "Package directory: $PACKAGE_DIR"

# Source ROS 2 if available on system but not yet in environment
if [ -f "/opt/ros/humble/setup.bash" ] && ! command -v colcon >/dev/null 2>&1; then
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

if command -v colcon >/dev/null 2>&1; then
    echo "-> colcon found. Building driveguard_scenario_runner with colcon..."
    BUILD_WS="${COLCON_WS:-/tmp/driveguard_build_ws}"
    mkdir -p "$BUILD_WS/src"

    # Symlink package into build workspace src
    rm -rf "$BUILD_WS/src/driveguard_scenario_runner"
    ln -s "$PACKAGE_DIR" "$BUILD_WS/src/driveguard_scenario_runner"

    echo "   Building in $BUILD_WS..."
    (cd "$BUILD_WS" && colcon build --packages-select driveguard_scenario_runner)

    if [ -f "$BUILD_WS/install/setup.bash" ]; then
        echo "✅ colcon build succeeded. Generated $BUILD_WS/install/setup.bash."
    else
        echo "❌ colcon build finished but install/setup.bash was not found."
        exit 1
    fi
else
    echo "-> colcon not found in PATH."
    if python3 -c "import setuptools" >/dev/null 2>&1; then
        echo "   Testing Python package installation metadata..."
        (cd "$PACKAGE_DIR" && python3 setup.py check)
        echo "✅ Python package metadata and setup.py verified cleanly."
    else
        echo "   setuptools not installed in host Python. Checking setup.py syntax..."
        python3 -m py_compile "$PACKAGE_DIR/setup.py"
        echo "✅ setup.py syntax verified cleanly."
    fi
    echo "ℹ️  Full 'colcon build' requires ROS 2 Humble environment (e.g. inside driveguard-dev container or CI)."
fi

exit 0
