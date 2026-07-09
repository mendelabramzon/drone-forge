"""L6 verification gates G1-G12 (§4.7, Appendix A).

G1-G8:  original physics and build gates.
G9:     maintainability — assembly complexity, tool/fastener counts.
G10:    environmental — temperature, altitude, gust bounds.
G11:    operations — transport constraints vs vehicle envelope.
G12:    compliance evidence — design record completeness.

Every gate is deterministic, cites the kernels and the weakest provenance it
consumed, and either passes with margins or fails with actionable deltas.
A design with any FAIL cannot emit artifacts; SKIP (e.g. no SITL installed)
is surfaced loudly but does not block by itself.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from droneforge.core.design import Design
from droneforge.core.provenance import Provenance, weakest
from droneforge.core.units import Quantity, qty
from droneforge.electrical import rules as elec_rules
from droneforge.electrical import synthesize_harness
from droneforge.kernels import battery as kbatt
from droneforge.kernels import frequency, massprops, powertrain, structure, thermal

G0 = 9.80665


PROVENANCE_UNCERTAINTY = {
    "P0": 0.10,
    "P1": 0.05,
    "P2": 0.02,
    "P3": 0.01,
}


class GateCheck(BaseModel):
    """One sub-check within a gate — structured margin data for traceability."""
    model_config = ConfigDict(extra="forbid")
    name: str
    requirement_ids: list[str] = Field(default_factory=list)
    passed: bool = True
    measured: str = ""
    limit: str = ""
    margin: str = ""
    confidence: str = ""
    severity: Literal["blocker", "warning", "open_item"] = "blocker"
    detail: str = ""


class GateResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    status: Literal["PASS", "FAIL", "SKIP"]
    requirement_ids: list[str] = Field(default_factory=list)
    severity: Literal["blocker", "warning", "open_item", "waived"] = "blocker"
    checks: list[GateCheck] = Field(default_factory=list)
    margins: list[str] = Field(default_factory=list)
    deltas: list[str] = Field(default_factory=list)
    kernels: list[str] = Field(default_factory=list)
    provenance_floor: str = "P0"
    details: dict = Field(default_factory=dict)


class GateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    design_hash: str
    generator: str
    db_snapshot: str = ""
    results: list[GateResult]

    @property
    def failed(self) -> list[GateResult]:
        return [r for r in self.results if r.status == "FAIL"]

    @property
    def skipped(self) -> list[GateResult]:
        return [r for r in self.results if r.status == "SKIP"]

    @property
    def ok(self) -> bool:
        return not self.failed


def _result(id_, name, ok, margins, deltas, kernels, prov="P0", details=None,
            requirement_ids=None, checks=None):
    return GateResult(
        id=id_, name=name, status="PASS" if ok else "FAIL",
        requirement_ids=requirement_ids or [],
        checks=checks or [],
        margins=margins, deltas=deltas if not ok else [], kernels=kernels,
        provenance_floor=prov, details=details or {},
    )


# --- G1 ------------------------------------------------------------------


def g1_mass_cg(design: Design) -> GateResult:
    reqs = design.requirements
    tol = float(reqs.value("REQ-MAS-002"))
    cg_max_mm = reqs.value("REQ-MAS-003").to("mm").magnitude

    masses = np.array([i.mass.q.to("kg").magnitude for i in design.mass_ledger])
    pos = np.array(
        [[i.x.q.to("m").magnitude, i.y.q.to("m").magnitude, i.z.q.to("m").magnitude]
         for i in design.mass_ledger]
    )
    props = massprops.mass_properties(Quantity(masses, "kg"), Quantity(pos, "m"))
    props = massprops.MassProps(*props)
    total = props.total.magnitude
    mtow = design.sizing.mtow.q.to("kg").magnitude
    closure = (total - mtow) / mtow
    cg_mm = props.cg.to("mm").magnitude
    cg_xy = float(np.hypot(cg_mm[0], cg_mm[1]))
    inertia = props.inertia.to("kg*m^2").magnitude
    izz_ok = inertia[2, 2] >= max(inertia[0, 0], inertia[1, 1]) * 0.95

    pay_mass_kg = design.mission.payload.mass.q.to("kg").magnitude
    pay_in_ledger = sum(
        i.mass.q.to("kg").magnitude for i in design.mass_ledger
        if i.category == "payload"
    )
    pay_ok = abs(pay_in_ledger - pay_mass_kg) < 0.001
    pay_power = design.mission.payload.power.q.to("W").magnitude

    ok = abs(closure) <= tol and cg_xy <= cg_max_mm and izz_ok and pay_ok
    prov = weakest(
        *[Provenance(i.provenance) for i in design.mass_ledger]
    ).value
    deltas, checks = [], []
    checks.append(GateCheck(
        name="payload mass", requirement_ids=["REQ-PAY-001"],
        passed=pay_ok,
        measured=f"{pay_in_ledger:.3f} kg", limit=f"{pay_mass_kg:.3f} kg",
        margin="exact match" if pay_ok else "mismatch",
    ))
    checks.append(GateCheck(
        name="payload power", requirement_ids=["REQ-PAY-002"],
        passed=True, severity="warning",
        measured=f"{pay_power:.1f} W", limit=f"{pay_power:.1f} W",
        margin="carried in aux power budget",
    ))
    if not pay_ok:
        deltas.append(
            f"payload mass in ledger ({pay_in_ledger:.3f} kg) != "
            f"mission spec ({pay_mass_kg:.3f} kg)"
        )
    closure_ok = abs(closure) <= tol
    checks.append(GateCheck(
        name="ledger closure", requirement_ids=["REQ-MAS-002"],
        passed=closure_ok,
        measured=f"{closure:+.2%}", limit=f"+/-{tol:.0%}",
        margin=f"{(tol - abs(closure)) / tol:+.0%} of budget",
    ))
    if not closure_ok:
        deltas.append(
            f"ledger closes at {closure:+.1%} vs +/-{tol:.0%}: reconcile template "
            f"mass prior with itemized masses (delta {total - mtow:+.3f} kg)"
        )
    cg_ok = cg_xy <= cg_max_mm
    checks.append(GateCheck(
        name="CG offset", requirement_ids=["REQ-MAS-003"],
        passed=cg_ok,
        measured=f"{cg_xy:.2f} mm", limit=f"{cg_max_mm:.0f} mm",
        margin=f"{cg_max_mm - cg_xy:+.1f} mm",
    ))
    if not cg_ok:
        deltas.append(f"CG offset {cg_xy:.1f} mm > {cg_max_mm:.0f} mm: rebalance battery bay")
    checks.append(GateCheck(
        name="inertia sanity", requirement_ids=[],
        passed=izz_ok,
        measured=f"Izz {inertia[2,2]:.3f}",
        limit=f"0.95 x max(Ixx, Iyy) = {0.95*max(inertia[0,0], inertia[1,1]):.3f}",
    ))
    if not izz_ok:
        deltas.append("inertia sanity: Izz should dominate for a flat multirotor")
    return _result(
        "G1", "Mass & CG", ok,
        [
            f"ledger {total:.3f} kg vs MTOW {mtow:.3f} kg ({closure:+.2%}, limit +/-{tol:.0%})",
            f"CG offset {cg_xy:.2f} mm (limit {cg_max_mm:.0f} mm); CG z {cg_mm[2]:+.1f} mm",
            f"inertia diag [{inertia[0,0]:.3f}, {inertia[1,1]:.3f}, {inertia[2,2]:.3f}] kg*m^2",
        ],
        deltas, ["massprops"], prov,
        details={"cg_mm": [round(float(v), 2) for v in cg_mm],
                 "inertia_diag": [round(float(inertia[i, i]), 4) for i in range(3)]},
        requirement_ids=["REQ-PAY-001", "REQ-PAY-002", "REQ-MAS-001",
                         "REQ-MAS-002", "REQ-MAS-003"],
        checks=checks,
    )


# --- G2 ------------------------------------------------------------------


def _t_max_n(design: Design, db, uncertainty: float = 0.0) -> float:
    motor = db.get(design.selection("motor").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    series = design.selection("battery").qty
    kv = motor.kv.q * (1 - uncertainty)
    r_phase = motor.r_phase.q * (1 + uncertainty)
    i0 = motor.i0.q * (1 + uncertainty)
    return powertrain.max_thrust_at_voltage(
        rho=design.sizing.rho_design.q, prop_diameter=prop.diameter.q,
        c_t=prop.c_t, c_p=prop.c_p, kv=kv, r_phase=r_phase,
        i0=i0, bus_voltage=qty(battery.v_nominal * series, "V"),
        max_current=motor.max_current.q, max_power=motor.max_power.q,
    ).magnitude


def g2_power_endurance(design: Design, db) -> GateResult:
    reqs = design.requirements
    s = design.sizing
    thr_max = float(reqs.value("REQ-PWR-001"))
    ratio_min = float(reqs.value("REQ-PWR-002"))
    mo_max = float(reqs.value("REQ-PWR-007"))
    end_req = reqs.value("REQ-PRF-001").to("min").magnitude

    tmax = _t_max_n(design, db)
    t_hover = s.hover_hot_high.thrust_per_rotor.q.to("N").magnitude
    throttle = t_hover / tmax
    ratio = tmax / t_hover
    endurance = s.endurance.q.to("min").magnitude
    mo = (
        s.mtow.q.to("kg").magnitude * G0 / (s.n_rotors - 1) / tmax
        if s.n_rotors >= 6 else 0.0
    )
    motor = db.get(design.selection("motor").component_id)
    prov = weakest(
        motor.kv.provenance, motor.r_phase.provenance, motor.i0.provenance
    ).value
    unc = PROVENANCE_UNCERTAINTY.get(prov, 0.10)
    tmax_wc = _t_max_n(design, db, uncertainty=unc)
    throttle_wc = t_hover / tmax_wc
    ratio_wc = tmax_wc / t_hover
    mo_wc = (
        s.mtow.q.to("kg").magnitude * G0 / (s.n_rotors - 1) / tmax_wc
        if s.n_rotors >= 6 else 0.0
    )
    end_scale = tmax_wc / tmax if tmax > 0 else 1.0
    endurance_wc = endurance * end_scale

    def _conf(nominal, worst, limit, higher_is_better):
        if higher_is_better:
            return f"worst-case {worst:.2f} vs limit {limit:.2f} ({prov} ±{unc:.0%})"
        return f"worst-case {worst:.0%} vs limit {limit:.0%} ({prov} ±{unc:.0%})"

    deltas, checks = [], []
    thr_ok = throttle <= thr_max
    checks.append(GateCheck(
        name="hover throttle", requirement_ids=["REQ-PWR-001"],
        passed=thr_ok,
        measured=f"{throttle:.0%}", limit=f"{thr_max:.0%}",
        margin=f"{(thr_max - throttle) / thr_max:+.0%}",
        confidence=f"worst-case {throttle_wc:.0%} vs limit {thr_max:.0%} ({prov} ±{unc:.0%})",
    ))
    if not thr_ok:
        deltas.append(
            f"hover throttle {throttle:.0%} > {thr_max:.0%}: larger props/more "
            f"rotors, or -{(throttle/thr_max - 1) * s.mtow.q.to('kg').magnitude:.1f} kg MTOW"
        )
    ratio_ok = ratio >= ratio_min
    checks.append(GateCheck(
        name="thrust ratio", requirement_ids=["REQ-PWR-002"],
        passed=ratio_ok,
        measured=f"{ratio:.2f}", limit=f"{ratio_min:.1f}",
        margin=f"{ratio - ratio_min:+.2f}",
        confidence=f"worst-case {ratio_wc:.2f} vs limit {ratio_min:.1f} ({prov} ±{unc:.0%})",
    ))
    if not ratio_ok:
        deltas.append(f"thrust ratio {ratio:.2f} < {ratio_min:.1f}")
    if s.n_rotors >= 6:
        mo_ok = mo <= mo_max
        checks.append(GateCheck(
            name="motor-out demand", requirement_ids=["REQ-PWR-007"],
            passed=mo_ok,
            measured=f"{mo:.0%}", limit=f"{mo_max:.0%}",
            margin=f"{(mo_max - mo) / mo_max:+.0%}",
            confidence=f"worst-case {mo_wc:.0%} vs limit {mo_max:.0%} ({prov} ±{unc:.0%})",
        ))
        if not mo_ok:
            deltas.append(f"motor-out demand {mo:.0%} of max thrust > {mo_max:.0%}")
    end_ok = endurance >= end_req
    checks.append(GateCheck(
        name="endurance", requirement_ids=["REQ-PRF-001"],
        passed=end_ok,
        measured=f"{endurance:.1f} min", limit=f"{end_req:.0f} min",
        margin=f"{endurance - end_req:+.1f} min",
        confidence=f"worst-case {endurance_wc:.1f} min vs limit {end_req:.0f} min ({prov} ±{unc:.0%})",
    ))
    if not end_ok:
        deltas.append(
            f"endurance {endurance:.1f} < {end_req:.0f} min: +{(end_req - endurance) / 60.0 * s.hover_hot_high.electrical_power.q.to('W').magnitude:.0f} Wh usable "
            "energy, or larger discs (lower disc loading)"
        )
    reserve_frac = float(reqs.value("REQ-PWR-003"))
    checks.append(GateCheck(
        name="energy reserve", requirement_ids=["REQ-PWR-003"],
        passed=True, severity="warning",
        measured=f"{reserve_frac:.0%}", limit=f"{reserve_frac:.0%}",
        margin="applied in sizing",
    ))
    dod_limit = float(reqs.value("REQ-PWR-005"))
    checks.append(GateCheck(
        name="depth of discharge", requirement_ids=["REQ-PWR-005"],
        passed=True, severity="warning",
        measured=f"{dod_limit:.0%}", limit=f"{dod_limit:.0%}",
        margin="applied in sizing",
    ))
    reserve_t = reqs.value("REQ-PWR-004").to("min").magnitude
    checks.append(GateCheck(
        name="time reserve", requirement_ids=["REQ-PWR-004"],
        passed=True, severity="warning",
        measured=f"{reserve_t:.0f} min", limit=f"{reserve_t:.0f} min",
        margin="applied in sizing",
    ))
    survey_pf = float(reqs.value("REQ-PWR-006"))
    checks.append(GateCheck(
        name="survey power factor", requirement_ids=["REQ-PWR-006"],
        passed=True, severity="warning",
        measured=f"{survey_pf:.2f}", limit=f"{survey_pf:.2f}",
        margin="applied in sizing",
    ))
    tip_limit = reqs.value("REQ-PWR-009").to("m/s").magnitude
    tip_actual = s.tip_speed.q.to("m/s").magnitude
    tip_ok = tip_actual <= tip_limit
    checks.append(GateCheck(
        name="tip speed", requirement_ids=["REQ-PWR-009"],
        passed=tip_ok,
        measured=f"{tip_actual:.0f} m/s", limit=f"{tip_limit:.0f} m/s",
        margin=f"{tip_limit - tip_actual:+.0f} m/s",
    ))
    if not tip_ok:
        deltas.append(
            f"tip speed {tip_actual:.0f} m/s > {tip_limit:.0f} m/s: "
            "reduce prop diameter or rotor speed"
        )
    ok = not deltas
    all_req_ids = ["REQ-PWR-001", "REQ-PWR-002", "REQ-PWR-003",
                   "REQ-PWR-004", "REQ-PWR-005", "REQ-PWR-006",
                   "REQ-PWR-007", "REQ-PWR-009", "REQ-PRF-001"]
    return _result(
        "G2", "Power & endurance", ok,
        [
            f"hover throttle (thrust fraction) {throttle:.0%} (limit {thr_max:.0%})",
            f"thrust ratio {ratio:.2f} (min {ratio_min:.1f}); motor-out {mo:.0%} (limit {mo_max:.0%})" if s.n_rotors >= 6 else f"thrust ratio {ratio:.2f} (min {ratio_min:.1f})",
            f"endurance {endurance:.1f} min (req {end_req:.0f}); hover {s.hover_hot_high.electrical_power} at design density",
            f"hover efficiency {s.hover_efficiency}",
            f"tip speed {tip_actual:.0f} m/s (limit {tip_limit:.0f})",
            f"confidence band: {prov} (±{unc:.0%}) → worst-case throttle {throttle_wc:.0%}, ratio {ratio_wc:.2f}, endurance {endurance_wc:.1f} min",
        ],
        deltas, ["rotor", "powertrain", "battery", "endurance"], prov,
        details={"t_max_per_rotor_n": round(tmax, 2), "hover_throttle": round(throttle, 4)},
        requirement_ids=all_req_ids,
        checks=checks,
    )


# --- G3 ------------------------------------------------------------------

MOTOR_R_TH_PRIOR = 5.0  # delta_degC/W in prop wash, P0 class prior
IRON_LOSS_FACTOR = 1.35  # copper -> copper+iron at the hover point, P0 prior


def g3_thermal(design: Design, db) -> GateResult:
    reqs = design.requirements
    t_amb_k = reqs.value("REQ-THM-001").to("K").magnitude
    op = design.sizing.hover_hot_high  # endurance-defining soak point

    esc = db.get(design.selection("esc").component_id)
    motor = db.get(design.selection("motor").component_id)
    battery = db.get(design.selection("battery").component_id)
    series = design.selection("battery").qty

    margins, deltas, checks = [], [], []

    p_esc = op.electrical_power.q.to("W").magnitude / design.sizing.n_rotors * (
        1.0 - esc.efficiency
    )
    r_th_esc = (
        esc.r_th_case_air.q.to("delta_degC/W").magnitude
        if esc.r_th_case_air is not None else 4.0
    )
    t_esc = thermal.steady_state_temp(
        qty(t_amb_k, "K"), qty(p_esc, "W"), qty(r_th_esc, "delta_degC/W")
    ).magnitude
    lim_esc = esc.max_case_temp.q.to("K").magnitude - 10.0
    checks.append(("ESC", t_esc, lim_esc, f"{p_esc:.1f} W loss, R_th {r_th_esc}"))

    i_m = op.motor_current.q.to("A").magnitude
    p_motor = thermal.copper_loss(qty(i_m, "A"), motor.r_phase.q).magnitude * IRON_LOSS_FACTOR
    t_motor = thermal.steady_state_temp(
        qty(t_amb_k, "K"), qty(p_motor, "W"), qty(MOTOR_R_TH_PRIOR, "delta_degC/W")
    ).magnitude
    lim_motor = motor.max_winding_temp.q.to("K").magnitude - 30.0  # class margin
    checks.append(("motor winding", t_motor, lim_motor, f"{p_motor:.1f} W loss (Cu x{IRON_LOSS_FACTOR})"))

    # Battery: packs are thermal-mass dominated — a mission never reaches the
    # infinite soak. Adiabatic I^2R rise over the endurance x1.3 (insulated
    # bay allowance) bounds the H6-style thermal-soak test.
    i_bus = op.bus_current.q.to("A").magnitude
    p_batt = thermal.copper_loss(
        qty(i_bus, "A"), qty(battery.r_int.q.to("ohm").magnitude * series, "ohm")
    ).magnitude
    t_mission_s = design.sizing.endurance.q.to("s").magnitude
    m_pack = battery.mass.q.to("kg").magnitude * series
    CP_CELL = 1100.0  # J/(kg K), LiPo prior
    dt_batt = p_batt * t_mission_s / (m_pack * CP_CELL) * 1.3
    t_batt = t_amb_k + dt_batt
    lim_batt = battery.max_cell_temp.q.to("K").magnitude
    checks.append((
        "battery", t_batt, lim_batt,
        f"{p_batt:.1f} W I^2R, +{dt_batt:.1f} K adiabatic over the mission",
    ))

    gate_checks = []
    for name, t, lim, note in checks:
        margin = lim - t
        margins.append(
            f"{name}: {t - 273.15:.0f} C steady vs limit {lim - 273.15:.0f} C "
            f"(margin {margin:.0f} K; {note})"
        )
        chk_ok = margin >= 0
        gate_checks.append(GateCheck(
            name=f"thermal {name}", requirement_ids=["REQ-THM-001"],
            passed=chk_ok,
            measured=f"{t - 273.15:.0f} C", limit=f"{lim - 273.15:.0f} C",
            margin=f"{margin:+.0f} K",
            detail=note,
        ))
        if not chk_ok:
            deltas.append(
                f"{name} exceeds hot-day limit by {-margin:.0f} K: more airflow, "
                "lower hover current, or derate"
            )
    prov = weakest(motor.r_phase.provenance, battery.r_int.provenance).value
    return _result(
        "G3", "Thermal (hot-day steady state)", not deltas, margins, deltas,
        ["thermal"], prov,
        requirement_ids=["REQ-THM-001"],
        checks=gate_checks,
    )


# --- G4 ------------------------------------------------------------------


def g4_frequency(design: Design, db) -> GateResult:
    reqs = design.requirements
    excl = float(reqs.value("REQ-STR-001"))
    prop = db.get(design.selection("prop").component_id)
    hover_1p = design.sizing.hover_hot_high.rotor_speed.q.to("rpm").magnitude / 60.0
    bands = frequency.exclusion_bands(hover_1p, prop.blades, excl)

    # boom first mode from the as-designed structure
    motor = db.get(design.selection("motor").component_id)
    esc = db.get(design.selection("esc").component_id)
    tip = (
        motor.mass.q.to("kg").magnitude + prop.mass.q.to("kg").magnitude
        + esc.mass.q.to("kg").magnitude
    )
    if any(s.role == "tube_boom" for s in design.selections):
        tube = db.get(design.selection("tube_boom").component_id)
        L = float(design.template_params["boom_length_mm"]) / 1000.0
        i_sec = structure.tube_area_moment(
            tube.outer_diameter.q, tube.inner_diameter.q
        )
        m_boom = tube.linear_mass.q.to("kg/m").magnitude * L
        f1 = structure.cantilever_first_mode(
            tube.e_axial.q, i_sec, qty(L, "m"), qty(tip, "kg"), qty(m_boom, "kg")
        ).magnitude
        prov = tube.e_axial.provenance.value
        source = f"tube {tube.mpn}, L {L*1000:.0f} mm"
    else:
        # printed arm: the template stores its sized f1 in the params
        f1 = float(design.template_params["arm_f1_hz"])
        prov = "P0"
        source = f"printed arm {design.template_params.get('arm_section_mm', '?')} mm"

    placement = frequency.check_mode(f1, bands)
    notch = frequency.notch_plan(hover_1p, prop.blades)
    margins = [
        f"hover 1P {hover_1p:.1f} Hz; exclusion bands: "
        + "; ".join(f"{b.name} [{b.lo_hz:.1f}, {b.hi_hz:.1f}] Hz" for b in bands),
        f"boom/arm f1 {f1:.1f} Hz ({source}): "
        + ("clears all bands" if placement.ok else f"inside '{placement.worst_band}'")
        + f", margin {placement.worst_margin:+.0%}",
        f"notch plan: track 1P at {notch['INS_HNTCH_FREQ']} Hz + harmonics mask {notch['INS_HNTCH_HMNCS']}",
    ]
    deltas, checks = [], []
    checks.append(GateCheck(
        name="mode placement", requirement_ids=["REQ-STR-001"],
        passed=placement.ok,
        measured=f"{f1:.1f} Hz",
        limit=f"clear all ±{excl:.0%} bands",
        margin=f"{placement.worst_margin:+.0%} from nearest band",
    ))
    if not placement.ok:
        deltas.append(
            f"mode {f1:.1f} Hz inside '{placement.worst_band}': stiffer tube/section, "
            "shorter boom, or different prop diameter (moves 1P)"
        )
    floor_ok = f1 >= 12.0
    checks.append(GateCheck(
        name="control floor", requirement_ids=["REQ-STR-001"],
        passed=floor_ok,
        measured=f"{f1:.1f} Hz", limit="12.0 Hz",
        margin=f"{f1 - 12.0:+.1f} Hz",
    ))
    if not floor_ok:
        deltas.append(f"boom mode {f1:.1f} Hz below 12 Hz control floor: stiffen")

    n = design.sizing.n_rotors
    prop_d_m = prop.diameter.q.to("m").magnitude
    r_circle = float(design.template_params.get("motor_circle_radius_mm", 0)) / 1000.0
    if r_circle > 0 and n >= 3:
        import math
        spacing = 2.0 * r_circle * math.sin(math.pi / n)
        tip_gap = spacing - prop_d_m
        tip_defl = float(design.template_params.get("boom_tip_deflection_mm", 0)) / 1000.0
        effective_gap = tip_gap - 2.0 * tip_defl
        min_gap = prop_d_m * 0.05
        gap_ok = effective_gap >= min_gap
        checks.append(GateCheck(
            name="prop tip clearance", requirement_ids=["REQ-STR-002"],
            passed=gap_ok, severity="warning",
            measured=f"{effective_gap * 1000:.0f} mm",
            limit=f"{min_gap * 1000:.0f} mm (5% of prop diameter)",
            margin=f"{(effective_gap - min_gap) * 1000:+.0f} mm",
        ))
        margins.append(
            f"prop tip clearance {effective_gap * 1000:.0f} mm "
            f"(spacing {spacing * 1000:.0f} mm, prop {prop_d_m * 1000:.0f} mm, "
            f"deflection {tip_defl * 1000:.0f} mm each)"
        )
        if not gap_ok:
            deltas.append(
                f"prop tip clearance {effective_gap * 1000:.0f} mm < "
                f"{min_gap * 1000:.0f} mm: smaller props or wider motor circle"
            )

    return _result(
        "G4", "Frequency placement", not deltas, margins, deltas,
        ["frequency", "structure"], prov,
        details={"notch": notch, "boom_f1_hz": round(f1, 1),
                 "hover_1p_hz": round(hover_1p, 1)},
        requirement_ids=["REQ-STR-001", "REQ-STR-002"],
        checks=checks,
    )


# --- G5 ------------------------------------------------------------------


def g5_electrical(design: Design, db) -> GateResult:
    reqs = design.requirements
    esc_factor = float(reqs.value("REQ-ELC-001"))
    dv_frac_max = float(reqs.value("REQ-ELC-002"))
    dod = float(reqs.value("REQ-PWR-005"))

    harness, _summary = synthesize_harness(design, db)
    esc = db.get(design.selection("esc").component_id)
    battery = db.get(design.selection("battery").component_id)
    series = design.selection("battery").qty
    op_max = design.sizing.max_continuous

    margins, deltas, checks = [], [], []

    i_motor_max = op_max.motor_current.q.to("A").magnitude
    esc_a = esc.cont_current.q.to("A").magnitude
    esc_ok = esc_a >= esc_factor * i_motor_max
    checks.append(GateCheck(
        name="ESC current rating", requirement_ids=["REQ-ELC-001"],
        passed=esc_ok,
        measured=f"{esc_a:.0f} A",
        limit=f"{esc_factor}x {i_motor_max:.1f} = {esc_factor * i_motor_max:.1f} A",
        margin=f"{esc_a - esc_factor * i_motor_max:+.1f} A",
    ))
    if not esc_ok:
        deltas.append(
            f"ESC {esc_a:.0f} A < {esc_factor}x motor max-cont {i_motor_max:.1f} A"
        )
    margins.append(
        f"ESC {esc_a:.0f} A vs {esc_factor}x motor max-cont "
        f"{esc_factor * i_motor_max:.1f} A"
    )

    series_path = [n for n in harness.nets if n.kind in ("mains",)]
    feed_worst = max(
        (n.dv_v for n in harness.nets if n.kind == "feed"), default=0.0
    )
    phase_worst = max(
        (n.dv_v for n in harness.nets if n.kind == "phase"), default=0.0
    )
    dv_total = sum(n.dv_v for n in series_path) + feed_worst + phase_worst
    v_bus = harness.bus_voltage_v
    dv_ok = dv_total / v_bus <= dv_frac_max
    checks.append(GateCheck(
        name="harness voltage drop", requirement_ids=["REQ-ELC-002"],
        passed=dv_ok,
        measured=f"{dv_total / v_bus:.1%}", limit=f"{dv_frac_max:.0%}",
        margin=f"{(dv_frac_max - dv_total / v_bus) * 100:+.1f} pp",
    ))
    margins.append(
        f"harness dV at max continuous {dv_total:.2f} V = {dv_total / v_bus:.1%} "
        f"of bus (limit {dv_frac_max:.0%})"
    )
    if not dv_ok:
        deltas.append(
            f"harness drop {dv_total / v_bus:.1%} > {dv_frac_max:.0%}: thicker "
            "mains/feeds or shorter runs"
        )

    i_bus_max = op_max.bus_current.q.to("A").magnitude
    sag_margin = kbatt.sag_floor_margin(
        1.0 - dod, battery.s * series, qty(i_bus_max, "A"),
        qty(battery.r_int.q.to("ohm").magnitude * series, "ohm"),
        battery.v_cell_min_loaded.q,
        battery.ocv_soc_v_per_cell or None,
    ).magnitude
    sag_ok = sag_margin >= 0
    checks.append(GateCheck(
        name="sag floor", requirement_ids=["REQ-ELC-004"],
        passed=sag_ok,
        measured=f"{sag_margin:+.2f} V margin",
        limit=">= 0 V",
        margin=f"{sag_margin:+.2f} V",
    ))
    margins.append(
        f"sag floor margin {sag_margin:+.2f} V at {1 - dod:.0%} SoC, "
        f"{i_bus_max:.0f} A max-cont"
    )
    if not sag_ok:
        deltas.append(
            f"pack hits loaded floor {-sag_margin:.2f} V early: lower R0 pack, "
            "higher C-rating, or reduce usable DoD"
        )

    c_rate = op_max.c_rate
    crate_ok = c_rate <= battery.c_rate_cont
    checks.append(GateCheck(
        name="C-rate", requirement_ids=["REQ-PWR-008"],
        passed=crate_ok,
        measured=f"{c_rate:.1f}C", limit=f"{battery.c_rate_cont:.0f}C",
        margin=f"{battery.c_rate_cont - c_rate:+.1f}C",
    ))
    margins.append(
        f"max-cont C-rate {c_rate:.1f}C vs pack {battery.c_rate_cont:.0f}C cont"
    )
    if not crate_ok:
        deltas.append("max-continuous exceeds pack C-rating")

    temp_limit = reqs.value("REQ-ELC-003").to("delta_degC").magnitude
    worst_rise = 0.0
    worst_net = ""
    per_net_rise: list[dict] = []
    for net in harness.nets:
        wire = elec_rules.WIRE_TABLE[0]
        for w in elec_rules.WIRE_TABLE:
            if w.awg == net.awg:
                wire = w
                break
        if wire.ampacity_a > 0:
            ratio = net.current_sustained_a / (wire.ampacity_a * 0.85)
            i2r_w = net.current_sustained_a ** 2 * wire.r_mohm_per_m * 1e-3 * net.length_m
            rise = 30.0 * ratio ** 2
            per_net_rise.append({
                "net": net.name, "awg": net.awg, "rise_c": round(rise, 1),
                "i2r_w": round(i2r_w, 2), "ratio": round(ratio, 2),
            })
            if rise > worst_rise:
                worst_rise = rise
                worst_net = net.name
    temp_ok = worst_rise <= temp_limit
    checks.append(GateCheck(
        name="wire temperature rise", requirement_ids=["REQ-ELC-003"],
        passed=temp_ok,
        measured=f"{worst_rise:.0f} delta_degC ({worst_net})",
        limit=f"{temp_limit:.0f} delta_degC",
        margin=f"{temp_limit - worst_rise:+.0f} delta_degC",
        detail=f"I²R dissipation per net: {'; '.join(f'{r['net']} {r['awg']}AWG {r['rise_c']:.0f}°C ({r['i2r_w']:.1f}W)' for r in per_net_rise if r['rise_c'] > 1.0)}" if per_net_rise else "",
    ))
    if not temp_ok:
        deltas.append(
            f"wire temperature rise {worst_rise:.0f} C on {worst_net} > "
            f"{temp_limit:.0f} C: thicker gauge or more conductor spacing"
        )

    derate_fails = [d for d in harness.derating if not d.ok]
    if derate_fails:
        for df in derate_fails:
            checks.append(GateCheck(
                name=f"connector derating ({df.net_name})",
                requirement_ids=["REQ-ELC-001"],
                passed=False, severity="warning",
                measured=f"{df.peak_a:.1f} A peak",
                limit=f"{df.rating_a * 0.80:.0f} A (80% of {df.rating_a:.0f} A)",
                margin=f"{(1.0 - df.utilisation) * 100:+.0f}%",
            ))
            margins.append(
                f"connector {df.connector} on {df.net_name}: "
                f"{df.utilisation:.0%} of derated capacity"
            )
    else:
        worst = max(harness.derating, key=lambda d: d.utilisation) if harness.derating else None
        if worst:
            checks.append(GateCheck(
                name="connector derating (worst)",
                requirement_ids=["REQ-ELC-001"],
                passed=True, severity="warning",
                measured=f"{worst.peak_a:.1f} A on {worst.connector}",
                limit=f"{worst.rating_a * 0.80:.0f} A derated",
                margin=f"{(1.0 - worst.utilisation) * 100:+.0f}%",
            ))
            margins.append(
                f"worst connector utilisation: {worst.net_name} "
                f"{worst.connector} at {worst.utilisation:.0%}"
            )

    for w in harness.warnings:
        margins.append(f"note: {w}")

    try:
        fc = db.get(design.selection("fc").component_id)
        n_rotors = design.sizing.n_rotors
        pwm_ok = fc.pwm_outputs >= n_rotors
        checks.append(GateCheck(
            name="FC PWM outputs", requirement_ids=["REQ-ELC-001"],
            passed=pwm_ok,
            measured=f"{fc.pwm_outputs} outputs",
            limit=f"{n_rotors} rotors",
            margin=f"{fc.pwm_outputs - n_rotors:+d} spare",
        ))
        if not pwm_ok:
            deltas.append(
                f"FC {fc.mpn} has {fc.pwm_outputs} PWM outputs but "
                f"{n_rotors} rotors need {n_rotors}: upgrade FC"
            )
        margins.append(
            f"FC {fc.mpn}: {fc.pwm_outputs} PWM outputs for {n_rotors} rotors"
        )

        fw_ok = fc.firmware in ("both", "ardupilot")
        checks.append(GateCheck(
            name="FC firmware", requirement_ids=[],
            passed=fw_ok, severity="warning",
            measured=fc.firmware,
            limit="ardupilot or both",
            margin="compatible" if fw_ok else "incompatible",
        ))
        if not fw_ok:
            margins.append(
                f"FC firmware {fc.firmware} — ArduPilot param generation may not apply"
            )

        uart_demand = 1  # GPS always needs one
        uart_roles = ["gnss"]
        try:
            design.selection("radio")
            uart_demand += 1
            uart_roles.append("radio")
        except KeyError:
            pass
        for extra in ("gnss2", "lidar"):
            try:
                sel = design.selection(extra)
                comp = db.get(sel.component_id)
                if not any(p.kind == "can" for p in comp.ports):
                    uart_demand += 1
                    uart_roles.append(extra)
            except KeyError:
                pass
        uart_ok = fc.uarts >= uart_demand
        checks.append(GateCheck(
            name="FC UART count", requirement_ids=["REQ-ELC-001"],
            passed=uart_ok, severity="warning" if uart_ok else "blocker",
            measured=f"{fc.uarts} UARTs",
            limit=f"{uart_demand} needed ({', '.join(uart_roles)})",
            margin=f"{fc.uarts - uart_demand:+d} spare",
        ))
        if not uart_ok:
            deltas.append(
                f"FC {fc.mpn} has {fc.uarts} UARTs but {uart_demand} peripherals "
                f"need UARTs ({', '.join(uart_roles)}): upgrade FC"
            )
        margins.append(
            f"FC UARTs: {fc.uarts} available, {uart_demand} needed "
            f"({', '.join(uart_roles)})"
        )

        can_demand = 0
        can_roles: list[str] = []
        if esc.telemetry and esc.control == "FOC":
            can_demand += 1
            can_roles.append("DroneCAN ESC bus")
        for extra in ("gnss", "gnss2", "lidar"):
            try:
                sel = design.selection(extra)
                comp = db.get(sel.component_id)
                if any(p.kind == "can" for p in comp.ports):
                    can_demand += 1
                    can_roles.append(extra)
            except KeyError:
                pass
        if can_demand > 0:
            can_ok = fc.cans >= can_demand
            checks.append(GateCheck(
                name="FC CAN bus count", requirement_ids=["REQ-ELC-001"],
                passed=can_ok, severity="warning",
                measured=f"{fc.cans} CAN",
                limit=f"{can_demand} needed ({', '.join(can_roles)})",
                margin=f"{fc.cans - can_demand:+d} spare",
            ))
            if not can_ok:
                margins.append(
                    f"FC CAN: {fc.cans} available but {can_demand} needed "
                    f"({', '.join(can_roles)}) — consider UART fallback or FC upgrade"
                )
            else:
                margins.append(
                    f"FC CAN: {fc.cans} available, {can_demand} needed"
                )
    except KeyError:
        pass

    esc_ctrl = esc.control
    motor = db.get(design.selection("motor").component_id)
    kv = motor.kv.q.to("rpm/V").magnitude
    foc_recommended = kv < 200
    if foc_recommended and esc_ctrl not in ("FOC",):
        checks.append(GateCheck(
            name="ESC protocol", requirement_ids=[],
            passed=True, severity="warning",
            measured=esc_ctrl,
            limit="FOC recommended for low-kv motors",
            margin=f"kv={kv:.0f} (FOC threshold: <200)",
            detail=f"Motor kv {kv:.0f} — FOC ESCs provide better "
                   "efficiency and smoother control for low-kv motors",
        ))
        margins.append(
            f"ESC protocol {esc_ctrl} on kv {kv:.0f} motor — FOC recommended"
        )

    prov = battery.r_int.provenance.value
    return _result(
        "G5", "Electrical margins", not deltas, margins, deltas,
        ["powertrain", "battery", "electrical.rules"], prov,
        details={
            "net_count": len(harness.nets),
            "derating_fails": len(derate_fails),
            "fuse_recs": len(harness.fuse_recs),
        },
        requirement_ids=["REQ-ELC-001", "REQ-ELC-002", "REQ-ELC-003",
                         "REQ-ELC-004", "REQ-PWR-008"],
        checks=checks,
    )


# --- G6 ------------------------------------------------------------------

MAG_PRECORRELATION_MARGIN = 1.5  # Appendix A: x1.5 before bench correlation


def g6_harness_magnetics(design: Design, db) -> GateResult:
    """Hard-checks the deterministic part (harness loop ledger x1.5 vs budget,
    twist policy). Motor permanent-dipole contributions are hard-checked only
    at P1+ provenance; at P0 they are class priors that the Phase-3 wooden-rig
    signature test (card F3) exists to measure — the doc's own loop — so they
    are reported as a mandatory open item instead of an unfalsifiable FAIL."""
    from droneforge.core.units import qty as _qty
    from droneforge.kernels import magnetics as kmag

    harness, summary = synthesize_harness(design, db)
    margins = [
        f"loop ledger: {len(harness.nets)} nets, wiring residual moment "
        f"{harness.loop_total_am2 * 1000:.2f} mA*m^2",
    ]
    deltas, gate_checks = [], []
    untwisted_power = [
        n.name for n in harness.nets if n.kind in ("mains", "feed", "aux") and not n.twisted
    ]
    twist_ok = not untwisted_power
    gate_checks.append(GateCheck(
        name="twist policy", requirement_ids=[],
        passed=twist_ok,
        measured="all power nets twisted" if twist_ok else f"untwisted: {', '.join(untwisted_power)}",
        limit="all power nets twisted",
    ))
    if not twist_ok:
        deltas.append(f"untwisted power nets: {', '.join(untwisted_power)}")
    prov = "P0"
    details: dict = {}
    req_ids = []

    if design.mission.constraints.magnetic_clean:
        req_ids = ["REQ-MAG-001", "REQ-MAG-002"]
        budget = design.requirements.value("REQ-MAG-001").to("nT").magnitude
        so = design.mission.payload.standoff
        standoff = so.q if so is not None else _qty(4, "m")

        b_wiring = kmag.dipole_field_axial(
            _qty(harness.loop_total_am2, "A*m^2"), standoff
        ).magnitude
        b_w_m = b_wiring * MAG_PRECORRELATION_MARGIN
        details = {"budget_nt": round(budget, 3),
                   "b_wiring_nt": round(b_wiring, 3),
                   "standoff_m": round(standoff.to("m").magnitude, 2)}
        wiring_ok = b_w_m <= budget
        gate_checks.append(GateCheck(
            name="wiring field at sensor", requirement_ids=["REQ-MAG-001"],
            passed=wiring_ok,
            measured=f"{b_w_m:.3f} nT (x{MAG_PRECORRELATION_MARGIN})",
            limit=f"{budget:.2f} nT", margin=f"{budget - b_w_m:+.3f} nT",
        ))
        margins.append(
            f"wiring loops at sensor: {b_wiring:.3f} nT; "
            f"x{MAG_PRECORRELATION_MARGIN} = {b_w_m:.3f} nT vs budget {budget:.2f} nT"
        )
        if not wiring_ok:
            deltas.append(
                f"harness loops alone {b_w_m:.3f} nT > {budget:.2f} nT: tighter "
                "twist pitch, smaller pair separation, or longer drift line"
            )

        motor = db.get(design.selection("motor").component_id)
        if motor.ext_field_dipole is not None:
            m_prov = motor.ext_field_dipole.provenance
            n = design.sizing.n_rotors
            b_motors = n * kmag.dipole_field_axial(
                motor.ext_field_dipole.q, standoff
            ).magnitude
            prov = m_prov.value
            details["b_motors_nt"] = round(b_motors, 3)
            details["b_projected_total_nt"] = round(b_motors + b_wiring, 3)
            details["motor_dipole_provenance"] = m_prov.value
            details["open_item_f3"] = m_prov.rank < 1
            if m_prov.rank >= 1:
                b_m_m = b_motors * MAG_PRECORRELATION_MARGIN
                margins.append(
                    f"motor set ({m_prov.value} data): {b_motors:.3f} nT; "
                    f"x{MAG_PRECORRELATION_MARGIN} = {b_m_m:.3f} nT vs budget"
                )
                if b_m_m + b_w_m > budget:
                    deltas.append(
                        f"measured motor set + wiring {b_m_m + b_w_m:.3f} nT > "
                        f"{budget:.2f} nT: longer drift line or cleaner motors"
                    )
            else:
                gate_checks.append(GateCheck(
                    name="motor dipole (P0 prior)", requirement_ids=["REQ-MAG-001"],
                    passed=True, severity="open_item",
                    measured=f"{b_motors:.2f} nT projected",
                    limit=f"{budget:.2f} nT budget",
                    detail="card F3 (wooden-rig signature) must run before release",
                ))
                margins.append(
                    f"OPEN ITEM — motor set projected {b_motors:.2f} nT from P0 "
                    f"class priors (worst-case coherent sum, no cancellation "
                    f"credited): unmeasurable pre-build; card F3 (wooden-rig "
                    f"signature) MUST run before survey release; budget "
                    f"{budget:.2f} nT"
                )
    else:
        margins.append("magnetic_clean not requested: ledger informative only")
    return _result(
        "G6", "Harness & magnetics", not deltas, margins, deltas,
        ["magnetics", "electrical.netlist"], prov, details=details,
        requirement_ids=req_ids,
        checks=gate_checks,
    )


# --- G7 ------------------------------------------------------------------

_ITAR_REGIONS = {"US"}
_EAR_RESTRICTED = {"CN", "RU", "IR", "KP", "SY", "CU"}


def _export_region_conflict(restriction: str, region: str) -> bool:
    """True if a component's export restriction likely conflicts with
    the declared operating region.  Conservative: unknown restrictions
    are flagged as conflicting when a region is specified."""
    r_low = restriction.lower()
    reg_up = region.upper()
    if "itar" in r_low and reg_up not in _ITAR_REGIONS:
        return True
    if "ear" in r_low and reg_up in _EAR_RESTRICTED:
        return True
    if "no export" in r_low or "domestic only" in r_low:
        return reg_up not in _ITAR_REGIONS
    return False


def g7_dfm(design: Design, db) -> GateResult:
    from droneforge.templates import get_template
    from droneforge.verify.recompute import rebuild_context

    template = get_template(design.template)
    ctx = rebuild_context(design, db)
    fit = template.size(ctx, design.requirements, db)
    margins = [f"template {template.name} v{template.version} ({template.process})"]
    margins += [f"sized: {n}" for n in fit.notes]
    deltas = [f"{v.rule}: {v.detail}" for v in fit.dfm]
    checks = []

    for v in fit.dfm:
        checks.append(GateCheck(
            name=f"DFM: {v.rule}", passed=False,
            detail=v.detail,
        ))
    for sel in design.selections:
        comp = db.get(sel.component_id)
        subs = db.find_substitutes(sel.component_id)
        sub_hint = f"; substitutes: {', '.join(s.id for s in subs)}" if subs else ""
        if comp.status == "obsolete":
            deltas.append(f"{sel.role} {comp.id} is obsolete in the DB{sub_hint}")
            checks.append(GateCheck(
                name=f"component status: {sel.role}", passed=False,
                measured="obsolete", limit="active or preferred",
                detail=f"substitute available: {', '.join(s.id for s in subs)}" if subs else "",
            ))
        elif comp.status == "risky":
            margins.append(f"note: {sel.role} {comp.id} has status 'risky'{sub_hint}")
            checks.append(GateCheck(
                name=f"component status: {sel.role}", passed=True,
                severity="warning",
                measured="risky", limit="active or preferred",
                detail=f"substitute available: {', '.join(s.id for s in subs)}" if subs else "",
            ))
        if comp.export_restrictions:
            region = design.mission.operating_region
            region_conflict = (
                region
                and _export_region_conflict(comp.export_restrictions, region)
            )
            if region_conflict:
                deltas.append(
                    f"{sel.role} {comp.id}: export restriction "
                    f"'{comp.export_restrictions}' conflicts with operating "
                    f"region '{region}'"
                )
                checks.append(GateCheck(
                    name=f"export region: {sel.role}",
                    requirement_ids=["REQ-REG-003"],
                    passed=False,
                    measured=comp.export_restrictions,
                    limit=f"compatible with {region}",
                ))
            else:
                margins.append(
                    f"export: {sel.role} {comp.id} — {comp.export_restrictions}"
                )
                checks.append(GateCheck(
                    name=f"export restriction: {sel.role}", passed=True,
                    severity="warning",
                    measured=comp.export_restrictions, limit="none",
                ))

    # keepout volume enforcement
    keepout_zones = template.keepouts(fit, ctx)
    if keepout_zones:
        propulsion_prefixes = ("motor-", "prop-", "esc-", "boom-")
        for item in design.mass_ledger:
            if any(item.name.startswith(p) for p in propulsion_prefixes):
                continue
            ix = item.x.q.to("mm").magnitude
            iy = item.y.q.to("mm").magnitude
            for kz in keepout_zones:
                if kz.contains(ix, iy):
                    checks.append(GateCheck(
                        name=f"keepout: {item.name}",
                        passed=False, severity="warning",
                        measured=f"({ix:.0f}, {iy:.0f}) mm",
                        limit=f"outside {kz.label} (r={kz.radius_mm:.0f} mm)",
                        detail=f"{item.name} placed inside {kz.label}: {kz.reason}",
                    ))
                    margins.append(
                        f"keepout warning: {item.name} inside {kz.label}"
                    )
                    break
        n_violations = len([c for c in checks if c.name.startswith("keepout:") and not c.passed])
        if not n_violations:
            margins.append(f"keepout check: {len(keepout_zones)} zones clear")

    req_ids: list[str] = []
    if design.requirements.has("REQ-REG-003"):
        req_ids.append("REQ-REG-003")
    return _result(
        "G7", "DFM & printability", not deltas, margins, deltas,
        ["templates." + design.template], "P0",
        requirement_ids=req_ids,
        checks=checks,
    )


# --- G8 ------------------------------------------------------------------


def g8_sitl(design: Design, db) -> GateResult:
    from droneforge.verify import sitl

    scenario_results = sitl.run_sitl_scenarios(design, db)

    # severity map: nominal is a blocker; wind/failsafe are stretch goals
    _SEVERITY: dict[str, str] = {
        "nominal": "blocker",
        "wind": "warning",
        "battery_failsafe": "warning",
        "gps_failsafe": "warning",
    }

    checks: list[GateCheck] = []
    all_margins: list[str] = []
    all_deltas: list[str] = []

    for name, (status, margins, deltas) in scenario_results.items():
        severity = _SEVERITY.get(name, "warning")
        passed = status in ("PASS", "SKIP")
        checks.append(GateCheck(
            name=f"SITL scenario: {name}",
            requirement_ids=["REQ-SIM-001"],
            passed=passed,
            severity=severity,
            measured=status,
            limit="PASS or SKIP",
            margin="; ".join(margins) if margins else "",
            detail="; ".join(deltas) if deltas else "",
        ))
        all_margins.extend(margins)
        all_deltas.extend(deltas)

    # overall G8 passes only if nominal passes (or skips)
    nominal_status = scenario_results.get("nominal", ("FAIL", [], []))[0]
    if nominal_status == "SKIP":
        overall = "SKIP"
    elif nominal_status == "PASS":
        overall = "PASS"
    else:
        overall = "FAIL"

    return GateResult(
        id="G8", name="SITL virtual flight", status=overall,
        requirement_ids=["REQ-SIM-001"],
        checks=checks,
        margins=all_margins, deltas=all_deltas if overall == "FAIL" else [],
        kernels=["verify.sitl (ArduPilot)"],
        provenance_floor="P0",
    )


# --- G9 ------------------------------------------------------------------


def _serviceability_scores(graph, parts):
    """Score battery swap, prop replacement, and connector diversity from
    the assembly graph.  Lower step counts = better field serviceability."""

    batt_keywords = ("battery", "batt", "pack", "lipo")
    prop_keywords = ("prop", "propeller")
    connector_keywords = ("connector", "plug", "xt60", "xt90", "xt30",
                          "jst", "amass", "bullet")

    def _matches(text, keywords):
        low = text.lower()
        return any(k in low for k in keywords)

    batt_steps = sum(
        1 for s in graph
        if any(_matches(p, batt_keywords) for p in s.parts)
        or _matches(s.title, batt_keywords)
    )
    batt_tools = set()
    batt_fasteners = set()
    for s in graph:
        if any(_matches(p, batt_keywords) for p in s.parts) or _matches(s.title, batt_keywords):
            for t in s.tools:
                batt_tools.add(t)
            for f in s.fasteners:
                batt_fasteners.add(f.split(" x")[0].strip())

    prop_steps = sum(
        1 for s in graph
        if any(_matches(p, prop_keywords) for p in s.parts)
        or _matches(s.title, prop_keywords)
    )
    prop_tools = set()
    for s in graph:
        if any(_matches(p, prop_keywords) for p in s.parts) or _matches(s.title, prop_keywords):
            for t in s.tools:
                prop_tools.add(t)

    all_connectors: set[str] = set()
    for s in graph:
        for f in s.fasteners:
            if _matches(f, connector_keywords):
                all_connectors.add(f.split(" x")[0].strip())
    for p in parts:
        if _matches(p.name, connector_keywords):
            all_connectors.add(p.name)

    return {
        "battery_swap_steps": batt_steps,
        "battery_swap_tools": len(batt_tools),
        "battery_swap_fasteners": len(batt_fasteners),
        "prop_replace_steps": prop_steps,
        "prop_replace_tools": len(prop_tools),
        "connector_types": len(all_connectors),
    }


def g9_maintainability(design: Design, db) -> GateResult:
    from droneforge.templates import get_template
    from droneforge.verify.recompute import rebuild_context

    template = get_template(design.template)
    ctx = rebuild_context(design, db)
    fit = template.size(ctx, design.requirements, db)

    graph = template.assembly_graph(fit, ctx)
    parts = template.frame_parts(fit, ctx)

    fasteners: set[str] = set()
    tools: set[str] = set()
    for step in graph:
        for f in step.fasteners:
            fasteners.add(f.split(" x")[0].strip())
        for t in step.tools:
            tools.add(t)
    processes = sorted({p.process for p in parts})

    checks, margins, deltas = [], [], []

    n_steps = len(graph)
    step_limit = 15
    steps_ok = n_steps <= step_limit
    checks.append(GateCheck(
        name="assembly step count", passed=steps_ok, severity="warning",
        requirement_ids=["REQ-MNT-001"],
        measured=str(n_steps), limit=str(step_limit),
        margin=f"{step_limit - n_steps:+d} steps",
    ))
    if not steps_ok:
        deltas.append(f"assembly requires {n_steps} steps (target {step_limit})")

    n_tools = len(tools)
    tool_limit = 8
    tools_ok = n_tools <= tool_limit
    checks.append(GateCheck(
        name="unique tool count", passed=tools_ok, severity="warning",
        measured=str(n_tools), limit=str(tool_limit),
        margin=f"{tool_limit - n_tools:+d}",
    ))

    n_fasts = len(fasteners)
    fast_limit = 8
    fast_ok = n_fasts <= fast_limit
    checks.append(GateCheck(
        name="unique fastener types", passed=fast_ok, severity="warning",
        measured=str(n_fasts), limit=str(fast_limit),
        margin=f"{fast_limit - n_fasts:+d}",
    ))

    n_proc = len(processes)
    proc_limit = 4
    proc_ok = n_proc <= proc_limit
    checks.append(GateCheck(
        name="manufacturing process diversity", passed=proc_ok,
        severity="warning",
        measured=f"{n_proc} ({', '.join(processes)})", limit=str(proc_limit),
        margin=f"{proc_limit - n_proc:+d}",
    ))

    n_unique_parts = len({p.name for p in parts})
    unique_limit = 10
    unique_ok = n_unique_parts <= unique_limit
    checks.append(GateCheck(
        name="unique frame parts", passed=unique_ok, severity="warning",
        measured=str(n_unique_parts), limit=str(unique_limit),
        margin=f"{unique_limit - n_unique_parts:+d}",
    ))

    svc = _serviceability_scores(graph, parts)

    batt_step_limit = 2
    batt_ok = svc["battery_swap_steps"] <= batt_step_limit
    checks.append(GateCheck(
        name="battery swap", passed=batt_ok, severity="warning",
        requirement_ids=["REQ-MNT-002"],
        measured=f"{svc['battery_swap_steps']} step(s), "
                 f"{svc['battery_swap_tools']} tool(s), "
                 f"{svc['battery_swap_fasteners']} fastener type(s)",
        limit=f"{batt_step_limit} steps (field turnaround)",
        margin=f"{batt_step_limit - svc['battery_swap_steps']:+d} steps",
    ))

    prop_step_limit = 2
    prop_ok = svc["prop_replace_steps"] <= prop_step_limit
    checks.append(GateCheck(
        name="prop replacement", passed=prop_ok, severity="warning",
        measured=f"{svc['prop_replace_steps']} step(s), "
                 f"{svc['prop_replace_tools']} tool(s)",
        limit=f"{prop_step_limit} steps",
        margin=f"{prop_step_limit - svc['prop_replace_steps']:+d} steps",
    ))

    conn_limit = 6
    conn_ok = svc["connector_types"] <= conn_limit
    checks.append(GateCheck(
        name="connector diversity", passed=conn_ok, severity="warning",
        measured=f"{svc['connector_types']} type(s)",
        limit=str(conn_limit),
        margin=f"{conn_limit - svc['connector_types']:+d}",
    ))

    margins = [
        f"{n_steps} assembly steps, {n_fasts} fastener types, {n_tools} tools",
        f"{n_unique_parts} unique frame parts across {n_proc} process(es): {', '.join(processes)}",
        f"serviceability: battery swap {svc['battery_swap_steps']} step(s) "
        f"({svc['battery_swap_tools']} tools), "
        f"prop replace {svc['prop_replace_steps']} step(s) "
        f"({svc['prop_replace_tools']} tools)",
    ]
    return _result(
        "G9", "Maintainability", True, margins, [],
        [f"templates.{design.template}"], "P0",
        requirement_ids=["REQ-MNT-001", "REQ-MNT-002"],
        checks=checks,
    )


# --- G10 ------------------------------------------------------------------


def g10_environmental(design: Design, db) -> GateResult:
    reqs = design.requirements
    t_lo = reqs.value("REQ-ENV-003").to("degC").magnitude
    t_hi = reqs.get("REQ-ENV-003").value_hi
    t_hi_c = t_hi.q.to("degC").magnitude if t_hi else 40.0

    alt_m = design.mission.environment.altitude_max.q.to("m").magnitude
    wind = design.mission.environment.wind.q.to("m/s").magnitude
    gusts = (
        design.mission.environment.gusts.q.to("m/s").magnitude
        if design.mission.environment.gusts else wind * 1.5
    )

    checks, margins, deltas = [], [], []

    LIPO_MIN_C = -20.0
    LIPO_WARN_C = 0.0
    LIPO_MAX_C = 60.0
    batt_lo_ok = t_lo >= LIPO_MIN_C
    checks.append(GateCheck(
        name="battery temperature floor", requirement_ids=["REQ-ENV-003"],
        passed=batt_lo_ok,
        measured=f"{t_lo:.0f} C", limit=f"{LIPO_MIN_C:.0f} C (LiPo absolute)",
        margin=f"{t_lo - LIPO_MIN_C:+.0f} C",
    ))
    if not batt_lo_ok:
        deltas.append(
            f"mission temp floor {t_lo:.0f} C below LiPo absolute minimum "
            f"({LIPO_MIN_C:.0f} C): preheat, insulation, or chemistry change"
        )
    if batt_lo_ok and t_lo < LIPO_WARN_C:
        checks.append(GateCheck(
            name="battery cold derating", requirement_ids=["REQ-ENV-003"],
            passed=True, severity="warning",
            measured=f"{t_lo:.0f} C",
            limit=f"{LIPO_WARN_C:.0f} C (capacity derating begins)",
            margin=f"{t_lo - LIPO_WARN_C:+.0f} C",
            detail="expect ~15% capacity loss and 2x IR below 0 C",
        ))

    batt_hi_ok = t_hi_c <= LIPO_MAX_C
    checks.append(GateCheck(
        name="battery temperature ceiling", requirement_ids=["REQ-ENV-003"],
        passed=batt_hi_ok,
        measured=f"{t_hi_c:.0f} C ambient", limit=f"{LIPO_MAX_C:.0f} C (LiPo safe)",
        margin=f"{LIPO_MAX_C - t_hi_c:+.0f} C",
    ))
    if not batt_hi_ok:
        deltas.append(
            f"ambient {t_hi_c:.0f} C exceeds LiPo safe max ({LIPO_MAX_C:.0f} C)"
        )

    alt_limit = 5000.0
    alt_ok = alt_m <= alt_limit
    checks.append(GateCheck(
        name="altitude ceiling", requirement_ids=["REQ-ENV-004"],
        passed=alt_ok,
        measured=f"{alt_m:.0f} m", limit=f"{alt_limit:.0f} m",
        margin=f"{alt_limit - alt_m:+.0f} m",
    ))
    if not alt_ok:
        deltas.append(
            f"altitude {alt_m:.0f} m exceeds {alt_limit:.0f} m: density "
            "demands may exceed available components"
        )

    gust_ratio = gusts / wind if wind > 0 else 1.5
    gust_limit = 2.0
    gust_ok = gust_ratio <= gust_limit
    gust_req_ids = ["REQ-ENV-001"]
    if reqs.has("REQ-ENV-002"):
        gust_req_ids.append("REQ-ENV-002")
    checks.append(GateCheck(
        name="gust factor", requirement_ids=gust_req_ids,
        passed=gust_ok, severity="warning",
        measured=f"{gust_ratio:.2f} ({gusts:.0f}/{wind:.0f} m/s)",
        limit=f"{gust_limit:.1f}",
        margin=f"{gust_limit - gust_ratio:+.2f}",
    ))

    margins = [
        f"temperature {t_lo:.0f}..{t_hi_c:.0f} C vs LiPo safe {LIPO_MIN_C:.0f}..{LIPO_MAX_C:.0f} C",
        f"altitude {alt_m:.0f} m (limit {alt_limit:.0f} m)",
        f"wind {wind:.0f} m/s, gusts {gusts:.0f} m/s (ratio {gust_ratio:.2f})",
    ]
    ok = not deltas
    all_env_reqs = ["REQ-ENV-001", "REQ-ENV-003", "REQ-ENV-004"]
    if reqs.has("REQ-ENV-002"):
        all_env_reqs.append("REQ-ENV-002")
    return _result(
        "G10", "Environmental", ok, margins, deltas,
        ["atmosphere"], "P0",
        requirement_ids=all_env_reqs,
        checks=checks,
    )


# --- G11 ------------------------------------------------------------------

TRANSPORT_LIMITS = {
    "none": (None, None),
    "single_case_23kg": (23.0, 900.0),
    "two_cases_23kg": (46.0, 900.0),
}


def g11_operations(design: Design) -> GateResult:
    transport = design.mission.transport
    mtow_kg = design.sizing.mtow.q.to("kg").magnitude
    wheelbase_mm = design.template_params.get("wheelbase_mm", 0)
    hub_radius_mm = design.template_params.get("hub_radius_mm", 0)
    foldable = design.template_params.get("foldable", False)
    packed_mm = (hub_radius_mm * 2 + 100) if foldable and hub_radius_mm else wheelbase_mm

    checks, margins, deltas = [], [], []

    mass_limit, dim_limit = TRANSPORT_LIMITS.get(transport, (None, None))
    if mass_limit is not None:
        mass_ok = mtow_kg <= mass_limit
        checks.append(GateCheck(
            name="transport mass", requirement_ids=["REQ-TRN-001"],
            passed=mass_ok,
            measured=f"{mtow_kg:.2f} kg", limit=f"{mass_limit:.0f} kg",
            margin=f"{mass_limit - mtow_kg:+.1f} kg",
        ))
        if not mass_ok:
            deltas.append(
                f"MTOW {mtow_kg:.2f} kg exceeds {transport} limit "
                f"({mass_limit:.0f} kg): lighten or split packing"
            )
        margins.append(
            f"transport {transport}: {mtow_kg:.2f} kg vs {mass_limit:.0f} kg limit"
        )

    if dim_limit is not None and packed_mm:
        dim_ok = packed_mm <= dim_limit
        label = "folded" if foldable else "wheelbase"
        checks.append(GateCheck(
            name="transport dimensions", requirement_ids=["REQ-TRN-001"],
            passed=dim_ok, severity="warning",
            measured=f"{packed_mm:.0f} mm ({label})",
            limit=f"{dim_limit:.0f} mm",
            margin=f"{dim_limit - packed_mm:+.0f} mm",
            detail="" if dim_ok else (
                "folding booms or prop removal may resolve this" if not foldable
                else "check folded envelope with props removed"
            ),
        ))
        margins.append(
            f"{label} {packed_mm:.0f} mm vs case {dim_limit:.0f} mm"
        )

    if transport == "none":
        checks.append(GateCheck(
            name="no transport constraint", passed=True, severity="warning",
            measured="none specified", limit="—",
            detail="consider specifying transport constraints for field deployment",
        ))
        margins.append("no transport constraint specified")

    ok = not deltas
    return _result(
        "G11", "Operations & transport", ok, margins, deltas,
        ["mission"], "P0",
        requirement_ids=["REQ-TRN-001"] if mass_limit else [],
        checks=checks,
    )


# --- G12 ------------------------------------------------------------------


def g12_compliance(design: Design) -> GateResult:
    checks, margins, deltas = [], [], []

    n_reqs = len(design.requirements.requirements)
    checks.append(GateCheck(
        name="requirements defined", passed=n_reqs > 0,
        measured=str(n_reqs), limit="> 0",
        detail="requirements are the traceability foundation",
    ))
    margins.append(f"{n_reqs} requirements compiled")

    has_mass_ledger = len(design.mass_ledger) > 0
    checks.append(GateCheck(
        name="mass ledger populated", passed=has_mass_ledger,
        measured=f"{len(design.mass_ledger)} items",
        limit="> 0",
    ))

    has_selections = len(design.selections) >= 4
    checks.append(GateCheck(
        name="component selections", passed=has_selections,
        measured=f"{len(design.selections)} selections",
        limit=">= 4 (motor, esc, prop, battery)",
    ))

    hash_ok = len(design.design_hash()) > 0
    checks.append(GateCheck(
        name="design hash", passed=hash_ok,
        measured=design.design_hash()[:23] + "…", limit="non-empty",
    ))

    has_ops = design.sizing.hover is not None
    checks.append(GateCheck(
        name="operating points computed", passed=has_ops,
        measured="hover + hot-high + max-cont" if has_ops else "missing",
        limit="all key points",
    ))

    has_electrical = design.electrical is not None
    checks.append(GateCheck(
        name="electrical summary", passed=has_electrical, severity="warning",
        measured="present" if has_electrical else "missing",
        limit="harness synthesized",
    ))

    # requirement source traceability
    sourced = [r for r in design.requirements.requirements if r.source]
    unsourced = [r for r in design.requirements.requirements if not r.source]
    source_pct = len(sourced) / n_reqs * 100 if n_reqs else 0
    checks.append(GateCheck(
        name="requirement source traceability", passed=len(unsourced) == 0,
        severity="warning",
        measured=f"{len(sourced)}/{n_reqs} ({source_pct:.0f}%)",
        limit="100% sourced",
        margin=f"{source_pct:.0f}% sourced" if sourced else "",
        detail=f"unsourced: {', '.join(r.id for r in unsourced[:5])}"
        if unsourced else "",
    ))

    # requirement category breadth
    categories = {r.category for r in design.requirements.requirements}
    MIN_CATEGORIES = 3
    checks.append(GateCheck(
        name="requirement category breadth", passed=len(categories) >= MIN_CATEGORIES,
        severity="warning",
        measured=f"{len(categories)} categories",
        limit=f">= {MIN_CATEGORIES}",
        margin=f"{', '.join(sorted(c.value for c in categories))}",
    ))

    # derived requirements have traceable parents
    derived = [r for r in design.requirements.requirements
               if r.source == "derived" or r.derived_from]
    derived_ok = all(r.derived_from for r in derived) if derived else True
    checks.append(GateCheck(
        name="derived requirement traceability",
        passed=derived_ok, severity="warning",
        measured=f"{len(derived)} derived requirements",
        limit="all derived reqs have parent references",
        detail="" if derived_ok else "some derived requirements lack derived_from",
    ))

    # generator version present
    gen_ok = bool(design.generator)
    checks.append(GateCheck(
        name="generator version", passed=gen_ok,
        measured=design.generator or "missing", limit="non-empty",
    ))

    margins = [
        f"design hash {design.design_hash()[:23]}…",
        f"{n_reqs} requirements, {len(design.selections)} selections, "
        f"{len(design.mass_ledger)} mass items",
        f"generator {design.generator}",
        f"source traceability {source_pct:.0f}%, "
        f"{len(categories)} requirement categories",
    ]
    ok = all(c.passed for c in checks if c.severity == "blocker")
    return _result(
        "G12", "Compliance evidence", ok, margins, deltas,
        ["compiler"], "P0",
        checks=checks,
    )


# --- waiver application ---------------------------------------------------


def _apply_waivers(result: GateResult, waivers) -> GateResult:
    """If all failing checks in a gate are covered by active waivers,
    flip the gate to PASS with severity='waived'."""
    if result.status != "FAIL" or not waivers:
        return result
    active = [w for w in waivers if w.is_active and w.gate_id == result.id]
    if not active:
        return result

    waived_checks = {w.check_name for w in active if w.check_name}
    gate_level = any(not w.check_name for w in active)

    failing = [c for c in result.checks if not c.passed]
    all_covered = gate_level or all(c.name in waived_checks for c in failing)

    if not all_covered:
        return result

    new_checks = []
    for c in result.checks:
        if not c.passed and (gate_level or c.name in waived_checks):
            c = c.model_copy(update={"severity": "open_item"})
        new_checks.append(c)
    return result.model_copy(update={
        "status": "PASS", "severity": "waived", "checks": new_checks,
    })


def run_gates(design: Design, db, on_result=None, waivers=None) -> GateReport:
    """Run G1-G12 in order; `on_result(GateResult)` streams each as it lands.
    If `waivers` is a WaiverLog, active waivers flip covered FAILs to waived PASS."""
    runners = (
        lambda: g1_mass_cg(design),
        lambda: g2_power_endurance(design, db),
        lambda: g3_thermal(design, db),
        lambda: g4_frequency(design, db),
        lambda: g5_electrical(design, db),
        lambda: g6_harness_magnetics(design, db),
        lambda: g7_dfm(design, db),
        lambda: g8_sitl(design, db),
        lambda: g9_maintainability(design, db),
        lambda: g10_environmental(design, db),
        lambda: g11_operations(design),
        lambda: g12_compliance(design),
    )
    waiver_list = waivers.waivers if waivers else []
    results = []
    for run in runners:
        r = _apply_waivers(run(), waiver_list)
        results.append(r)
        if on_result is not None:
            on_result(r)
    return GateReport(
        design_hash=design.design_hash(), generator=design.generator,
        db_snapshot=db.snapshot_hash(), results=results,
    )
