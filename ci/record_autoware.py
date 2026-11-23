"""Add optional camera capture around a CI scenario using the existing supervisor."""

import argparse
import json
from pathlib import Path
import signal

from driveguard_config_compare.recording.recorded_run import ros_command, supervise


def interrupt(signum, _frame):
    raise KeyboardInterrupt(f"signal {signum}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("recorder", type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.command:
        parser.error("A scenario runner command is required.")

    results_link = args.directory / "results"
    results_link.symlink_to(args.results.resolve(), target_is_directory=True)
    recorder = ros_command(args.workspace, [
        "python3", str(args.recorder), "--output-dir", str(args.directory / "camera"), "--fps", "5",
    ])
    signal.signal(signal.SIGTERM, interrupt)
    try:
        recording_exit = supervise(args.directory, args.command, recorder)
    finally:
        results_link.unlink()

    status = json.loads((args.directory / "status.json").read_text())
    if recording_exit:
        print(f"Camera capture or runner failed. Details: {args.directory / 'status.json'}", flush=True)
    return status["runner_exit"] or recording_exit


if __name__ == "__main__":
    raise SystemExit(main())
