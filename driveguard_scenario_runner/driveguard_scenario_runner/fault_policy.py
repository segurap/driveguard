"""Transport-independent scheduled sensor fault policy.

Times are supplied by the caller so simulation-clock behavior is deterministic.
"""
from collections import deque
import math


class FaultPolicyError(RuntimeError):
    """The requested injection cannot be applied reliably."""


class FaultPolicy:
    """Apply one schedule to a stream of opaque messages using simulation time.

    The caller serializes access and supplies monotonically increasing simulation
    time and a monotonic wall timestamp. Delays preserve arrival order and the
    original message. Wall timestamps are evidence and never drive the schedule.
    """

    def __init__(self, kind, start_after_s, duration_s, delay_s=0.0, max_pending=1024):
        if kind not in ("lidar_dropout", "gnss_loss", "message_delay"):
            raise ValueError("unsupported fault type")
        if not all(math.isfinite(v) for v in (start_after_s, duration_s, delay_s)):
            raise ValueError("fault times must be finite")
        if start_after_s < 0 or duration_s <= 0 or delay_s < 0:
            raise ValueError("invalid fault timing")
        if kind == "message_delay" and delay_s <= 0:
            raise ValueError("message_delay requires a positive delay")
        if max_pending < 1:
            raise ValueError("max_pending must be positive")
        self.kind, self.start_after_s, self.duration_s = kind, start_after_s, duration_s
        self.delay_s, self.max_pending = delay_s, max_pending
        self.start_s = self.end_s = self.last_clock_s = None
        self.window_entry = None
        self.first_effect = self.last_effect = self.removal = None
        self.first_release = self.last_release = self.first_normal_after_removal = None
        self.released_delayed = 0
        self.removal_reason = None
        self.dropped = self.delayed = self.forwarded = self.discarded = self.overflow = 0
        self.pending = deque()
        self.closed = False

    def arm(self, sim_s):
        """Start the schedule relative to autonomous engagement; arm only once."""
        if self.start_s is not None or self.closed or not math.isfinite(sim_s):
            raise FaultPolicyError("fault cannot be armed")
        self.start_s = sim_s + self.start_after_s
        self.end_s = self.start_s + self.duration_s
        self.last_clock_s = sim_s

    def _advance(self, sim_s, wall_s):
        if self.closed:
            raise FaultPolicyError("fault is closed")
        if not math.isfinite(sim_s) or not math.isfinite(wall_s):
            raise FaultPolicyError("non-finite clock")
        if self.last_clock_s is not None and sim_s < self.last_clock_s:
            raise FaultPolicyError("simulation clock moved backwards")
        self.last_clock_s = sim_s
        if self.window_entry is None and self.start_s is not None and self.start_s <= sim_s < self.end_s:
            # A clock reading inside the window can arrive before any affected message.
            self.window_entry = {"sim_s": sim_s, "wall_s": wall_s}
        if self.end_s is not None and sim_s >= self.end_s and self.removal is None:
            self.removal = {"sim_s": sim_s, "wall_s": wall_s}
            self.removal_reason = "scheduled"

    def tick(self, sim_s, wall_s):
        """Release queued messages due at this clock reading, even without input."""
        self._advance(sim_s, wall_s)
        ready = []
        while self.pending and self.pending[0][0] <= sim_s:
            _, message, delayed = self.pending.popleft()
            ready.append(message)
            if delayed:
                event = {"sim_s": sim_s, "wall_s": wall_s}
                if self.first_release is None:
                    self.first_release = event
                self.last_release = event
                self.released_delayed += 1
        self.forwarded += len(ready)
        return ready

    def process(self, message, sim_s, wall_s):
        """Return due messages and forward, drop, or queue the arriving message.

        The active window is [start, end). Messages queued during that window
        retain their deadlines after it ends; later arrivals cannot overtake them.
        """
        ready = self.tick(sim_s, wall_s)
        active = self.start_s is not None and self.start_s <= sim_s < self.end_s
        if ((active and self.kind == "message_delay" or not active and self.pending)
                and len(self.pending) >= self.max_pending):
            self.overflow += 1
            raise FaultPolicyError("delay queue overflow")
        if active:
            event = {"sim_s": sim_s, "wall_s": wall_s}
            if self.first_effect is None:
                self.first_effect = event
            self.last_effect = event
            if self.kind != "message_delay":
                self.dropped += 1
                return ready
            self.delayed += 1
        # Preserve arrival order while a previous delayed message is queued.
        if active or self.pending:
            due = sim_s + self.delay_s if active else sim_s
            if self.pending:
                due = max(due, self.pending[-1][0])
            self.pending.append((due, message, active))
        else:
            ready.append(message)
            self.forwarded += 1
            if self.removal is not None and self.first_normal_after_removal is None:
                self.first_normal_after_removal = {"sim_s": sim_s, "wall_s": wall_s}
        return ready

    def close(self, sim_s, wall_s):
        """End injection and discard pending messages; safe to call repeatedly."""
        if self.closed:
            return
        if self.removal is None and self.start_s is not None:
            self.removal = {"sim_s": sim_s, "wall_s": wall_s}
            self.removal_reason = "cleanup"
        self.discarded += len(self.pending)
        self.pending.clear()
        self.closed = True

    def report(self):
        return {"type": self.kind, "window_sim_s": [self.start_s, self.end_s] if self.start_s is not None else None,
                "window_entry": self.window_entry,
                "first_effect": self.first_effect, "last_effect": self.last_effect, "removal": self.removal,
                "removal_reason": self.removal_reason, "first_release": self.first_release,
                "last_release": self.last_release, "released_delayed": self.released_delayed,
                "first_normal_after_removal": self.first_normal_after_removal,
                "dropped": self.dropped, "delayed": self.delayed,
                "forwarded": self.forwarded, "pending": len(self.pending), "discarded": self.discarded,
                "overflow": self.overflow, "closed": self.closed}
