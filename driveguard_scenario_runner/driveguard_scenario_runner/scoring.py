"""How the car reacted to a fault, worked out from the monitor's samples after the run."""

from .adapter import FallbackState
from .monitor import traveled_m


def fault_metrics(samples, fault_start_s, stopped_speed_mps, stopped_hold_s):
    # samples are EgoStates in time order, all times are sim seconds
    after_fault = [ego for ego in samples if ego.sim_time_s >= fault_start_s]

    # stopped = slower than stopped_speed_mps for at least stopped_hold_s in a row
    stopped_at_s = None
    slow_since_s = None
    for ego in after_fault:
        if ego.speed_mps < stopped_speed_mps:
            if slow_since_s is None:
                slow_since_s = ego.sim_time_s
            if ego.sim_time_s - slow_since_s >= stopped_hold_s:
                stopped_at_s = slow_since_s
                break
        else:
            slow_since_s = None

    # distance from the fault until it stopped, or until the run ended if it never did
    distance_m = 0.0
    previous = None
    for ego in after_fault:
        if stopped_at_s is not None and ego.sim_time_s > stopped_at_s:
            break
        if previous is not None:
            distance_m += traveled_m(previous, ego)
        previous = ego

    time_to_stop_s = None
    if stopped_at_s is not None:
        time_to_stop_s = round(stopped_at_s - fault_start_s, 3)
    return {
        "time_to_stop_s": time_to_stop_s,
        "distance_after_fault_m": round(distance_m, 2),
    }


def fallback_timing(events, fault_start_s):
    # events are (sim_s, FallbackState) changes from the stack adapter, in time order. only an episode that gets to
    # succeeded or failed before going back to normal counts: autoware flickers into operating for 0.1-0.5 s with no
    # fault at all (7 times in the 2026-11-08 dropout run) and one of those could land right after the fault
    start_s = None  # when the current episode went to operating, None while normal
    terminal = None  # (sim_s, state) once it got to succeeded or failed
    for sim_s, state in events:
        if state == FallbackState.NORMAL:
            if terminal is not None and sim_s > fault_start_s:
                break  # first full episode that wasnt over before the fault
            start_s = None
            terminal = None
            continue
        if start_s is None:
            start_s = sim_s
        if terminal is None and state in (FallbackState.SUCCEEDED, FallbackState.FAILED):
            terminal = (sim_s, state)

    timing = {
        "fallback_engaged": False,
        "fallback_active_at_fault": False,
        "fallback_started_sim_s": None,
        "time_to_fallback_s": None,
        "fallback_succeeded_sim_s": None,
        "fallback_failed_sim_s": None,
    }
    if terminal is None:
        return timing
    if start_s < fault_start_s:
        # already on when the fault started so theres no detection time to give
        timing["fallback_active_at_fault"] = True
    else:
        timing["fallback_started_sim_s"] = round(start_s, 3)
        timing["time_to_fallback_s"] = round(start_s - fault_start_s, 3)
    terminal_s, terminal_state = terminal
    key = "fallback_succeeded_sim_s" if terminal_state == FallbackState.SUCCEEDED else "fallback_failed_sim_s"
    timing[key] = round(terminal_s, 3)
    timing["fallback_engaged"] = True
    return timing
