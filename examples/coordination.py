"""Run with python3 -m examples.coordination."""

from contextlib import closing

from control_plane.bot_flow import snapshot
from control_plane.devices import ConfirmedProbe, Device, SyntheticInventory
from control_plane.handoffs import LocalHandoffs
from control_plane.runtime import Runtime, SimulatedExecutor
from control_plane.scheduler import connect, submit, transition
from control_plane.ticks import TickLoop


def run():
    device = Device("example-host", "device-a")
    inventory = SyntheticInventory([device])
    inventory.busy.add(device)
    probe = ConfirmedProbe({"slot": device}, inventory)
    config = {"bots": ["planner"], "queues": {"work": ["slot"]}}
    with closing(connect(":memory:")) as db:
        runtime = Runtime(db, config["queues"], probe, SimulatedExecutor())
        inbox = LocalHandoffs(db)
        job = submit(db, config, "planner", "Review draft", "work")
        transition(db, job, 1, "approve")
        loop = TickLoop()
        history = []

        def step():
            runtime.tick()
            if not history:
                inventory.busy.clear()
            elif len(history) == 1:
                for worker in ("writer", "reviewer"):
                    inbox.send(worker, job, "draft", worker)
                for _ in range(2):
                    inbox.finish("writer", "writer", "completed")
            else:
                inbox.finish("reviewer", "reviewer", "completed")
                loop.stop()
            history.append(snapshot(db, config)["fleet"])
            loop.wake()

        loop.wake()
        loop.run(step)
        return history


if __name__ == "__main__":
    for tick, fleet in enumerate(run(), 1):
        print(f"Tick {tick}: leases={fleet['leased_slots']} "
              f"worker_unread={fleet['worker_unread']} job_unread={fleet['unread']}")
