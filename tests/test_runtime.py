import unittest

from control_plane.bot_flow import snapshot
from control_plane.runtime import Runtime, SimulatedExecutor, SimulatedProbe
from control_plane.scheduler import Conflict, connect, dispatch_tick, submit, transition


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.config = {"bots": ["a", "b"], "queues": {"work": ["one", "two"]}}
        self.probe = SimulatedProbe()
        self.executor = SimulatedExecutor()
        self.runtime = Runtime(self.db, self.config["queues"], self.probe, self.executor)

    def queue(self, bot="a", slots=1):
        jid = submit(self.db, self.config, bot, "sample", "work", slots=slots)
        transition(self.db, jid, 1, "approve")
        return jid

    def state(self):
        return snapshot(self.db, self.config)

    def test_probe_failure_and_partial_capacity(self):
        self.queue(slots=2)
        self.probe.blocked.add("two")
        self.assertEqual(self.runtime.tick(), [])
        self.probe.sample = lambda slots: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.runtime.tick()
        self.assertFalse(self.state()["leases"])

    def test_unknown_launch_holds_until_positive_confirmation(self):
        jid = self.queue(slots=2)
        self.executor.start = lambda assignment: 1 / 0
        self.assertEqual(self.runtime.tick(), [jid])
        self.assertEqual(self.state()["fleet"]["uncertain"], [jid])
        with self.assertRaises(Conflict):
            transition(self.db, jid, 3, "complete")
        self.queue("b")
        self.assertEqual(self.runtime.tick(), [])
        self.assertEqual(len(self.state()["leases"]), 2)
        self.executor.observe = lambda assignment: "failed"
        self.assertEqual(self.runtime.reconcile(), [jid])
        self.assertEqual(self.runtime.reconcile(), [])
        self.assertEqual(self.state()["bots"]["a"]["unread"], [1])
        self.assertFalse(self.state()["leases"])

    def test_manual_and_managed_jobs_are_isolated(self):
        manual = self.queue()
        dispatch_tick(self.db, self.config["queues"], {"one": True})
        managed = self.queue("b")
        self.assertEqual(self.runtime.tick(), [managed])
        self.assertEqual(self.state()["fleet"]["active_bots"], 2)
        self.assertEqual(self.state()["fleet"]["leased_slots"], 2)
        self.assertEqual(self.runtime.reconcile(), [managed])
        self.assertEqual(self.state()["leases"], [{"slot": "one", "job_id": manual}])
        transition(self.db, manual, 3, "complete")

    def test_restart_does_not_invent_success_or_relaunch(self):
        jid = self.queue()
        self.runtime.tick()
        other = Runtime(self.db, self.config["queues"], self.probe, SimulatedExecutor())
        self.assertEqual(other.tick(), [])
        self.assertEqual(self.state()["fleet"]["uncertain"], [jid])
        self.assertEqual(self.runtime.reconcile(), [jid])

    def test_unknown_observation_and_running_keep_lease(self):
        jid = self.queue()
        self.runtime.tick()
        for state in ("running", None, "missing"):
            self.executor.observe = lambda assignment: state
            self.assertEqual(self.runtime.reconcile(), [])
            self.assertEqual(self.state()["fleet"]["leased_slots"], 1)
            self.assertEqual(self.state()["jobs"][0]["actions"], [])
        self.assertEqual(self.state()["fleet"]["uncertain"], [jid])

    def test_memory_override_and_simulated_api(self):
        from os import environ
        from pathlib import Path
        from unittest.mock import patch

        from control_plane.__main__ import command, load_config

        with patch.dict(environ, ACP_DATABASE=":memory:"):
            config = load_config(Path(__file__).resolve().parents[1] / "examples/config.json")
        self.assertEqual(config["database"], ":memory:")
        jid = self.queue()
        tick = {"action": "tick"}
        self.assertEqual(command(self.db, self.config, tick, self.runtime), [jid])
        self.assertEqual(command(self.db, self.config, tick, self.runtime), [])
        self.assertEqual(self.state()["fleet"]["counts"], {"completed": 1})

    def test_fleet_example(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from examples.fleet import run

        with redirect_stdout(StringIO()):
            fleet = run()
        self.assertEqual(fleet["counts"], {"completed": 90, "failed": 10})
        self.assertEqual(fleet["unread"], 100)
        self.assertEqual(fleet["slots"], 10)
        self.assertEqual(fleet["leased_slots"], 0)
