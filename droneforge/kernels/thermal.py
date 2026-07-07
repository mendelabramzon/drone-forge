"""Lumped steady-state thermal kernel (hot-day gate points; ±7 degC correlation target).

T_steady = T_amb + P_loss * R_th  — per component, R-C network's DC limit.
Transient RC (soak time constants) is a bench-fit refinement; gates check the
steady state at the hot-day operating point, which bounds the soak.
"""

from __future__ import annotations

from droneforge.core.units import Q, Quantity, unit_checked


@unit_checked
def steady_state_temp(
    t_ambient: Q["K"], p_loss: Q["W"], r_th: Q["delta_degC/W"]
) -> Q["K"]:
    return Quantity(t_ambient.magnitude + p_loss.magnitude * r_th.magnitude, "K")


@unit_checked
def temp_margin(t_limit: Q["K"], t_actual: Q["K"]) -> Q["delta_degC"]:
    return Quantity(t_limit.magnitude - t_actual.magnitude, "delta_degC")


@unit_checked
def copper_loss(current: Q["A"], resistance: Q["ohm"]) -> Q["W"]:
    return Quantity(current.magnitude**2 * resistance.magnitude, "W")
