from collections import Counter

from .handoffs import conversations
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
        channels = conversations(db)
        jobs = [dict(row) for row in db.execute("""
            SELECT jobs.*,backend,observation,event_id,coalesce(through_id,0) AS watermark
            FROM jobs LEFT JOIN executions USING(job_id)
            LEFT JOIN completions USING(job_id) LEFT JOIN reads USING(bot)
            ORDER BY priority,job_id
        """)]
        leases = [dict(row) for row in db.execute("SELECT * FROM leases ORDER BY slot")]
    uncertain = []
    counts = Counter()
    for job in jobs:
        flow = flows.get(job["bot"])
        if flow is None:
            raise ValueError("database contains an unconfigured bot")
        status = job["status"]
        job["actions"] = list(TRANSITIONS.get(status, {}))
        if job["backend"]:
            job["actions"] = []
        if job["observation"] == "unknown":
            job["alert_flags"] = ["execution_unknown"]
            uncertain.append(job["job_id"])
        counts[status] += 1
        flow["counts"][status] += 1
        if status == "pending":
            flow["approvals"].append(job["job_id"])
        elif status in ("queued", "running", "paused"):
            flow["active"].append(job["job_id"])
        if job["event_id"] and job["event_id"] > job["watermark"]:
            flow["unread"].append(job["event_id"])
    fleet = {
        "bots": len(flows),
        "active_bots": sum(bool(flow["active"]) for flow in flows.values()),
        "pending_bots": sum(bool(flow["approvals"]) for flow in flows.values()),
        "unread": sum(len(flow["unread"]) for flow in flows.values()),
        "counts": counts,
        "slots": len({s for pool in config["queues"].values() for s in pool}),
        "leased_slots": len(leases),
        "uncertain": uncertain,
        "worker_unread": sum(len(c["unread"]) for c in channels),
    }
    return dict(fleet=fleet, bots=flows, queues=config["queues"], jobs=jobs,
                leases=leases, channels=channels)
