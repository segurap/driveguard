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
    NO_SIM_DATA = 'no_sim_data'  # the drive ended before awsim sent both speed and position
    ABORTED = 'aborted'
    ERROR = 'error'


class Outcome(Enum):
    # what the spec scores a run as, the verdict says why
    PASSED = 'passed'
    FAILED = 'failed'
    ABORTED = 'aborted'
    INVALID = 'invalid'


OUTCOMES = {
    Verdict.PASS: Outcome.PASSED,
    Verdict.FAIL_TIMEOUT: Outcome.FAILED,
    Verdict.FAIL_STUCK: Outcome.FAILED,
    Verdict.FAIL_OFF_GOAL: Outcome.FAILED,
    Verdict.FAIL_ROUTE_LOST: Outcome.FAILED,
    Verdict.FAIL_NO_STOP: Outcome.FAILED,
    Verdict.NO_SIM_DATA: Outcome.INVALID,
    Verdict.ABORTED: Outcome.ABORTED,
    Verdict.ERROR: Outcome.INVALID,
}


def traveled_m(previous: EgoState, ego: EgoState) -> float:
    # integrate speed rather than diff positions: the simulator's position is only 1 Hz
    return (previous.speed_mps + ego.speed_mps) / 2 * (ego.sim_time_s - previous.sim_time_s)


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
        self.arrived_sim_s = None
        self.arrival_xy = None

    def update(self, wall_s: float, route: RouteStatus, ego: Optional[EgoState]) -> Optional[Verdict]:
        """Feed one sample; returns a verdict once the drive is over, else None."""
        new_sample = ego is not None and (self.last is None or ego.sim_time_s > self.last.sim_time_s)
        if new_sample and self.arrived_sim_s is None:
            if self.last is not None:
                self.distance_m += traveled_m(self.last, ego)
            else:
                self.start_sim_s = ego.sim_time_s
            self.max_speed_mps = max(self.max_speed_mps, ego.speed_mps)
            self.last = ego
            self.samples.append(ego)

        if route == RouteStatus.ARRIVED:
            if self.last is None:
                return Verdict.NO_SIM_DATA
            if self.arrived_sim_s is None:
                self.arrived_sim_s = self.last.sim_time_s
            # Position is a 1 Hz fix, so judge where the car stopped from one taken after it arrived. The drive
            # ended at arrival: later samples only supply that fix, or standing at the goal would score as a
            # stop after the fault.
            for state in (self.last, ego):
                if state is not None and state.position_sim_s >= self.arrived_sim_s:
                    self.arrival_xy = (state.x, state.y)
            if self.arrival_xy is not None:
                if self.scenario.goal.distance_to(*self.arrival_xy) > self.scenario.arrival_tolerance_m:
                    return Verdict.FAIL_OFF_GOAL
                return Verdict.PASS
        elif route == RouteStatus.UNSET:
            return Verdict.FAIL_ROUTE_LOST if self.last is not None else Verdict.NO_SIM_DATA

        if wall_s - self.start_wall_s > self.scenario.drive_timeout_s:
            return Verdict.FAIL_TIMEOUT if self.last is not None else Verdict.NO_SIM_DATA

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
            final_xy = self.arrival_xy or (self.last.x, self.last.y)
            metrics["final_distance_to_goal_m"] = round(self.scenario.goal.distance_to(*final_xy), 2)
        return metrics
