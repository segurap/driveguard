"""How the car reacted to a fault, worked out from the monitor's samples after the run."""

import math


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
            distance_m += math.hypot(ego.x - previous.x, ego.y - previous.y)
        previous = ego

    time_to_stop_s = None
    if stopped_at_s is not None:
        time_to_stop_s = round(stopped_at_s - fault_start_s, 3)
    return {
        "time_to_stop_s": time_to_stop_s,
        "distance_after_fault_m": round(distance_m, 2),
    }
