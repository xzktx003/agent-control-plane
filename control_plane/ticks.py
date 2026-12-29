"""Event-driven or periodic ticks, on the calling thread."""

import math
from threading import Condition


class TickLoop:
    def __init__(self, interval=None):
        if interval is not None and (not math.isfinite(interval) or interval <= 0):
            raise ValueError("expected a positive interval in seconds")
        self.interval = interval
        self.condition = Condition()
        self.pending = self.stopped = self.running = False

    def wake(self):
        with self.condition:
            self.pending = True
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()

    def run(self, tick):
        with self.condition:
            if self.running:
                raise RuntimeError("loop already running")
            self.running = True
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.pending or self.stopped, self.interval)
                    if self.stopped:
                        return
                    self.pending = False
                tick()
        finally:
            with self.condition:
                self.running = False
