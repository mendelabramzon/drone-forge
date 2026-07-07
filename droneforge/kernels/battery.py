"""Battery ECM (steady-state slice) — OCV(SoC) source + ohmic R0 (Powertrain ch. 4).

V_t = V_OC(SoC) - I*R0        (RC diffusion pairs are a bench-fit refinement;
SoC(t) = SoC0 - (1/Q) int I dt this kernel covers the sizing/gate use cases)

Default LiPo OCV curve is a P0 framework prior; cycler pulses upgrade it per
pack (±30 mV/cell correlation target, software-stack Table 7.1).
"""

from __future__ import annotations

from droneforge.core.units import Q, Quantity, unit_checked

# (SoC, V per cell) — generic LiPo discharge OCV, framework prior (P0)
DEFAULT_LIPO_OCV: list[tuple[float, float]] = [
    (0.00, 3.27), (0.05, 3.50), (0.10, 3.61), (0.20, 3.69), (0.30, 3.73),
    (0.40, 3.75), (0.50, 3.79), (0.60, 3.83), (0.70, 3.87), (0.80, 3.95),
    (0.90, 4.05), (1.00, 4.20),
]


def ocv_per_cell(soc: float, curve: list[tuple[float, float]] | None = None) -> float:
    """Piecewise-linear OCV interpolation, V/cell."""
    pts = sorted(curve or DEFAULT_LIPO_OCV)
    if not 0.0 <= soc <= 1.0:
        raise ValueError(f"SoC {soc} outside 0..1")
    if soc <= pts[0][0]:
        return pts[0][1]
    for (s0, v0), (s1, v1) in zip(pts, pts[1:], strict=False):
        if s0 <= soc <= s1:
            f = (soc - s0) / (s1 - s0) if s1 > s0 else 0.0
            return v0 + f * (v1 - v0)
    return pts[-1][1]


@unit_checked
def pack_ocv(soc: float, s: int, curve: list[tuple[float, float]] | None = None) -> Q["V"]:
    return Quantity(s * ocv_per_cell(soc, curve), "V")


@unit_checked
def terminal_voltage(ocv: Q["V"], current: Q["A"], r0: Q["ohm"]) -> Q["V"]:
    return Quantity(ocv.magnitude - current.magnitude * r0.magnitude, "V")


@unit_checked
def usable_energy(capacity: Q["A*hr"], s: int, v_cell_nom: Q["V"], dod: float) -> Q["W*hr"]:
    """Usable pack energy at a depth-of-discharge cap (H6: 80% DoD -> 570 of 710 Wh)."""
    if not 0.0 < dod <= 1.0:
        raise ValueError(f"depth of discharge {dod} outside (0, 1]")
    return Quantity(capacity.magnitude * s * v_cell_nom.magnitude * dod, "W*hr")


@unit_checked
def sag_floor_margin(
    soc: float,
    s: int,
    current: Q["A"],
    r0: Q["ohm"],
    v_cell_min_loaded: Q["V"],
    curve: list[tuple[float, float]] | None = None,
) -> Q["V"]:
    """Loaded-voltage margin above the pack floor at a given SoC and current.

    Gate G5 evaluates this at end-of-usable-charge with max-continuous current:
    a negative margin means the pack hits the ESC/battery floor before the
    energy reserve is actually usable.
    """
    v_loaded = s * ocv_per_cell(soc, curve) - current.magnitude * r0.magnitude
    return Quantity(v_loaded - s * v_cell_min_loaded.magnitude, "V")
