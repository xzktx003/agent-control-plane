"""Two independent observations must agree before a device is eligible."""

from dataclasses import dataclass
from typing import Mapping, Protocol


@dataclass(frozen=True)
class Device:
    host: str
    name: str


@dataclass(frozen=True)
class Reading:
    sequence: int
    online: bool
    busy: bool
    processes: int

    def idle(self):
        return (self.online is True and self.busy is False
                and type(self.processes) is int and self.processes == 0)


class Inventory(Protocol):
    def poll(self, devices: tuple[Device, ...]) -> Mapping[Device, Reading]: ...


class SyntheticInventory:
    def __init__(self, devices):
        self.devices = set(devices)
        self.offline_hosts = set()
        self.busy = set()
        self.sequence = 0

    def poll(self, devices):
        self.sequence += 1
        return {d: Reading(self.sequence, d.host not in self.offline_hosts,
                           d in self.busy, int(d in self.busy))
                for d in devices if d in self.devices}


class ConfirmedProbe:
    def __init__(self, topology: Mapping[str, Device], inventory: Inventory):
        self.topology = dict(topology)
        if len(set(topology.values())) != len(topology):
            raise ValueError("multiple slots alias one device")
        self.inventory = inventory
        self.last = {}

    def sample(self, slots):
        devices = tuple(self.topology[s] for s in slots if s in self.topology)
        confirmed = dict.fromkeys(slots, True)
        for _ in range(2):
            readings = self.inventory.poll(devices)
            for slot in slots:
                device = self.topology.get(slot)
                reading = readings.get(device) if device else None
                if (not isinstance(reading, Reading) or type(reading.sequence) is not int
                        or reading.sequence <= self.last.get(device, -1)):
                    confirmed[slot] = False
                    continue
                self.last[device] = reading.sequence
                if not reading.idle():
                    confirmed[slot] = False
        return confirmed
