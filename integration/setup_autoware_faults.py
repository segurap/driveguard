#!/usr/bin/env python3
"""Check or install the DriveGuard fault remaps in an existing Autoware workspace."""

import argparse
import ast
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile

from integration.apply_gnss_patch import RELATIVE_LAUNCH, patched_content as patch_gnss


LIDAR_LAUNCH = Path(
    "sensor_kit/sample_sensor_kit_launch/common_sensor_launch/launch/nebula_node_container.launch.py"
)
LIDAR_ORIGINAL = b'("input", "pointcloud_raw_ex"),'
LIDAR_PATCHED = b'("input", os.environ.get("DRIVEGUARD_LIDAR_INPUT", "pointcloud_raw_ex")),'


def patch_lidar(content):
    original_count, patched_count = content.count(LIDAR_ORIGINAL), content.count(LIDAR_PATCHED)
    if (original_count, patched_count) not in ((1, 0), (0, 1)):
        raise ValueError("Expected one original or patched crop-box LiDAR input.")
    tree = ast.parse(content)
    imports_os = any(
        isinstance(node, ast.Import)
        and any(alias.name == "os" and alias.asname in (None, "os") for alias in node.names)
        for node in tree.body
    )
    if not imports_os:
        if content.count(b"\nimport launch\n") != 1:
            raise ValueError("Could not safely locate the LiDAR launch imports.")
        content = content.replace(b"\nimport launch\n", b"\nimport os\n\nimport launch\n", 1)
    return content.replace(LIDAR_ORIGINAL, LIDAR_PATCHED, 1)


def installed_layout(workspace):
    marker = workspace / "install/.colcon_install_layout"
    if marker.is_file():
        layout = marker.read_text().strip()
        if layout not in ("merged", "isolated"):
            raise ValueError(f"Unrecognized colcon install layout in {marker}")
        return layout
    return "merged" if (workspace / "install/share/ament_index").is_dir() else "isolated"


def installations(workspace, layout):
    patches = (
        ("tier4_localization_launch", RELATIVE_LAUNCH, patch_gnss),
        ("common_sensor_launch", LIDAR_LAUNCH, patch_lidar),
    )
    for package, source_path, patch in patches:
        prefix = workspace / "install"
        if layout == "isolated":
            prefix /= package
        launch_path = Path(*source_path.parts[source_path.parts.index("launch"):])
        installed = prefix / "share" / package / launch_path
        source = workspace / "src/launcher/autoware_launch" / source_path
        yield package, source, installed, patch


def is_patched(path, patch):
    if not path.is_file():
        return False
    content = path.read_bytes()
    try:
        return patch(content) == content
    except (ValueError, SyntaxError):
        return False


@contextmanager
def installation_lock():
    lock_path = Path(tempfile.gettempdir()) / f"driveguard-recorded-run-{os.getuid()}.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("A DriveGuard simulation is active. Stop it before rebuilding Autoware.") from exc
        yield


def install(workspace, check_only):
    setup = workspace / "install/setup.bash"
    if not setup.is_file():
        raise ValueError(f"Autoware workspace setup not found: {setup}")
    layout = installed_layout(workspace)
    launch_files = list(installations(workspace, layout))
    missing = [(package, source, installed, patch) for package, source, installed, patch in launch_files
               if not is_patched(installed, patch)]
    if not missing:
        print(f"Autoware GNSS and LiDAR remaps verified in {workspace / 'install'}.")
        return
    for package, _, installed, _ in missing:
        print(f"{package}: installed remap needs updating ({installed})", flush=True)
    if check_only:
        raise ValueError("One or more installed Autoware fault remaps are missing.")

    with installation_lock():
        active = subprocess.run(
            ["pgrep", "-af", "[A]WSIM-Demo-Lightweight.x86_64|[e]2e_simulator.launch.xml"], check=False,
        )
        if active.returncode != 1:
            raise ValueError("Simulator or stack processes exist, or the process check failed.")

        # Validate both sources before editing either. A rerun can rebuild a previously patched source.
        changes = []
        for package, source, installed, patch in missing:
            try:
                original = source.read_bytes()
                changes.append((package, source, original, patch(original), installed))
            except (OSError, ValueError, SyntaxError) as exc:
                raise ValueError(f"Cannot safely patch {source}: {exc}") from exc

        for package, source, original, updated, installed in changes:
            # Preserve the existing install layout and whether this package uses symlinks.
            build_args = ["--merge-install"] if layout == "merged" else []
            if installed.is_symlink():
                build_args.append("--symlink-install")
            if updated != original:
                source.write_bytes(updated)
                print(f"Patched {source}", flush=True)
            subprocess.run(
                ["bash", "-ec", 'source /opt/ros/humble/setup.bash; source "$1"; shift; exec colcon build "$@"',
                 "setup-autoware-faults", str(setup), *build_args, "--packages-select", package],
                cwd=workspace, check=True,
            )

        for _, _, installed, patch in launch_files:
            if not is_patched(installed, patch):
                raise ValueError(f"Rebuild did not install the expected remap: {installed}")
    print("Autoware GNSS and LiDAR remaps installed and verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.home() / "autoware")
    parser.add_argument("--check", action="store_true", help="Check installed launch files without changing them")
    args = parser.parse_args()
    try:
        install(args.workspace.expanduser().resolve(), args.check)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Autoware fault setup failed: {exc}\n")


if __name__ == "__main__":
    main()
