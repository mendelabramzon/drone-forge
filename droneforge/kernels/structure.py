"""Tube-boom structural kernel (Airframe doc ch. "Booms" + Appendix).

  I = pi/64 (OD^4 - ID^4)
  delta_tip = F L^3 / (3 E I)
  sigma_root = M c / I,  M = F L
  f1 = (1/2 pi) sqrt( 3 E I / (L^3 (m_tip + 0.24 m_boom)) )   [doc formula]
  P_cr = pi^2 E I / (K L)^2
  n_landing = v^2 / (2 s g) + 1

Anchor: O30x27 CFRP, E ~100 GPa -> EI ~1.4 kN*m^2; L=0.57 m, m_tip=0.32 kg,
m_boom=0.11 kg -> f1 ~41-43 Hz (doc: ~43 Hz, inside the hover-1P exclusion
band -> retune to O34x31 or below-band placement; that decision is gate G4's).
"""

from __future__ import annotations

import math

from droneforge.core.units import Q, Quantity, unit_checked

G0 = 9.80665


@unit_checked
def tube_area_moment(od: Q["m"], id_: Q["m"]) -> Q["m^4"]:
    if id_.magnitude >= od.magnitude:
        raise ValueError("inner diameter must be smaller than outer diameter")
    return Quantity(math.pi / 64.0 * (od.magnitude**4 - id_.magnitude**4), "m^4")


@unit_checked
def cantilever_tip_deflection(force: Q["N"], length: Q["m"], e: Q["Pa"], i: Q["m^4"]) -> Q["m"]:
    return Quantity(
        force.magnitude * length.magnitude**3 / (3.0 * e.magnitude * i.magnitude), "m"
    )


@unit_checked
def cantilever_root_stress(force: Q["N"], length: Q["m"], od: Q["m"], i: Q["m^4"]) -> Q["Pa"]:
    m = force.magnitude * length.magnitude
    c = od.magnitude / 2.0
    return Quantity(m * c / i.magnitude, "Pa")


@unit_checked
def cantilever_first_mode(
    e: Q["Pa"], i: Q["m^4"], length: Q["m"], m_tip: Q["kg"], m_beam: Q["kg"]
) -> Q["Hz"]:
    """First bending mode of a tip-mass cantilever, 0.24 effective-beam-mass rule."""
    k = 3.0 * e.magnitude * i.magnitude / length.magnitude**3
    m_eff = m_tip.magnitude + 0.24 * m_beam.magnitude
    return Quantity(math.sqrt(k / m_eff) / (2.0 * math.pi), "Hz")


@unit_checked
def euler_buckling_load(e: Q["Pa"], i: Q["m^4"], length: Q["m"], k_factor: float = 2.0) -> Q["N"]:
    """Euler critical load; K=2 for the cantilever gear-leg case."""
    return Quantity(
        math.pi**2 * e.magnitude * i.magnitude / (k_factor * length.magnitude) ** 2, "N"
    )


@unit_checked
def landing_load_factor(v_sink: Q["m/s"], stroke: Q["m"]) -> float:
    """Peak load factor in g for a constant-force stroke (H6: 1.5 m/s, 40 mm -> ~3.9 g)."""
    n = v_sink.magnitude**2 / (2.0 * stroke.magnitude * G0) + 1.0
    return n
