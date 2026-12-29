"""Synchronous adapters. Never call external code inside a write transaction."""

from dataclasses import dataclass
from typing import Mapping, Protocol

from .scheduler import Conflict, dispatch_tick, transaction, transition


@dataclass(frozen=True)
class Assignment:
    job_id: int
    version: int
    bot: str
    title: str
    queue: str
    slots: tuple[str, ...]


class Probe(Protocol):
    def sample(self, slots: tuple[str, ...]) -> Mapping[str, bool | None]: ...


class Executor(Protocol):
    backend: str

    def start(self, assignment: Assignment) -> None: ...

    def observe(self, assignment: Assignment) -> str:
        """Return running, completed, failed or unknown."""
        ...


class SimulatedProbe:
    def __init__(self):
        self.blocked = set()

    def sample(self, slots):
        return {slot: slot not in self.blocked for slot in slots}


class SimulatedExecutor:
    backend = "simulation"

    def __init__(self, fail_bots=()):
        self.fail_bots = set(fail_bots)
        self.started = set()

    def start(self, assignment):
        self.started.add(assignment)

    def observe(self, assignment):
        if assignment not in self.started:
            return "unknown"
        return "failed" if assignment.bot in self.fail_bots else "completed"


class Runtime:
    def __init__(self, db, queues, probe: Probe, executor: Executor):
        self.db = db
        self.queues = queues
        self.probe = probe
        self.executor = executor
        self.backend = executor.backend
        if not isinstance(self.backend, str) or not self.backend.strip():
            raise ValueError("expected a backend name")

    def assignments(self):
        rows = self.db.execute("""
            SELECT job_id,version,bot,title,queue,slot FROM executions
            JOIN jobs USING(job_id) JOIN leases USING(job_id)
            WHERE backend=? AND status='running' ORDER BY job_id,slot
        """, (self.backend,)).fetchall()
        grouped = {}
        for row in rows:
            grouped.setdefault(tuple(row)[:-1], []).append(row["slot"])
        return [Assignment(*key, tuple(slots)) for key, slots in grouped.items()]

    def record(self, job, observation):
        with transaction(self.db):
            self.db.execute("""
                UPDATE executions SET observation=? WHERE job_id=? AND backend=?
                AND EXISTS (SELECT 1 FROM jobs WHERE job_id=? AND version=?)
            """, (observation, job.job_id, self.backend, job.job_id, job.version))

    def reconcile(self):
        finished = []
        for job in self.assignments():
            try:
                state = self.executor.observe(job)
            except Exception:
                state = "unknown"
            if state not in ("completed", "failed"):
                self.record(job, "running" if state == "running" else "unknown")
                continue
            try:
                transition(self.db, job.job_id, job.version,
                           "complete" if state == "completed" else "fail", backend=self.backend)
            except Conflict:
                continue  # Another observation already settled this version.
            finished.append(job.job_id)
        return finished

    def tick(self):
        self.reconcile()
        slots = tuple(dict.fromkeys(s for pool in self.queues.values() for s in pool))
        idle = dict(self.probe.sample(slots))
        allocated = dispatch_tick(self.db, self.queues, idle, backend=self.backend)
        new = set(allocated)
        for job in self.assignments():
            if job.job_id not in new:
                continue
            try:
                self.executor.start(job)
            except Exception:
                continue  # Delivery is uncertain. Keep the reservation and observe later.
            self.record(job, "running")
        return allocated
