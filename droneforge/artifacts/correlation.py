"""Standalone correlation report: predicted vs measured across all bench/flight data.

Complements the design report's measured-results section with a dedicated
artifact that includes provenance burn-down, per-rig correlation tables,
delta bar charts (inline SVG), upgrade audit trail, and accuracy trend.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from droneforge.artifacts.common import html_page, table, write_text
from droneforge.core.design import Design
from droneforge.core.testlog import TestLog
from droneforge.verify.recompute import audit_provenance


@dataclass
class AccuracySnapshot:
    """One accuracy measurement from a single testlog entry."""
    recorded_utc: str
    card_id: str
    n_axes: int
    mean_abs_error_pct: float
    max_abs_error_pct: float
    all_in_band: bool
    rig: str


def accuracy_trend(log: TestLog, design_hash: str | None = None) -> list[AccuracySnapshot]:
    """Compute per-entry accuracy snapshots from the testlog.

    Returns snapshots in chronological order (append order). If design_hash
    is given, only entries for that design are included.
    """
    snapshots: list[AccuracySnapshot] = []
    for entry in log.entries:
        if design_hash and entry.design_hash != design_hash:
            continue
        if not entry.correlation:
            continue
        errors = [abs(c.delta_pct) for c in entry.correlation]
        snapshots.append(AccuracySnapshot(
            recorded_utc=entry.recorded_utc,
            card_id=entry.card_id,
            n_axes=len(errors),
            mean_abs_error_pct=round(sum(errors) / len(errors), 2),
            max_abs_error_pct=round(max(errors), 2),
            all_in_band=all(c.ok for c in entry.correlation),
            rig=entry.rig,
        ))
    return snapshots


def check_regression(snapshots: list[AccuracySnapshot]) -> str | None:
    """Warn if the latest entry regressed accuracy vs the historical mean.

    Returns a warning string, or None if no regression detected.
    """
    if len(snapshots) < 2:
        return None
    prior = snapshots[:-1]
    latest = snapshots[-1]
    prior_mean = sum(s.mean_abs_error_pct for s in prior) / len(prior)
    if latest.mean_abs_error_pct > prior_mean * 1.5 and latest.mean_abs_error_pct > 5.0:
        return (
            f"accuracy regression: latest {latest.card_id} MAE "
            f"{latest.mean_abs_error_pct:.1f}% vs historical "
            f"{prior_mean:.1f}% (>{prior_mean * 1.5:.1f}% threshold)"
        )
    return None


def _bar_chart_svg(axes: list[dict], width: int = 700, bar_h: int = 22) -> str:
    if not axes:
        return ""
    margin_l, margin_r = 180, 40
    chart_w = width - margin_l - margin_r
    max_abs = max(abs(a["delta_pct"]) for a in axes)
    scale = max(max_abs, 5.0)
    height = len(axes) * (bar_h + 6) + 30
    mid_x = margin_l + chart_w // 2

    lines = [
        f"<svg viewBox='0 0 {width} {height}' xmlns='http://www.w3.org/2000/svg'"
        f" style='font:12px sans-serif; max-width:{width}px'>",
        f"<line x1='{mid_x}' y1='10' x2='{mid_x}' y2='{height - 20}'"
        " stroke='#94a3b8' stroke-dasharray='4'/>",
    ]
    for i, a in enumerate(axes):
        y = 14 + i * (bar_h + 6)
        label = f"{a['card']} / {a['axis']}"
        d = a["delta_pct"]
        bw = abs(d) / scale * (chart_w // 2)
        x = mid_x - bw if d < 0 else mid_x
        color = "#22c55e" if a["in_band"] else "#ef4444"
        lines.append(
            f"<text x='{margin_l - 6}' y='{y + bar_h // 2 + 4}'"
            f" text-anchor='end' fill='#475569'>{label}</text>"
        )
        lines.append(
            f"<rect x='{x:.0f}' y='{y}' width='{bw:.0f}' height='{bar_h}'"
            f" rx='3' fill='{color}' opacity='0.8'/>"
        )
        lines.append(
            f"<text x='{x + bw + 4 if d >= 0 else x - 4:.0f}' y='{y + bar_h // 2 + 4}'"
            f" text-anchor='{'start' if d >= 0 else 'end'}'"
            f" fill='#334155' font-size='11'>{d:+.1f}%</text>"
        )
    lines.append(
        f"<text x='{mid_x}' y='{height - 4}' text-anchor='middle'"
        " fill='#64748b' font-size='10'>0%</text>"
    )
    lines.append("</svg>")
    return "\n".join(lines)


def _prov_summary_svg(counts: dict[str, int], width: int = 400) -> str:
    total = sum(counts.values())
    if total == 0:
        return "<p>No chain parameters found.</p>"
    colors = {"P0": "#f59e0b", "P1": "#eab308", "P2": "#22c55e", "P3": "#0ea5e9"}
    bar_h = 28
    lines = [
        f"<svg viewBox='0 0 {width} {bar_h + 30}' xmlns='http://www.w3.org/2000/svg'"
        f" style='font:12px sans-serif; max-width:{width}px'>",
    ]
    x = 0
    for p in ("P0", "P1", "P2", "P3"):
        n = counts.get(p, 0)
        if n == 0:
            continue
        w = n / total * width
        lines.append(
            f"<rect x='{x:.0f}' y='0' width='{w:.0f}' height='{bar_h}'"
            f" fill='{colors[p]}' rx='2'/>"
        )
        if w > 30:
            lines.append(
                f"<text x='{x + w / 2:.0f}' y='{bar_h // 2 + 5}'"
                f" text-anchor='middle' fill='white' font-weight='600'>"
                f"{p}: {n}</text>"
            )
        x += w
    lines.append("</svg>")
    return "\n".join(lines)


def build_correlation_report(
    design: Design, db, out_dir: Path, testlog: TestLog | None = None,
) -> list[Path]:
    all_prov = audit_provenance(design, db)
    prov_counts: dict[str, int] = {}
    for e in all_prov:
        p = e["provenance"]
        prov_counts[p] = prov_counts.get(p, 0) + 1

    if testlog is None:
        testlog = TestLog()
    latest = testlog.latest(design.design_hash())

    all_corr: list[dict] = []
    for card_id in sorted(latest):
        entry = latest[card_id]
        for cr in entry.correlation:
            all_corr.append({
                "card": card_id, "axis": cr.name,
                "predicted": cr.predicted, "measured": cr.measured,
                "delta_pct": cr.delta_pct, "band_pct": cr.band_pct,
                "in_band": cr.ok,
            })

    out_of_band = [c for c in all_corr if not c["in_band"]]
    mean_abs_err = (
        sum(abs(c["delta_pct"]) for c in all_corr) / len(all_corr)
        if all_corr else 0
    )

    prov_bar = _prov_summary_svg(prov_counts)
    total_params = sum(prov_counts.values())
    p0_n = prov_counts.get("P0", 0)
    p2_n = prov_counts.get("P2", 0) + prov_counts.get("P3", 0)

    body_parts = [
        "<h2>Provenance burn-down</h2>",
        f"<p>{total_params} chain parameters: "
        f"<b>{p0_n} at P0</b> (datasheet), {p2_n} at P2+ (bench-verified).</p>",
        prov_bar,
    ]

    if all_corr:
        corr_rows = [
            [c["card"], c["axis"], f"{c['predicted']:g}", f"{c['measured']:g}",
             f"{c['delta_pct']:+.1f}%", f"±{c['band_pct']:g}%",
             "<span class='pass'>OK</span>" if c["in_band"]
             else "<span class='fail'>OUT</span>"]
            for c in all_corr
        ]
        corr_cls = ["" if c["in_band"] else "p0" for c in all_corr]

        body_parts += [
            "<h2>Correlation axes</h2>",
            f"<p>{len(all_corr)} axes · "
            f"mean |Δ| {mean_abs_err:.1f}% · "
            f"{len(out_of_band)} out of band</p>",
            table(["Card", "Axis", "Predicted", "Measured", "Δ", "Band", ""],
                  corr_rows, corr_cls),
            "<h2>Delta chart</h2>",
            _bar_chart_svg(all_corr),
        ]
    else:
        body_parts.append(
            "<h2>Correlation axes</h2>"
            "<p class='small'>No bench/flight data yet — run test cards to populate.</p>"
        )

    snapshots = accuracy_trend(testlog, design.design_hash())
    if snapshots:
        from droneforge.artifacts.charts import accuracy_trend_svg
        trend_chart = accuracy_trend_svg(snapshots)
        regression = check_regression(snapshots)
        trend_rows = [
            [s.recorded_utc[:19], s.card_id, s.rig, str(s.n_axes),
             f"{s.mean_abs_error_pct:.1f}%", f"{s.max_abs_error_pct:.1f}%",
             "<span class='pass'>yes</span>" if s.all_in_band
             else "<span class='fail'>no</span>"]
            for s in snapshots
        ]
        trend_cls = ["" if s.all_in_band else "p0" for s in snapshots]
        body_parts += [
            "<h2>Accuracy trend</h2>",
            "<p class='small'>Mean absolute prediction error per test entry. "
            "Decreasing trend = model improving with bench data. "
            "Out-of-band entries are circled in red.</p>",
        ]
        if regression:
            body_parts.append(
                f"<p class='p0' style='padding:6px'><b>Warning:</b> {regression}</p>"
            )
        if trend_chart:
            body_parts.append(trend_chart)
        body_parts.append(
            table(["Time", "Card", "Rig", "Axes", "MAE", "Max |Δ|", "In band"],
                  trend_rows, trend_cls)
        )

    # P0 hotspots
    p0_items = [e for e in all_prov if e["provenance"] == "P0"]
    if p0_items:
        p0_rows = [[e["component"], e["param"], e["value"], e["source"]]
                    for e in p0_items]
        body_parts += [
            "<h2>P0 hotspots — bench these first</h2>",
            table(["Component", "Parameter", "Value", "Source"],
                  p0_rows, ["p0"] * len(p0_rows)),
        ]

    # Upgrade audit trail
    upgrade_entries = db.upgrade_log()
    if upgrade_entries:
        upg_rows = [
            [u["component_id"], u["param"],
             f"{u['old_provenance']} → {u['new_provenance']}",
             f"{u['old_magnitude']:g} → {u['new_magnitude']:g} {u['unit']}",
             u["source"] or "—", u["upgraded_utc"][:19]]
            for u in upgrade_entries
        ]
        body_parts += [
            "<h2>Upgrade audit trail</h2>",
            "<p class='small'>Every parameter upgrade recorded by the DB.</p>",
            table(["Component", "Param", "Provenance", "Value", "Source", "When"],
                  upg_rows),
        ]

    body = "\n".join(body_parts)
    path = out_dir / "correlation" / "correlation_report.html"
    write_text(path, html_page(
        f"Correlation report — {design.project}", body,
        f"design {design.design_hash()[:23]}",
    ))
    return [path]
