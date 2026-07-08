"""L3 search & sizing (§4.4): filter -> enumerate -> chain-solve -> Pareto.

The design space after hard filtering is thousands of combos at most;
each is solved through the L1 chain in fractions of a millisecond, so we
enumerate honestly instead of black-box optimizing. Continuous variables
(boom length, tube choice, arm section) are tuned per candidate by the
template's physics hooks during `size()`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from droneforge.core.components import Battery
from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementSet
from droneforge.core.units import qty
from droneforge.geometry.api import SizingContext, TemplateFit
from droneforge.kernels import atmosphere
from droneforge.kernels import battery as kbatt
from droneforge.kernels import endurance as kend
from droneforge.kernels import powertrain as kpow
from droneforge.kernels import rotor as krot
from droneforge.search import kits
from droneforge.templates import REGISTRY, get_template

G0 = 9.80665


@dataclass
class PackOption:
    battery: Battery
    series: int  # packs wired in series (H6: 2x6S -> 12S)

    @property
    def s_total(self) -> int:
        return self.battery.s * self.series

    @property
    def mass_kg(self) -> float:
        return self.battery.mass.q.to("kg").magnitude * self.series

    @property
    def capacity_ah(self) -> float:
        return self.battery.capacity.q.to("Ah").magnitude

    @property
    def r_pack_ohm(self) -> float:
        return self.battery.r_int.q.to("ohm").magnitude * self.series

    @property
    def cost_usd(self) -> float:
        return (self.battery.cost_usd or 0.0) * self.series

    @property
    def label(self) -> str:
        return (
            f"{self.series}x {self.battery.mpn}" if self.series > 1 else self.battery.mpn
        )


@dataclass
class Candidate:
    template: str
    n_rotors: int
    motor_id: str
    esc_id: str
    prop_id: str
    battery_id: str
    battery_series: int
    feasible: bool
    fail_reasons: list[str] = field(default_factory=list)
    # metrics (populated when sizing completes, even if infeasible on margins)
    mtow_kg: float = 0.0
    endurance_min: float = 0.0
    cost_usd: float = 0.0
    hover_throttle: float = 0.0  # thrust fraction (project convention)
    thrust_ratio: float = 0.0
    motor_out_frac: float = 0.0
    hover_power_w: float = 0.0
    hover_eff_gfw: float = 0.0
    tip_speed_ms: float = 0.0
    disc_loading_nm2: float = 0.0
    c_rate_margin: float = 0.0
    boom_f1_hz: float = 0.0
    availability_score: float = 0.0
    pareto: bool = False

    def key(self) -> str:
        return (
            f"{self.template}/{self.n_rotors}r/{self.motor_id}/{self.prop_id}/"
            f"{self.battery_series}x{self.battery_id}"
        )


@dataclass
class SizedDetail:
    """Everything the design builder needs for the winning candidate."""

    candidate: Candidate
    fit: TemplateFit
    ctx: SizingContext
    kit: list[tuple[str, str]]
    aux_power_w: float
    hover_design: kpow.ChainPoint
    hover_sl: kpow.ChainPoint
    max_cont: kpow.ChainPoint
    motor_out: kpow.ChainPoint | None
    rho_design: float
    rho_sl: float
    usable_wh: float
    mission_wh: float
    harness_mass_kg: float


@dataclass
class SearchResult:
    candidates: list[Candidate]
    pareto: list[Candidate]
    detail: SizedDetail | None  # sized detail for the picked candidate


def _pack_options(db, s_lo: int, s_hi: int) -> list[PackOption]:
    out = []
    for b in db.all("battery"):
        for series in (1, 2):
            s = b.s * series
            if s_lo <= s <= s_hi:
                out.append(PackOption(b, series))
    return out


def _reserve_time_min(reqs: RequirementSet) -> float:
    return reqs.value("REQ-PWR-004").to("min").magnitude


_STATUS_SCORE = {"preferred": 3, "active": 2, "risky": 0}


def _component_availability(comp) -> float:
    score = _STATUS_SCORE.get(comp.status, 0)
    lt = comp.lead_time_days
    if lt is not None:
        if lt <= 7:
            score += 2
        elif lt <= 21:
            score += 1
    if comp.export_restrictions:
        score -= 1
    return score


SELECTION_POLICIES = {
    "max_endurance": lambda c: (c.endurance_min, -c.cost_usd, -c.mtow_kg),
    "lowest_mass": lambda c: (-c.mtow_kg, c.endurance_min, -c.cost_usd),
    "lowest_cost": lambda c: (-c.cost_usd, c.endurance_min, -c.mtow_kg),
    "highest_margin": lambda c: (c.thrust_ratio, -c.hover_throttle, c.endurance_min),
    "highest_efficiency": lambda c: (c.hover_eff_gfw, c.endurance_min, -c.cost_usd),
    "magnetic_clean": lambda c: (-c.hover_power_w, -c.disc_loading_nm2, c.endurance_min),
    "availability_first": lambda c: (c.availability_score, c.endurance_min, -c.cost_usd),
}


def run_search(
    db,
    mission: MissionSpec,
    reqs: RequirementSet,
    pick: str | None = None,
    policy: str = "max_endurance",
    exclude_ids: set[str] | None = None,
) -> SearchResult:
    rho_design = float(reqs.value("REQ-ENV-004").magnitude)
    rho_sl = atmosphere.RHO_SL
    throttle_max = float(reqs.value("REQ-PWR-001"))
    ratio_min = float(reqs.value("REQ-PWR-002"))
    dod = float(reqs.value("REQ-PWR-005"))
    survey_factor = float(reqs.value("REQ-PWR-006"))
    motor_out_max = float(reqs.value("REQ-PWR-007"))
    c_rate_margin_min = float(reqs.value("REQ-PWR-008"))
    tip_max = reqs.value("REQ-PWR-009").to("m/s").magnitude
    esc_factor = float(reqs.value("REQ-ELC-001"))
    endurance_req = mission.endurance.q.to("min").magnitude
    reserve_min = _reserve_time_min(reqs)
    mtow_cap = reqs.value("REQ-MAS-001").to("kg").magnitude

    payload_kg = mission.payload.mass.q.to("kg").magnitude
    payload_w = mission.payload.power.q.to("W").magnitude
    towed = mission.payload.carriage == "towed"

    templates = (
        [get_template(mission.preferences.template)]
        if mission.preferences.template
        else list(REGISTRY.values())
    )

    def _usable(comps):
        out = comps if mission.preferences.allow_risky else [c for c in comps if c.status == "active"]
        if exclude_ids:
            out = [c for c in out if c.id not in exclude_ids]
        return out

    motors = _usable(db.all("motor"))
    escs = _usable(db.all("esc"))
    props = _usable(db.all("prop"))
    s_classes = set(mission.preferences.voltage_classes_s)

    candidates: list[Candidate] = []
    details: dict[str, SizedDetail] = {}

    for template in templates:
        for n in template.n_rotors_allowed:
            if n not in mission.preferences.n_rotors:
                continue
            kit = kits.kit_for(template.name, towed)
            kit_mass = kits.kit_mass_kg(kit, db)
            aux_w = (
                mission.avionics_power.q.to("W").magnitude
                if mission.avionics_power is not None
                else kits.kit_power_w(kit, db)
            ) + payload_w
            kit_cost = kits.kit_cost_usd(kit, db)

            for motor in motors:
                d_lo = motor.prop_min.q.to("in").magnitude
                d_hi = motor.prop_max.q.to("in").magnitude
                for prop in props:
                    d_in = prop.diameter.q.to("in").magnitude
                    if not d_lo <= d_in <= d_hi:
                        continue
                    if not template.prop_min_in <= d_in <= template.prop_max_in:
                        continue
                    for pack in _pack_options(db, motor.s_min, motor.s_max):
                        if pack.s_total not in s_classes:
                            continue
                        if not mission.preferences.allow_risky and (
                            pack.battery.status != "active"
                        ):
                            continue
                        if exclude_ids and pack.battery.id in exclude_ids:
                            continue
                        esc_ok = [
                            e for e in escs
                            if e.s_min <= pack.s_total <= e.s_max
                            and e.cont_current.q.to("A").magnitude
                            >= motor.max_current.q.to("A").magnitude
                        ]
                        if not esc_ok:
                            continue
                        esc = min(esc_ok, key=lambda e: (e.cost_usd or 1e9))
                        cand = _size_candidate(
                            db, template, n, motor, esc, prop, pack, kit,
                            kit_mass, kit_cost, aux_w, payload_kg, towed, reqs,
                            rho_design, rho_sl, throttle_max, ratio_min, dod,
                            survey_factor, motor_out_max, c_rate_margin_min,
                            tip_max, esc_factor, endurance_req, reserve_min,
                            mtow_cap, details,
                        )
                        candidates.append(cand)

    feasible = [c for c in candidates if c.feasible]
    pareto = _pareto(feasible)
    for c in pareto:
        c.pareto = True

    chosen: Candidate | None = None
    if pick is not None:
        matches = [c for c in candidates if c.key() == pick]
        if not matches:
            raise KeyError(f"--pick '{pick}' does not match any candidate key")
        chosen = matches[0]
    elif pareto:
        key_fn = SELECTION_POLICIES.get(policy)
        if key_fn is None:
            raise ValueError(
                f"unknown policy '{policy}'; available: "
                + ", ".join(SELECTION_POLICIES)
            )
        chosen = max(pareto, key=key_fn)

    detail = details.get(chosen.key()) if chosen else None
    return SearchResult(candidates=candidates, pareto=pareto, detail=detail)


def _size_candidate(
    db, template, n, motor, esc, prop, pack, kit, kit_mass, kit_cost, aux_w,
    payload_kg, towed, reqs, rho_design, rho_sl, throttle_max, ratio_min, dod,
    survey_factor, motor_out_max, c_rate_margin_min, tip_max, esc_factor,
    endurance_req, reserve_min, mtow_cap, details,
) -> Candidate:
    cand = Candidate(
        template=template.name, n_rotors=n, motor_id=motor.id, esc_id=esc.id,
        prop_id=prop.id, battery_id=pack.battery.id, battery_series=pack.series,
        feasible=False,
    )
    reasons = cand.fail_reasons

    prop_d_m = prop.diameter.q.to("m").magnitude
    unit_masses = (
        motor.mass.q.to("kg").magnitude
        + esc.mass.q.to("kg").magnitude
        + prop.mass.q.to("kg").magnitude
    )

    # --- MTOW fixed point with the frame prior --------------------------------
    mtow = payload_kg + pack.mass_kg + n * unit_masses + kit_mass + 1.0
    for _ in range(40):
        frame = template.frame_mass_prior_kg(mtow, n, prop_d_m)
        harness = max(0.033 * mtow, 0.04)
        new = payload_kg + pack.mass_kg + n * unit_masses + kit_mass + frame + harness
        if abs(new - mtow) < 1e-6:
            mtow = new
            break
        mtow = new

    if not (template.mtow_min_kg <= mtow <= template.mtow_max_kg):
        reasons.append(
            f"MTOW {mtow:.2f} kg outside template range "
            f"[{template.mtow_min_kg}, {template.mtow_max_kg}]"
        )
        cand.mtow_kg = mtow
        return cand

    ocv_mid = kbatt.pack_ocv(0.5, pack.s_total, pack.battery.ocv_soc_v_per_cell or None)

    def chain_at(thrust_n: float, rho: float, n_rotors_active: int, ocv):
        return kpow.solve_chain(
            thrust_per_rotor=qty(thrust_n, "N"), rho=qty(rho, "kg/m^3"),
            prop_diameter=prop.diameter.q, c_t=prop.c_t, c_p=prop.c_p,
            kv=motor.kv.q, r_phase=motor.r_phase.q, i0=motor.i0.q,
            esc_efficiency=esc.efficiency, ocv_pack=ocv,
            r_pack=qty(pack.r_pack_ohm, "ohm"), n_rotors=n_rotors_active,
            aux_power=qty(aux_w, "W"), capacity=qty(pack.capacity_ah, "A*hr"),
        )

    def t_max_n(rho: float) -> float:
        return kpow.max_thrust_at_voltage(
            rho=qty(rho, "kg/m^3"), prop_diameter=prop.diameter.q,
            c_t=prop.c_t, c_p=prop.c_p, kv=motor.kv.q, r_phase=motor.r_phase.q,
            i0=motor.i0.q, bus_voltage=qty(pack.s_total * 3.7, "V"),
            max_current=motor.max_current.q, max_power=motor.max_power.q,
        ).magnitude

    # cheap pre-check: a string that cannot lift its share never reaches the
    # (comparatively expensive) template sizing
    tmax_pre = t_max_n(rho_design)
    if mtow * G0 / n >= tmax_pre:
        reasons.append(
            f"hover thrust {mtow * G0 / n:.1f} N/rotor exceeds max thrust "
            f"{tmax_pre:.1f} N (pre-size)"
        )
        cand.mtow_kg = mtow
        return cand

    # --- solve, then refine frame mass once via the template ------------------
    try:
        for _refine in range(2):
            t_hover = mtow * G0 / n
            hover_design = chain_at(t_hover, rho_design, n, ocv_mid)
            tmax = t_max_n(rho_design)
            ctx = SizingContext(
                mtow_kg=mtow, n_rotors=n, motor=motor, esc=esc, prop=prop,
                battery=pack.battery, battery_series=pack.series,
                hover_1p_hz=hover_design.rotor_speed.magnitude / 60.0,
                t_max_per_rotor_n=tmax, towed_payload=towed,
                payload_mass_kg=payload_kg,
            )
            fit = template.size(ctx, reqs, db)
            harness = max(0.033 * mtow, 0.04)
            mtow = (
                payload_kg + pack.mass_kg + n * unit_masses + kit_mass
                + fit.frame_mass_kg + harness
            )
        # final pass: fit/ctx must correspond to the converged MTOW
        t_hover = mtow * G0 / n
        hover_design = chain_at(t_hover, rho_design, n, ocv_mid)
        tmax = t_max_n(rho_design)
        ctx = SizingContext(
            mtow_kg=mtow, n_rotors=n, motor=motor, esc=esc, prop=prop,
            battery=pack.battery, battery_series=pack.series,
            hover_1p_hz=hover_design.rotor_speed.magnitude / 60.0,
            t_max_per_rotor_n=tmax, towed_payload=towed,
            payload_mass_kg=payload_kg,
        )
        fit = template.size(ctx, reqs, db)
        hover_sl = chain_at(t_hover, rho_sl, n, ocv_mid)
    except ValueError as e:
        reasons.append(f"chain infeasible: {e}")
        cand.mtow_kg = mtow
        return cand

    # Max-continuous is a wiring/thermal sizing point (2x hover, controller-
    # limited); step down deterministically if the pack/motor cannot reach it.
    max_cont = None
    t_mc = min(2.0 * t_hover, tmax * 0.95)
    for _ in range(6):
        try:
            max_cont = chain_at(t_mc, rho_design, n, ocv_mid)
            break
        except ValueError:
            t_mc *= 0.85
    if max_cont is None:
        reasons.append("max-continuous point unsolvable even at reduced thrust")
        cand.mtow_kg = mtow
        return cand

    # Motor-out is a hard flight demand: n-1 rotors must carry MTOW.
    motor_out = None
    if n >= 6:
        try:
            motor_out = chain_at(mtow * G0 / (n - 1), rho_design, n - 1, ocv_mid)
        except ValueError as e:
            reasons.append(f"motor-out point electrically infeasible: {e}")
    throttle = t_hover / tmax
    ratio = tmax / t_hover
    mo_frac = (mtow * G0 / (n - 1)) / tmax if n >= 6 else 0.0
    tip = krot.tip_speed(
        qty(hover_design.rotor_speed.magnitude / 60.0, "1/s"), prop.diameter.q
    ).magnitude

    # --- energy ----------------------------------------------------------------
    usable = kbatt.usable_energy(
        qty(pack.capacity_ah, "A*hr"), pack.s_total,
        pack.battery.v_cell_nom.q, dod,
    ).magnitude
    p_prop = hover_design.electrical_power.magnitude - aux_w
    p_total = p_prop * survey_factor + aux_w
    endurance = kend.survey_endurance(
        qty(usable, "W*hr"), qty(p_total, "W"), qty(reserve_min, "min")
    ).magnitude

    # --- margins ----------------------------------------------------------------
    i_motor_max = max_cont.motor_current.magnitude
    if throttle > throttle_max:
        reasons.append(f"hover throttle {throttle:.0%} > {throttle_max:.0%}")
    if ratio < ratio_min:
        reasons.append(f"thrust ratio {ratio:.2f} < {ratio_min}")
    if n >= 6 and mo_frac > motor_out_max:
        reasons.append(f"motor-out fraction {mo_frac:.0%} > {motor_out_max:.0%}")
    if tip > tip_max:
        reasons.append(f"tip speed {tip:.0f} m/s > {tip_max:.0f}")
    if esc.cont_current.q.to("A").magnitude < esc_factor * i_motor_max:
        reasons.append(
            f"ESC {esc.cont_current.q.to('A').magnitude:.0f} A < "
            f"{esc_factor}x motor max-cont {i_motor_max:.1f} A"
        )
    c_margin = (
        pack.battery.c_rate_cont / hover_design.c_rate
        if hover_design.c_rate > 0 else 99.0
    )
    if c_margin < c_rate_margin_min:
        reasons.append(f"C-rate margin {c_margin:.1f} < {c_rate_margin_min}")
    if endurance < endurance_req:
        reasons.append(f"endurance {endurance:.1f} min < {endurance_req:.0f} min")
    if mtow > mtow_cap:
        reasons.append(f"MTOW {mtow:.2f} kg > cap {mtow_cap:.1f} kg")
    for v in fit.dfm:
        reasons.append(f"template DFM: {v.rule}: {v.detail}")

    cost = (
        n * ((motor.cost_usd or 0) + (esc.cost_usd or 0) + (prop.cost_usd or 0))
        + pack.cost_usd + kit_cost
        + (650.0 if template.name == "tube-hexa-heavy" else 60.0)  # frame materials
    )

    cand.mtow_kg = round(mtow, 3)
    cand.endurance_min = round(endurance, 2)
    cand.cost_usd = round(cost, 2)
    cand.hover_throttle = round(throttle, 4)
    cand.thrust_ratio = round(ratio, 3)
    cand.motor_out_frac = round(mo_frac, 4)
    cand.hover_power_w = round(hover_design.electrical_power.magnitude, 1)
    cand.hover_eff_gfw = round(mtow * 1000.0 / hover_design.electrical_power.magnitude, 2)
    cand.tip_speed_ms = round(tip, 1)
    cand.disc_loading_nm2 = round(
        krot.disc_loading(qty(mtow, "kg"), n, prop.diameter.q).magnitude, 1
    )
    cand.c_rate_margin = round(c_margin, 2)
    cand.boom_f1_hz = round(fit.boom.f1_hz, 1) if fit.boom else 0.0
    cand.availability_score = sum(
        _component_availability(c) for c in (motor, esc, prop, pack.battery)
    )
    cand.feasible = not reasons

    if cand.feasible:
        details[cand.key()] = SizedDetail(
            candidate=cand, fit=fit, ctx=ctx, kit=kit, aux_power_w=aux_w,
            hover_design=hover_design, hover_sl=hover_sl, max_cont=max_cont,
            motor_out=motor_out, rho_design=rho_design, rho_sl=rho_sl,
            usable_wh=usable, mission_wh=p_total * endurance / 60.0,
            harness_mass_kg=max(0.033 * mtow, 0.04),
        )
    return cand


def _pareto(cands: list[Candidate]) -> list[Candidate]:
    """Non-dominated on (endurance max, mtow min, cost min)."""
    out = []
    for a in cands:
        dominated = any(
            (b.endurance_min >= a.endurance_min and b.mtow_kg <= a.mtow_kg
             and b.cost_usd <= a.cost_usd)
            and (b.endurance_min > a.endurance_min or b.mtow_kg < a.mtow_kg
                 or b.cost_usd < a.cost_usd)
            for b in cands
        )
        if not dominated:
            out.append(a)
    return sorted(out, key=lambda c: -c.endurance_min)


def fix_deltas(c: Candidate, reqs) -> list[str]:
    """Compute actionable fix suggestions for a failed candidate."""
    if c.feasible or not c.fail_reasons:
        return []

    fixes: list[str] = []
    for reason in c.fail_reasons:
        if "hover throttle" in reason and c.hover_throttle > 0:
            throttle_max = float(reqs.value("REQ-PWR-001"))
            excess_frac = (c.hover_throttle - throttle_max) / c.hover_throttle
            mass_kg = c.mtow_kg * excess_frac
            fixes.append(f"reduce mass by ~{mass_kg:.1f} kg, or use larger props")
        elif "endurance" in reason and c.endurance_min > 0:
            end_req = reqs.value("REQ-PRF-001").to("min").magnitude
            deficit = end_req - c.endurance_min
            pct = deficit / c.endurance_min * 100
            fixes.append(f"need +{deficit:.1f} min (+{pct:.0f}% energy)")
        elif "MTOW" in reason and "cap" in reason:
            mtow_cap = reqs.value("REQ-MAS-001").to("kg").magnitude
            excess = c.mtow_kg - mtow_cap
            fixes.append(f"over cap by {excess:.2f} kg — lighter components or fewer rotors")
        elif "thrust ratio" in reason:
            ratio_min = float(reqs.value("REQ-PWR-002"))
            if c.thrust_ratio > 0:
                shortfall = (ratio_min - c.thrust_ratio) / c.thrust_ratio * 100
                fixes.append(f"thrust ratio {shortfall:.0f}% short — higher-kv motor or bigger props")
        elif "tip speed" in reason:
            fixes.append("lower-pitch props or smaller diameter")
        elif "C-rate" in reason:
            fixes.append("higher C-rating pack or lower hover current")
        elif "ESC" in reason:
            fixes.append("higher-rated ESC or lower max-continuous motor current")
        elif "motor-out" in reason:
            fixes.append("more rotors, or higher per-rotor max thrust")
        elif "template range" in reason.lower() or "outside template" in reason.lower():
            fixes.append("different template or lighter build")
        elif "chain infeasible" in reason:
            fixes.append("motor/prop/battery electrically incompatible at this voltage")
        elif "DFM" in reason:
            fixes.append("template manufacturing constraint — see DFM detail")
        else:
            fixes.append(reason)
    return fixes
