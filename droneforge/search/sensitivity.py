"""Sensitivity analysis: perturb one input at a time, re-solve the chain.

Given a sized design, sweeps key environmental and component parameters
through ±deltas and reports how endurance, MTOW, throttle, and margins respond.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementSet
from droneforge.core.units import qty
from droneforge.kernels import battery as kbatt
from droneforge.kernels import endurance as kend
from droneforge.kernels import powertrain as kpow
from droneforge.search.engine import G0, PackOption, SizedDetail


@dataclass
class SensitivityAxis:
    name: str
    unit: str
    nominal: float
    deltas: list[float]
    endurance_min: list[float]
    hover_throttle: list[float]
    thrust_ratio: list[float]
    mtow_kg: list[float]


@dataclass
class SensitivityResult:
    axes: list[SensitivityAxis] = field(default_factory=list)


_AXES = [
    ("payload_mass_kg", "kg", [-0.5, -0.25, 0.0, 0.25, 0.5, 1.0]),
    ("air_density_kg_m3", "kg/m³", [-0.15, -0.10, -0.05, 0.0, 0.05, 0.10]),
    ("battery_r_int_factor", "×", [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]),
    ("motor_r_phase_factor", "×", [0.75, 1.0, 1.25, 1.5]),
    ("prop_ct_factor", "×", [0.85, 0.90, 0.95, 1.0, 1.05, 1.10]),
    ("wind_power_factor", "×", [1.0, 1.10, 1.15, 1.25, 1.35]),
]


def run_sensitivity(
    detail: SizedDetail,
    mission: MissionSpec,
    reqs: RequirementSet,
    db,
) -> SensitivityResult:
    cand = detail.candidate
    motor = db.get(cand.motor_id)
    esc = db.get(cand.esc_id)
    prop = db.get(cand.prop_id)
    batt = db.get(cand.battery_id)
    pack = PackOption(batt, cand.battery_series)

    dod = float(reqs.value("REQ-PWR-005"))
    survey_factor_base = float(reqs.value("REQ-PWR-006"))
    reserve_min = reqs.value("REQ-PWR-004").to("min").magnitude
    n = cand.n_rotors
    payload_kg_nom = detail.ctx.payload_mass_kg
    rho_nom = detail.rho_design
    aux_w = detail.aux_power_w
    ocv_mid = kbatt.pack_ocv(0.5, pack.s_total, batt.ocv_soc_v_per_cell or None)

    unit_masses = (
        motor.mass.q.to("kg").magnitude
        + esc.mass.q.to("kg").magnitude
        + prop.mass.q.to("kg").magnitude
    )
    kit_mass = (
        detail.candidate.mtow_kg - payload_kg_nom - pack.mass_kg
        - n * unit_masses - detail.harness_mass_kg
        - detail.fit.frame_mass_kg
    )

    result = SensitivityResult()

    for axis_name, unit, deltas in _AXES:
        endurances = []
        throttles = []
        ratios = []
        mtows = []
        nominal_val = _nominal(axis_name, payload_kg_nom, rho_nom, survey_factor_base)

        for delta in deltas:
            payload_kg = payload_kg_nom
            rho = rho_nom
            r_int_factor = 1.0
            r_phase_factor = 1.0
            ct_factor = 1.0
            survey_factor = survey_factor_base

            if axis_name == "payload_mass_kg":
                payload_kg = payload_kg_nom + delta
            elif axis_name == "air_density_kg_m3":
                rho = rho_nom + delta
            elif axis_name == "battery_r_int_factor":
                r_int_factor = delta
            elif axis_name == "motor_r_phase_factor":
                r_phase_factor = delta
            elif axis_name == "prop_ct_factor":
                ct_factor = delta
            elif axis_name == "wind_power_factor":
                survey_factor = delta

            if payload_kg <= 0 or rho <= 0.3:
                continue

            try:
                e, thr, rat, mtow = _evaluate(
                    n, motor, esc, prop, pack, payload_kg, rho, aux_w,
                    dod, survey_factor, reserve_min, ocv_mid,
                    r_int_factor, r_phase_factor, ct_factor, detail,
                    kit_mass,
                )
                endurances.append(e)
                throttles.append(thr)
                ratios.append(rat)
                mtows.append(mtow)
            except (ValueError, ZeroDivisionError):
                endurances.append(0.0)
                throttles.append(1.0)
                ratios.append(0.0)
                mtows.append(0.0)

        result.axes.append(SensitivityAxis(
            name=axis_name, unit=unit, nominal=nominal_val,
            deltas=deltas, endurance_min=endurances, hover_throttle=throttles,
            thrust_ratio=ratios, mtow_kg=mtows,
        ))

    return result


def _nominal(axis: str, payload_kg: float, rho: float, survey_factor: float) -> float:
    if axis == "payload_mass_kg":
        return payload_kg
    if axis == "air_density_kg_m3":
        return rho
    if axis in ("battery_r_int_factor", "motor_r_phase_factor", "prop_ct_factor"):
        return 1.0
    if axis == "wind_power_factor":
        return survey_factor
    return 0.0


def _evaluate(
    n, motor, esc, prop, pack, payload_kg, rho, aux_w,
    dod, survey_factor, reserve_min, ocv_mid,
    r_int_factor, r_phase_factor, ct_factor, detail,
    kit_mass,
) -> tuple[float, float, float, float]:
    from droneforge.templates import get_template
    template = get_template(detail.candidate.template)

    unit_masses = (
        motor.mass.q.to("kg").magnitude
        + esc.mass.q.to("kg").magnitude
        + prop.mass.q.to("kg").magnitude
    )

    prop_d_m = prop.diameter.q.to("m").magnitude
    mtow = payload_kg + pack.mass_kg + n * unit_masses + kit_mass + 1.0
    for _ in range(40):
        frame = template.frame_mass_prior_kg(mtow, n, prop_d_m)
        harness = max(0.033 * mtow, 0.04)
        new = payload_kg + pack.mass_kg + n * unit_masses + kit_mass + frame + harness
        if abs(new - mtow) < 1e-6:
            mtow = new
            break
        mtow = new

    r_pack = qty(pack.r_pack_ohm * r_int_factor, "ohm")
    r_phase = qty(motor.r_phase.q.magnitude * r_phase_factor, "ohm")
    c_t = prop.c_t * ct_factor
    c_p = prop.c_p * (ct_factor ** 1.5)

    def chain_at(thrust_n, rho_val, n_active):
        return kpow.solve_chain(
            thrust_per_rotor=qty(thrust_n, "N"), rho=qty(rho_val, "kg/m^3"),
            prop_diameter=prop.diameter.q, c_t=c_t, c_p=c_p,
            kv=motor.kv.q, r_phase=r_phase, i0=motor.i0.q,
            esc_efficiency=esc.efficiency, ocv_pack=ocv_mid,
            r_pack=r_pack, n_rotors=n_active,
            aux_power=qty(aux_w, "W"), capacity=qty(pack.capacity_ah, "A*hr"),
        )

    t_hover = mtow * G0 / n
    hover = chain_at(t_hover, rho, n)

    tmax = kpow.max_thrust_at_voltage(
        rho=qty(rho, "kg/m^3"), prop_diameter=prop.diameter.q,
        c_t=c_t, c_p=c_p, kv=motor.kv.q, r_phase=r_phase,
        i0=motor.i0.q, bus_voltage=qty(pack.s_total * 3.7, "V"),
        max_current=motor.max_current.q, max_power=motor.max_power.q,
    ).magnitude

    throttle = t_hover / tmax
    ratio = tmax / t_hover

    usable = kbatt.usable_energy(
        qty(pack.capacity_ah, "A*hr"), pack.s_total,
        pack.battery.v_cell_nom.q, dod,
    ).magnitude
    p_prop = hover.electrical_power.magnitude - aux_w
    p_total = p_prop * survey_factor + aux_w
    endurance = kend.survey_endurance(
        qty(usable, "W*hr"), qty(p_total, "W"), qty(reserve_min, "min"),
    ).magnitude

    return endurance, throttle, ratio, mtow
