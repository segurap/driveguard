#!/usr/bin/env bash
# Install the ROS 2 Humble interfaces used by the fake stack.
set -euo pipefail

apt-get install -y --no-install-recommends \
    python3-colcon-common-extensions \
    python3-pytest \
    python3-yaml \
    ros-humble-sensor-msgs \
    ros-humble-autoware-adapi-v1-msgs=1.9.2-2jammy.20261105.205207 \
    ros-humble-autoware-perception-msgs=1.13.0-1jammy.20261105.203023 \
    ros-humble-autoware-vehicle-msgs=1.13.0-1jammy.20261105.204312 \
    "$@"
