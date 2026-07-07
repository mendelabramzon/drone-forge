"""ISA atmosphere (troposphere) — density scaling for altitude/hot-day points.

Anchor (GeoMag sizing calculator): 4500 m -> T = 258.9 K, p ~= 57.73 kPa,
rho ~= 0.7768 kg/m^3 (63% of sea level).
"""

from __future__ import annotations

from droneforge.core.units import Q, Quantity, unit_checked

T0_K = 288.15
P0_PA = 101325.0
LAPSE_K_PER_M = 0.0065
R_SPECIFIC = 287.05  # J/(kg K)
G0 = 9.80665
_EXP = G0 / (R_SPECIFIC * LAPSE_K_PER_M)  # ~5.2559

RHO_SL = 1.225  # kg/m^3, ISA sea level


@unit_checked
def isa_temperature(altitude: Q["m"]) -> Q["K"]:
    h = altitude.magnitude
    if h < 0 or h > 11000:
        raise ValueError(f"ISA troposphere model valid 0..11 km, got {h} m")
    return Quantity(T0_K - LAPSE_K_PER_M * h, "K")


@unit_checked
def isa_pressure(altitude: Q["m"]) -> Q["Pa"]:
    t = isa_temperature(altitude).magnitude
    return Quantity(P0_PA * (t / T0_K) ** _EXP, "Pa")


@unit_checked
def density(altitude: Q["m"], temp_offset: Q["delta_degC"]) -> Q["kg/m^3"]:
    """Air density at altitude with an offset above/below ISA temperature.

    Hot-day check points use temp_offset = mission temp_max - ISA(alt).
    Pressure is taken at the ISA altitude; temperature offset only changes T
    (constant-pressure heating - the standard density-altitude approximation).
    """
    p = isa_pressure(altitude).magnitude
    t = isa_temperature(altitude).magnitude + temp_offset.magnitude
    return Quantity(p / (R_SPECIFIC * t), "kg/m^3")


@unit_checked
def isa_density(altitude: Q["m"]) -> Q["kg/m^3"]:
    return density(altitude, Quantity(0.0, "delta_degC"))
