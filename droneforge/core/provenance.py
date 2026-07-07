"""Provenance ladder (§2.5): every parameter says where its number came from."""

from __future__ import annotations

from enum import Enum


class Provenance(str, Enum):
    P0 = "P0"  # datasheet claim
    P1 = "P1"  # vendor bench data
    P2 = "P2"  # our bench measurement
    P3 = "P3"  # fleet-correlated

    @property
    def rank(self) -> int:
        return int(self.value[1])

    def at_least(self, floor: "Provenance") -> bool:
        return self.rank >= floor.rank

    def __lt__(self, other):  # enables min()/sorted() over provenance
        if isinstance(other, Provenance):
            return self.rank < other.rank
        return NotImplemented


def weakest(*items: Provenance) -> Provenance:
    """The provenance of a derived number is its weakest input."""
    if not items:
        raise ValueError("weakest() needs at least one provenance")
    return min(items, key=lambda p: p.rank)
