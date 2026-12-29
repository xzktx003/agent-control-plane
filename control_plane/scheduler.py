"""A queue is a named view of a shared set of logical slots."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Conflict(Exception):
    """The caller's view of a job or completion is stale."""


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            job_id INTEGER PRIMARY KEY,
            bot TEXT NOT NULL, title TEXT NOT NULL, queue TEXT NOT NULL,
            priority INTEGER NOT NULL, slots INTEGER NOT NULL,
            status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
            finished_at TEXT
        );
        CREATE TABLE IF NOT EXISTS leases (
            slot TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs
        );
        CREATE TABLE IF NOT EXISTS executions (
            job_id INTEGER PRIMARY KEY REFERENCES jobs,
            backend TEXT NOT NULL, observation TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handoffs (
            request_key TEXT PRIMARY KEY NOT NULL, job_id INTEGER NOT NULL REFERENCES jobs,
            channel TEXT NOT NULL, worker TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS receipts (
            receipt_id INTEGER PRIMARY KEY,
            request_key TEXT UNIQUE NOT NULL REFERENCES handoffs,
            outcome TEXT NOT NULL CHECK(outcome IN ('completed','failed')),
            seen INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS reads (
            bot TEXT PRIMARY KEY, through_id INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS completions (
            event_id INTEGER PRIMARY KEY, job_id INTEGER UNIQUE REFERENCES jobs
        );
    """)
    return db


@contextmanager
def transaction(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def integer(value, maximum=2**63 - 1, minimum=1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("integer outside allowed range")
    return value


def submit(db, config, bot, title, queue, priority=5, slots=1):
    if bot not in config["bots"] or not isinstance(queue, str) or queue not in config["queues"]:
        raise ValueError("unknown bot or queue")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160:
        raise ValueError("expected a title of 1–160 characters")
    integer(priority, 9, 0)
    integer(slots, len(config["queues"][queue]))
    with transaction(db):
        return db.execute("""
            INSERT INTO jobs(bot,title,queue,priority,slots,status)
            VALUES(?,?,?,?,?,'pending')
        """, (bot, title.strip(), queue, priority, slots)).lastrowid


TRANSITIONS = {
    "pending": {"approve": "queued", "reject": "cancelled"},
    "queued": {"pause": "paused", "cancel": "cancelled"},
    "paused": {"resume": "queued", "cancel": "cancelled"},
    "running": {"complete": "completed", "fail": "failed"},
}


def transition(db, job_id, version, action, *, backend=None):
    with transaction(db):
        row = db.execute("SELECT status,version FROM jobs WHERE job_id=?",
                         (integer(job_id),)).fetchone()
        if not row or row["version"] != integer(version):
            raise Conflict("missing job or stale version")
        owner = db.execute("SELECT backend FROM executions WHERE job_id=?", (job_id,)).fetchone()
        if (owner[0] if owner else None) != backend:
            raise Conflict("execution belongs to another controller")
        status = TRANSITIONS.get(row["status"], {}).get(action)
        if not status:
            raise Conflict("invalid transition")
        terminal = status in ("completed", "failed", "cancelled")
        db.execute("""
            UPDATE jobs SET status=?, version=version+1,
              finished_at=CASE WHEN ? THEN CURRENT_TIMESTAMP END WHERE job_id=?
        """, (status, terminal, job_id))
        if row["status"] == "running":
            db.execute("DELETE FROM executions WHERE job_id=?", (job_id,))
            db.execute("DELETE FROM leases WHERE job_id=?", (job_id,))
            db.execute("INSERT INTO completions(job_id) VALUES(?)", (job_id,))


def dispatch_tick(db, queues, idle, *, backend=None):
    """Only explicitly confirmed idle slots may be allocated."""
    dispatched = []
    with transaction(db):
        busy = {row[0] for row in db.execute("SELECT slot FROM leases")}
        for job in db.execute("""
            SELECT * FROM jobs WHERE status='queued' ORDER BY priority,job_id
        """).fetchall():
            available = [s for s in queues.get(job["queue"], [])
                         if s not in busy and idle.get(s) is True]
            count = job["slots"]
            if len(available) < count:
                continue
            chosen = available[:count]
            jid = job["job_id"]
            db.executemany("INSERT INTO leases VALUES(?,?)", [(s, jid) for s in chosen])
            db.execute("UPDATE jobs SET status='running',version=version+1 WHERE job_id=?", (jid,))
            if backend is not None:
                db.execute("INSERT INTO executions VALUES(?,?,'unknown')", (jid, backend))
            busy.update(chosen)
            dispatched.append(jid)
    return dispatched
