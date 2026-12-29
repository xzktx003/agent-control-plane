"""Run with python3 -m examples.fleet from the repository root."""

from contextlib import closing

from control_plane.bot_flow import snapshot
from control_plane.runtime import Runtime, SimulatedExecutor, SimulatedProbe
from control_plane.scheduler import connect, submit, transition


def run():
    bots = [f"agent-{i:03}" for i in range(100)]
    slots = [f"slot-{i}" for i in range(10)]
    config = {"bots": bots, "queues": {"work": slots, "review": slots[:5]}}
    with closing(connect(":memory:")) as db:
        runtime = Runtime(db, config["queues"], SimulatedProbe(), SimulatedExecutor(bots[::10]))
        for i, bot in enumerate(bots):
            jid = submit(db, config, bot, "Example", "review" if i % 2 else "work")
            transition(db, jid, 1, "approve")
        for cycle in range(1, 102):
            runtime.tick()
            fleet = snapshot(db, config)["fleet"]
            print(f"Tick {cycle}: {fleet['active_bots']} active, {fleet['unread']} unread")
            if not fleet["active_bots"]:
                return fleet
        raise RuntimeError("simulation did not drain")


if __name__ == "__main__":
    print(run())
