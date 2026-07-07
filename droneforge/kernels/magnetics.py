"""Magnetic signature kernel — dipole superposition + loop-area ledger math.

(Powertrain doc ch. 8 / software stack §magnetics; magpylib is the deep-check
tool, this kernel is the fast analytic superposition used by gate G6.)

  Loop moment:      m = I * A = I * s * L      (pair separation s, run length L)
  Twisted residual: m_res = m * residual        (sign alternates each half-pitch;
                     residual default 0.05 is a P0 prior, conservative vs the
                     "factor 2 pre-correlation" model accuracy band)
  Dipole field:     B_axial = mu0 m / (2 pi r^3);  B_equatorial = mu0 m / (4 pi r^3)

Worst-case ledger: axial orientation for every source, magnitudes summed
(no lucky cancellation is credited before bench correlation).

Anchor: dipole decay ~200 nT @0.5 m -> ~2 nT @2 m -> <0.4 nT @4 m
(design-plan §standoff: m ~= 0.157 A*m^2 equivalent motor signature).
"""

from __future__ import annotations

import math
from typing import NamedTuple

from droneforge.core.units import Q, Quantity, unit_checked

MU0 = 4.0e-7 * math.pi  # T*m/A
DEFAULT_TWIST_RESIDUAL = 0.05  # P0 prior for a properly twisted pair


@unit_checked
def loop_moment(current: Q["A"], separation: Q["m"], length: Q["m"]) -> Q["A*m^2"]:
    return Quantity(
        current.magnitude * separation.magnitude * length.magnitude, "A*m^2"
    )


@unit_checked
def twisted_residual_moment(moment: Q["A*m^2"], residual: float = DEFAULT_TWIST_RESIDUAL) -> Q["A*m^2"]:
    if not 0.0 <= residual <= 1.0:
        raise ValueError("twist residual must be within 0..1")
    return Quantity(moment.magnitude * residual, "A*m^2")


@unit_checked
def dipole_field_axial(moment: Q["A*m^2"], distance: Q["m"]) -> Q["nT"]:
    """On-axis dipole field magnitude — the worst-case orientation."""
    r = distance.magnitude
    if r <= 0:
        raise ValueError("distance must be positive")
    return Quantity(MU0 * moment.magnitude / (2.0 * math.pi * r**3) * 1e9, "nT")


class LedgerEntry(NamedTuple):
    name: str
    moment_am2: float
    distance_m: float
    b_nt: float


@unit_checked
def ledger_field(entries: list, sensor_distance: Q["m"]) -> tuple:
    """Sum worst-case |B| at the sensor from (name, moment Q[A*m^2], extra_offset Q[m] | None).

    Returns (total Q[nT], [LedgerEntry...]). Distances default to the straight
    standoff; an entry may carry its own extra offset (e.g. a motor further
    from the tow point than the hub).
    """
    rows: list[LedgerEntry] = []
    total = 0.0
    r0 = sensor_distance.magnitude
    for name, moment, extra in entries:
        m = moment.to("A*m^2").magnitude
        r = r0 + (extra.to("m").magnitude if extra is not None else 0.0)
        b = MU0 * m / (2.0 * math.pi * r**3) * 1e9
        rows.append(LedgerEntry(name, m, r, b))
        total += b
    return Quantity(total, "nT"), rows
