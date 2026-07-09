"""Component compatibility rules (§2): formal cross-component checks.

The search engine applies these rules implicitly during enumeration.
This module makes them explicit, reusable, and testable — callable from
`df db compat`, the audit command, and future gates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from droneforge.core.components import ESC, Battery, FlightController, Motor, Propeller


@dataclass
class CompatIssue:
    severity: Literal["error", "warning"]
    rule: str
    detail: str
    component_ids: list[str] = field(default_factory=list)


def check_kit_compatibility(
    motor: Motor,
    esc: ESC,
    prop: Propeller,
    battery: Battery,
    battery_series: int = 1,
    fc: FlightController | None = None,
    n_rotors: int = 4,
) -> list[CompatIssue]:
    """Check compatibility rules across a propulsion kit + optional FC.

    Returns a list of issues sorted by severity (errors first).
    """
    issues: list[CompatIssue] = []
    s_total = battery.s * battery_series

    # --- voltage class overlap ------------------------------------------------
    if not (motor.s_min <= s_total <= motor.s_max):
        issues.append(CompatIssue(
            "error", "motor-battery voltage",
            f"Battery {s_total}S outside motor range {motor.s_min}-{motor.s_max}S",
            [motor.id, battery.id],
        ))

    if not (esc.s_min <= s_total <= esc.s_max):
        issues.append(CompatIssue(
            "error", "esc-battery voltage",
            f"Battery {s_total}S outside ESC range {esc.s_min}-{esc.s_max}S",
            [esc.id, battery.id],
        ))

    if motor.s_max < esc.s_min or motor.s_min > esc.s_max:
        issues.append(CompatIssue(
            "error", "motor-esc voltage",
            f"No voltage overlap: motor {motor.s_min}-{motor.s_max}S, "
            f"ESC {esc.s_min}-{esc.s_max}S",
            [motor.id, esc.id],
        ))

    # --- ESC current adequacy -------------------------------------------------
    motor_max_a = motor.max_current.q.to("A").magnitude
    esc_cont_a = esc.cont_current.q.to("A").magnitude
    if esc_cont_a < motor_max_a:
        issues.append(CompatIssue(
            "error", "esc-motor current",
            f"ESC continuous {esc_cont_a:.0f} A < motor max {motor_max_a:.0f} A",
            [esc.id, motor.id],
        ))
    elif esc_cont_a < motor_max_a * 1.1:
        issues.append(CompatIssue(
            "warning", "esc-motor current margin",
            f"ESC continuous {esc_cont_a:.0f} A only {esc_cont_a / motor_max_a:.0%} "
            f"of motor max {motor_max_a:.0f} A — thin margin",
            [esc.id, motor.id],
        ))

    # --- prop-motor size match ------------------------------------------------
    d_in = prop.diameter.q.to("in").magnitude
    d_lo = motor.prop_min.q.to("in").magnitude
    d_hi = motor.prop_max.q.to("in").magnitude
    if not (d_lo <= d_in <= d_hi):
        issues.append(CompatIssue(
            "error", "prop-motor size",
            f"Prop {d_in:.1f}\" outside motor range {d_lo:.0f}-{d_hi:.0f}\"",
            [prop.id, motor.id],
        ))

    # --- ESC protocol vs motor kv ---------------------------------------------
    kv = motor.kv.q.to("rpm/V").magnitude
    if kv < 200 and esc.control not in ("FOC",):
        issues.append(CompatIssue(
            "warning", "esc-protocol-kv",
            f"Motor kv {kv:.0f} < 200 — FOC ESC recommended for "
            f"efficiency and control; current ESC uses {esc.control}",
            [esc.id, motor.id],
        ))

    # --- FC firmware ----------------------------------------------------------
    if fc is not None:
        if fc.firmware not in ("both", "ardupilot"):
            issues.append(CompatIssue(
                "warning", "fc-firmware",
                f"FC firmware '{fc.firmware}' — ArduPilot param generation "
                "may not apply; consider a dual-firmware or ArduPilot FC",
                [fc.id],
            ))

        if fc.pwm_outputs < n_rotors:
            issues.append(CompatIssue(
                "error", "fc-pwm-outputs",
                f"FC has {fc.pwm_outputs} PWM outputs but {n_rotors} rotors "
                "require at least that many",
                [fc.id],
            ))

    issues.sort(key=lambda i: (0 if i.severity == "error" else 1, i.rule))
    return issues


def check_design_compatibility(design, db) -> list[CompatIssue]:
    """Check component compatibility for a compiled Design object."""
    try:
        motor = db.get(design.selection("motor").component_id)
        esc = db.get(design.selection("esc").component_id)
        prop = db.get(design.selection("prop").component_id)
        batt_sel = design.selection("battery")
        battery = db.get(batt_sel.component_id)
    except KeyError:
        return [CompatIssue(
            "error", "missing-selection",
            "Design missing one or more core selections (motor/esc/prop/battery)",
        )]

    fc = None
    try:
        fc = db.get(design.selection("fc").component_id)
    except KeyError:
        pass

    return check_kit_compatibility(
        motor, esc, prop, battery,
        battery_series=batt_sel.qty,
        fc=fc,
        n_rotors=design.sizing.n_rotors,
    )
