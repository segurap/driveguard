import argparse
import json
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import rclpy
from rclpy.executors import MultiThreadedExecutor

from .adapter import AdapterError, RouteStatus
from .autoware_adapter import DEFAULT_AUTOWARE_DIR, AutowareAdapter
from .awsim import Awsim, SimulatorError
from .faults import LIDAR_INJECTED_NAME, FaultError, LidarDropout
from .monitor import DriveMonitor, Verdict
from .scenario import ScenarioError, load_scenario

DEFAULT_PINS = Path.home() / "driveguard-env/pins.env"
MONITOR_HZ = 10.0


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def git_commit(path) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    )
    return result.stdout.strip() if result.returncode == 0 else None


def read_pins(path: Path) -> dict:
    if not path.exists():
        return {}
    pins = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            pins[key.strip()] = value.strip().strip('"')
    return pins


def read_patches(pins_path: Path) -> list:
    patches_dir = pins_path.parent / "patches"
    return sorted(str(p.relative_to(patches_dir)) for p in patches_dir.rglob("*.patch")) if patches_dir.is_dir() else []


def versions(scenario_path: Path, pins_path: Path) -> dict:
    return {
        "driveguard": git_commit(scenario_path.resolve().parent),
        "autoware": git_commit(DEFAULT_AUTOWARE_DIR),
        "pins": read_pins(pins_path),
        "autoware_patches": read_patches(pins_path),
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", type=Path, help="scenario YAML file")
    parser.add_argument("--attach", action="store_true", help="use AWSIM and Autoware that are already running")
    parser.add_argument("--rviz", action="store_true", help="show RViz (ignored with --attach)")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="default: ./results")
    parser.add_argument(
        "--pins", type=Path, default=DEFAULT_PINS, help=f"pins file to record (default: {DEFAULT_PINS})"
    )
    parser.add_argument("--awsim-timeout", type=float, default=180.0, help="seconds to wait for AWSIM's scene")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        scenario = load_scenario(args.scenario)
    except (OSError, ScenarioError) as e:
        print(f"Bad scenario: {e}", file=sys.stderr)
        return 2

    run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{scenario.name}"
    run_dir = args.results_dir / run_id
    run_dir.mkdir(parents=True)
    shutil.copy(args.scenario, run_dir / "scenario.yaml")
    log("Run %s  ->  %s" % (run_id, run_dir))

    result = {
        "run_id": run_id,
        "scenario": scenario.name,
        "mode": "attach" if args.attach else "launch",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "versions": versions(args.scenario, args.pins),
        "verdict": Verdict.ERROR.value,
        "reason": None,
        "metrics": {},
        "diagnostics": {},
        "fault": None,
    }

    def on_signal(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")

    signal.signal(signal.SIGTERM, on_signal)

    rclpy.init()
    node = rclpy.create_node("driveguard_scenario_runner")
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    spin_thread = threading.Thread(target=executor.spin, daemon=True)
    spin_thread.start()

    # the relay has to be up before autoware starts, autoware needs lidar to localize
    dropout = None
    lidar_input = None
    if scenario.faults:
        dropout = LidarDropout(node, scenario.faults[0])
        lidar_input = LIDAR_INJECTED_NAME

    logs = run_dir / "logs"
    sim = Awsim(node, logs, launch=not args.attach)
    stack = AutowareAdapter(node, logs, launch=not args.attach, rviz=args.rviz, lidar_input=lidar_input)
    monitor = None
    t0 = time.monotonic()

    try:
        if not args.attach:
            log("Starting AWSIM")
        sim.start()
        sim.wait_until_publishing(args.awsim_timeout)
        log("AWSIM ready")

        if not args.attach:
            log("Starting Autoware (first launch on a new GPU also builds TensorRT engines)")
        stack.start()
        stack.wait_until_ready(scenario.stack_ready_timeout_s, scenario.initial_pose)
        log("Autoware ready")
        if dropout:
            dropout.check_wiring()

        stack.set_goal(scenario.goal)
        log("Route set")

        if scenario.require_traffic_lights:
            log(f"Waiting up to {scenario.stack_ready_timeout_s:g}s for traffic-light output")
            stack.wait_for_traffic_lights(scenario.stack_ready_timeout_s)
            log("Traffic-light output ready")

        start_ego = stack.ego_state()
        stack.engage(timeout_s=60.0)
        log("Engaged, driving")
        if dropout:
            dropout.arm(stack.ego_state().sim_time_s)
            log(f"LiDAR dropout in {dropout.fault.start_after_s:g}s for {dropout.fault.duration_s:g}s")

        monitor = DriveMonitor(scenario, start_wall_s=time.monotonic())
        # Count the first meters, driven while engage() was still waiting
        monitor.update(monitor.start_wall_s, RouteStatus.SET, start_ego)
        verdict = None
        fault_started = False
        fault_ended = False
        while verdict is None:
            verdict = monitor.update(time.monotonic(), stack.route_status(), stack.ego_state())
            if dropout:
                dropped, ended = dropout.progress()
                if dropped > 0 and not fault_started:
                    log("LiDAR dropout started")
                    fault_started = True
                if ended and not fault_ended:
                    log("LiDAR dropout ended")
                    fault_ended = True
            time.sleep(1.0 / MONITOR_HZ)
        result["verdict"] = verdict.value
        if verdict != Verdict.PASS:
            result["reason"] = verdict.value
        if dropout:
            dropped, _ = dropout.progress()
            if dropped == 0:
                # the fault never happened so this wasnt the test we asked for
                result["verdict"] = Verdict.ERROR.value
                result["reason"] = f"drive ended ({verdict.value}) before the fault started"
    except (SimulatorError, AdapterError, FaultError) as e:
        result["reason"] = str(e)
        log(f"ERROR: {e}")
    except KeyboardInterrupt as e:
        result["reason"] = f"interrupted ({e or 'Ctrl+C'})"
        log("Interrupted")
    except Exception as e:
        result["reason"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        result["diagnostics"] = stack.diagnostics()
        if monitor is not None:
            result["metrics"] = monitor.metrics()
        if dropout:
            result["fault"] = dropout.report()
        result["wall_time_s"] = round(time.monotonic() - t0, 1)
        # print(json.dumps(result, indent=2))
        (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n")

        if not args.attach:
            log("Shutting down Autoware and AWSIM")
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        stack.stop()
        sim.stop()
        executor.shutdown()
        spin_thread.join(timeout=5.0)
        node.destroy_node()
        rclpy.try_shutdown()

    log(f"Verdict: {result['verdict'].upper()}" + (f" ({result['reason']})" if result["reason"] else ""))
    log(f"Result: {run_dir / 'result.json'}")
    if result["verdict"] == Verdict.PASS.value:
        return 0
    return 2 if result["verdict"] == Verdict.ERROR.value else 1


if __name__ == "__main__":
    sys.exit(main())
