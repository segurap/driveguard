import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Tuple

import yaml


@dataclass(frozen=True)
class Pose2D:
    x: float
    y: float
    z: float = 0.0
    yaw: float = 0.0

    def quaternion(self):
        return (0.0, 0.0, math.sin(self.yaw / 2.0), math.cos(self.yaw / 2.0))

    def distance_to(self, x: float, y: float) -> float:
        return math.hypot(self.x - x, self.y - y)


FAULT_TYPES = ("lidar_dropout", "gnss_loss", "message_delay")


@dataclass(frozen=True)
class Fault:
    type: str
    start_after_s: float  # sim seconds after engage
    duration_s: float
    max_time_to_stop_s: Optional[float] = None  # optional stop-based criterion
    target: Optional[str] = None
    delay_s: Optional[float] = None
    max_pending: int = 1024


@dataclass(frozen=True)
class Scenario:
    name: str
    goal: Pose2D
    initial_pose: Optional[Pose2D] = None
    description: str = ""
    stack_ready_timeout_s: float = 300.0
    require_traffic_lights: bool = True
    drive_timeout_s: float = 600.0
    stuck_timeout_s: float = 120.0
    stuck_speed_mps: float = 0.1  # below this counts as stopped
    stopped_hold_s: float = 2.0  # fault runs: has to stay below stuck_speed_mps this long to count as stopped
    arrival_tolerance_m: float = 3.0
    faults: Tuple[Fault, ...] = ()
    source_path: Optional[str] = field(default=None, compare=False)


class ScenarioError(ValueError):
    pass


def _pose(d):
    converted = {k: float(v) for k, v in d.items()}
    return Pose2D(**converted)


def _fault(d):
    fault = Fault(**d)  # unknown or missing keys raise TypeError
    if fault.type not in FAULT_TYPES:
        raise ValueError(f"unknown fault type {fault.type}, expected one of {FAULT_TYPES}")
    start_after_s = float(fault.start_after_s)
    duration_s = float(fault.duration_s)
    limit = None if fault.max_time_to_stop_s is None else float(fault.max_time_to_stop_s)
    delay = None if fault.delay_s is None else float(fault.delay_s)
    if not math.isfinite(start_after_s) or start_after_s < 0:
        raise ValueError("fault start_after_s must be finite and >= 0")
    if not math.isfinite(duration_s) or duration_s <= 0:
        raise ValueError("fault duration_s must be finite and > 0")
    if limit is not None and (not math.isfinite(limit) or limit <= 0):
        raise ValueError("fault max_time_to_stop_s must be finite and > 0")
    if fault.type == "lidar_dropout" and limit is None:
        raise ValueError("lidar_dropout requires max_time_to_stop_s")
    if fault.type == "message_delay":
        if fault.target not in ("lidar", "gnss") or delay is None or not math.isfinite(delay) or delay <= 0:
            raise ValueError("message_delay requires target lidar or gnss and finite positive delay_s")
    elif fault.target is not None or delay is not None:
        raise ValueError("target and delay_s are only valid for message_delay")
    if isinstance(fault.max_pending, bool) or not isinstance(
            fault.max_pending, int) or not 1 <= fault.max_pending <= 10000:
        raise ValueError("max_pending must be an integer between 1 and 10000")
    return Fault(fault.type, start_after_s, duration_s, limit, fault.target, delay, fault.max_pending)


def load_scenario(path):
    try:
        data = yaml.safe_load(Path(path).read_text())
        if "require_traffic_lights" in data and not isinstance(data["require_traffic_lights"], bool):
            raise ValueError("require_traffic_lights must be a YAML boolean (true or false)")
        data["goal"] = _pose(data["goal"])
        if "initial_pose" in data:
            data["initial_pose"] = _pose(data["initial_pose"])
        data["faults"] = tuple(_fault(f) for f in data.get("faults") or ())
        if len(data["faults"]) > 1:
            raise ValueError("only one fault per scenario is supported for now")
        return Scenario(**data, source_path=str(path))
    except (yaml.YAMLError, KeyError, ValueError, AttributeError, TypeError) as e:
        raise ScenarioError(f"{path}: {type(e).__name__}: {e}") from e
