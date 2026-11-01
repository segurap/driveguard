import math
from enum import Enum
from typing import Optional

from .adapter import EgoState, RouteStatus
from .scenario import Scenario


class Verdict(Enum):
    PASS = 'pass'
    FAIL_TIMEOUT = 'fail_timeout'
    FAIL_STUCK = 'fail_stuck'
    FAIL_OFF_GOAL = 'fail_off_goal'
    FAIL_ROUTE_LOST = 'fail_route_lost'
    FAIL_NO_STOP = 'fail_no_stop'  # fault runs: didn't stop in time after the fault
    ABORTED = 'aborted'
    ERROR = 'error'


class DriveMonitor:
    def __init__(self, scenario: Scenario, start_wall_s: float):
        self.scenario = scenario
        self.start_wall_s = start_wall_s
        self.distance_m = 0.0
        self.max_speed_mps = 0.0
        self.start_sim_s = None
        self.last = None
        self.samples = []  # every new ego state, used to score fault runs
        self.slow_since_wall_s = None

    def update(self, wall_s: float, route: RouteStatus, ego: Optional[EgoState]) -> Optional[Verdict]:
        """Feed one sample; returns a verdict once the drive is over, else None."""
        # TODO score from sim ground truth, not autoware's own pose
        if ego is not None and (self.last is None or ego.sim_time_s > self.last.sim_time_s):
            if self.last is not None:
                self.distance_m += math.hypot(ego.x - self.last.x, ego.y - self.last.y)
            else:
                self.start_sim_s = ego.sim_time_s
            self.max_speed_mps = max(self.max_speed_mps, ego.speed_mps)
            self.last = ego
            self.samples.append(ego)

        if route == RouteStatus.ARRIVED:
            if (
                self.last is not None
                and self.scenario.goal.distance_to(self.last.x, self.last.y) > self.scenario.arrival_tolerance_m
            ):
                return Verdict.FAIL_OFF_GOAL
            return Verdict.PASS
        if route == RouteStatus.UNSET:
            return Verdict.FAIL_ROUTE_LOST

        if wall_s - self.start_wall_s > self.scenario.drive_timeout_s:
            return Verdict.FAIL_TIMEOUT

        if self.last is not None and self.last.speed_mps < self.scenario.stuck_speed_mps:
            if self.slow_since_wall_s is None:
                self.slow_since_wall_s = wall_s
            elif wall_s - self.slow_since_wall_s > self.scenario.stuck_timeout_s:
                return Verdict.FAIL_STUCK
        else:
            self.slow_since_wall_s = None
        return None

    def metrics(self) -> dict:
        metrics = {
            "drive_sim_time_s": None,
            "distance_traveled_m": round(self.distance_m, 2),
            "max_speed_mps": round(self.max_speed_mps, 2),
            "final_distance_to_goal_m": None,
        }
        if self.last is not None:
            metrics["drive_sim_time_s"] = round(self.last.sim_time_s - self.start_sim_s, 3)
            metrics["final_distance_to_goal_m"] = round(self.scenario.goal.distance_to(self.last.x, self.last.y), 2)
        return metrics
