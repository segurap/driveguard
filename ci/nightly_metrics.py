"""Read and label the measurements available in retained simulation evidence."""

import math
from pathlib import Path
from typing import NamedTuple

from driveguard_config_compare.prepare_comparison import startup_phases
from driveguard_scenario_runner.adapter import FallbackState
from driveguard_scenario_runner.scenario import Scenario
from driveguard_scenario_runner.scoring import fallback_timing


class Metric(NamedTuple):
    key: str
    label: str
    unit: str = ""
    compare: bool = True


METRIC_GROUPS = (
    ("Drive and route", (
        Metric("drive_result", "Drive outcome", compare=False),
        Metric("drive_sim_time_s", "Simulated drive time", "s"),
        Metric("distance_traveled_m", "Total distance traveled", "m"),
        Metric("max_speed_mps", "Maximum speed", "m/s"),
        Metric("final_distance_to_goal_m", "Final distance to goal", "m"),
        Metric("arrival_tolerance_m", "Goal tolerance", "m", False),
    )),
    ("Stop scoring", (
        Metric("time_to_stop_s", "Time to sustained stop", "s"),
        Metric("distance_after_fault_m", "Distance after fault", "m"),
        Metric("max_time_to_stop_s", "Maximum allowed time to stop", "s", False),
        Metric("stopped_speed_mps", "Stop speed threshold", "m/s", False),
        Metric("stopped_hold_s", "Required time below threshold", "s", False),
    )),
    ("Fault timing and relay", (
        Metric("planned_start_sim_s", "Requested fault start", "sim s", False),
        Metric("planned_end_sim_s", "Requested fault end", "sim s", False),
        Metric("first_effect_sim_s", "First affected message", "sim s", False),
        Metric("last_effect_sim_s", "Last affected message", "sim s", False),
        Metric("affected_message_span_s", "First to last affected message", "s"),
        Metric("removal_sim_s", "Observed relay removal", "sim s", False),
        Metric("normal_forwarding_sim_s", "First normally forwarded message after window", "sim s", False),
        Metric("injection_offset_ms", "Requested start to first effect", "ms"),
        Metric("injection_timing_target", "Provisional 100 ms first-effect target", compare=False),
        Metric("lidar_dropped", "Dropped LiDAR scans", "scans"),
        Metric("relay_forwarded", "Total forwarded by relay", "messages"),
        Metric("relay_pending", "Pending at report time", "messages"),
        Metric("relay_discarded", "Discarded during cleanup", "messages"),
        Metric("relay_overflow", "Queue overflows", "events"),
    )),
    ("GNSS relay observations", (
        Metric("gnss_dropped", "Dropped GNSS messages", "messages"),
        Metric("gnss_delayed", "Delayed GNSS messages", "messages"),
        Metric("gnss_released_delayed", "Released delayed GNSS messages", "messages"),
        Metric("gnss_configured_delay_s", "Requested message delay", "s", False),
        Metric("gnss_first_release_sim_s", "First delayed release", "sim s", False),
        Metric("gnss_last_release_sim_s", "Last delayed release", "sim s", False),
        Metric("gnss_first_release_delay_s", "First affected message to first delayed release", "s"),
        Metric("gnss_effect_to_normal_s", "First effect to normal forwarding", "s"),
        Metric("gnss_removal_to_normal_s", "Removal to normal forwarding", "s"),
        Metric("gnss_mrm_changes_during_effect_to_normal", "Recorded MRM changes in relay interval", "changes"),
    )),
    ("Autoware fallback diagnostics", (
        Metric("operation_mode", "Last Autoware operation mode (code)", compare=False),
        Metric("autoware_control_enabled", "Autoware control enabled at last observation", compare=False),
        Metric("localization_state", "Last localization initialization state (code)", compare=False),
        Metric("fallback_active_at_fault", "MRM active when the fault took effect", compare=False),
        Metric("fallback_engaged", "Qualifying MRM episode observed", compare=False),
        Metric("fallback_started_sim_s", "Observed MRM onset", "sim s", False),
        Metric("time_to_fallback_s", "First effect to observed MRM onset", "s"),
        Metric("fallback_succeeded_sim_s", "MRM succeeded", "sim s", False),
        Metric("fallback_failed_sim_s", "MRM failed", "sim s", False),
    )),
    ("Wall-clock execution", (
        Metric("wall_time_s", "Total run time", "s"),
        Metric("startup_to_engagement_wall_s", "AWSIM start to engagement", "s"),
        Metric("traffic_light_wait_wall_s", "Traffic-light readiness wait", "s"),
        Metric("driving_wall_s", "Engagement to shutdown", "s"),
    )),
)
METRICS = {metric.key: metric for _, group in METRIC_GROUPS for metric in group}
CORE_TIMES_AND_DISTANCES = (
    "drive_sim_time_s", "distance_traveled_m", "max_speed_mps", "final_distance_to_goal_m",
    "time_to_stop_s", "distance_after_fault_m",
)
MRM_STATES = dict(enumerate((FallbackState.NORMAL, FallbackState.OPERATING,
                            FallbackState.SUCCEEDED, FallbackState.FAILED), start=1))


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def sim_time(event):
    value = event.get("sim_s") if isinstance(event, dict) else None
    return value if finite_number(value) else None


def elapsed(start, end):
    return round(end - start, 3) if finite_number(start) and finite_number(end) and end >= start else None


def gnss_observations(result):
    fault = result.get("fault") or {}
    if fault.get("type") != "gnss_loss" and (fault.get("type"), fault.get("target")) != ("message_delay", "gnss"):
        return None
    first_effect = sim_time(fault.get("first_effect"))
    first_normal = sim_time(fault.get("first_normal_after_removal"))
    effect_to_normal = elapsed(first_effect, first_normal)
    events = (result.get("diagnostics") or {}).get("mrm_events") or []
    event_times = [time for event in events if (time := sim_time(event)) is not None]
    changes = None
    if effect_to_normal is not None and event_times and event_times[0] <= first_effect:
        changes = sum(first_effect <= time <= first_normal for time in event_times[1:])
    return {
        "dropped": fault.get("dropped"), "delayed": fault.get("delayed"),
        "released_delayed": fault.get("released_delayed"),
        "first_release_delay_s": elapsed(first_effect, sim_time(fault.get("first_release"))),
        "effect_to_normal_s": effect_to_normal,
        "removal_to_normal_s": elapsed(sim_time(fault.get("removal")), first_normal),
        "mrm_changes_during_effect_to_normal": changes,
    }


def fault_metrics(result):
    fault = result.get("fault") or {}
    if not fault:
        return {}
    score = result.get("fault_score") or {}
    start, end = fault.get("window_sim_s") or (None, None)
    first_drop, last_drop = fault.get("dropped_sim_s") or (None, None)
    first = first_drop if finite_number(first_drop) else sim_time(fault.get("first_effect"))
    last = last_drop if finite_number(last_drop) else sim_time(fault.get("last_effect"))
    normal = fault.get("restored_sim_s")
    if not finite_number(normal):
        normal = sim_time(fault.get("first_normal_after_removal"))
    offset = (first - start) * 1000 if finite_number(first) and finite_number(start) else None
    target = None
    if offset is not None:
        target = "within target" if abs(offset) <= 100 else "outside target"
    stop_keys = (
        "time_to_stop_s", "distance_after_fault_m", "max_time_to_stop_s", "stopped_speed_mps", "stopped_hold_s",
    )
    metrics = {
        "planned_start_sim_s": start, "planned_end_sim_s": end,
        "first_effect_sim_s": first, "last_effect_sim_s": last,
        "affected_message_span_s": elapsed(first, last),
        "removal_sim_s": sim_time(fault.get("removal")), "normal_forwarding_sim_s": normal,
        "injection_offset_ms": round(offset, 3) if offset is not None else None,
        "injection_timing_target": target,
        "lidar_dropped": fault.get("dropped") if fault.get("type") == "lidar_dropout" else None,
        **{f"relay_{key}": fault.get(key) for key in ("forwarded", "pending", "discarded", "overflow")},
        **{key: score.get(key) for key in stop_keys},
    }
    gnss = gnss_observations(result)
    if gnss is not None:
        metrics.update({f"gnss_{key}": value for key, value in gnss.items()})
        metrics["gnss_configured_delay_s"] = fault.get("delay_s")
        metrics["gnss_first_release_sim_s"] = sim_time(fault.get("first_release"))
        metrics["gnss_last_release_sim_s"] = sim_time(fault.get("last_release"))
        if normal is None and "fallback_engaged" not in score:
            return metrics
    return metrics | mrm_metrics(result, first, normal if gnss is not None else None)


def mrm_metrics(result, first_effect, gnss_end):
    score = result.get("fault_score") or {}
    if "fallback_engaged" in score:
        return {key: score.get(key) for key in METRICS if key.startswith("fallback_") or key == "time_to_fallback_s"}
    if not finite_number(first_effect):
        return {}
    events = [(stamp, MRM_STATES[event["state"]])
              for event in (result.get("diagnostics") or {}).get("mrm_events") or []
              if (stamp := sim_time(event)) is not None and event.get("state") in MRM_STATES
              and (gnss_end is None or stamp <= gnss_end)]
    events.sort(key=lambda event: event[0])
    if not events or events[0][0] > first_effect:
        return {}
    return fallback_timing(events, first_effect)


def run_metrics(run):
    result, scenario = run["result"], run["scenario"]
    drive = result.get("metrics") or {}
    score = result.get("fault_score") or {}
    diagnostics = result.get("diagnostics") or {}
    drive_result = score.get("drive_result")
    if drive_result is None and not scenario.get("faults") and not result.get("fault"):
        drive_result = result.get("verdict")
    runner_log = Path(run["dir"]) / "recording-metadata/runner.log"
    return {
        **{key: drive.get(key) for key in CORE_TIMES_AND_DISTANCES[:4]},
        "drive_result": drive_result,
        "arrival_tolerance_m": scenario.get("arrival_tolerance_m", Scenario.arrival_tolerance_m),
        "wall_time_s": result.get("wall_time_s"),
        **(startup_phases(runner_log) if runner_log.is_file() else {}),
        **{key: diagnostics.get(key) for key in ("operation_mode", "autoware_control_enabled", "localization_state")},
        **fault_metrics(result),
    }
