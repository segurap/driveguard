import pytest

from driveguard_scenario_runner.adapter import EgoState, RouteStatus
from driveguard_scenario_runner.monitor import OUTCOMES, DriveMonitor, Verdict
from driveguard_scenario_runner.scenario import Pose2D, Scenario

SCENARIO = Scenario(
    name="s", goal=Pose2D(100, 0), drive_timeout_s=50, stuck_timeout_s=10, arrival_tolerance_m=3
)


def ego(sim_s, x, speed, position_sim_s=None):
    """Position measured at sim_s unless position_sim_s says it's an older fix."""
    return EgoState(sim_s, x, 0, speed, sim_s if position_sim_s is None else position_sim_s)


def drive(samples):
    """samples: (wall_s, route, ego). Returns (verdict, monitor)."""
    monitor = DriveMonitor(SCENARIO, start_wall_s=0.0)
    verdict = None
    for wall_s, route, state in samples:
        verdict = monitor.update(wall_s, route, state)
        if verdict is not None:
            break
    return verdict, monitor


def test_arrival_near_goal_passes_and_measures_distance():
    verdict, monitor = drive(
        [
            (0, RouteStatus.SET, ego(10.0, 0, 0.0)),
            (1, RouteStatus.SET, ego(11.0, 50, 99.0)),
            (2, RouteStatus.ARRIVED, ego(12.0, 99, 0.0)),
        ]
    )
    assert verdict == Verdict.PASS
    m = monitor.metrics()
    assert m["distance_traveled_m"] == 99.0  # (0 + 99) / 2 * 1 s + (99 + 0) / 2 * 1 s
    assert m["drive_sim_time_s"] == 2.0
    assert m["max_speed_mps"] == 99.0
    assert m["final_distance_to_goal_m"] == 1.0


def test_distance_comes_from_speed_not_position():
    # a stale position that never moves must not hide 10 m/s for 2 s
    _, monitor = drive([(t, RouteStatus.SET, ego(float(t), 0, 10.0, position_sim_s=0.0)) for t in range(3)])
    assert monitor.metrics()["distance_traveled_m"] == 20.0


def test_arrival_far_from_goal_fails():
    verdict, _ = drive([(0, RouteStatus.ARRIVED, ego(1.0, 50, 0.0))])
    assert verdict == Verdict.FAIL_OFF_GOAL


@pytest.mark.parametrize(
    "end",
    [
        (1, RouteStatus.ARRIVED),  # arrived on the stack's word only
        (1, RouteStatus.UNSET),  # route dropped
        (51, RouteStatus.SET),  # past drive_timeout_s (50)
    ],
)
def test_drive_that_ends_without_sim_data_is_invalid(end):
    wall_s, route = end
    verdict, monitor = drive([(0, RouteStatus.SET, None), (wall_s, route, None)])
    assert verdict == Verdict.NO_SIM_DATA
    assert monitor.metrics()["final_distance_to_goal_m"] is None


@pytest.mark.parametrize(
    "verdict, outcome",
    [
        ("pass", "passed"),
        ("fail_timeout", "failed"),  # didn't complete the route in time
        ("fail_stuck", "failed"),
        ("fail_off_goal", "failed"),  # stopped outside arrival_tolerance_m
        ("fail_route_lost", "failed"),
        ("fail_no_stop", "failed"),  # fault runs: didnt stop within max_time_to_stop_s
        ("no_sim_data", "invalid"),  # no speed/position from awsim
        ("aborted", "aborted"),  # ctrl+c / sigterm
        ("error", "invalid"),  # setup broke, nothing to score
    ],
)
def test_verdict_maps_to_the_spec_outcome(verdict, outcome):
    assert OUTCOMES[Verdict(verdict)].value == outcome


def test_every_verdict_has_an_outcome():
    # runner's finally looks these up, a missing one = keyerror and no result.json
    assert set(OUTCOMES) == set(Verdict)


def test_arrival_waits_for_a_position_fix_taken_after_it():
    # arrives at sim 20 s with a fix from 19.2 s that is 10 m short; the next fix at 20.2 s is at the goal
    verdict, monitor = drive(
        [
            (0, RouteStatus.ARRIVED, ego(20.0, 90, 0.0, position_sim_s=19.2)),
            (1, RouteStatus.ARRIVED, ego(20.1, 90, 0.0, position_sim_s=19.2)),
            (2, RouteStatus.ARRIVED, ego(20.2, 99, 0.0, position_sim_s=20.2)),
        ]
    )
    assert verdict == Verdict.PASS
    assert monitor.metrics()["final_distance_to_goal_m"] == 1.0


def test_samples_after_arrival_are_not_part_of_the_drive():
    # waiting at the goal for a fresh fix must not add distance, or stopped samples for fault scoring
    verdict, monitor = drive(
        [
            (0, RouteStatus.SET, ego(19.0, 80, 10.0)),
            (1, RouteStatus.ARRIVED, ego(20.0, 90, 0.0, position_sim_s=19.0)),
            (2, RouteStatus.ARRIVED, ego(20.5, 90, 4.0, position_sim_s=19.0)),
            (3, RouteStatus.ARRIVED, ego(21.0, 99, 0.0, position_sim_s=21.0)),
        ]
    )
    assert verdict == Verdict.PASS
    assert [s.sim_time_s for s in monitor.samples] == [19.0, 20.0]
    m = monitor.metrics()
    assert m["distance_traveled_m"] == 5.0  # (10 + 0) / 2 * 1 s, nothing after arrival
    assert m["drive_sim_time_s"] == 1.0
    assert m["max_speed_mps"] == 10.0


def test_stale_fix_after_arrival_still_fails_off_goal_once_fresh():
    verdict, _ = drive(
        [
            (0, RouteStatus.ARRIVED, ego(20.0, 99, 0.0, position_sim_s=19.2)),
            (1, RouteStatus.ARRIVED, ego(20.2, 90, 0.0, position_sim_s=20.2)),
        ]
    )
    assert verdict == Verdict.FAIL_OFF_GOAL


def test_timeout():
    verdict, _ = drive([(t, RouteStatus.SET, ego(float(t), t, 1.0)) for t in range(0, 60)])
    assert verdict == Verdict.FAIL_TIMEOUT


def test_stuck_after_stuck_timeout_but_not_before():
    samples = [(t, RouteStatus.SET, ego(float(t), 0, 0.0)) for t in range(0, 30)]
    verdict, monitor = drive(samples)
    assert verdict == Verdict.FAIL_STUCK
    assert monitor.last.sim_time_s == 11.0


def test_moving_again_resets_stuck_timer():
    samples = []
    for t in range(0, 40):
        # Stops for 8 s at a time (a red light), then moves for 1 s
        speed = 5.0 if t % 9 == 8 else 0.0
        samples.append((t, RouteStatus.SET, ego(float(t), t, speed)))
    verdict, _ = drive(samples)
    assert verdict is None


def test_route_dropped_without_arrival_fails():
    verdict, _ = drive([(0, RouteStatus.SET, ego(1.0, 0, 5.0)), (1, RouteStatus.UNSET, ego(2.0, 5, 5.0))])
    assert verdict == Verdict.FAIL_ROUTE_LOST


def test_repeated_samples_are_not_double_counted():
    repeated = ego(5.0, 10, 1.0)
    _, monitor = drive(
        [(0, RouteStatus.SET, ego(4.0, 0, 1.0)), (1, RouteStatus.SET, repeated), (2, RouteStatus.SET, repeated)]
    )
    assert monitor.metrics()["distance_traveled_m"] == 1.0  # 1 m/s for 1 s, once


def test_sample_from_before_engage_counts_distance():
    monitor = DriveMonitor(SCENARIO, start_wall_s=0.0)
    monitor.update(0.0, RouteStatus.SET, ego(1.0, 0, 0.0))
    monitor.update(1.0, RouteStatus.SET, ego(2.0, 5, 5.0))
    assert monitor.metrics()["distance_traveled_m"] == 2.5  # (0 + 5) / 2 * 1 s
    assert monitor.metrics()["drive_sim_time_s"] == 1.0
