"""Design report: requirement-vs-achieved, gate results, budgets, provenance audit.

Engine-owned numbers only; prose slots are deliberately terse (the LLM drafting
path of §5 may wrap this later — it can never alter the numbers)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from droneforge.artifacts.common import html_page, table, write_text
from droneforge.core.design import Design
from droneforge.verify.gates import GateReport


def _achieved_map(design: Design, gates: GateReport) -> dict[str, str]:
    s = design.sizing
    g2 = next(r for r in gates.results if r.id == "G2")
    out = {
        "REQ-PAY-001": str(design.mission.payload.mass),
        "REQ-PAY-002": str(design.mission.payload.power),
        "REQ-PRF-001": f"{s.endurance.q.to('min').magnitude:.1f} min",
        "REQ-PWR-001": f"{g2.details.get('hover_throttle', 0):.0%}",
        "REQ-PWR-009": f"{s.tip_speed.q.to('m/s').magnitude:.0f} m/s",
        "REQ-MAS-001": f"{s.mtow.q.to('kg').magnitude:.2f} kg",
        "REQ-ENV-004": f"{s.rho_design.q.magnitude:.3f} kg/m^3 (used)",
    }
    if design.electrical and design.electrical.b_at_sensor is not None:
        out["REQ-MAG-001"] = f"{design.electrical.b_at_sensor.q.magnitude:.3f} nT (pre-margin)"
    if design.mission.speeds:
        line_km = (s.endurance.q.to("min").magnitude * 60.0
                   * design.mission.speeds.survey.q.to("m/s").magnitude / 1000.0)
        out["REQ-PRF-003"] = f"{line_km:.1f} km"
    return out


def _measured_section(design: Design, testlog) -> str:
    """Correlation tables for every card benched against THIS design."""
    if testlog is None:
        return ""
    latest = testlog.latest(design.design_hash())
    if not latest:
        return ""
    blocks = []
    for card_id in sorted(latest):
        e = latest[card_id]
        rows = [[r.name, f"{r.predicted:g}", f"{r.measured:g}",
                 f"{r.delta_pct:+.1f}%", f"±{r.band_pct:g}%",
                 "OK" if r.ok else "OUT OF BAND"]
                for r in e.correlation]
        cls = ["" if r.ok else "p0" for r in e.correlation]
        verdict = "in band" if e.verdict == "pass" else "OUT OF BAND"
        meta_parts = [f"{card_id} — {e.rig}", verdict, e.recorded_utc]
        if e.operator:
            meta_parts.append(e.operator)
        if getattr(e, "calibration_date", None):
            meta_parts.append(f"cal {e.calibration_date}")
        if getattr(e, "calibration_ref", None):
            meta_parts.append(f"ref {e.calibration_ref}")
        if getattr(e, "environment", None):
            meta_parts.append(e.environment)
        blocks.append(
            f"<h3>{' · '.join(meta_parts)}</h3>"
            + table(["Axis", "Predicted", "Measured", "Δ", "Band", ""],
                    rows, cls)
        )
    return (
        "<h2>Measured results — this design</h2>"
        "<p class='small'>Latest testlog entry per card for this design "
        "hash. Out-of-band rows mean the model or the build is off — "
        "never the log.</p>" + "".join(blocks)
    )


def _accuracy_trend_section(design: Design, testlog) -> str:
    if testlog is None:
        return ""
    from droneforge.artifacts.correlation import accuracy_trend

    snapshots = accuracy_trend(testlog, design.design_hash())
    if not snapshots:
        return ""
    from droneforge.artifacts.charts import accuracy_trend_svg

    chart = accuracy_trend_svg(snapshots)
    rows = [
        [s.recorded_utc[:19], s.card_id, s.rig, str(s.n_axes),
         f"{s.mean_abs_error_pct:.1f}%", f"{s.max_abs_error_pct:.1f}%",
         "yes" if s.all_in_band else "<span class='fail'>no</span>"]
        for s in snapshots
    ]
    return (
        "<h2>Accuracy trend</h2>"
        "<p class='small'>Prediction error over time as bench/flight data "
        "accumulates. Decreasing error = the test loop is improving the model. "
        "Out-of-band entries (red ring) mean the build or model needs attention.</p>"
        + chart
        + table(["Time", "Card", "Rig", "Axes", "MAE", "Max |Δ|", "In band"],
                rows)
    )


def _supply_chain_section(supply_chain) -> str:
    if not supply_chain:
        return ""
    rows, cls = [], []
    singles = 0
    for r in supply_chain:
        if r.feasible:
            alt = r.alternative_id or "(same)"
            end_d = f"{r.endurance_delta_min:+.1f} min" if r.endurance_delta_min else "—"
            mass_d = f"{r.mass_delta_kg:+.2f} kg" if r.mass_delta_kg else "—"
            cost_d = f"${r.cost_delta_usd:+.0f}" if r.cost_delta_usd else "—"
            rows.append([r.role, r.excluded_id, "OK", alt, end_d, mass_d, cost_d])
            cls.append("")
        else:
            rows.append([r.role, r.excluded_id, "SINGLE SOURCE", "—", "—", "—", "—"])
            cls.append("p0")
            singles += 1
    note = (f" <b>{singles} single-source component(s)</b> — "
            "procurement risk." if singles else "")
    return (
        "<h2>Supply chain risk</h2>"
        "<p class='small'>Each selected component excluded and re-searched. "
        f"Deltas show the best alternative's impact on the design.{note}</p>"
        + table(["Role", "Component", "Status", "Alternative",
                 "Endurance Δ", "Mass Δ", "Cost Δ"], rows, cls)
    )


def build_report(design: Design, db, gates: GateReport, out_dir: Path,
                 created_utc: str, testlog=None, waivers=None,
                 search_result=None, sensitivity=None,
                 scenarios=None, supply_chain=None) -> list[Path]:
    s = design.sizing
    achieved = _achieved_map(design, gates)

    req_rows, req_cls = [], []
    for r in design.requirements.requirements:
        req_rows.append([
            r.id, r.category.value, r.name, r.describe(),
            achieved.get(r.id, "—"),
            r.source or "—",
            r.derivation or r.rationale,
        ])
        req_cls.append("")

    gate_rows, gate_cls = [], []
    for g in gates.results:
        reqs_col = ", ".join(g.requirement_ids) if g.requirement_ids else "—"
        gate_rows.append([
            g.id, g.name,
            f"<span class='{g.status.lower()}'>{g.status}</span>",
            reqs_col,
            "<br>".join(g.margins), "<br>".join(g.deltas) or "—",
            g.provenance_floor,
        ])
        gate_cls.append("")

    check_rows, check_cls = [], []
    for g in gates.results:
        for c in g.checks:
            tag = "pass" if c.passed else "fail"
            sev = "" if c.severity == "blocker" else f" ({c.severity})"
            check_rows.append([
                g.id,
                c.name + sev,
                ", ".join(c.requirement_ids) or "—",
                f"<span class='{tag}'>{tag.upper()}</span>",
                c.measured, c.limit, c.margin,
            ])
            check_cls.append("" if c.passed else "p0")

    by_cat = defaultdict(float)
    for i in design.mass_ledger:
        by_cat[i.category] += i.mass.q.to("g").magnitude
    mass_rows = [[c, f"{m:.0f} g", f"{m / (s.mtow.q.to('g').magnitude):.1%}"]
                 for c, m in sorted(by_cat.items(), key=lambda kv: -kv[1])]
    mass_rows.append(["<b>total</b>", f"<b>{sum(by_cat.values()):.0f} g</b>",
                      f"vs MTOW {s.mtow.q.to('g').magnitude:.0f} g"])

    ops = [s.hover, s.hover_hot_high, s.max_continuous] + (
        [s.motor_out] if s.motor_out else []
    )
    op_rows = [[
        o.name, f"{o.thrust_per_rotor.q.to('N').magnitude:.1f} N",
        f"{o.rotor_speed.q.to('rpm').magnitude:.0f}",
        f"{o.motor_current.q.to('A').magnitude:.1f} A",
        f"{o.bus_current.q.to('A').magnitude:.1f} A",
        f"{o.electrical_power.q.to('W').magnitude:.0f} W",
        f"{o.throttle:.0%}", f"{o.c_rate:.1f}C",
    ] for o in ops]

    # provenance audit over the parameters the chain actually consumed
    from droneforge.verify.recompute import audit_provenance

    p0_hotspots = [
        [e["component"], e["param"], e["value"], e["source"]]
        for e in audit_provenance(design, db) if e["provenance"] == "P0"
    ]

    from droneforge.core.testlog import TestLog
    from droneforge.verify.recompute import build_coverage_matrix

    testlog_for_matrix = testlog if testlog else TestLog()
    matrix = build_coverage_matrix(design, gates=gates, testlog=testlog_for_matrix)
    METHOD_LABEL = {
        "analysis": "A", "test": "T", "analysis+test": "A+T",
        "simulation": "S", "open": "—",
    }
    cov_rows, cov_cls = [], []
    for e in matrix.entries:
        cov_rows.append([
            e.req_id, e.name, e.category,
            METHOD_LABEL.get(e.method, e.method),
            ", ".join(e.gates) or "—",
            ", ".join(e.cards) or "—",
            e.card_status or "—",
            e.margin or "—",
        ])
        cov_cls.append("p0" if e.method == "open" else "")
    coverage_section = (
        "<h2>Verification coverage matrix</h2>"
        "<p class='small'>A = analysis (gate), T = test (bench/flight card), "
        "S = simulation (SITL), A+T = both analysis and test. "
        f"Coverage: {matrix.coverage_pct:.0f}% "
        f"({matrix.total - matrix.by_method.get('open', 0)}/{matrix.total}).</p>"
        + table(["ID", "Requirement", "Category", "Method", "Gates",
                 "Cards", "Card status", "Margin"],
                cov_rows, cov_cls)
    )

    waiver_section = ""
    if waivers and waivers.active():
        waiver_rows = [
            [w.id, w.gate_id, w.check_name or "(gate)", w.reviewer,
             w.rationale, w.conditions or "—",
             w.expires_utc or "none"]
            for w in waivers.active()
        ]
        waiver_section = (
            "<h2>Active waivers</h2>"
            "<p class='small'>Waivers are formal risk acceptances. A waived "
            "gate check passes with severity 'waived' instead of blocking "
            "artifacts.</p>"
            + table(["ID", "Gate", "Check", "Reviewer", "Rationale",
                     "Conditions", "Expires"], waiver_rows, ["p0"] * len(waiver_rows))
        )

    margin_rows, margin_cls = [], []
    for g in gates.results:
        for c in g.checks:
            if c.margin and c.passed:
                margin_rows.append([g.id, c.name, c.measured, c.limit, c.margin,
                                    ", ".join(c.requirement_ids) or "—"])
                margin_cls.append("")
    margin_rows.sort(key=lambda r: r[4])

    margin_chart_svg = ""
    try:
        from droneforge.artifacts.charts import compute_margins, margin_waterfall_svg
        design_margins = compute_margins(design, db)
        margin_chart_svg = margin_waterfall_svg(design_margins)
    except Exception:
        pass

    trade_section = ""
    if search_result or sensitivity or scenarios:
        from droneforge.artifacts.charts import (
            mass_donut_svg,
            pareto_scatter_svg,
            scenario_bars_svg,
            sensitivity_tornado_svg,
        )

        trade_section = "<h2>Trade study charts</h2>"
        if search_result:
            trade_section += (
                "<h3>Pareto front — endurance vs mass</h3>"
                + pareto_scatter_svg(search_result, "mtow_kg", "endurance_min",
                                     "MTOW (kg)", "Endurance (min)")
                + "<h3>Pareto front — endurance vs cost</h3>"
                + pareto_scatter_svg(search_result, "cost_usd", "endurance_min",
                                     "System cost ($)", "Endurance (min)")
            )
        trade_section += (
            "<h3>Mass budget</h3>"
            + mass_donut_svg(design)
        )
        if sensitivity:
            trade_section += (
                "<h3>Sensitivity — endurance</h3>"
                + sensitivity_tornado_svg(sensitivity)
                + "<h3>Sensitivity — hover throttle</h3>"
                + sensitivity_tornado_svg(sensitivity, metric="hover_throttle",
                                          metric_label="Hover throttle (fraction)")
            )
        if scenarios:
            trade_section += (
                "<h3>Scenario comparison — endurance</h3>"
                + scenario_bars_svg(scenarios)
            )

    body = (
        "<h2>Vehicle</h2>"
        + table(["", ""], [
            ["Template", f"{design.template} v{design.template_version}"],
            ["Configuration", f"{s.n_rotors} rotors · wheelbase "
             f"{design.template_params.get('wheelbase_mm', '?')} mm"],
            ["MTOW", f"{s.mtow.q.to('kg').magnitude:.2f} kg"],
            ["Hover power (design density)",
             f"{s.hover_hot_high.electrical_power.q.to('W').magnitude:.0f} W"],
            ["Hover efficiency", f"{s.hover_efficiency.q.magnitude:.1f} gf/W"],
            ["Endurance (design point)", f"{s.endurance.q.to('min').magnitude:.1f} min"],
            ["Disc loading", f"{s.disc_loading.q.magnitude:.0f} N/m²"],
            ["System cost", f"${s.cost_usd:,.0f}"],
        ])
        + "<h2>Requirement vs achieved</h2>"
        + table(["ID", "Category", "Requirement", "Target", "Achieved", "Source", "Derivation"],
                req_rows, req_cls)
        + "<h2>Verification gates</h2>"
        + table(["Gate", "Name", "Status", "Requirements", "Margins", "Deltas", "Prov floor"],
                gate_rows, gate_cls)
        + "<h2>Gate checks — structured margins</h2>"
        + "<p class='small'>Each sub-check within a gate, with measured values, "
        "limits, and margins. Failed checks are highlighted.</p>"
        + table(["Gate", "Check", "Requirement", "Status", "Measured", "Limit", "Margin"],
                check_rows, check_cls)
        + "<h2>Margin waterfall</h2>"
        + "<p class='small'>All passing gate checks sorted by tightest margin "
        "first. The tightest margins are the design's weakest links and "
        "should be priorities for bench validation.</p>"
        + (margin_chart_svg if margin_chart_svg else "")
        + table(["Gate", "Check", "Measured", "Limit", "Margin", "Requirement"],
                margin_rows, margin_cls)
        + trade_section
        + waiver_section
        + coverage_section
        + _supply_chain_section(supply_chain)
        + "<h2>Mass budget</h2>" + table(["Category", "Mass", "Share"], mass_rows)
        + "<h2>Operating points</h2>"
        + table(["Point", "T/rotor", "RPM", "I motor", "I bus", "P elec",
                 "duty", "C-rate"], op_rows)
        + "<h2>Provenance audit — P0 hotspots</h2>"
        + "<p class='small'>Every number below is a datasheet claim or class "
        "prior. Bench them first (cards B1/B2); the ingest pipeline upgrades "
        "them to P2 and re-gates the design.</p>"
        + table(["Component", "Parameter", "Value", "Source"], p0_hotspots,
                ["p0"] * len(p0_hotspots))
        + _measured_section(design, testlog)
        + _accuracy_trend_section(design, testlog)
    )
    path = out_dir / "report" / "design_report.html"
    write_text(path, html_page(
        f"Design report — {design.project}", body,
        f"design {design.design_hash()} · {design.generator} · compiled {created_utc} · "
        f"DB {design.db_snapshot[:23]}",
    ))
    return [path]
