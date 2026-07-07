"""Momentum theory + static prop-map rotor kernel (Powertrain doc §"Propeller").

Model set:
  P_ideal = T * sqrt(T / (2 rho A))          (momentum theory)
  P_real  = P_ideal / FM                     (FM 0.65-0.75 for good props)
  T = C_T rho n^2 D^4 ;  P = C_P rho n^3 D^5 (rev-based static coefficients)
  FM = C_T^1.5 / (sqrt(2) C_P)

Anchors:
  GeoMag @4500 m: 6 rotors, 28 in, T/rotor 23.60 N, rho 0.7768
    -> P_ideal total 875.7 W; /(FM .65 * eta .85) = 1585 W electrical.
  GEOMAG-H6 @SL: 6x26 in, T/rotor 22.0 N -> P_ideal total ~676 W;
    /(0.70*0.85*0.97) ~= 1171 W + 60 W aux ~= 1230 W hover electric.
"""

from __future__ import annotations

import math

from droneforge.core.units import Q, Quantity, unit_checked

G0 = 9.80665


@unit_checked
def disc_area(diameter: Q["m"]) -> Q["m^2"]:
    d = diameter.magnitude
    return Quantity(math.pi * (d / 2.0) ** 2, "m^2")


@unit_checked
def hover_thrust_per_rotor(mtow: Q["kg"], n_rotors: int) -> Q["N"]:
    return Quantity(mtow.magnitude * G0 / n_rotors, "N")


@unit_checked
def disc_loading(mtow: Q["kg"], n_rotors: int, diameter: Q["m"]) -> Q["N/m^2"]:
    a = disc_area(diameter).magnitude
    return Quantity(mtow.magnitude * G0 / (n_rotors * a), "N/m^2")


@unit_checked
def ideal_power(thrust: Q["N"], rho: Q["kg/m^3"], area: Q["m^2"]) -> Q["W"]:
    """Per-rotor momentum-theory induced power."""
    t, r, a = thrust.magnitude, rho.magnitude, area.magnitude
    return Quantity(t * math.sqrt(t / (2.0 * r * a)), "W")


@unit_checked
def hover_shaft_power(thrust: Q["N"], rho: Q["kg/m^3"], area: Q["m^2"], fom: float) -> Q["W"]:
    """Per-rotor shaft power at a figure of merit."""
    if not 0.3 <= fom <= 0.9:
        raise ValueError(f"figure of merit {fom} outside plausible 0.3..0.9")
    return Quantity(ideal_power(thrust, rho, area).magnitude / fom, "W")


@unit_checked
def speed_for_thrust(thrust: Q["N"], rho: Q["kg/m^3"], c_t: float, diameter: Q["m"]) -> Q["1/s"]:
    """Rotor speed n (rev/s) producing `thrust`: n = sqrt(T / (C_T rho D^4))."""
    t, r, d = thrust.magnitude, rho.magnitude, diameter.magnitude
    return Quantity(math.sqrt(t / (c_t * r * d**4)), "1/s")


@unit_checked
def prop_thrust(n: Q["1/s"], rho: Q["kg/m^3"], c_t: float, diameter: Q["m"]) -> Q["N"]:
    return Quantity(c_t * rho.magnitude * n.magnitude**2 * diameter.magnitude**4, "N")


@unit_checked
def prop_shaft_power(n: Q["1/s"], rho: Q["kg/m^3"], c_p: float, diameter: Q["m"]) -> Q["W"]:
    return Quantity(c_p * rho.magnitude * n.magnitude**3 * diameter.magnitude**5, "W")


@unit_checked
def prop_torque(n: Q["1/s"], rho: Q["kg/m^3"], c_p: float, diameter: Q["m"]) -> Q["N*m"]:
    p = prop_shaft_power(n, rho, c_p, diameter).magnitude
    return Quantity(p / (2.0 * math.pi * n.magnitude), "N*m")


@unit_checked
def tip_speed(n: Q["1/s"], diameter: Q["m"]) -> Q["m/s"]:
    """Rule: hover tip speed < ~150 m/s (H6 runs ~100 m/s)."""
    return Quantity(math.pi * n.magnitude * diameter.magnitude, "m/s")


def figure_of_merit(c_t: float, c_p: float) -> float:
    """FM from rev-based prop coefficients: FM = C_T^1.5 / (sqrt(pi/2) C_P).

    Note: the powertrain doc quotes FM = C_T^1.5/(sqrt(2) C_P), which holds
    for disc-based coefficients (T = C_T rho A (Omega R)^2). For the rev-based
    convention used throughout this kernel (T = C_T rho n^2 D^4, n in rev/s)
    the exact identity carries sqrt(pi/2); with it, solve_chain's shaft power
    equals ideal_power/FM at the same operating point.
    """
    return c_t**1.5 / (math.sqrt(math.pi / 2.0) * c_p)


def c_p_for_fom(c_t: float, fom: float) -> float:
    """Inverse of figure_of_merit — used when seeding C_P from a vendor FM claim."""
    return c_t**1.5 / (math.sqrt(math.pi / 2.0) * fom)
