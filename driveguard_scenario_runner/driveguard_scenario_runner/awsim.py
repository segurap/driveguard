"""AWSIM (the simulator) as a managed process."""

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

from autoware_vehicle_msgs.msg import VelocityReport
from geometry_msgs.msg import PoseStamped
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from .adapter import EgoState
from .processes import ManagedProcess

DEFAULT_AWSIM_BINARY = Path.home() / "awsim/AWSIM-Demo-Lightweight/AWSIM-Demo-Lightweight.x86_64"
READY_TOPIC = "/sensing/lidar/top/pointcloud_raw"
# Scoring ground truth (NFR-003). The pinned v2.0.1 build has no /awsim/ground_truth/* topic, so use these two,
# which AWSIM itself publishes upstream of any fault relay.
VELOCITY_TOPIC = "/vehicle/status/velocity_status"  # 30 Hz
GNSS_POSE_TOPIC = "/sensing/gnss/pose"  # 1 Hz, map frame


class SimulatorError(RuntimeError):
    pass


def preflight() -> list:
    problems = []
    if shutil.which("nvidia-smi") is None or subprocess.run(["nvidia-smi", "-L"], capture_output=True).returncode != 0:
        problems.append("GPU not visible in the container (on the host: docker restart driveguard-dev)")
    if not os.environ.get("DISPLAY"):
        problems.append("no X display (on the host: bash host/host-up.sh)")
    return problems


class Awsim:
    def __init__(self, node: Node, log_dir: Path, binary: Path = DEFAULT_AWSIM_BINARY, launch: bool = True):
        self.node = node
        self.binary = Path(binary)
        self.launch = launch
        self.process = None
        self._velocity = None
        self._gnss_pose = None
        node.create_subscription(VelocityReport, VELOCITY_TOPIC, self._on_velocity, qos_profile_sensor_data)
        node.create_subscription(PoseStamped, GNSS_POSE_TOPIC, self._on_gnss_pose, qos_profile_sensor_data)
        if launch:
            self.process = ManagedProcess(
                [self.binary],
                log_dir / "awsim.log",
                cwd=self.binary.parent,
                # Hybrid-GPU laptops: render AWSIM on the NVIDIA GPU
                extra_env={"__NV_PRIME_RENDER_OFFLOAD": "1", "__VK_LAYER_NV_optimus": "NVIDIA_only"},
            )

    def start(self) -> None:
        if not self.launch:
            return
        if not self.binary.exists():
            raise SimulatorError(f"AWSIM not found at {self.binary}")
        if subprocess.run(["pgrep", "-f", self.binary.name], capture_output=True).returncode == 0:
            raise SimulatorError("AWSIM is already running; stop it or use --attach")
        problems = preflight()
        if problems:
            raise SimulatorError("; ".join(problems))
        self.process.start()

    def wait_until_publishing(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.process is not None and not self.process.is_running():
                raise SimulatorError(f"AWSIM exited with code {self.process.exit_code()}; see {self.process.log_path}")
            if self.node.count_publishers(READY_TOPIC) > 0:
                return
            time.sleep(1.0)  # first launch takes forever, shader cache?
        raise SimulatorError(f"AWSIM not publishing {READY_TOPIC} after {timeout_s:.0f}s")

    def _on_velocity(self, msg): self._velocity = msg
    def _on_gnss_pose(self, msg): self._gnss_pose = msg

    def sim_time_s(self) -> Optional[float]:
        """Latest velocity timestamp, available independently of the GNSS fix."""
        velocity = self._velocity
        return None if velocity is None else _seconds(velocity.header.stamp)

    def speed_sample(self):
        velocity = self._velocity
        if velocity is None:
            return None
        return _seconds(velocity.header.stamp), abs(velocity.longitudinal_velocity)

    def ego_state(self) -> Optional[EgoState]:
        """The simulator's own view of the ego vehicle, None until both topics have arrived.

        The GNSS position is at gnss_link, about 0.7 m ahead of base_link (measured at the spawn pose), and AWSIM
        leaves its orientation unset.
        """
        velocity, pose = self._velocity, self._gnss_pose
        if velocity is None or pose is None:
            return None
        return EgoState(
            sim_time_s=_seconds(velocity.header.stamp),
            x=pose.pose.position.x,
            y=pose.pose.position.y,
            speed_mps=abs(velocity.longitudinal_velocity),
            position_sim_s=_seconds(pose.header.stamp),
        )

    def stop(self) -> None:
        if self.process is not None:
            self.process.stop()


def _seconds(stamp) -> float:
    return stamp.sec + stamp.nanosec * 1e-9
