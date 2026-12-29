"""Local worker conversations. Receipts do not authorize lease release."""

from typing import Protocol

from .scheduler import Conflict, integer, transaction


class Handoffs(Protocol):
    def send(self, key: str, job_id: int, channel: str, worker: str) -> str: ...

    def finish(self, key: str, worker: str, outcome: str) -> int: ...


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError("expected a label of 1–128 characters")
    return value


class LocalHandoffs:
    def __init__(self, db):
        self.db = db

    def send(self, key, job_id, channel, worker):
        values = (label(key), integer(job_id), label(channel), label(worker))
        with transaction(self.db):
            previous = self.db.execute("""
                SELECT request_key,job_id,channel,worker FROM handoffs WHERE request_key=?
            """, (key,)).fetchone()
            if previous:
                if tuple(previous) != values:
                    raise Conflict("request key already used")
                return key
            job = self.db.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if not job or job["status"] != "running":
                raise Conflict("handoff requires a running job")
            self.db.execute("INSERT INTO handoffs VALUES(?,?,?,?)", values)
        return key

    def finish(self, key, worker, outcome):
        if outcome not in ("completed", "failed"):
            raise ValueError("expected a terminal outcome")
        with transaction(self.db):
            row = self.db.execute("""
                SELECT receipt_id,outcome FROM handoffs LEFT JOIN receipts USING(request_key)
                WHERE request_key=? AND worker=?
            """, (label(key), label(worker))).fetchone()
            if not row:
                raise Conflict("unknown assignment for worker")
            if row["receipt_id"] is not None:
                if row["outcome"] != outcome:
                    raise Conflict("conflicting outcome")
                return row["receipt_id"]
            return self.db.execute("""
                INSERT INTO receipts(request_key,outcome) VALUES(?,?)
            """, (key, outcome)).lastrowid

    def mark_read(self, bot, channel, receipt_id):
        with transaction(self.db):
            result = self.db.execute("""
                UPDATE receipts SET seen=1 WHERE receipt_id=? AND request_key IN (
                    SELECT request_key FROM handoffs JOIN jobs USING(job_id)
                    WHERE bot=? AND channel=?
                )
            """, (integer(receipt_id), bot, label(channel)))
            if not result.rowcount:
                raise Conflict("unknown receipt for channel")


def conversations(db):
    """Each (bot, channel) may have multiple simultaneous worker assignments."""
    groups = {}
    for row in db.execute("""
        SELECT bot,channel,worker,job_id,request_key,receipt_id,outcome,seen
        FROM handoffs JOIN jobs USING(job_id) LEFT JOIN receipts USING(request_key)
        ORDER BY bot,channel,worker,request_key
    """):
        key = row["bot"], row["channel"]
        group = groups.setdefault(key, dict(bot=key[0], channel=key[1], workers=[], unread=[]))
        group["workers"].append({k: row[k] for k in
                                 ("worker", "job_id", "request_key", "receipt_id", "outcome")})
        if row["seen"] == 0:
            group["unread"].append(row["receipt_id"])
    return list(groups.values())
