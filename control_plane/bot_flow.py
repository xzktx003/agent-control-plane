from collections import Counter

from .scheduler import Conflict, TRANSITIONS, integer, transaction


def mark_read(db, bot, through_id):
    with transaction(db):
        event = db.execute("""
            SELECT 1 FROM completions JOIN jobs USING(job_id)
            WHERE bot=? AND event_id=?
        """, (bot, integer(through_id))).fetchone()
        if not event:
            raise Conflict("unknown completion for bot")
        db.execute("""
            INSERT INTO reads VALUES(?,?) ON CONFLICT(bot)
            DO UPDATE SET through_id=max(through_id,excluded.through_id)
        """, (bot, through_id))


def snapshot(db, config):
    flows = {bot: {"counts": Counter(), "approvals": [], "active": [], "unread": []}
             for bot in config["bots"]}
    with db:
        db.execute("BEGIN")
        jobs = [dict(row) for row in db.execute("""
            SELECT jobs.*,event_id,coalesce(through_id,0) AS watermark
            FROM jobs LEFT JOIN completions USING(job_id) LEFT JOIN reads USING(bot)
            ORDER BY priority,job_id
        """)]
        leases = [dict(row) for row in db.execute("SELECT * FROM leases ORDER BY slot")]
    for job in jobs:
        flow = flows.get(job["bot"])
        if flow is None:
            raise ValueError("database contains an unconfigured bot")
        status = job["status"]
        job["actions"] = list(TRANSITIONS.get(status, {}))
        flow["counts"][status] += 1
        if status == "pending":
            flow["approvals"].append(job["job_id"])
        elif status in ("queued", "running", "paused"):
            flow["active"].append(job["job_id"])
        if job["event_id"] and job["event_id"] > job["watermark"]:
            flow["unread"].append(job["event_id"])
    return dict(bots=flows, queues=config["queues"], jobs=jobs, leases=leases)
