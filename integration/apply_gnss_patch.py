#!/usr/bin/env python3
"""Configure the pinned Autoware pose initializer for DriveGuard GNSS faults.

This performs the same one-line change as patches/autoware-gnss-input.patch,
without requiring Git. Rebuild tier4_localization_launch after applying it.
"""

import argparse
from pathlib import Path
import sys


RELATIVE_LAUNCH = Path(
    "tier4_universe_launch/tier4_localization_launch/launch/"
    "pose_twist_estimator/pose_twist_estimator.launch.xml"
)
ORIGINAL = b'<let name="sub_gnss_pose_cov" value="/sensing/gnss/pose_with_covariance"/>'
PATCHED = (
    b'<let name="sub_gnss_pose_cov" value="$(env DRIVEGUARD_GNSS_INPUT '
    b'/sensing/gnss/pose_with_covariance)"/>'
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--autoware-launch-repo", type=Path,
        default=Path.home() / "autoware/src/launcher/autoware_launch",
        help="path to the Autoware launch source checkout",
    )
    args = parser.parse_args(argv)
    path = args.autoware_launch_repo / RELATIVE_LAUNCH
    try:
        content = path.read_bytes()
        original_count, patched_count = content.count(ORIGINAL), content.count(PATCHED)
        if original_count == 0 and patched_count == 1:
            print(f"Already configured: {path}")
        elif original_count == 1 and patched_count == 0:
            path.write_bytes(content.replace(ORIGINAL, PATCHED, 1))
            print(f"Updated: {path}")
        else:
            print(f"Expected exactly one unmodified or patched GNSS setting in {path}; no changes made.",
                  file=sys.stderr)
            return 1
    except OSError as exc:
        print(f"Could not update {path}: {exc}", file=sys.stderr)
        return 1
    print("Rebuild tier4_localization_launch and source the Autoware workspace before running.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
