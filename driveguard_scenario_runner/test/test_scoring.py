from driveguard_scenario_runner.adapter import EgoState
from driveguard_scenario_runner.scoring import fault_metrics


def drive(speeds):
    """One sample per second from t=0 at each speed. Position stays at a stale fix, distance comes from speed."""
    return [EgoState(float(t), 0, 0, speed, 0.0) for t, speed in enumerate(speeds)]


def test_stop_after_the_fault_is_timed_from_the_fault():
    # fault at t=2, slows down, below 0.1 m/s from t=5 on
    samples = drive([10, 10, 10, 6, 2, 0, 0, 0, 0])
    m = fault_metrics(samples, fault_start_s=2.0, stopped_speed_mps=0.1, stopped_hold_s=2.0)
    assert m["time_to_stop_s"] == 3.0
    assert m["distance_after_fault_m"] == 13.0  # (10+6)/2 + (6+2)/2 + (2+0)/2 between t=2 and t=5


def test_never_stopping_has_no_time_to_stop_and_counts_distance_to_the_end():
    samples = drive([10, 10, 10, 10])
    m = fault_metrics(samples, fault_start_s=1.0, stopped_speed_mps=0.1, stopped_hold_s=2.0)
    assert m["time_to_stop_s"] is None
    assert m["distance_after_fault_m"] == 20.0  # 10 m/s from t=1 to t=3


def test_short_stop_doesnt_count():
    # stopped for 1 s at t=2, then moves again, then really stops from t=5
    samples = drive([10, 10, 0, 5, 5, 0, 0, 0])
    m = fault_metrics(samples, fault_start_s=1.0, stopped_speed_mps=0.1, stopped_hold_s=2.0)
    assert m["time_to_stop_s"] == 4.0


def test_stop_before_the_fault_is_ignored():
    # stopped at t=1-3 (a red light), fault at t=4 while driving, never stops after
    samples = drive([10, 0, 0, 0, 10, 10, 10])
    m = fault_metrics(samples, fault_start_s=4.0, stopped_speed_mps=0.1, stopped_hold_s=2.0)
    assert m["time_to_stop_s"] is None
