#!/usr/bin/env python3
"""Configure the pinned Autoware pose initializer for DriveGuard GNSS faults.

This applies the GNSS remap from driveguard-env without requiring Git.
Rebuild tier4_localization_launch after applying it.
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


def patched_content(content):
    original_count, patched_count = content.count(ORIGINAL), content.count(PATCHED)
    if (original_count, patched_count) not in ((1, 0), (0, 1)):
        raise ValueError("Expected exactly one unmodified or patched GNSS setting")
    return content.replace(ORIGINAL, PATCHED, 1)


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
        updated = patched_content(content)
        if updated == content:
            print(f"Already configured: {path}")
        else:
            path.write_bytes(updated)
            print(f"Updated: {path}")
    except ValueError as exc:
        print(f"{exc} in {path}; no changes made.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Could not update {path}: {exc}", file=sys.stderr)
        return 1
    print("Rebuild tier4_localization_launch and source the Autoware workspace before running.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
