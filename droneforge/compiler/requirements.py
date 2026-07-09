"""L2 requirements compiler: mission.yaml -> typed requirement set (§4.3).

Applies the derivation rules and default margins from the GEOMAG-H6 design
plan (Table 2.1 pattern) and Appendix A of the architecture spec so nothing
is implicit. Requirements that depend on the sized vehicle (MTOW, rpm) stay
parametric — gates evaluate them against the design.
"""

from __future__ import annotations

from droneforge.core.mission import MissionSpec
from droneforge.core.pq import ProvQ
from droneforge.core.provenance import Provenance
from droneforge.core.requirements import (
    Requirement,
    RequirementCategory,
    RequirementSet,
)
from droneforge.core.units import qty
from droneforge.kernels import atmosphere

_CAT = RequirementCategory

# Appendix-A defaults (mission.margins may override)
DEFAULTS = {
    "hover_throttle_max": 0.55,  # thrust fraction vs max thrust (H6 uses 0.50)
    "thrust_ratio_min": 2.0,  # T_max / T_hover per rotor
    "reserve_energy_frac": 0.20,
    "reserve_time_min": 2.0,  # climb / RTL / landing allowance
    "survey_power_factor": 1.15,  # wind + motion over calm hover
    "dod_usable": 0.80,
    "avionics_power_w": 20.0,
    "mass_ledger_tolerance": 0.02,
    "esc_current_factor": 1.3,
    "c_rate_margin": 3.0,  # pack C-rating over mean mission C-rate
    "harness_dv_frac": 0.02,
    "wire_temp_rise_c": 30.0,
    "mode_exclusion_frac": 0.15,
    "mag_budget_nt": 0.5,
    "mag_powertrain_alloc_nt": 0.35,
    "motor_out_thrust_frac": 0.85,  # (MTOW g / (n-1)) / T_max per rotor
    "tip_speed_max_ms": 150.0,
    "cg_offset_max_mm": 5.0,
}


def _pq(value, unit, source) -> ProvQ:
    return ProvQ.coerce(qty(value, unit)).with_provenance(Provenance.P0, source)


def compile_requirements(mission: MissionSpec) -> RequirementSet:
    m = mission
    ov = m.margins
    reqs: list[Requirement] = []

    def add(id_, name, op, value, rationale="", derived_from=(), derivation="",
            value_hi=None, category=_CAT.payload, source=""):
        reqs.append(
            Requirement(
                id=id_, name=name, category=category, op=op, value=value,
                value_hi=value_hi, rationale=rationale, source=source,
                derived_from=list(derived_from), derivation=derivation,
            )
        )

    # --- payload ------------------------------------------------------------
    add("REQ-PAY-001", "Payload mass", "==",
        m.payload.mass, "Mission input", ["payload.mass"],
        category=_CAT.payload, source="mission.yaml")
    add("REQ-PAY-002", "Payload power", "==",
        m.payload.power, "Mission input", ["payload.power"],
        category=_CAT.payload, source="mission.yaml")
    if m.payload.carriage == "towed":
        standoff = m.payload.standoff or ProvQ.coerce("4 m")
        add("REQ-PAY-003", "Towed carriage standoff", ">=", standoff,
            "Magnetic/wash standoff; dipole falls 1/r^3", ["payload.standoff"],
            "drift line, damped, weak link + commanded release (R2 pattern)",
            category=_CAT.payload, source="mission.yaml")

    # --- performance ----------------------------------------------------------
    add("REQ-PRF-001", "Mission endurance", ">=", m.endurance,
        "Mission input; evaluated at design-point density, survey power",
        ["endurance"], category=_CAT.performance, source="mission.yaml")
    if m.speeds is not None:
        add("REQ-PRF-002", "Survey speed", ">=", m.speeds.survey,
            "Mission input", ["speeds.survey"], category=_CAT.performance,
            source="mission.yaml")
        line_km = (
            m.endurance.q.to("min").magnitude * 60.0
            * m.speeds.survey.q.to("m/s").magnitude / 1000.0
        )
        add("REQ-PRF-003", "Line-km per flight (informative)", "info",
            _pq(line_km, "km", "derived"), "Productivity metric (R5 pattern)",
            ["REQ-PRF-001", "REQ-PRF-002"],
            "endurance x survey speed", category=_CAT.performance,
            source="derived")

    # --- environment ----------------------------------------------------------
    add("REQ-ENV-001", "Wind, sustained", ">=", m.environment.wind,
        "Operate at sustained wind", ["environment.wind"],
        category=_CAT.environment, source="mission.yaml")
    if m.environment.gusts is not None:
        add("REQ-ENV-002", "Gusts", ">=", m.environment.gusts,
            "Mission input", ["environment.gusts"], category=_CAT.environment,
            source="mission.yaml")
    add("REQ-ENV-003", "Ambient temperature range", "range",
        m.environment.temp_min, value_hi=m.environment.temp_max,
        rationale="Field reality (R14 pattern)", derived_from=["environment.temp*"],
        category=_CAT.environment, source="mission.yaml")

    alt = m.environment.altitude_max.q
    t_isa = atmosphere.isa_temperature(alt)
    dt_hot = m.environment.temp_max.q.to("K").magnitude - t_isa.magnitude
    rho_design = atmosphere.density(alt, qty(max(dt_hot, 0.0), "delta_degC"))
    add("REQ-ENV-004", "Design air density (hot & high)", "==",
        _pq(rho_design.magnitude, "kg/m^3",
            f"ISA {alt.to('m').magnitude:.0f} m + hot-day offset {max(dt_hot,0):.1f} K"),
        "All power/thrust sizing at the worst-case density altitude",
        ["environment.altitude_max", "environment.temp_max"],
        "rho = p_ISA(alt) / (R (T_ISA(alt) + max(T_max - T_ISA, 0)))",
        category=_CAT.environment, source="derived")

    # --- power & energy ---------------------------------------------------------
    _src_a = "Appendix A"
    _src_m = "mission.yaml" if ov.hover_throttle_max else "Appendix A"
    add("REQ-PWR-001", "Hover throttle (thrust fraction)", "<=",
        ov.hover_throttle_max or DEFAULTS["hover_throttle_max"],
        "Hover thrust / max thrust per rotor at sagged bus voltage "
        "(project convention; H6 R8 uses 0.50)",
        ["margins.hover_throttle_max"], category=_CAT.power, source=_src_m)
    _src_m = "mission.yaml" if ov.thrust_ratio_min else "Appendix A"
    add("REQ-PWR-002", "Thrust ratio per rotor", ">=",
        ov.thrust_ratio_min or DEFAULTS["thrust_ratio_min"],
        "T_max/T_hover; H6 derivation: <=50% throttle demands 2:1",
        ["margins.thrust_ratio_min"], category=_CAT.power, source=_src_m)
    _src_m = "mission.yaml" if ov.reserve_energy_frac else "Appendix A"
    add("REQ-PWR-003", "Energy reserve fraction", ">=",
        ov.reserve_energy_frac or DEFAULTS["reserve_energy_frac"],
        "Mission plan = endurance minus reserve (R4 pattern)",
        ["margins.reserve_energy_frac"], category=_CAT.power, source=_src_m)
    reserve_t = ov.reserve_time or ProvQ.coerce(f"{DEFAULTS['reserve_time_min']} min")
    _src_m = "mission.yaml" if ov.reserve_time else "Appendix A"
    add("REQ-PWR-004", "Fixed time reserve", ">=", reserve_t,
        "Climb / RTL / landing allowance (sizing-calculator pattern)",
        ["margins.reserve_time"], category=_CAT.power, source=_src_m)
    _src_m = "mission.yaml" if ov.dod_usable else "Appendix A"
    add("REQ-PWR-005", "Usable depth of discharge", "<=",
        ov.dod_usable or DEFAULTS["dod_usable"],
        "Pack life vs endurance trade (80% DoD standard)",
        ["margins.dod_usable"], category=_CAT.power, source=_src_m)
    _src_m = "mission.yaml" if ov.survey_power_factor else "Appendix A"
    add("REQ-PWR-006", "Survey power factor", "==",
        ov.survey_power_factor or DEFAULTS["survey_power_factor"],
        "Wind + motion over calm hover", ["margins.survey_power_factor"],
        category=_CAT.power, source=_src_m)
    add("REQ-PWR-007", "Motor-out thrust fraction (n>=6)", "<=",
        DEFAULTS["motor_out_thrust_frac"],
        "Controllable hover with one motor out (R8 pattern); quads exempt "
        "(no yaw authority after a failure regardless)",
        category=_CAT.power, source=_src_a)
    add("REQ-PWR-008", "Pack C-rate margin", ">=", DEFAULTS["c_rate_margin"],
        "Pack C-rating >= 3x mean mission C-rate (Powertrain §4)",
        category=_CAT.power, source=_src_a)
    add("REQ-PWR-009", "Rotor tip speed", "<=",
        _pq(DEFAULTS["tip_speed_max_ms"], "m/s", "Powertrain §5 rule"),
        "Hover tip speed < ~150 m/s (noise, compressibility)",
        category=_CAT.power, source=_src_a)

    # --- mass ---------------------------------------------------------------
    if m.constraints.max_mtow is not None:
        add("REQ-MAS-001", "MTOW cap", "<=", m.constraints.max_mtow,
            "Mission constraint", ["constraints.max_mtow"],
            category=_CAT.mass, source="mission.yaml")
    else:
        add("REQ-MAS-001", "MTOW cap", "<=", _pq(25, "kg", "regulatory class"),
            "Sub-25 kg class keeps regulatory burden low (R3 pattern)",
            category=_CAT.mass, source="regulatory")
    add("REQ-MAS-002", "Mass ledger closure", "<=",
        DEFAULTS["mass_ledger_tolerance"],
        "Sum of ledger vs MTOW within +/-2% (gate G1)",
        category=_CAT.mass, source=_src_a)
    add("REQ-MAS-003", "CG offset from hub center", "<=",
        _pq(DEFAULTS["cg_offset_max_mm"], "mm", "H6 ATP: CG within +/-5 mm"),
        "Weigh-and-balance envelope (gate G1)",
        category=_CAT.mass, source=_src_a)

    # --- structure / frequency ----------------------------------------------
    add("REQ-STR-001", "Mode exclusion band", "==",
        DEFAULTS["mode_exclusion_frac"],
        "No structural mode within +/-15% of 1P dwell or blade-pass "
        "(Airframe doc; gate G4)", category=_CAT.structure, source=_src_a)
    add("REQ-STR-002", "Structural safety factors", "info",
        "limit x1.5 = ultimate; no yield at limit",
        "Airframe load cases LC1-LC7; deep checks via CalculiX out of the "
        "fast loop", category=_CAT.structure, source=_src_a)

    # --- electrical -----------------------------------------------------------
    add("REQ-ELC-001", "ESC current rating factor", ">=",
        DEFAULTS["esc_current_factor"],
        "ESC continuous rating >= 1.3x motor max-continuous current "
        "(Powertrain §3 sizing rule)", category=_CAT.electrical, source=_src_a)
    add("REQ-ELC-002", "Harness voltage drop", "<=",
        DEFAULTS["harness_dv_frac"],
        "Total harness dV < 2% of bus at max continuous (Powertrain §8)",
        category=_CAT.electrical, source=_src_a)
    add("REQ-ELC-003", "Wire temperature rise", "<=",
        _pq(DEFAULTS["wire_temp_rise_c"], "delta_degC", "Powertrain §8"),
        "Conductor temp rise < ~30 C in still air",
        category=_CAT.electrical, source=_src_a)
    add("REQ-ELC-004", "Battery sag floor", ">=", _pq(0, "V", "gate G5"),
        "Loaded voltage above per-cell floor at end of usable charge, "
        "max-continuous current", category=_CAT.electrical, source=_src_a)

    # --- thermal --------------------------------------------------------------
    add("REQ-THM-001", "Hot-day steady temps", "<=",
        m.environment.temp_max,
        "ESC/motor/battery steady-state below derated limits at ambient "
        "temp_max (gate G3 uses component limits)",
        ["environment.temp_max"], category=_CAT.thermal, source="mission.yaml")

    # --- magnetics ------------------------------------------------------------
    if m.constraints.magnetic_clean:
        budget = m.constraints.mag_budget or _pq(
            DEFAULTS["mag_budget_nt"], "nT", "R11 pattern default"
        )
        _src_mag = "mission.yaml" if m.constraints.mag_budget else "Appendix A"
        add("REQ-MAG-001", "Platform magnetic noise at sensor", "<=", budget,
            "Data quality; drives standoff and wiring rules (R11 pattern)",
            ["constraints.mag_budget"], category=_CAT.magnetics, source=_src_mag)
        alloc = budget.q.to("nT").magnitude * (
            DEFAULTS["mag_powertrain_alloc_nt"] / DEFAULTS["mag_budget_nt"]
        )
        add("REQ-MAG-002", "Powertrain allocation", "<=",
            _pq(alloc, "nT", "Powertrain §8: 0.35 of 0.5 nT"),
            "Joint signature model allocation; x1.5 pre-correlation margin "
            "applied by gate G6", ["REQ-MAG-001"], category=_CAT.magnetics,
            source="derived")

    # --- transport ------------------------------------------------------------
    if m.transport != "none":
        n_cases = 1 if m.transport == "single_case_23kg" else 2
        add("REQ-TRN-001", "Transport", "<=",
            _pq(23 * n_cases, "kg", "airline / pickup logistics"),
            f"Folds into {n_cases} case(s), each under 23 kg (R16 pattern)",
            ["transport"], category=_CAT.transport, source="mission.yaml")

    # --- assurance ------------------------------------------------------------
    add("REQ-SIM-001", "SITL virtual flight", "==", True,
        "Scripted mission completes; failsafes reach safe state (gate G8)",
        category=_CAT.assurance, source=_src_a)

    # --- regulatory -----------------------------------------------------------
    mtow_kg = m.constraints.max_mtow.q.to("kg").magnitude if m.constraints.max_mtow else 25.0
    if mtow_kg <= 25.0:
        add("REQ-REG-001", "Regulatory mass class", "<=",
            _pq(25, "kg", "sub-25 kg UAS class"),
            "Sub-25 kg keeps regulatory burden low; above 25 kg triggers "
            "additional airworthiness requirements in most jurisdictions",
            ["constraints.max_mtow"], category=_CAT.regulatory,
            source="regulatory")
    else:
        add("REQ-REG-001", "Regulatory mass class", "info",
            f"MTOW {mtow_kg:.1f} kg — exceeds 25 kg small UAS class in most "
            "jurisdictions; additional certification required",
            category=_CAT.regulatory, source="regulatory")
    add("REQ-REG-002", "Remote ID capability", "info",
        "Remote ID broadcast required for all outdoor UAS operations; "
        "verify FC firmware support",
        category=_CAT.regulatory, source="regulatory")
    if m.operating_region:
        add("REQ-REG-003", "Operating region", "info",
            f"Declared operating region: {m.operating_region}; "
            "components with export restrictions are checked against this "
            "region in gate G7",
            category=_CAT.regulatory, source="mission.yaml")

    # --- safety ---------------------------------------------------------------
    add("REQ-SAF-001", "Failsafe: low battery RTL", "info",
        "Autopilot must trigger RTL at reserve SoC; verified by card E2 "
        "and SITL (G8)",
        "Links to energy reserve requirement",
        ["REQ-PWR-003"], category=_CAT.safety, source=_src_a)
    add("REQ-SAF-002", "Failsafe: GPS loss", "info",
        "Autopilot must hold position or land on GPS loss; verified by SITL (G8)",
        category=_CAT.safety, source=_src_a)

    # --- maintainability ------------------------------------------------------
    add("REQ-MNT-001", "Assembly complexity", "<=", step_limit_default,
        "Assembly within target step count (gate G9); fewer steps = faster "
        "field turnaround",
        category=_CAT.maintainability, source=_src_a)
    add("REQ-MNT-002", "Battery swap", "info",
        "Battery replacement without tools or with single release; "
        "evaluated by G9 serviceability score",
        category=_CAT.maintainability, source=_src_a)

    # --- manufacturing --------------------------------------------------------
    add("REQ-MFG-001", "DFM compliance", "info",
        "All printed/machined parts pass template DFM rules (gate G7)",
        category=_CAT.manufacturing, source=_src_a)

    return RequirementSet(mission_name=m.mission, requirements=reqs)


step_limit_default = 15
