"""BOM artifact: purchasable parts + build items, availability-checked (§4.8)."""

from __future__ import annotations

from pathlib import Path

from droneforge.artifacts.common import html_page, table, write_csv, write_text
from droneforge.core.design import Design
from droneforge.templates import get_template
from droneforge.verify.recompute import rebuild_context

ROLE_LABEL = {
    "motor": "Propulsion", "esc": "Propulsion", "prop": "Propulsion",
    "battery": "Power", "power_module": "Power", "fc": "Avionics",
    "gnss": "Avionics", "gnss2": "Avionics", "radio": "Avionics",
    "lidar": "Avionics", "tow": "Payload systems", "tube_boom": "Structure",
}


def build_bom(design: Design, db, out_dir: Path) -> list[Path]:
    template = get_template(design.template)
    ctx = rebuild_context(design, db)
    fit = template.size(ctx, design.requirements, db)

    rows, html_rows, classes = [], [], []
    total = 0.0
    for sel in design.selections:
        comp = db.get(sel.component_id)
        unit = comp.cost_usd or 0.0
        ext = unit * sel.qty
        total += ext
        status_note = "" if comp.status == "active" else f" [{comp.status.upper()}]"
        rows.append([
            ROLE_LABEL.get(sel.role, sel.role), sel.role, comp.manufacturer,
            comp.mpn + status_note, comp.id, sel.qty, f"{unit:.2f}", f"{ext:.2f}",
            "Buy", comp.notes,
        ])
        html_rows.append([
            ROLE_LABEL.get(sel.role, sel.role), comp.manufacturer,
            comp.mpn + status_note, str(sel.qty), f"${unit:.2f}", f"${ext:.2f}",
            comp.notes,
        ])
        classes.append("p0" if comp.status != "active" else "")

    for part in template.frame_parts(fit, ctx):
        rows.append([
            "Structure", "frame", "custom", part.name, part.material, part.qty,
            "", "", part.process.upper(), part.notes,
        ])
        html_rows.append([
            "Structure", "custom", f"{part.name} ({part.material}, {part.process})",
            str(part.qty), "-", "-", part.notes,
        ])
        classes.append("")

    frame_cost = 650.0 if design.template == "tube-hexa-heavy" else 60.0
    rows.append(["Structure", "frame-materials", "-", "tubes/plates/prints/fasteners lot",
                 "-", 1, f"{frame_cost:.2f}", f"{frame_cost:.2f}", "Buy", "materials estimate"])
    html_rows.append(["Structure", "-", "Frame materials lot", "1",
                      f"${frame_cost:.2f}", f"${frame_cost:.2f}", "materials estimate"])
    classes.append("")
    total += frame_cost

    csv_path = out_dir / "bom" / "bom.csv"
    write_csv(
        csv_path,
        ["subsystem", "role", "manufacturer", "part", "id/material", "qty",
         "unit_usd", "ext_usd", "buy_build", "notes"],
        rows,
    )
    body = table(
        ["Subsystem", "Mfr", "Part", "Qty", "Unit", "Ext", "Notes"],
        html_rows, classes,
    )
    body += f"<h2>Total (excl. payload): ${total:,.2f}</h2>"
    body += (
        "<p class='small'>Rows tinted amber carry non-active DB status — "
        "recheck availability before ordering. Prices are street, per DB "
        "provenance.</p>"
    )
    html_path = out_dir / "bom" / "bom.html"
    write_text(html_path, html_page(
        f"BOM — {design.project}", body,
        f"design {design.design_hash()[:23]} · {design.template} v{design.template_version}",
    ))
    return [csv_path, html_path]
