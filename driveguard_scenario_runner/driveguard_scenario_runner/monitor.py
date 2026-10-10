import math
from enum import Enum
from typing import Optional

from .adapter import EgoState, RouteStatus
from .scenario import Scenario


class Verdict(Enum):
    PASS = 'pass'
    FAIL_TIMEOUT = 'fail_timeout'
    FAIL_OFF_GOAL = 'fail_off_goal'
    FAIL_ROUTE_LOST = 'fail_route_lost'
    ERROR = 'error'


class DriveMonitor:
    def __init__(self, scenario: Scenario, start_wall_s: float):
        self.scenario = scenario
        self.start_wall_s = start_wall_s
        self.dist = 0.0
        self.last = None
        self.trajectory = []

    def update(self, wall_s: float, route: RouteStatus, ego: Optional[EgoState]) -> Optional[Verdict]:
        # TODO score from sim ground truth, not autoware's own pose
        if ego is not None:
            if self.last is not None:
                self.dist += math.hypot(ego.x - self.last.x, ego.y - self.last.y)
            self.last = ego
            self.trajectory.append((ego.sim_time_s, ego.x, ego.y, ego.speed_mps))

        if route == RouteStatus.ARRIVED:
            if self.scenario.goal.distance_to(self.last.x, self.last.y) > self.scenario.arrival_tolerance_m:
                return Verdict.FAIL_OFF_GOAL
            return Verdict.PASS
        if route == RouteStatus.UNSET:
            return Verdict.FAIL_ROUTE_LOST
        if wall_s - self.start_wall_s > self.scenario.drive_timeout_s:
            return Verdict.FAIL_TIMEOUT
        return None
