"""Conductor & connector rules (Powertrain doc ch. 8, Table 8.1).

Rules: fine-strand silicone wire, crimped (gas-tight) terminations only;
conductor temp rise < ~30 C in still air; total harness dV < 2% of bus at max
continuous; twisted pairs everywhere current flows.
"""

from __future__ import annotations

from typing import NamedTuple


class WireSpec(NamedTuple):
    awg: int
    area_mm2: float
    r_mohm_per_m: float
    ampacity_a: float  # continuous, ~30 C rise, still air, silicone
    g_per_m: float  # per conductor incl. insulation


# P0 table (silicone-insulated fine-strand copper)
WIRE_TABLE: list[WireSpec] = [
    WireSpec(8, 8.37, 2.06, 80.0, 105.0),
    WireSpec(10, 5.26, 3.28, 60.0, 72.0),
    WireSpec(12, 3.31, 5.21, 45.0, 48.0),
    WireSpec(14, 2.08, 8.29, 32.0, 32.0),
    WireSpec(16, 1.31, 13.2, 22.0, 21.0),
    WireSpec(18, 0.823, 21.0, 16.0, 14.0),
    WireSpec(20, 0.518, 33.3, 11.0, 9.5),
    WireSpec(22, 0.326, 53.0, 7.0, 6.0),
    WireSpec(24, 0.205, 84.2, 3.5, 4.0),
    WireSpec(26, 0.129, 134.0, 2.2, 2.6),
]


class ConnectorSpec(NamedTuple):
    name: str
    rating_a: float
    mating_cycles: int
    mass_g: float


CONNECTORS: list[ConnectorSpec] = [
    ConnectorSpec("JST-GH", 1.0, 50, 1.0),
    ConnectorSpec("XT30", 30.0, 100, 3.0),
    ConnectorSpec("MR30", 30.0, 100, 5.0),
    ConnectorSpec("XT60", 60.0, 250, 8.0),
    ConnectorSpec("XT90-S", 90.0, 250, 22.0),
    ConnectorSpec("AS150U", 150.0, 500, 45.0),
    ConnectorSpec("bullet-3.5mm", 40.0, 200, 3.0),
    ConnectorSpec("bullet-4mm", 70.0, 200, 5.0),
]

# twist pitches per run class (Powertrain ch. 5/8)
TWIST_PITCH_MM = {"mains": 60.0, "feed": 50.0, "aux": 40.0, "signal": 25.0}
TWIST_RESIDUAL = 0.05  # effective fraction of untwisted loop area (P0 prior)


def pick_wire(sustained_a: float, peak_a: float, length_m: float,
              dv_budget_v: float, bundle_derate: float = 0.85) -> WireSpec:
    """Smallest gauge meeting ampacity (sustained) and dV at peak over the run.

    length_m is the *loop* conductor length (out + return for a pair).
    """
    for w in reversed(WIRE_TABLE):  # thin -> thick
        if w.ampacity_a * bundle_derate < sustained_a:
            continue
        dv = peak_a * w.r_mohm_per_m * 1e-3 * length_m
        if dv <= dv_budget_v:
            return w
    return WIRE_TABLE[0]


def pick_connector(peak_a: float, preferred: str | None = None) -> ConnectorSpec:
    if preferred:
        for c in CONNECTORS:
            if c.name.lower() == preferred.lower() and c.rating_a >= peak_a:
                return c
    for c in sorted(CONNECTORS, key=lambda c: c.rating_a):
        if c.rating_a >= peak_a and c.name != "JST-GH":
            return c
    return CONNECTORS[-1]
