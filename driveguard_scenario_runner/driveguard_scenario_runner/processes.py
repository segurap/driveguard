import os
import signal
import subprocess
from pathlib import Path


class ManagedProcess:
    def __init__(self, cmd, log_path: Path, cwd=None, extra_env=None):
        self.cmd = [str(c) for c in cmd]
        self.log_path = Path(log_path)
        self.cwd = cwd
        self.env = {**os.environ, **(extra_env or {})}
        self.proc = None
        self._log = None

    def start(self):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(
            self.cmd,
            cwd=self.cwd,
            env=self.env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def exit_code(self):
        return None if self.proc is None else self.proc.poll()

    def stop(self):
        if self.proc is None:
            return
        # SIGINT first so ros2 launch can shut down its nodes, if it takes to long just kill the whole group
        try:
            os.killpg(self.proc.pid, signal.SIGINT)
            self.proc.wait(timeout=20)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        if self._log:
            self._log.close()
            self._log = None
