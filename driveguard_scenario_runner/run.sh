#!/usr/bin/env bash
# Run the baseline inside the existing driveguard-env container.
set -e

# Limit CPU thread pools during traffic-light TensorRT initialization.
export OMP_NUM_THREADS=4
export OMP_THREAD_LIMIT=8
export OMP_DYNAMIC=FALSE
export OMP_MAX_ACTIVE_LEVELS=1
export OPENBLAS_NUM_THREADS=4
export MKL_NUM_THREADS=4
export NUMEXPR_NUM_THREADS=4

source /opt/ros/humble/setup.bash
# shellcheck disable=SC1090
source "${DRIVEGUARD_AUTOWARE_SETUP:-$HOME/autoware/install/setup.bash}"
workspace="${DRIVEGUARD_WS:-$HOME/driveguard_ws}"
if [ ! -f "$workspace/install/setup.bash" ]; then
    (cd "$workspace" && colcon build --packages-select driveguard_scenario_runner)
fi
source "$workspace/install/setup.bash"

package_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
scenario="${SCENARIO:-$package_dir/scenarios/shinjuku_spawn_to_lanelet136.yaml}"
exec ros2 run driveguard_scenario_runner run_scenario "$scenario" "$@"
