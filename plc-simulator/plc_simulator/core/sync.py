"""One synchronization cohort per Start All operation."""
import threading
import time


class Cohort:
    def __init__(self, count, repeat, timeout):
        self.repeat = repeat
        self.timeout = timeout
        self.first_deadline = time.monotonic() + timeout
        self.gate = threading.Barrier(count, action=self._opened)

    def _opened(self):
        self.first_deadline = None

    def expired(self):
        deadline = self.first_deadline
        return self.gate.broken or (deadline is not None and time.monotonic() >= deadline)

    def release(self):
        try:
            deadline = self.first_deadline
            remaining = self.timeout if deadline is None else max(0, deadline-time.monotonic())
            self.gate.wait(remaining)
            return True
        except threading.BrokenBarrierError:
            return False

    def cancel(self):
        self.gate.abort()
