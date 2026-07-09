"""SITL scenario report: persisted artifact from gate G8 virtual flight results."""

from __future__ import annotations

from pathlib import Path

from droneforge.artifacts.common import html_page, table, write_text
from droneforge.core.design import Design
from droneforge.verify.gates import GateReport


def build_sitl_report(
    design: Design, gate_report: GateReport, out_dir: Path,
) -> list[Path]:
    """Generate an HTML report from SITL scenario results in G8."""
    g8 = next((r for r in gate_report.results if r.id == "G8"), None)
    if g8 is None:
        return []

    body_parts = []

    # Design recap
    s = design.sizing
    body_parts.append("<h2>Design parameters</h2>")
    body_parts.append(table(
        ["Parameter", "Value"],
        [
            ["Project", design.project],
            ["Rotors", str(s.n_rotors)],
            ["MTOW", f"{s.mtow.q.to('kg').magnitude:.3f} kg"],
            ["Design altitude",
             f"{design.mission.environment.altitude_max.q.to('m').magnitude:.0f} m"],
            ["Design wind",
             f"{design.mission.environment.wind.q.to('m/s').magnitude:.1f} m/s"],
            ["Template", design.template],
        ],
    ))

    # Overall status
    status_class = "pass" if g8.status == "PASS" else (
        "skip" if g8.status == "SKIP" else "fail"
    )
    body_parts.append(
        f"<h2>Overall: <span class='{status_class}'>{g8.status}</span></h2>"
    )

    # Scenario summary table
    if g8.checks:
        summary_rows = []
        summary_cls = []
        for c in g8.checks:
            status_str = (
                "<span class='pass'>PASS</span>" if c.passed
                else "<span class='fail'>FAIL</span>"
            )
            summary_rows.append([c.name, status_str, c.severity, c.detail or ""])
            summary_cls.append("" if c.passed else "p0")
        body_parts.append("<h2>Scenario results</h2>")
        body_parts.append(table(
            ["Scenario", "Status", "Severity", "Detail"],
            summary_rows, summary_cls,
        ))

    # Margins
    if g8.margins:
        body_parts.append("<h2>Flight margins</h2><ul>")
        for m in g8.margins:
            body_parts.append(f"<li>{m}</li>")
        body_parts.append("</ul>")

    # Deltas (failures)
    if g8.deltas:
        body_parts.append("<h2>Failure details</h2><ul>")
        for d in g8.deltas:
            body_parts.append(f"<li class='fail'>{d}</li>")
        body_parts.append("</ul>")

    # Provenance
    body_parts.append(
        f"<p class='small'>Provenance floor: {g8.provenance_floor} · "
        f"Design hash: <code>{gate_report.design_hash[:24]}</code></p>"
    )

    body = "\n".join(body_parts)
    path = out_dir / "sitl" / "sitl_report.html"
    write_text(path, html_page(
        f"SITL report — {design.project}", body,
        f"gate G8 · design {gate_report.design_hash[:24]}",
    ))
    return [path]
