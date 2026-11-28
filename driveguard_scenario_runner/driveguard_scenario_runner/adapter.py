from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from .scenario import Pose2D


class RouteStatus(Enum):
    UNKNOWN = "unknown"
    UNSET = "unset"
    SET = "set"
    ARRIVED = "arrived"


class FallbackState(Enum):
    # the stack's own fallback (autoware: mrm), stack neutral so scoring doesnt need autoware types
    NORMAL = "normal"
    OPERATING = "operating"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass
class EgoState:
    sim_time_s: float
    x: float
    y: float
    speed_mps: float
    position_sim_s: float  # when x/y were measured; lags sim_time_s because the position source is slower


class AdapterError(RuntimeError):
    pass


class StopInterfaceUnavailable(AdapterError):
    pass


class StackAdapter(ABC):
    @abstractmethod
    def start(self) -> None:
        """Launch the stack (or attach to one that's already running). Returns once the processes are started."""

    @abstractmethod
    def wait_until_ready(self, timeout_s: float, initial_pose: Optional[Pose2D]) -> None:
        """Block until the stack is localized and can accept a goal. Raises AdapterError on timeout."""

    @abstractmethod
    def set_goal(self, goal: Pose2D) -> None:
        """Plan a route to `goal`. Raises AdapterError if the stack rejects it."""

    def wait_for_traffic_lights(self, timeout_s: float) -> None:
        """Wait for live traffic-light output after routing, when the scenario requires it."""
        raise AdapterError("this stack adapter does not support traffic-light readiness checks")

    @abstractmethod
    def engage(self, timeout_s: float) -> None:
        """Hand control to the stack so it starts driving. Raises AdapterError if it can't."""

    @abstractmethod
    def route_status(self) -> RouteStatus:
        pass

    def request_stop(self, timeout_s: float) -> None:
        """Request a vehicle stop while leaving the stack running."""
        raise StopInterfaceUnavailable("operator stop interface unavailable")

    def diagnostics(self) -> dict:
        """Optional stack-specific health signals, reported in a separate column from the score."""
        return {}

    def fallback_events(self) -> list:
        """Changes of the stack's fallback state as (sim_s, FallbackState) in time order, empty if it has none."""
        return []

    @abstractmethod
    def stop(self) -> None:
        """Shut the stack down (or detach). Must be safe to call more than once."""
