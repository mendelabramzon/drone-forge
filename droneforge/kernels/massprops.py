"""Mass properties: total, CG, inertia tensor from placed masses.

Point masses + optional slender-rod terms for booms. Axes: +x forward,
+y right, +z down, origin at hub center (matches core.design.MassItem).
Anchor: weigh-and-balance, CG within +/-5 mm of ledger prediction (H6 ATP).
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

from droneforge.core.units import Q, Quantity, unit_checked


class MassProps(NamedTuple):
    total: Quantity  # kg
    cg: Quantity  # m, 3-vector
    inertia: Quantity  # kg*m^2, 3x3 about CG


@unit_checked
def mass_properties(masses: Q["kg"], positions: Q["m"]) -> tuple:
    """Point-mass CG and inertia tensor about the CG. Returns MassProps.

    masses: (N,) Quantity array; positions: (N,3) Quantity array.
    """
    m = np.atleast_1d(np.asarray(masses.magnitude, dtype=float))
    r = np.atleast_2d(np.asarray(positions.magnitude, dtype=float))
    if r.shape != (m.size, 3):
        raise ValueError(f"positions shape {r.shape} != ({m.size}, 3)")
    if np.any(m < 0):
        raise ValueError("negative mass in ledger")
    total = float(m.sum())
    if total <= 0:
        raise ValueError("ledger is empty")
    cg = (m[:, None] * r).sum(axis=0) / total
    d = r - cg
    i = np.zeros((3, 3))
    for mk, dk in zip(m, d, strict=True):
        i += mk * ((dk @ dk) * np.eye(3) - np.outer(dk, dk))
    return MassProps(Quantity(total, "kg"), Quantity(cg, "m"), Quantity(i, "kg*m^2"))


@unit_checked
def rod_inertia_about_center(mass: Q["kg"], length: Q["m"]) -> Q["kg*m^2"]:
    """Slender rod about its center, perpendicular axis: m L^2 / 12."""
    return Quantity(mass.magnitude * length.magnitude**2 / 12.0, "kg*m^2")
