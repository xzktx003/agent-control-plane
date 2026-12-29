import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path

from control_plane.__main__ import Handler, load_config
from control_plane.bot_flow import mark_read, snapshot
from control_plane.scheduler import Conflict, connect, dispatch_tick, submit, transition


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config(Path(__file__).resolve().parents[1] / "examples/config.json")
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.queues = self.config["queues"]

    def queue(self, priority=5, slots=1, queue="cpu"):
        jid = submit(self.db, self.config, "builder", "Example", queue, priority, slots)
        transition(self.db, jid, 1, "approve")
        return jid

    def test_atomic_dispatch_priority_and_mutual_exclusion(self):
        low = self.queue()
        high = self.queue(0, queue="review")
        idle = {"slot-b": True}
        self.assertEqual(dispatch_tick(self.db, self.queues, idle), [high])
        self.assertEqual(dispatch_tick(self.db, self.queues, idle), [])
        with self.assertRaises(Conflict):
            transition(self.db, high, 3, "cancel")
        transition(self.db, high, 3, "fail")
        self.assertEqual(dispatch_tick(self.db, self.queues, idle), [low])

    def test_unknown_is_never_idle_and_no_partial_leases(self):
        self.queue(slots=2)
        for value in (None, False, "unknown", 1):
            dispatch_tick(self.db, self.queues, {"slot-a": True, "slot-b": value})
            self.assertEqual(snapshot(self.db, self.config)["leases"], [])

    def test_pause_resume_and_stale_approval(self):
        jid = self.queue()
        with self.assertRaises(Conflict):
            transition(self.db, jid, 1, "reject")
        transition(self.db, jid, 2, "pause")
        self.assertFalse(dispatch_tick(self.db, self.queues, {"slot-a": True}))
        transition(self.db, jid, 3, "resume")
        self.assertEqual(dispatch_tick(self.db, self.queues, {"slot-a": True}), [jid])

    def test_completion_order_and_monotone_watermark(self):
        first, second = self.queue(), self.queue()
        dispatch_tick(self.db, self.queues, {"slot-a": True, "slot-b": True})
        transition(self.db, second, 3, "complete")
        transition(self.db, first, 3, "fail")
        with self.assertRaises(Conflict):
            mark_read(self.db, "planner", 1)
        mark_read(self.db, "builder", 1)
        self.assertEqual(snapshot(self.db, self.config)["bots"]["builder"]["unread"], [2])
        mark_read(self.db, "builder", 2)
        mark_read(self.db, "builder", 1)
        self.assertEqual(snapshot(self.db, self.config)["bots"]["builder"]["unread"], [])

    def test_invalid_inputs(self):
        for slots in (3, True, 0, "1"):
            with self.assertRaises(ValueError):
                submit(self.db, self.config, "builder", "test", "cpu", slots=slots)

    def test_http_lifecycle(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            path = Path(directory) / "test.sqlite3"
            with HTTPServer(("127.0.0.1", 0), Handler) as server:
                server.config = self.config

                def run():
                    server.db = connect(path)
                    try:
                        server.serve_forever(poll_interval=0.01)
                    finally:
                        server.db.close()

                thread = threading.Thread(target=run)
                thread.start()
                client = HTTPConnection(*server.server_address, timeout=3)

                def request(route, body=None, status=200, **headers):
                    headers["Content-Type"] = "application/json"
                    client.request("POST" if body else "GET", route, json.dumps(body), headers)
                    response = client.getresponse()
                    data = response.read()
                    self.assertEqual(response.status, status, data)
                    return data

                try:
                    for route in ("/", "/style.css", "/app.mjs", "/incidents.mjs"):
                        self.assertTrue(request(route))
                    request("/api/state", status=403, Host="example.org")
                    route = "/api/action"
                    body = dict(action="submit", title="Example", bot="planner", queue="cpu")
                    request(route, body, 403, Origin="https://example.org")
                    self.assertEqual(request(route, body), b"1")
                    approve = dict(action="approve", job_id=1, version=1)
                    request(route, approve)
                    request(route, approve, 409)
                    request(route, dict(action="tick"))
                    self.assertEqual(len(json.loads(request("/api/state"))["leases"]), 1)
                    request(route, dict(action="complete", job_id=1, version=3))
                finally:
                    client.close()
                    server.shutdown()
                    thread.join()
            db = connect(path)
            self.assertEqual(snapshot(db, self.config)["bots"]["planner"]["unread"], [1])
            db.close()
