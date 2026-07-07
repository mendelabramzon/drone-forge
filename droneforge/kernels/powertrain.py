"""Motor / ESC / chain solver (Powertrain doc ch. 3-5).

Motor (surface-magnet PMSM, dq steady state):
  K_t [N*m/A] = 60 / (2 pi Kv[rpm/V]);  K_e = K_t (SI)
  I = Q_shaft / K_t + i0            (i0 folds iron loss at the working point)
  V = e + I R = n/Kv + I R
ESC: efficiency eta_esc at operating points (FOC 0.97-0.985).
Battery at bus: V_bus = OCV(SoC)*S - I_bus * R0   (ECM, steady state).

The chain solver composes battery -> ESC -> motor -> prop for one operating
point; used per-candidate in L3 (milliseconds each).
"""

from __future__ import annotations

import math
from typing import NamedTuple

from droneforge.core.units import Q, Quantity, UnitError, unit_checked
from droneforge.kernels import rotor as _rotor


@unit_checked
def kt_from_kv(kv: Q["rpm/V"]) -> Q["N*m/A"]:
    return Quantity(60.0 / (2.0 * math.pi * kv.magnitude), "N*m/A")


class MotorPoint(NamedTuple):
    current: Quantity  # A
    voltage: Quantity  # V (terminal)
    p_electrical: Quantity  # W into motor
    p_shaft: Quantity  # W out
    p_copper: Quantity  # W
    efficiency: float


@unit_checked
def motor_point(
    torque: Q["N*m"],
    speed: Q["rpm"],
    kv: Q["rpm/V"],
    r_phase: Q["ohm"],
    i0: Q["A"],
) -> tuple:
    """Solve one steady motor operating point. Returns MotorPoint."""
    q, n_rpm = torque.magnitude, speed.magnitude
    kt = 60.0 / (2.0 * math.pi * kv.magnitude)
    i = q / kt + i0.magnitude
    e = n_rpm / kv.magnitude  # back-EMF
    v = e + i * r_phase.magnitude
    p_el = v * i
    p_shaft = q * (2.0 * math.pi * n_rpm / 60.0)
    p_cu = i * i * r_phase.magnitude
    eff = p_shaft / p_el if p_el > 0 else 0.0
    return MotorPoint(
        Quantity(i, "A"), Quantity(v, "V"), Quantity(p_el, "W"),
        Quantity(p_shaft, "W"), Quantity(p_cu, "W"), eff,
    )


class ChainPoint(NamedTuple):
    """A fully solved operating point (all rotors + aux)."""

    thrust_per_rotor: Quantity  # N
    rotor_speed: Quantity  # rpm
    shaft_power: Quantity  # W per rotor
    motor_torque: Quantity  # N*m
    motor_current: Quantity  # A per motor
    motor_voltage: Quantity  # V
    motor_efficiency: float
    esc_input_power: Quantity  # W per ESC
    bus_voltage: Quantity  # V (under load)
    bus_current: Quantity  # A total
    electrical_power: Quantity  # W total from battery, incl. aux
    throttle: float  # V_motor / V_bus
    c_rate: float  # bus current / capacity (0 if capacity not given)


@unit_checked
def solve_chain(
    thrust_per_rotor: Q["N"],
    rho: Q["kg/m^3"],
    prop_diameter: Q["m"],
    c_t: float,
    c_p: float,
    kv: Q["rpm/V"],
    r_phase: Q["ohm"],
    i0: Q["A"],
    esc_efficiency: float,
    ocv_pack: Q["V"],
    r_pack: Q["ohm"],
    n_rotors: int,
    aux_power: Q["W"],
    capacity: Q["A*hr"] | None = None,
) -> tuple:
    """Solve the full chain at one thrust demand. Returns ChainPoint.

    Fixed-point on bus voltage (converges in <6 iterations; R0 sag is small
    relative to OCV). Raises UnitError-free ValueError if the point is
    electrically impossible (V_motor > V_bus, i.e. throttle > 1).
    """
    t = thrust_per_rotor.magnitude
    d = prop_diameter.magnitude
    rho_m = rho.magnitude

    n_rev = math.sqrt(t / (c_t * rho_m * d**4))  # rev/s
    n_rpm = n_rev * 60.0
    p_shaft = c_p * rho_m * n_rev**3 * d**5
    torque = p_shaft / (2.0 * math.pi * n_rev)

    kt = 60.0 / (2.0 * math.pi * kv.magnitude)
    i_m = torque / kt + i0.magnitude
    v_m = n_rpm / kv.magnitude + i_m * r_phase.magnitude
    p_m = v_m * i_m
    p_esc_in = p_m / esc_efficiency

    v_oc = ocv_pack.magnitude
    r0 = r_pack.magnitude
    p_bus = n_rotors * p_esc_in + aux_power.magnitude

    v_bus = v_oc
    for _ in range(8):
        i_bus = p_bus / v_bus
        v_new = v_oc - i_bus * r0
        if v_new <= 0:
            raise ValueError("bus collapse: pack cannot supply this operating point")
        if abs(v_new - v_bus) < 1e-6:
            v_bus = v_new
            break
        v_bus = v_new
    i_bus = p_bus / v_bus

    throttle = v_m / v_bus
    if throttle > 1.0:
        raise ValueError(
            f"infeasible point: motor needs {v_m:.1f} V but bus sags to {v_bus:.1f} V "
            f"(throttle {throttle:.2f})"
        )

    c_rate = i_bus / capacity.magnitude if capacity is not None else 0.0
    m_eff = p_shaft / p_m if p_m > 0 else 0.0

    return ChainPoint(
        thrust_per_rotor=Quantity(t, "N"),
        rotor_speed=Quantity(n_rpm, "rpm"),
        shaft_power=Quantity(p_shaft, "W"),
        motor_torque=Quantity(torque, "N*m"),
        motor_current=Quantity(i_m, "A"),
        motor_voltage=Quantity(v_m, "V"),
        motor_efficiency=m_eff,
        esc_input_power=Quantity(p_esc_in, "W"),
        bus_voltage=Quantity(v_bus, "V"),
        bus_current=Quantity(i_bus, "A"),
        electrical_power=Quantity(p_bus, "W"),
        throttle=throttle,
        c_rate=c_rate,
    )


@unit_checked
def hover_efficiency(mtow: Q["kg"], electrical_power: Q["W"]) -> Q["gf/W"]:
    """System hover efficiency (R4: >= 11 g/W for the H6 class)."""
    return Quantity(mtow.magnitude * 1000.0 / electrical_power.magnitude, "gf/W")


@unit_checked
def max_thrust_at_voltage(
    rho: Q["kg/m^3"],
    prop_diameter: Q["m"],
    c_t: float,
    c_p: float,
    kv: Q["rpm/V"],
    r_phase: Q["ohm"],
    i0: Q["A"],
    bus_voltage: Q["V"],
    max_current: Q["A"],
    max_power: Q["W"],
) -> Q["N"]:
    """Max steady thrust with this prop at a given (sagged) bus voltage.

    Full throttle = motor terminal voltage equals bus voltage; additionally
    capped by the motor's current and power ratings. Bisection on rotor speed
    (V(n) and I(n) are monotonic in n).

    "Hover throttle" in every project doc is the *thrust fraction* against
    this number (H6: 2.25/6.5 kg -> ~35%); gate G2 consumes it that way.
    """
    d = prop_diameter.magnitude
    rho_m = rho.magnitude
    kt = 60.0 / (2.0 * math.pi * kv.magnitude)
    v_lim = bus_voltage.magnitude
    i_lim = max_current.magnitude
    p_lim = max_power.magnitude

    def electrics(n_rev: float) -> tuple[float, float, float]:
        p_shaft = c_p * rho_m * n_rev**3 * d**5
        torque = p_shaft / (2.0 * math.pi * n_rev) if n_rev > 0 else 0.0
        i = torque / kt + i0.magnitude
        v = n_rev * 60.0 / kv.magnitude + i * r_phase.magnitude
        return v, i, v * i

    lo, hi = 1.0, kv.magnitude * v_lim / 60.0 * 1.2 + 1.0  # above no-load speed
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        v, i, p = electrics(mid)
        if v > v_lim or i > i_lim or p > p_lim:
            hi = mid
        else:
            lo = mid
    n_max = lo
    return Quantity(c_t * rho_m * n_max**2 * d**4, "N")
