from driveguard_scenario_runner.adapter import EgoState, RouteStatus
from driveguard_scenario_runner.monitor import DriveMonitor, Verdict
from driveguard_scenario_runner.scenario import Pose2D,Scenario

SCENARIO = Scenario(
    name="s", goal=Pose2D(100,0), drive_timeout_s=50, stuck_timeout_s=10, arrival_tolerance_m=3
)


def drive(samples):
    """samples: (wall_s, route, ego). Returns (verdict, monitor)."""
    monitor = DriveMonitor(SCENARIO, start_wall_s=0.0)
    verdict = None
    for wall_s, route, ego in samples:
        verdict = monitor.update(wall_s, route, ego)
        if verdict is not None:
            break
    return verdict, monitor


def test_arrival_near_goal_passes_and_measures_distance():
    verdict, monitor = drive(
        [
            (0, RouteStatus.SET, EgoState(10.0, 0, 0, 0.0)),
            (1, RouteStatus.SET, EgoState(11.0, 50, 0, 10.0)),
            (2, RouteStatus.ARRIVED, EgoState(12.0, 99, 0, 0.0)),
        ]
    )
    assert verdict == Verdict.PASS
    m = monitor.metrics()
    assert m["distance_traveled_m"] == 99.0
    assert m["drive_sim_time_s"] == 2.0
    assert m["max_speed_mps"] == 10.0
    assert m["final_distance_to_goal_m"] == 1.0


def test_arrival_far_from_goal_fails():
    verdict, _ = drive([(0, RouteStatus.ARRIVED, EgoState(1.0, 50, 0, 0.0))])
    assert verdict == Verdict.FAIL_OFF_GOAL


def test_timeout():
    verdict, _ = drive([(t, RouteStatus.SET, EgoState(float(t), t, 0, 1.0)) for t in range(0, 60)])
    assert verdict == Verdict.FAIL_TIMEOUT


def test_stuck_after_stuck_timeout_but_not_before():
    samples = [(t, RouteStatus.SET, EgoState(float(t), 0, 0, 0.0)) for t in range(0, 30)]
    verdict, monitor = drive(samples)
    assert verdict == Verdict.FAIL_STUCK
    assert monitor.last.sim_time_s == 11.0


def test_moving_again_resets_stuck_timer():
    samples = []
    for t in range(0, 40):
        # Stops for 8 s at a time (a red light), then moves for 1 s
        speed = 5.0 if t % 9 == 8 else 0.0
        samples.append((t, RouteStatus.SET, EgoState(float(t), t, 0, speed)))
    verdict, _ = drive(samples)
    assert verdict is None


def test_route_dropped_without_arrival_fails():
    verdict, _ = drive([(0, RouteStatus.SET, None), (1, RouteStatus.UNSET, None)])
    assert verdict == Verdict.FAIL_ROUTE_LOST


def test_repeated_samples_are_not_double_counted():
    ego = EgoState(5.0, 10, 0, 1.0)
    _, monitor = drive(
        [(0, RouteStatus.SET, EgoState(4.0, 0, 0, 1.0)), (1, RouteStatus.SET, ego), (2, RouteStatus.SET, ego)]
    )
    assert monitor.metrics()["distance_traveled_m"] == 10.0


def test_sample_from_before_engage_counts_distance():
    monitor = DriveMonitor(SCENARIO, start_wall_s=0.0)
    monitor.update(0.0, RouteStatus.SET, EgoState(1.0, 0, 0, 0.0))
    monitor.update(1.0, RouteStatus.SET, EgoState(2.0, 5, 0, 5.0))
    assert monitor.metrics()["distance_traveled_m"] == 5.0
    assert monitor.metrics()["drive_sim_time_s"] == 1.0
