import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock

from control_plane.bot_flow import snapshot
from control_plane.devices import ConfirmedProbe, Device, Reading, SyntheticInventory
from control_plane.handoffs import LocalHandoffs
from control_plane.scheduler import Conflict, connect, dispatch_tick, submit, transition
from control_plane.ticks import TickLoop
from examples.coordination import run


class TickTests(unittest.TestCase):
    def test_example(self):
        history = run()
        self.assertEqual([f["leased_slots"] for f in history], [0, 1, 0])
        self.assertEqual([f["worker_unread"] for f in history], [0, 1, 2])
        self.assertEqual([f["unread"] for f in history], [0, 0, 1])

    def test_coalescing_and_wake_during_tick(self):
        loop = TickLoop()
        calls = []

        def tick():
            calls.append(1)
            if len(calls) == 1:
                loop.wake()
                loop.wake()
            else:
                loop.stop()

        loop.wake()
        loop.wake()
        loop.run(tick)
        self.assertEqual(len(calls), 2)

    def test_periodic_and_cross_thread_stop(self):
        loop = TickLoop(0.01)
        fired = Event()
        thread = Thread(target=loop.run, args=(fired.set,), daemon=True)
        thread.start()
        try:
            self.assertTrue(fired.wait(2))
        finally:
            loop.stop()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(ValueError):
            TickLoop(0)

    def test_callback_errors_propagate(self):
        loop = TickLoop()
        loop.wake()
        with self.assertRaises(ZeroDivisionError):
            loop.run(lambda: 1 / 0)


class DeviceTests(unittest.TestCase):
    def test_host_and_device_isolation(self):
        a, b = Device("east", "card"), Device("west", "card")
        inventory = SyntheticInventory([a, b])
        inventory.offline_hosts.add("east")
        probe = ConfirmedProbe({"a": a, "b": b}, inventory)
        self.assertEqual(probe.sample(("a", "b", "c")), {"a": False, "b": True, "c": False})
        with self.assertRaises(ValueError):
            ConfirmedProbe({"a": a, "b": a}, inventory)

    def test_both_samples_must_be_fresh_and_idle(self):
        device = Device("east", "card")
        first = Reading(1, True, False, 0)
        for second in (None, first, Reading(2, True, True, 0), Reading(2, True, False, 1),
                       Reading(2, 1, False, 0), Reading(2, True, False, False)):
            inventory = Mock()
            inventory.poll.side_effect = [{device: first}, {device: second}]
            probe = ConfirmedProbe({"slot": device}, inventory)
            self.assertFalse(probe.sample(("slot",))["slot"])

    def test_replay_across_ticks(self):
        inventory = Mock()
        device = Device("east", "card")
        inventory.poll.side_effect = [{device: Reading(i, True, False, 0)} for i in (1, 2, 2, 3)]
        probe = ConfirmedProbe({"slot": device}, inventory)
        self.assertTrue(probe.sample(("slot",))["slot"])
        self.assertFalse(probe.sample(("slot",))["slot"])


class HandoffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "local.sqlite3"
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        self.config = {"bots": ["alpha", "beta"], "queues": {"work": ["slot"]}}
        self.job = submit(self.db, self.config, "alpha", "Example", "work")
        self.inbox = LocalHandoffs(self.db)
        transition(self.db, self.job, 1, "approve")
        dispatch_tick(self.db, self.config["queues"], {"slot": True})

    def test_parallel_channels_and_scoped_reads(self):
        for key, channel in (("a", "one"), ("b", "one"), ("c", "two")):
            self.inbox.send(key, self.job, channel, key)
        a = self.inbox.finish("a", "a", "completed")
        c = self.inbox.finish("c", "c", "failed")
        for bot, channel in (("beta", "one"), ("alpha", "two")):
            with self.assertRaises(Conflict):
                self.inbox.mark_read(bot, channel, a)
        self.inbox.mark_read("alpha", "one", a)
        self.inbox.mark_read("alpha", "one", a)
        state = snapshot(self.db, self.config)
        self.assertEqual([g["unread"] for g in state["channels"]], [[], [c]])
        self.assertEqual(len(state["channels"][0]["workers"]), 2)
        self.assertEqual(state["fleet"]["leased_slots"], 1)
        self.assertEqual(state["fleet"]["unread"], 0)

    def test_durable_dedup_and_conflicts(self):
        self.inbox.send("a", self.job, "one", "writer")
        receipt = self.inbox.finish("a", "writer", "failed")
        transition(self.db, self.job, 3, "fail")
        self.db.close()
        db = connect(self.path)
        self.addCleanup(db.close)
        inbox = LocalHandoffs(db)
        self.assertEqual(inbox.send("a", self.job, "one", "writer"), "a")
        self.assertEqual(inbox.finish("a", "writer", "failed"), receipt)
        self.assertEqual(snapshot(db, self.config)["fleet"]["worker_unread"], 1)
        with self.assertRaises(Conflict):
            inbox.send("a", self.job, "two", "writer")
        with self.assertRaises(Conflict):
            inbox.send("new", self.job, "one", "writer")
        with self.assertRaises(Conflict):
            inbox.finish("a", "other", "failed")
        with self.assertRaises(Conflict):
            inbox.finish("a", "writer", "completed")
