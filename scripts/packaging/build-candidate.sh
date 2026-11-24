#!/usr/bin/env bash
set -eo pipefail

# Build only the candidate exported from the selected Git commit.
workspace="${1:?workspace is required}"
ros_setup="${2:?ROS setup path is required}"
package="${3:?package name is required}"
read -r -a executables <<< "$4"
read -r -a scenarios <<< "$5"
read -r -a profiles <<< "$6"
cd "$workspace"
output="$PWD"
source "$ros_setup"
if [ -n "${7:-}" ]; then
    # Include the stack overlay when building for a live smoke run.
    source "$7"
fi
colcon build --packages-select "$package" 2>&1 | tee "$output/build.log"

# Verify ROS resolves the package from the new installation.
source install/setup.bash
prefix="$(ros2 pkg prefix "$package")"
test "$(realpath "$prefix")" = "$(realpath "install/$package")"
{
    printf 'Package prefix: %s\n' "$prefix"
    ros2 pkg executables "$package"
    for command in "${executables[@]}"; do
        test -x "$prefix/lib/$package/$command"
    done
    for scenario in "${scenarios[@]}"; do
        file="$prefix/share/$package/scenarios/$scenario.yaml"
        test -f "$file"
        printf '%s\n' "$file"
    done
    for profile in "${profiles[@]}"; do
        file="$(find "$prefix/lib" -path "*/$package/configs/$profile.yaml" -print -quit)"
        test -n "$file"
        printf '%s\n' "$file"
    done
} | tee "$output/installed-files.txt"
