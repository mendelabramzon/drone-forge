"""Mission-profile energy simulation (design-plan Appendix A / sizing calculator).

Anchors:
  GEOMAG-H6: 570 Wh usable / 1230 W hover -> ~28 min zero-wind hover.
  GeoMag @4500 m: (976.8 Wh * 0.8) / 1882.7 W * 60 - 2 min reserve
                  -> 22.90 min survey endurance.
"""

from __future__ import annotations

from typing import NamedTuple

from droneforge.core.units import Q, Quantity, unit_checked


class Segment(NamedTuple):
    name: str
    power_w: float
    duration_min: float | None  # None = "remainder" segment (exactly one)


class EnergyLedgerRow(NamedTuple):
    name: str
    power_w: float
    duration_min: float
    energy_wh: float


@unit_checked
def survey_endurance(
    usable_energy: Q["W*hr"], total_power: Q["W"], reserve_time: Q["min"]
) -> Q["min"]:
    """The sizing-calculator formula: t = E_usable / P - t_reserve."""
    t = usable_energy.magnitude / total_power.magnitude * 60.0 - reserve_time.magnitude
    return Quantity(max(t, 0.0), "min")


def mission_endurance(
    usable_energy_wh: float, segments: list[Segment]
) -> tuple[float, list[EnergyLedgerRow]]:
    """Solve the remainder segment's duration from the energy budget.

    Fixed-duration segments (climb, transit, landing reserve) consume energy
    first; the single remainder segment (survey/hover) gets what is left.
    Returns (remainder duration in minutes, full ledger). Raises if the fixed
    segments alone exceed the budget.
    """
    remainder = [s for s in segments if s.duration_min is None]
    if len(remainder) != 1:
        raise ValueError("exactly one segment must have duration=None (the remainder)")
    fixed_wh = sum(
        s.power_w * s.duration_min / 60.0 for s in segments if s.duration_min is not None
    )
    left_wh = usable_energy_wh - fixed_wh
    if left_wh <= 0:
        raise ValueError(
            f"fixed mission segments need {fixed_wh:.0f} Wh but only "
            f"{usable_energy_wh:.0f} Wh usable"
        )
    rem = remainder[0]
    rem_min = left_wh / rem.power_w * 60.0
    ledger = [
        EnergyLedgerRow(
            s.name,
            s.power_w,
            s.duration_min if s.duration_min is not None else rem_min,
            s.power_w * (s.duration_min if s.duration_min is not None else rem_min) / 60.0,
        )
        for s in segments
    ]
    return rem_min, ledger
