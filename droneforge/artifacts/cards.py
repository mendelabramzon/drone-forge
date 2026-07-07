"""Test cards with pre-filled predictions — the build-test-fix contract (§4.8).

Tolerance bands come from the software-stack correlation matrix (Table 7.1):
thrust/power ±5%, motor model ±10%, battery pulse ±30 mV/cell, system
energy ±8%, modal ±5%.
"""

from __future__ import annotations

from pathlib import Path

from droneforge.artifacts.common import html_page, table, write_json, write_text
from droneforge.core.design import Design
from droneforge.core.units import qty
from droneforge.electrical import synthesize_harness
from droneforge.kernels import powertrain as kpow


def _bench_points(design: Design, db) -> list[dict]:
    """Thrust-stand predictions at 25/50/75/100% of max thrust, nominal bus."""
    motor = db.get(design.selection("motor").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    series = design.selection("battery").qty
    v_nom = battery.v_nominal * series
    tmax_sl = kpow.max_thrust_at_voltage(
        rho=design.sizing.rho_sl.q, prop_diameter=prop.diameter.q,
        c_t=prop.c_t, c_p=prop.c_p, kv=motor.kv.q, r_phase=motor.r_phase.q,
        i0=motor.i0.q, bus_voltage=qty(v_nom, "V"),
        max_current=motor.max_current.q, max_power=motor.max_power.q,
    ).magnitude
    pts = []
    for frac in (0.25, 0.50, 0.75, 1.00):
        cp = kpow.solve_chain(
            thrust_per_rotor=qty(tmax_sl * frac, "N"), rho=design.sizing.rho_sl.q,
            prop_diameter=prop.diameter.q, c_t=prop.c_t, c_p=prop.c_p,
            kv=motor.kv.q, r_phase=motor.r_phase.q, i0=motor.i0.q,
            esc_efficiency=db.get(design.selection("esc").component_id).efficiency,
            ocv_pack=qty(v_nom, "V"), r_pack=qty(0.0, "ohm"),
            n_rotors=1, aux_power=qty(0, "W"),
        )
        pts.append({
            "thrust_frac_of_max": frac,
            "thrust_gf": round(tmax_sl * frac / 9.80665 * 1000.0, 0),
            "rpm": round(cp.rotor_speed.magnitude, 0),
            "motor_current_a": round(cp.motor_current.magnitude, 2),
            "electrical_power_w": round(cp.esc_input_power.magnitude, 1),
            "duty": round(cp.throttle, 3),
        })
    return pts


def _gate_details(gates, gate_id: str) -> dict:
    if gates is None:
        return {}
    g = next((r for r in gates.results if r.id == gate_id), None)
    return g.details if g else {}


def make_cards(design: Design, db, gates=None) -> list[dict]:
    s = design.sizing
    battery = db.get(design.selection("battery").component_id)
    series = design.selection("battery").qty
    cells = battery.s * series
    r_pack_mohm = battery.r_int.q.to("mohm").magnitude * series
    cards: list[dict] = []

    cards.append({
        "id": "B1", "title": "Thrust stand — motor+prop string", "rig": "thrust_stand",
        "applies_to": design.selection("motor").component_id,
        "procedure": [
            "Mount motor+prop on the stand with the flight ESC and a shop supply "
            f"at {battery.v_nominal * series:.1f} V (nominal bus).",
            "Sweep to each predicted thrust point, hold 10 s, log thrust/current/rpm.",
            "Sea-level ISA assumed; record density (baro+temp) for correction.",
        ],
        "predictions": _bench_points(design, db),
        "tolerances": {"thrust_power_pct": 5, "current_pct": 10, "rpm_pct": 5},
        "pass": "all points within band -> component params upgrade to P2",
    })
    cards.append({
        "id": "B2", "title": "Battery pack pulse DC-IR", "rig": "cycler",
        "applies_to": design.selection("battery").component_id,
        "procedure": [
            "Charge full, rest 1 h at 20-25 C.",
            "10 s discharge pulses at 1C and 5C at 80/50/30% SoC; log V, I, T.",
        ],
        "predictions": [{
            "r0_mohm_pack": round(r_pack_mohm, 1),
            "sag_v_at_1c": round(battery.capacity.q.to("Ah").magnitude * 1
                                 * r_pack_mohm / 1000.0, 2),
            "sag_v_at_5c": round(battery.capacity.q.to("Ah").magnitude * 5
                                 * r_pack_mohm / 1000.0, 2),
        }],
        "tolerances": {"v_per_cell_mv": 30},
        "pass": f"pulse voltage within ±30 mV/cell x {cells} cells of the ECM",
    })
    # per-string ESC-input power: what the stand's supply meter reads — the
    # vehicle total also carries aux, which a bench string does not
    esc_eff = db.get(design.selection("esc").component_id).efficiency
    p_string = (s.hover.motor_voltage.q.to("V").magnitude
                * s.hover.motor_current.q.to("A").magnitude / esc_eff)
    cards.append({
        "id": "B3", "title": "Hover-point string power", "rig": "thrust_stand",
        "applies_to": design.selection("motor").component_id,
        "procedure": [
            f"Command thrust {s.hover.thrust_per_rotor.q.to('N').magnitude / 9.80665 * 1000:.0f} gf "
            "(per-rotor hover, SL) and hold 60 s.",
        ],
        "predictions": [{
            "motor_current_a": round(s.hover.motor_current.q.to("A").magnitude, 2),
            "electrical_power_w": round(p_string, 1),
            "rpm": round(s.hover.rotor_speed.q.to("rpm").magnitude, 0),
        }],
        "tolerances": {"power_pct": 5, "current_pct": 10},
        "pass": "within band; else the chain model or the part is off — investigate before flight",
    })
    cards.append({
        "id": "F1", "title": "Hover flight — power & endurance", "rig": "flight",
        "applies_to": "vehicle",
        "procedure": [
            "Full pack, calm morning, hover at 5 m AGL until BATT_LOW failsafe.",
            "Log dataflash; compare bus power and total hover time.",
        ],
        "predictions": [{
            "hover_power_w": round(s.hover.electrical_power.q.to("W").magnitude, 0),
            "hover_bus_current_a": round(s.hover.bus_current.q.to("A").magnitude, 1),
            "hover_duty": round(s.hover.throttle, 3),
            # gross hover endurance — what hover-to-BATT_LOW measures; the
            # mission (survey-factored, reserve-subtracted) endurance in the
            # design report is a different, shorter number
            "endurance_min_design_density": round(
                s.usable_energy.q.to("W*hr").magnitude
                / s.hover_hot_high.electrical_power.q.to("W").magnitude * 60.0,
                1),
        }],
        "tolerances": {"energy_pct": 8},
        "pass": "endurance and mean power within ±8% -> virtual-flight model correlated",
    })
    g4 = _gate_details(gates, "G4")
    cards.append({
        "id": "F2", "title": "Structural modes — hammer test", "rig": "shaker",
        "applies_to": "airframe",
        "procedure": [
            "Accelerometer at boom tip; tap root; FFT first bending mode per arm.",
        ],
        "predictions": [{
            "boom_f1_hz": g4.get("boom_f1_hz", "see gate G4 margins"),
            "notch_center_hz": round(
                s.hover_hot_high.rotor_speed.q.to("rpm").magnitude / 60.0, 1),
        }],
        "tolerances": {"frequency_pct": 5},
        "pass": "measured f1 within ±5% of model; update tube E (P2) otherwise",
    })
    if design.mission.constraints.magnetic_clean:
        budget = design.requirements.value("REQ-MAG-001").to("nT").magnitude
        g6 = _gate_details(gates, "G6")
        cards.append({
            "id": "F3", "title": "Magnetic signature — wooden rig", "rig": "signature",
            "applies_to": "vehicle",
            "procedure": [
                "Vehicle on wooden rig at hover current; magnetometer at "
                "1/2/3/4/5 m offsets, all headings.",
            ],
            "predictions": [{
                "b_at_standoff_nt": g6.get("b_projected_total_nt",
                                           "see gate G6 margins"),
                "budget_nt": budget,
            }],
            "tolerances": {"model_accuracy": "factor 2 pre-correlation, ±30% after"},
            "pass": f"|B| p-p at the flight standoff < {budget} nT",
        })
    cards += _electrical_cards(design, db)
    return cards


def _electrical_cards(design: Design, db) -> list[dict]:
    """E1 continuity/isolation and E2 power-up sequence cards."""
    harness, _ = synthesize_harness(design, db)
    cards: list[dict] = []

    checklist = harness.continuity_checklist()
    continuity_nets = [c for c in checklist if c["test"] == "continuity"]
    isolation_nets = [c for c in checklist if c["test"] == "isolation"]
    cards.append({
        "id": "E1", "title": "Harness continuity & isolation", "rig": "dmm",
        "applies_to": "harness",
        "procedure": [
            "Disconnect battery. All connectors mated.",
            f"Continuity: check {len(continuity_nets)} nets end-to-end "
            "(DMM beep mode, expect < 0.5 ohm each).",
            f"Isolation: check {len(isolation_nets)} power nets for "
            "plus-to-minus shorts (expect > 1 M-ohm each).",
            "Record any fails with net name.",
        ],
        "predictions": [{
            "nets_to_check": len(continuity_nets),
            "isolation_checks": len(isolation_nets),
            "total_checks": len(checklist),
        }],
        "tolerances": {"continuity_ohm": 0.5, "isolation_mohm": 1.0},
        "pass": "all nets continuous, no rail-to-rail shorts",
        "checklist": checklist,
    })

    powerup = harness.powerup_sequence()
    cards.append({
        "id": "E2", "title": "Power-up sequence", "rig": "bench",
        "applies_to": "vehicle",
        "procedure": [step["action"] + ": " + step["verify"] for step in powerup],
        "predictions": [{
            "bus_voltage_v": round(harness.bus_voltage_v, 1),
            "powerup_steps": len(powerup),
        }],
        "tolerances": {"voltage_v": 0.5},
        "pass": "all steps nominal, no anomalies, connectors cool to touch",
        "powerup_sequence": powerup,
    })

    return cards


def card_command(card: dict, design: Design, db, project: str) -> str:
    """The exact CLI that returns this card's results to the loop."""
    cid = card["id"]
    if cid in ("B1", "B3"):
        motor = design.selection("motor").component_id
        desig = db.get(design.selection("prop").component_id).designation
        return (f"df ingest thrust <run.csv> --component {motor} "
                f"--prop {desig} --project {project}")
    if cid == "B2":
        return f"df ingest battery <pulse.csv> --project {project}"
    if cid == "F1":
        return f"df ingest flight <log.bin> --project {project}"
    if cid == "F2":
        return f"df test record {project} F2 --value boom_f1_hz=<measured Hz>"
    if cid == "F3":
        return (f"df test record {project} F3 "
                f"--value b_at_standoff_nt=<measured nT>")
    if cid == "E1":
        return (f"df test record {project} E1 "
                f"--value nets_passed=<count> --value isolation_passed=<count>")
    if cid == "E2":
        return (f"df test record {project} E2 "
                f"--value bus_voltage_v=<measured V>")
    return f"df test record {project} {cid} --value <key>=<value>"


def build_cards(design: Design, db, out_dir: Path, gates=None) -> list[Path]:
    cards = make_cards(design, db, gates=gates)
    for c in cards:
        c["ingest"] = card_command(c, design, db, design.project)
    payload = {"design_hash": design.design_hash(), "project": design.project,
               "cards": cards}
    j = out_dir / "test_cards" / "cards.json"
    write_json(j, payload)

    parts = []
    for c in cards:
        pred_rows = []
        for p in c["predictions"]:
            for k, v in p.items():
                pred_rows.append([k, str(v)])
        parts.append(
            f"<div class='stepbox'><h2>{c['id']} — {c['title']}</h2>"
            f"<p class='small'>rig: {c['rig']} · applies to: {c['applies_to']}</p>"
            "<ol>" + "".join(f"<li>{s}</li>" for s in c["procedure"]) + "</ol>"
            + table(["prediction", "value"], pred_rows)
            + f"<p><b>Tolerance:</b> {c['tolerances']}</p>"
            + f"<p><b>Pass:</b> {c['pass']}</p>"
            + f"<p><b>Return the results:</b> <code>{c['ingest']}</code></p></div>"
        )
    h = out_dir / "test_cards" / "cards.html"
    write_text(h, html_page(
        f"Test cards — {design.project}",
        "\n".join(parts),
        f"design {design.design_hash()[:23]} · predictions are the contract: "
        "outside band = fix the model or the build, never the log",
    ))
    return [j, h]
