"""Frequency placement (Airframe doc: "move the mode, not the hope").

Rule: no structural mode (especially arm bending) within +/-15% of the
excitation lines — rotor 1P at the hover dwell, and blade-pass (n_blades * 1P).
The 1P *sweep* (idle..max rpm) is crossed transiently and handled by
rpm-tracked notch filters; the dwell bands are what geometry must clear.

H6 anchor: hover 1P ~48 Hz -> exclusion ~40.8-55.2 Hz; O30x27 boom at ~43 Hz
fails, O34x31 at ~52+ Hz still marginal -> stiffen above 56 Hz or soften
below 40 Hz (doc targets f1 >= 56 or <= 40 Hz).
"""

from __future__ import annotations

from typing import NamedTuple

from droneforge.core.units import Q, Quantity, unit_checked


class Band(NamedTuple):
    name: str
    lo_hz: float
    hi_hz: float

    def contains(self, f_hz: float) -> bool:
        return self.lo_hz <= f_hz <= self.hi_hz

    def margin_to(self, f_hz: float) -> float:
        """Relative distance from f to the nearest band edge; negative inside."""
        if self.contains(f_hz):
            return -min(
                (f_hz - self.lo_hz) / self.lo_hz, (self.hi_hz - f_hz) / self.hi_hz
            )
        if f_hz < self.lo_hz:
            return (self.lo_hz - f_hz) / self.lo_hz
        return (f_hz - self.hi_hz) / self.hi_hz


@unit_checked
def one_p(rotor_speed: Q["rpm"]) -> Q["Hz"]:
    return Quantity(rotor_speed.magnitude / 60.0, "Hz")


def exclusion_bands(hover_1p_hz: float, n_blades: int, dwell_frac: float = 0.15) -> list[Band]:
    """1P and blade-pass exclusion bands around the hover dwell (+/-15% default)."""
    return [
        Band("1P hover dwell", hover_1p_hz * (1 - dwell_frac), hover_1p_hz * (1 + dwell_frac)),
        Band(
            f"{n_blades}P blade-pass",
            n_blades * hover_1p_hz * (1 - dwell_frac),
            n_blades * hover_1p_hz * (1 + dwell_frac),
        ),
    ]


class ModePlacement(NamedTuple):
    mode_hz: float
    ok: bool
    worst_band: str
    worst_margin: float  # relative margin to nearest violated/nearest band


def check_mode(mode_hz: float, bands: list[Band]) -> ModePlacement:
    worst = None
    for b in bands:
        m = b.margin_to(mode_hz)
        if worst is None or m < worst[1]:
            worst = (b.name, m)
    name, margin = worst
    return ModePlacement(mode_hz=mode_hz, ok=margin > 0.0, worst_band=name, worst_margin=margin)


def notch_plan(hover_1p_hz: float, n_blades: int) -> dict:
    """ArduPilot harmonic-notch plan from the dwell (consumed by L7 params)."""
    return {
        "INS_HNTCH_ENABLE": 1,
        "INS_HNTCH_MODE": 3,  # ESC telemetry rpm-tracked
        "INS_HNTCH_REF": 1.0,
        "INS_HNTCH_FREQ": round(hover_1p_hz, 1),
        "INS_HNTCH_BW": round(hover_1p_hz / 2.0, 1),
        "INS_HNTCH_HMNCS": 1 | (1 << (n_blades - 1)),  # 1P + blade-pass
    }
