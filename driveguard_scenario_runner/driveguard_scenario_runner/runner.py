import argparse
import json
import math
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import rclpy
from rclpy.executors import MultiThreadedExecutor

from .adapter import AdapterError, RouteStatus, StopInterfaceUnavailable
from .abort import service_name
from .autoware_adapter import DEFAULT_AUTOWARE_DIR, AutowareAdapter
from .awsim import Awsim, SimulatorError
from .compare import write_atomically
from .faults import GNSS_INJECTED_TOPIC, LIDAR_INJECTED_NAME, FaultError, LidarDropout, ScheduledRelay
from .monitor import OUTCOMES, DriveMonitor, Outcome, Verdict
from .scenario import ScenarioError, load_scenario
from .scoring import fallback_timing, fault_metrics
from .stack_config import DEFAULT_STACK_CONFIG, StackConfigError, available_configs, commit_matches, load_stack_config

DEFAULT_PINS = Path.home() / "driveguard-env/pins.env"
MONITOR_HZ = 10.0
ABORT_MAX_SAMPLE_GAP_S = 0.5


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def arm_fault(dropout, sim, timeout_s=5.0):
    if isinstance(dropout, ScheduledRelay):
        dropout.arm(None)  # ScheduledRelay uses its own /clock subscription.
        return
    # A full ego state also requires the slower GNSS position; LiDAR needs
    # only a simulator timestamp from the velocity stream.
    deadline = time.monotonic() + timeout_s
    engage_sim_s = sim.sim_time_s()
    while engage_sim_s is None and time.monotonic() < deadline:
        time.sleep(0.05)
        engage_sim_s = sim.sim_time_s()
    if engage_sim_s is None:
        raise SimulatorError(f"cannot arm LiDAR fault: no simulator velocity timestamp received within {timeout_s:g}s")
    dropout.arm(engage_sim_s)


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


def versions(scenario_path: Path, pins_path: Path, autoware_dir=DEFAULT_AUTOWARE_DIR) -> dict:
    return {
        "driveguard": git_commit(scenario_path.resolve().parent),
        "autoware": git_commit(autoware_dir),
        "pins": read_pins(pins_path),
        "autoware_patches": read_patches(pins_path),
    }


def score_fault_run(result, scenario, dropout, monitor, stack, drive_verdict):
    # a fault run passes or fails on how the car reacted to the fault, not on reaching the goal
    if drive_verdict == Verdict.NO_SIM_DATA:
        # no speed or position at all, so theres no reaction to score and the run stays invalid
        return
    evidence = dropout.report()
    if "first_effect" in evidence:
        if evidence["first_effect"] is not None and (evidence["removal_reason"] != "scheduled" or evidence["pending"]):
            result["verdict"] = Verdict.ERROR.value
            result["reason"] = "drive ended before fault removal or delayed messages were delivered"
            return
        effect = evidence["first_effect"]
        dropped_sim_s = [effect["sim_s"]] if effect else None
    else:
        dropped_sim_s = evidence["dropped_sim_s"]
    if dropped_sim_s is None:
        # the fault never happened so this wasnt the test we asked for
        result["verdict"] = Verdict.ERROR.value
        result["reason"] = f"drive ended ({drive_verdict.value}) before the fault started"
        return
    # score from when the first scan was really dropped, not when it was planned
    fault_start_s = dropped_sim_s[0]

    max_time_to_stop_s = dropout.fault.max_time_to_stop_s
    if max_time_to_stop_s is None:
        result["fault_score"] = {"fault_start_sim_s": fault_start_s, "drive_result": drive_verdict.value}
        return
    metrics = fault_metrics(monitor.samples, fault_start_s, scenario.stuck_speed_mps, scenario.stopped_hold_s)
    result["fault_score"] = {
        "fault_start_sim_s": fault_start_s,
        "max_time_to_stop_s": max_time_to_stop_s,
        "stopped_speed_mps": scenario.stuck_speed_mps,
        "stopped_hold_s": scenario.stopped_hold_s,
        "time_to_stop_s": metrics["time_to_stop_s"],
        "distance_after_fault_m": metrics["distance_after_fault_m"],
        "drive_result": drive_verdict.value,  # how the drive ended, just for info
    }
    # what the stack said it did, next to the score but it doesnt decide the verdict
    result["fault_score"].update(fallback_timing(stack.fallback_events(), fault_start_s))

    time_to_stop_s = metrics["time_to_stop_s"]
    if time_to_stop_s is None:
        result["verdict"] = Verdict.FAIL_NO_STOP.value
        result["reason"] = "never stopped after the fault"
    elif time_to_stop_s > max_time_to_stop_s:
        result["verdict"] = Verdict.FAIL_NO_STOP.value
        result["reason"] = f"stopped {time_to_stop_s:g}s after the fault, limit is {max_time_to_stop_s:g}s"
    else:
        result["verdict"] = Verdict.PASS.value
        result["reason"] = None


def observe_abort_stop(sim, scenario, timeout_s):
    sample = sim.speed_sample()
    last_stamp = sample[0] if sample else float("-inf")
    last_observed_at = None
    slow_since = None
    deadline = time.monotonic() + timeout_s
    while (observed_at := time.monotonic()) < deadline:
        sample = sim.speed_sample()
        if sample and sample[0] > last_stamp:
            stamp, speed = sample
            # A gap in simulation time or in observed updates breaks the hold.
            if (stamp - last_stamp > ABORT_MAX_SAMPLE_GAP_S
                    or (last_observed_at is not None
                        and observed_at - last_observed_at > ABORT_MAX_SAMPLE_GAP_S)):
                slow_since = None
            last_stamp = stamp
            last_observed_at = observed_at
            if speed < scenario.stuck_speed_mps:
                if slow_since is None:
                    slow_since = stamp
                if stamp - slow_since >= scenario.stopped_hold_s:
                    return "stopped"
            else:
                slow_since = None
        time.sleep(1.0 / MONITOR_HZ)
    return "timed_out"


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
    parser.add_argument("--abort-stop-timeout", type=float, default=10.0,
                        help="wall-clock seconds to observe a stop after acknowledgment")
    parser.add_argument("--enable-abort-service", action="store_true",
                        help="accept run-scoped abort requests on the simulation ROS graph")
    parser.add_argument(
        "--stack-config", default=DEFAULT_STACK_CONFIG,
        help=f"stack configuration profile name or YAML path (default: {DEFAULT_STACK_CONFIG}; "
             f"available: {', '.join(available_configs()) or 'none'})",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.abort_stop_timeout) or args.abort_stop_timeout <= 0:
        parser.error("--abort-stop-timeout must be finite and positive")
    return args


def save_result(run_dir, result):
    path = run_dir / "result.json"
    try:
        write_atomically(path, json.dumps(result, indent=2) + "\n")
    except OSError as exc:
        print(f"Cannot save run result to {path}: {exc}", file=sys.stderr)
        return False
    return True


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        scenario = load_scenario(args.scenario)
    except (OSError, ScenarioError) as e:
        print(f"Bad scenario: {e}", file=sys.stderr)
        return 2
    try:
        stack_cfg = load_stack_config(args.stack_config)
    except StackConfigError as e:
        print(f"Bad stack config: {e}", file=sys.stderr)
        return 2

    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{scenario.name}"
    run_dir = args.results_dir / run_id
    try:
        run_dir.mkdir(parents=True)
        shutil.copy(args.scenario, run_dir / "scenario.yaml")
    except OSError as exc:
        print(f"Cannot prepare run evidence at {run_dir}: {exc}", file=sys.stderr)
        return 2
    log("Run %s  ->  %s" % (run_id, run_dir))

    result = {
        "run_id": run_id,
        "scenario": scenario.name,
        "mode": "attach" if args.attach else "launch",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "versions": versions(args.scenario, args.pins, stack_cfg.autoware_path()),
        "outcome": Outcome.INVALID.value,
        "verdict": Verdict.ERROR.value,
        "reason": None,
        "metrics": {},
        "diagnostics": {},
        "fault": None,
    }
    autoware_commit = git_commit(stack_cfg.autoware_path())
    match = commit_matches(stack_cfg.expected_autoware_commit, autoware_commit)
    result["stack"] = {
        "name": stack_cfg.name,
        "autoware_dir": str(stack_cfg.autoware_path()),
        "autoware_commit": autoware_commit,
        "expected_commit": stack_cfg.expected_autoware_commit,
        "commit_match": match,
    }
    # In attach mode the running Autoware may not come from this workspace, so only
    # a launch can be verified against the profile's pinned commit.
    if not args.attach and stack_cfg.expected_autoware_commit and match is not True:
        result["reason"] = (
            f"stack config {stack_cfg.name}: {stack_cfg.autoware_path()} is at commit {autoware_commit or 'unknown'}, "
            f"expected {stack_cfg.expected_autoware_commit}"
        )
        save_result(run_dir, result)
        log(f"ERROR: {result['reason']}")
        return 2

    def on_signal(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")

    rclpy.init()
    previous_sigint = signal.signal(signal.SIGINT, on_signal)
    previous_sigterm = signal.signal(signal.SIGTERM, on_signal)
    node = rclpy.create_node("driveguard_scenario_runner")
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    spin_thread = threading.Thread(target=executor.spin, daemon=True)
    spin_thread.start()

    # the relay has to be up before autoware starts, autoware needs lidar to localize
    dropout = None
    lidar_input = None
    gnss_input = None
    if scenario.faults:
        fault = scenario.faults[0]
        dropout = LidarDropout(node, fault) if fault.type == "lidar_dropout" else ScheduledRelay(node, fault)
        if fault.type == "lidar_dropout" or fault.target == "lidar":
            lidar_input = LIDAR_INJECTED_NAME
        elif fault.type == "gnss_loss" or fault.target == "gnss":
            gnss_input = GNSS_INJECTED_TOPIC

    logs = run_dir / "logs"
    sim = Awsim(node, logs, launch=not args.attach)
    stack = AutowareAdapter(node, logs, launch=not args.attach, rviz=args.rviz,
                            lidar_input=lidar_input, gnss_input=gnss_input, stack_config=stack_cfg)
    monitor = None
    engagement_requested = False
    abort_service = None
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

        start_ego = sim.ego_state()
        engagement_requested = True
        stack.engage(timeout_s=60.0)
        log("Engaged, driving")
        if dropout:
            arm_fault(dropout, sim)
            log(f"{dropout.fault.type} in {dropout.fault.start_after_s:g}s for {dropout.fault.duration_s:g}s")

        monitor = DriveMonitor(scenario, start_wall_s=time.monotonic())
        # Count the first meters, driven while engage() was still waiting
        monitor.update(monitor.start_wall_s, RouteStatus.SET, start_ego)
        verdict = None
        fault_started = False
        fault_ended = False
        next_wiring_check = time.monotonic() + 1.0
        abort_requested = threading.Event()
        if args.enable_abort_service:
            from std_srvs.srv import Trigger

            def request_operator_abort(_request, response):
                abort_requested.set()
                response.success = True
                response.message = f"Abort queued for {run_id}. Check result.json for the outcome."
                return response

            abort_service = node.create_service(Trigger, service_name(run_id), request_operator_abort)
        while verdict is None:
            if abort_requested.is_set():
                raise KeyboardInterrupt("abort_run request")
            verdict = monitor.update(time.monotonic(), stack.route_status(), sim.ego_state())
            if dropout:
                if isinstance(dropout, ScheduledRelay) and time.monotonic() >= next_wiring_check:
                    dropout.check_wiring()
                    next_wiring_check = time.monotonic() + 1.0
                dropped, ended = dropout.progress()
                if dropped > 0 and not fault_started:
                    log(f"{dropout.fault.type} started")
                    fault_started = True
                if ended and not fault_ended:
                    log(f"{dropout.fault.type} ended")
                    fault_ended = True
            time.sleep(1.0 / MONITOR_HZ)
        if abort_service is not None:
            node.destroy_service(abort_service)
        if abort_requested.is_set():
            raise KeyboardInterrupt("abort_run request")
        result["verdict"] = verdict.value
        if verdict != Verdict.PASS:
            result["reason"] = verdict.value
        if dropout:
            if isinstance(dropout, ScheduledRelay):
                dropout.check_wiring()
            score_fault_run(result, scenario, dropout, monitor, stack, verdict)
    except (SimulatorError, AdapterError, FaultError) as e:
        result["verdict"] = Verdict.ERROR.value
        result["reason"] = str(e)
        log(f"ERROR: {e}")
    except KeyboardInterrupt as e:
        if abort_service is not None:
            node.destroy_service(abort_service)
            abort_service = None
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        result["verdict"] = Verdict.ABORTED.value
        result["reason"] = f"interrupted ({e or 'Ctrl+C'})"
        log("Interrupted")
        abort = result["abort"] = {"requested_at": datetime.now().astimezone().isoformat(),
                                   "outcome": "not_engaged"}
        if not engagement_requested:
            abort["reason"] = "No active drive to abort. Engagement was not requested."
            log(abort["reason"])
        if dropout:
            try:
                dropout.deactivate()
            except Exception as exc:
                abort["fault_deactivation_error"] = str(exc)
        if engagement_requested:
            abort["stop_requested_at"] = datetime.now().astimezone().isoformat()
            try:
                stack.request_stop(timeout_s=args.abort_stop_timeout)
            except StopInterfaceUnavailable as exc:
                abort.update(outcome="interface_unavailable", reason=str(exc))
            except Exception as exc:
                abort.update(outcome="stop_request_failed", reason=str(exc))
            else:
                abort.update(outcome=observe_abort_stop(sim, scenario, args.abort_stop_timeout),
                             speed_threshold_mps=scenario.stuck_speed_mps,
                             hold_s=scenario.stopped_hold_s,
                             timeout_s=args.abort_stop_timeout)
    except Exception as e:
        result["verdict"] = Verdict.ERROR.value
        result["reason"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        # Stop callbacks before destroying relay ROS entities, including on early errors.
        executor.shutdown()
        spin_thread.join(timeout=5.0)
        if monitor is not None:
            result["metrics"] = monitor.metrics()
        if dropout:
            if isinstance(dropout, ScheduledRelay):
                try:
                    dropout.close()
                except Exception as exc:
                    result["verdict"] = Verdict.ERROR.value
                    result["reason"] = f"fault cleanup failed: {exc}"
                if dropout.error:
                    result["verdict"] = Verdict.ERROR.value
                    result["reason"] = f"fault relay failed: {dropout.error}"
            result["fault"] = dropout.report()
        try:
            result["diagnostics"] = stack.diagnostics()
        except Exception as exc:
            result["verdict"] = Verdict.ERROR.value
            result["reason"] = f"diagnostics failed: {exc}"
        # after everything above that can still turn the run into an error
        result["outcome"] = OUTCOMES[Verdict(result["verdict"])].value
        result["wall_time_s"] = round(time.monotonic() - t0, 1)
        saved = save_result(run_dir, result)

        if not args.attach:
            log("Shutting down Autoware and AWSIM")
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        stack.stop()
        sim.stop()
        node.destroy_node()
        rclpy.try_shutdown()
        signal.signal(signal.SIGINT, previous_sigint)
        signal.signal(signal.SIGTERM, previous_sigterm)

    if not saved:
        return 2
    log(f"Verdict: {result['verdict'].upper()}" + (f" ({result['reason']})" if result["reason"] else ""))
    log(f"Outcome: {result['outcome'].upper()}")
    log(f"Result: {run_dir / 'result.json'}")
    if result["outcome"] == Outcome.PASSED.value:
        return 0
    if result["outcome"] == Outcome.ABORTED.value or result["outcome"] == Outcome.INVALID.value:
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
