"""L5 electrical synthesis (§4.6): netlist, gauges, connectors, loop-area ledger.

A pure function of (design, db): artifacts re-run it deterministically, so the
full harness never needs to be serialized into design.json — only its summary.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from droneforge.core.design import Design, ElectricalSummary
from droneforge.core.units import qty
from droneforge.electrical import rules
from droneforge.electrical.rules import check_connector_derating, fuse_for
from droneforge.kernels import magnetics


@dataclass
class Net:
    name: str
    kind: str  # mains | feed | phase | aux | signal
    from_node: str
    to_node: str
    current_sustained_a: float
    current_peak_a: float
    length_m: float
    conductors: int  # 2 pair, 3 phase, 4+ signal bundle
    awg: int
    connector: str
    twisted: bool
    separation_mm: float  # conductor pair separation (pre-twist)
    loop_moment_am2: float  # residual after twist policy
    dv_v: float  # at peak over the run
    mass_g: float
    shielded: bool = False
    notes: str = ""


TOPOLOGIES = ("star", "trunk", "distributed")


@dataclass
class HarnessDesign:
    bus_voltage_v: float
    topology: str = "star"
    nets: list[Net] = field(default_factory=list)
    loop_total_am2: float = 0.0
    b_at_sensor_nt: float | None = None
    mass_g: float = 0.0
    warnings: list[str] = field(default_factory=list)
    ledger_rows: list = field(default_factory=list)  # magnetics.LedgerEntry rows
    derating: list = field(default_factory=list)  # DeratingResult per net
    fuse_recs: list = field(default_factory=list)  # (net_name, FuseSpec)

    def cut_list(self) -> list[dict]:
        out = []
        for n in self.nets:
            out.append(
                {
                    "net": n.name, "awg": n.awg, "conductors": n.conductors,
                    "cut_length_mm": round(n.length_m * 1000.0, 0),
                    "connector": n.connector,
                    "twist": f"1 turn/{rules.TWIST_PITCH_MM[n.kind if n.kind in rules.TWIST_PITCH_MM else 'signal']:.0f} mm"
                    if n.twisted else "flat triplet against arm" if n.kind == "phase" else "-",
                }
            )
        return out

    def continuity_checklist(self) -> list[dict]:
        """Pre-power checklist: DMM continuity on every net, isolation between rails."""
        items: list[dict] = []
        seq = 0
        for n in self.nets:
            seq += 1
            items.append({
                "seq": seq, "test": "continuity", "net": n.name,
                "from": n.from_node, "to": n.to_node,
                "connector": n.connector, "awg": n.awg,
                "conductors": n.conductors,
                "expect": f"< 0.5 ohm ({n.awg} AWG, {n.length_m * 1000:.0f} mm)",
                "tool": "DMM continuity mode",
            })
        for n in self.nets:
            if n.kind in ("mains", "feed"):
                seq += 1
                items.append({
                    "seq": seq, "test": "isolation", "net": n.name,
                    "from": f"{n.from_node} +", "to": f"{n.from_node} −",
                    "connector": n.connector, "awg": n.awg,
                    "conductors": n.conductors,
                    "expect": "> 1 M-ohm (no short between + and −)",
                    "tool": "DMM resistance mode, 20M range",
                })
        return items

    def powerup_sequence(self) -> list[dict]:
        """Step-by-step energization with expected readings at each stage."""
        steps: list[dict] = []
        seq = 0

        seq += 1
        steps.append({
            "seq": seq, "action": "Pre-power inspection",
            "verify": "All connectors seated, no exposed conductors, props OFF",
            "measure": "Visual",
            "expect": "No anomalies",
        })

        seq += 1
        steps.append({
            "seq": seq, "action": "Connect battery (mains)",
            "verify": f"Bus voltage at PDB input",
            "measure": "DMM across battery connector",
            "expect": f"{self.bus_voltage_v:.1f} V +/- 0.5 V (nominal bus)",
        })

        aux = [n for n in self.nets if n.kind == "aux"]
        if aux:
            seq += 1
            steps.append({
                "seq": seq, "action": "Verify regulated rails",
                "verify": "FC power-on, status LED",
                "measure": "DMM at FC power connector",
                "expect": "5.0 V +/- 0.2 V on BEC output",
            })

        seq += 1
        steps.append({
            "seq": seq, "action": "ESC initialization (no props)",
            "verify": "ESC startup tones, no motor spin",
            "measure": "Current clamp on mains",
            "expect": f"Quiescent draw < 2.0 A total ({len([n for n in self.nets if n.kind == 'feed'])} ESCs)",
        })

        signal_nets = [n for n in self.nets if n.kind == "signal"]
        if signal_nets:
            seq += 1
            steps.append({
                "seq": seq, "action": "Signal link check",
                "verify": "FC telemetry, GNSS lock, radio link",
                "measure": "GCS heartbeat + satellite count",
                "expect": "Heartbeat within 5 s, GNSS > 6 sats (outdoor)",
            })

        seq += 1
        steps.append({
            "seq": seq, "action": "Motor spin test (props OFF)",
            "verify": "Each motor spins correct direction at low throttle",
            "measure": "Visual direction + current clamp",
            "expect": "< 3.0 A per string at idle throttle",
        })

        seq += 1
        steps.append({
            "seq": seq, "action": "Disconnect and cool-down check",
            "verify": "Disconnect battery, feel connectors for heat",
            "measure": "Touch test or IR thermometer",
            "expect": "All connectors ambient temperature",
        })

        return steps


def _star_power_nets(add, n_rotors, hover_motor_a, max_motor_a, feed_len):
    for k in range(n_rotors):
        add(f"esc-feed-{k+1}", "feed", "PDB", f"esc-{k+1}",
            hover_motor_a * 1.05, max_motor_a * 1.05, feed_len, 2, 6.0, True,
            0.45, None, "equal dressing on all arms (symmetry = cancellation)")
        add(f"phase-{k+1}", "phase", f"esc-{k+1}", f"motor-{k+1}",
            hover_motor_a, max_motor_a, 0.08, 3, 5.0, False, 0.15,
            "bullet-4mm" if max_motor_a > 25 else "bullet-3.5mm",
            "shortest possible; flat triplet against arm")


def _trunk_power_nets(add, n_rotors, hover_motor_a, max_motor_a,
                      hover_bus_a, max_bus_a, feed_len, hub_r_m):
    import math
    arm_spacing_m = 2 * math.pi * hub_r_m / max(n_rotors, 1)
    trunk_sustained = hover_bus_a
    trunk_peak = max_bus_a
    trunk_total_len = arm_spacing_m * n_rotors

    add("trunk-bus", "feed", "PDB", "trunk-ring",
        trunk_sustained, trunk_peak, trunk_total_len, 2, 8.0, True, 0.30,
        None, f"trunk bus ring, {n_rotors} taps")

    tap_len = 0.08 + hub_r_m * 0.3
    for k in range(n_rotors):
        add(f"trunk-tap-{k+1}", "feed", "trunk-ring", f"esc-{k+1}",
            hover_motor_a * 1.05, max_motor_a * 1.05, tap_len, 2, 6.0, True,
            0.15, None, f"tap from trunk to arm {k+1}")
        add(f"phase-{k+1}", "phase", f"esc-{k+1}", f"motor-{k+1}",
            hover_motor_a, max_motor_a, 0.08, 3, 5.0, False, 0.15,
            "bullet-4mm" if max_motor_a > 25 else "bullet-3.5mm",
            "shortest possible; flat triplet against arm")


def _distributed_power_nets(add, n_rotors, hover_motor_a, max_motor_a,
                            hover_bus_a, max_bus_a, feed_len, hub_r_m):
    import math
    arm_spacing_m = 2 * math.pi * hub_r_m / max(n_rotors, 1)
    trunk_len = arm_spacing_m * n_rotors

    add("dist-trunk", "feed", "PDB", "dist-ring",
        hover_bus_a, max_bus_a, trunk_len, 2, 8.0, True, 0.25,
        None, f"distribution trunk, {n_rotors} power modules")

    for k in range(n_rotors):
        pm_len = 0.06 + hub_r_m * 0.2
        add(f"pm-feed-{k+1}", "feed", "dist-ring", f"pm-{k+1}",
            hover_motor_a * 1.05, max_motor_a * 1.05, pm_len, 2, 6.0, True,
            0.10, None, f"power module {k+1} input from trunk")
        add(f"esc-feed-{k+1}", "feed", f"pm-{k+1}", f"esc-{k+1}",
            hover_motor_a * 1.05, max_motor_a * 1.05, feed_len * 0.7, 2, 6.0,
            True, 0.10, None, f"regulated feed from pm-{k+1} to esc-{k+1}")
        add(f"phase-{k+1}", "phase", f"esc-{k+1}", f"motor-{k+1}",
            hover_motor_a, max_motor_a, 0.08, 3, 5.0, False, 0.15,
            "bullet-4mm" if max_motor_a > 25 else "bullet-3.5mm",
            "shortest possible; flat triplet against arm")


def synthesize_harness(
    design: Design, db, *, topology: str = "star",
) -> tuple[HarnessDesign, ElectricalSummary]:
    if topology not in TOPOLOGIES:
        raise ValueError(
            f"unknown topology '{topology}'; available: {', '.join(TOPOLOGIES)}"
        )

    s = design.sizing
    v_bus = s.hover_hot_high.bus_voltage.q.to("V").magnitude
    n_rotors = s.n_rotors
    hover_bus_a = s.hover_hot_high.bus_current.q.to("A").magnitude
    max_bus_a = s.max_continuous.bus_current.q.to("A").magnitude
    hover_motor_a = s.hover_hot_high.motor_current.q.to("A").magnitude
    max_motor_a = s.max_continuous.motor_current.q.to("A").magnitude

    boom_len_m = float(design.template_params.get("boom_length_mm",
                       design.template_params.get("arm_length_mm", 200.0))) / 1000.0
    hub_r_m = float(design.template_params.get("hub_radius_mm", 60.0)) / 1000.0
    feed_len = hub_r_m + boom_len_m * 0.92

    battery = db.get(design.selection("battery").component_id)
    dv_budget_total = 0.02 * v_bus
    harness = HarnessDesign(bus_voltage_v=v_bus, topology=topology)

    def add(name, kind, a, b, sustained, peak, length, conductors, sep_mm,
            twisted, dv_share, preferred_conn=None, notes=""):
        wire = rules.pick_wire(
            sustained_a=sustained, peak_a=peak,
            length_m=length * (2 if conductors == 2 else 1),
            dv_budget_v=dv_budget_total * dv_share,
        )
        conn = rules.pick_connector(peak, preferred_conn)
        pitch = rules.TWIST_PITCH_MM.get(kind, 25.0)
        residual = rules.TWIST_RESIDUAL if twisted else 1.0
        moment = magnetics.loop_moment(
            qty(sustained, "A"), qty(sep_mm / 1000.0 * residual, "m"), qty(length, "m")
        ).magnitude
        dv = peak * wire.r_mohm_per_m * 1e-3 * length * (2 if conductors == 2 else 1)
        mass = wire.g_per_m * length * conductors + conn.mass_g * 2
        harness.nets.append(
            Net(
                name=name, kind=kind, from_node=a, to_node=b,
                current_sustained_a=sustained, current_peak_a=peak,
                length_m=round(length, 3), conductors=conductors, awg=wire.awg,
                connector=conn.name, twisted=twisted, separation_mm=sep_mm,
                loop_moment_am2=moment, dv_v=round(dv, 3), mass_g=round(mass, 1),
                notes=notes or (f"twist 1 turn/{pitch:.0f} mm" if twisted else ""),
            )
        )

    series = design.selection("battery").qty
    if series > 1:
        add("batt-series-link", "mains", "battery-1", "battery-2",
            hover_bus_a, max_bus_a, 0.15, 2, 8.0, True, 0.10,
            battery.connector or "AS150U",
            "keyed series harness; reverse connection mechanically impossible")
    add("mains", "mains", "battery", "power-module/PDB",
        hover_bus_a, max_bus_a, 0.35, 2, 8.0, True, 0.25,
        battery.connector or None, "length minimized; anti-spark")

    if topology == "star":
        _star_power_nets(add, n_rotors, hover_motor_a, max_motor_a, feed_len)
    elif topology == "trunk":
        _trunk_power_nets(add, n_rotors, hover_motor_a, max_motor_a,
                          hover_bus_a, max_bus_a, feed_len, hub_r_m)
    else:
        _distributed_power_nets(add, n_rotors, hover_motor_a, max_motor_a,
                                hover_bus_a, max_bus_a, feed_len, hub_r_m)

    add("fc-power", "aux", "power-module/PDB", "fc", 0.8, 1.5, 0.15, 2, 3.0,
        True, 0.05, "JST-GH", "sense + redundant 5V")
    add("gnss-mast", "signal", "fc", "gnss", 0.2, 0.3, 0.25, 4, 2.0, True, 0.05,
        "JST-GH", ">= one arm-width from power bundles")
    add("radio", "signal", "fc", "radio", 0.5, 1.0, 0.15, 4, 2.0, True, 0.05,
        "JST-GH")
    for role in ("gnss2", "lidar"):
        try:
            design.selection(role)
        except KeyError:
            continue
        add(role, "signal", "fc", role, 0.2, 0.4, 0.20, 4, 2.0, True, 0.05,
            "JST-GH")
    add("esc-signal", "signal", "fc", "esc-1..n", 0.05, 0.1,
        feed_len, n_rotors + 1, 2.0, True, 0.05, "JST-GH",
        "DShot + telemetry, twisted with ground")

    # connector derating and fuse recommendations
    for n in harness.nets:
        harness.derating.append(
            check_connector_derating(n.name, n.connector, n.current_peak_a)
        )
        if n.kind in ("mains", "feed"):
            harness.fuse_recs.append(
                (n.name, fuse_for(n.current_sustained_a, n.current_peak_a))
            )
    derate_fails = [d for d in harness.derating if not d.ok]
    for df in derate_fails:
        harness.warnings.append(
            f"connector {df.connector} on {df.net_name} at {df.utilisation:.0%} "
            f"of derated capacity ({df.peak_a:.1f} A peak vs "
            f"{df.rating_a * 0.80:.0f} A derated)"
        )

    shield_checks = rules.check_shielding(harness.nets)
    for sc in shield_checks:
        if not sc.ok:
            harness.warnings.append(
                f"signal net '{sc.signal_net}' shares routing with "
                f"'{sc.parallel_power_net}' ({sc.power_current_a:.1f} A peak) "
                f"— shielding recommended"
            )

    # loop-area ledger -> field at the sensor (worst-case axial superposition)
    harness.loop_total_am2 = sum(n.loop_moment_am2 for n in harness.nets)
    b_nt = None
    if design.mission.constraints.magnetic_clean:
        so = design.mission.payload.standoff
        standoff = so.q if so is not None else qty(4, "m")
        entries = [
            (n.name, qty(n.loop_moment_am2, "A*m^2"), None) for n in harness.nets
        ]
        # motor leakage dipoles from the DB (measured or class prior)
        motor = db.get(design.selection("motor").component_id)
        if motor.ext_field_dipole is not None:
            for k in range(n_rotors):
                entries.append(
                    (f"motor-{k+1} leakage", motor.ext_field_dipole.q, None)
                )
        total_q, rows = magnetics.ledger_field(entries, standoff)
        b_nt = total_q.magnitude
        harness.ledger_rows = rows  # attached for the report
    harness.b_at_sensor_nt = b_nt
    harness.mass_g = round(sum(n.mass_g for n in harness.nets) + 60.0, 1)  # +PDB copper

    prior_g = 0.0
    for item in design.mass_ledger:
        if item.category == "harness":
            prior_g = item.mass.q.to("g").magnitude
    if prior_g and abs(harness.mass_g - prior_g) / prior_g > 0.5:
        harness.warnings.append(
            f"synthesized harness mass {harness.mass_g:.0f} g deviates >50% from "
            f"ledger prior {prior_g:.0f} g; update the template prior via L8"
        )

    summary = ElectricalSummary(
        bus_voltage_nom=qty(battery.v_nominal * series, "V"),
        net_count=len(harness.nets),
        harness_mass_est=qty(harness.mass_g, "g"),
        loop_dipole_total=qty(harness.loop_total_am2, "A*m^2"),
        b_at_sensor=qty(b_nt, "nT") if b_nt is not None else None,
    )
    return harness, summary
