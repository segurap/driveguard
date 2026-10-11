"""AWSIM (the simulator) as a managed process."""

import sys
import time
from pathlib import Path

from rclpy.node import Node

from .processes import ManagedProcess

DEFAULT_AWSIM_BINARY = Path.home() / "awsim/AWSIM-Demo-Lightweight/AWSIM-Demo-Lightweight.x86_64"
READY_TOPIC = "/sensing/lidar/top/pointcloud_raw"


class SimulatorError(RuntimeError):
    pass


class Awsim:
    def __init__(self, node: Node, log_dir: Path, binary: Path = DEFAULT_AWSIM_BINARY, launch: bool = True):
        self.node = node
        self.binary = Path(binary)
        self.launch = launch
        self.process = None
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

    def stop(self) -> None:
        if self.process is not None:
            self.process.stop()
