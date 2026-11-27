from dataclasses import dataclass, asdict
from functools import reduce

from .fields import integer, obj


@dataclass(frozen=True)
class Resources:
    cpu: int = 0
    memory: int = 0
    slots: int = 0

    @classmethod
    def read(cls, raw, field, slots):
        value = obj(raw, field)
        return cls(integer(value.get('cpu'), f'{field}.cpu'),
                   integer(value.get('memory'), f'{field}.memory'), slots)

    def __add__(self, other):
        return Resources(self.cpu + other.cpu, self.memory + other.memory,
                         self.slots + other.slots)

    def __sub__(self, other):
        return Resources(self.cpu - other.cpu, self.memory - other.memory,
                         self.slots - other.slots)

    def missing(self, request):
        delta = request - self
        return {k: v for k, v in asdict(delta).items() if v > 0}


def total(items):
    return reduce(Resources.__add__, items, Resources())
