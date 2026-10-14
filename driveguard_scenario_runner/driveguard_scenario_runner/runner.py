import argparse
import json
import shutil
import signal
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import rclpy
from rclpy.executors import MultiThreadedExecutor

from .adapter import AdapterError, RouteStatus
from .autoware_adapter import AutowareAdapter
from .awsim import Awsim, SimulatorError
from .monitor import DriveMonitor, Verdict
from .scenario import ScenarioError, load_scenario

MONITOR_HZ = 10.0


def say(msg):
    print(msg, flush=True)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", type=Path, help="scenario YAML file")
    parser.add_argument("--attach", action="store_true", help="use AWSIM and Autoware that are already running")
    parser.add_argument("--rviz", action="store_true", help="show RViz (ignored with --attach)")
    parser.add_argument("--results-dir", type=Path, default=Path("results"), help="default: ./results")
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
    say("Run %s  ->  %s" % (run_id, run_dir))

    result = {
        "run_id": run_id,
        "scenario": scenario.name,
        "mode": "attach" if args.attach else "launch",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "verdict": Verdict.ERROR.value,
        "reason": None,
        "metrics": {},
        "diagnostics": {},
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

    logs = run_dir / "logs"
    sim = Awsim(node, logs, launch=not args.attach)
    stack = AutowareAdapter(node, logs, launch=not args.attach, rviz=args.rviz)
    monitor = None
    t0 = time.monotonic()

    try:
        if not args.attach:
            say("Starting AWSIM")
        sim.start()
        sim.wait_until_publishing(args.awsim_timeout)
        say("AWSIM ready")

        if not args.attach:
            say("Starting Autoware (first launch on a new GPU also builds TensorRT engines)")
        stack.start()
        stack.wait_until_ready(scenario.stack_ready_timeout_s, scenario.initial_pose)
        say("Autoware ready")

        stack.set_goal(scenario.goal)
        say("Route set")

        start_ego = stack.ego_state()
        stack.engage(timeout_s=60.0)
        say("Engaged, driving")

        monitor = DriveMonitor(scenario, start_wall_s=time.monotonic())
        # Count the first meters, driven while engage() was still waiting
        monitor.update(monitor.start_wall_s, RouteStatus.SET, start_ego)
        verdict = None
        while verdict is None:
            verdict = monitor.update(time.monotonic(), stack.route_status(), stack.ego_state())
            time.sleep(1.0 / MONITOR_HZ)
        result["verdict"] = verdict.value
        if verdict != Verdict.PASS:
            result["reason"] = verdict.value
    except (SimulatorError, AdapterError) as e:
        result["reason"] = str(e)
        say(f"ERROR: {e}")
    except KeyboardInterrupt as e:
        result["reason"] = f"interrupted ({e or 'Ctrl+C'})"
        say("Interrupted")
    except Exception as e:
        result["reason"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        result["diagnostics"] = stack.diagnostics()
        if monitor is not None:
            result["metrics"] = monitor.metrics()
        result["wall_time_s"] = round(time.monotonic() - t0, 1)
        print(json.dumps(result, indent=2))

        if not args.attach:
            say("Shutting down Autoware and AWSIM")
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        stack.stop()
        sim.stop()
        executor.shutdown()
        spin_thread.join(timeout=5.0)
        node.destroy_node()
        rclpy.try_shutdown()

    say(f"Verdict: {result['verdict'].upper()}" + (f" ({result['reason']})" if result["reason"] else ""))
    if result["verdict"] == Verdict.PASS.value:
        return 0
    return 2 if result["verdict"] == Verdict.ERROR.value else 1


if __name__ == "__main__":
    sys.exit(main())
