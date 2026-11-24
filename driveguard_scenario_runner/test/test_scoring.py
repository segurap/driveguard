from driveguard_scenario_runner.adapter import EgoState, FallbackState
from driveguard_scenario_runner.scoring import fallback_timing, fault_metrics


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


# mrm changes from results/20261108-225202_shinjuku_lidar_dropout, first scan dropped at 102.69
REAL_RUN_FAULT_S = 102.69
REAL_RUN_EVENTS = [
    (37.91, FallbackState.OPERATING), (38.41, FallbackState.NORMAL),  # flickers with no fault
    (73.91, FallbackState.OPERATING), (74.01, FallbackState.NORMAL),
    (91.41, FallbackState.OPERATING), (91.5, FallbackState.NORMAL),
    (92.01, FallbackState.OPERATING), (92.11, FallbackState.NORMAL),
    (103.704, FallbackState.OPERATING),  # the real one
    (106.305, FallbackState.SUCCEEDED),
    (113.81, FallbackState.NORMAL),
    (157.81, FallbackState.OPERATING), (157.91, FallbackState.NORMAL),
    (158.005, FallbackState.OPERATING), (158.105, FallbackState.NORMAL),
    (161.51, FallbackState.OPERATING), (161.81, FallbackState.NORMAL),
]


def test_fallback_from_the_real_run_skips_the_flickers():
    timing = fallback_timing(REAL_RUN_EVENTS, REAL_RUN_FAULT_S)
    assert timing["fallback_engaged"] is True
    assert timing["fallback_active_at_fault"] is False
    assert timing["fallback_started_sim_s"] == 103.704
    assert timing["time_to_fallback_s"] == 1.014  # 103.704 - 102.69
    assert timing["fallback_succeeded_sim_s"] == 106.305
    assert timing["fallback_failed_sim_s"] is None


def test_flicker_right_after_the_fault_isnt_the_detection():
    events = [
        (102.8, FallbackState.OPERATING),
        (102.9, FallbackState.NORMAL),
        (103.704, FallbackState.OPERATING),
        (106.305, FallbackState.SUCCEEDED),
        (113.81, FallbackState.NORMAL),
    ]
    timing = fallback_timing(events, REAL_RUN_FAULT_S)
    assert timing["fallback_started_sim_s"] == 103.704


def test_fallback_already_on_at_the_fault_has_no_detection_time():
    events = [(102.0, FallbackState.OPERATING), (104.0, FallbackState.SUCCEEDED), (110.0, FallbackState.NORMAL)]
    timing = fallback_timing(events, REAL_RUN_FAULT_S)
    assert timing["fallback_active_at_fault"] is True
    assert timing["fallback_engaged"] is True
    assert timing["fallback_started_sim_s"] is None
    assert timing["time_to_fallback_s"] is None
    assert timing["fallback_succeeded_sim_s"] == 104.0


def test_failed_fallback_is_engaged_but_not_succeeded():
    events = [(103.0, FallbackState.OPERATING), (105.5, FallbackState.FAILED)]
    timing = fallback_timing(events, REAL_RUN_FAULT_S)
    assert timing["fallback_engaged"] is True
    assert timing["time_to_fallback_s"] == 0.31  # 103.0 - 102.69
    assert timing["fallback_succeeded_sim_s"] is None
    assert timing["fallback_failed_sim_s"] == 105.5


def test_fallback_stamps_keep_full_precision_like_the_fault_start():
    # mrm stamps come from sec + nanosec, fault_start_sim_s isnt rounded either so they stay comparable
    events = [(103.704181, FallbackState.OPERATING), (106.305492, FallbackState.SUCCEEDED)]
    timing = fallback_timing(events, 102.690117)
    assert timing["fallback_started_sim_s"] == 103.704181
    assert timing["fallback_succeeded_sim_s"] == 106.305492
    assert timing["time_to_fallback_s"] == 1.014  # 103.704181 - 102.690117 = 1.014064
