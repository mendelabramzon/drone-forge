"""Top-view SVG of the layout — used by the assembly guide to highlight steps."""

from __future__ import annotations

import math

from droneforge.core.design import Design


def top_view_svg(design: Design, highlights: list[str] | None = None,
                 size_px: int = 420) -> str:
    p = design.template_params
    n = design.sizing.n_rotors
    r = float(p["motor_circle_radius_mm"])
    hub = float(p.get("plate_span_mm", 2 * float(p.get("hub_radius_mm", 60.0))))
    prop_r = None
    # prop radius from wheelbase spacing: adjacent gap 10% -> D = spacing/1.1
    spacing = 2 * r * math.sin(math.pi / n)
    prop_r = spacing / 1.1 / 2.0
    extent = (r + prop_r) * 1.08
    s = size_px / (2 * extent)
    cx = cy = size_px / 2
    hl = set(highlights or [])

    def col(name: str, base: str) -> str:
        return "#f97316" if name in hl else base

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {size_px} {size_px}' "
        f"width='{size_px}' height='{size_px}'>",
        f"<rect width='{size_px}' height='{size_px}' fill='#f8fafc'/>",
    ]
    angle0 = math.pi / n if n == 6 else math.pi / 4
    for k in range(n):
        a = angle0 + 2 * math.pi * k / n
        x, y = cx + r * s * math.cos(a), cy + r * s * math.sin(a)
        hx, hy = cx + hub / 2 * 0.9 * s * math.cos(a), cy + hub / 2 * 0.9 * s * math.sin(a)
        boom_name = f"boom-{k+1}" if f"boom-{k+1}" in hl or True else ""
        parts.append(
            f"<line x1='{hx:.1f}' y1='{hy:.1f}' x2='{x:.1f}' y2='{y:.1f}' "
            f"stroke='{col(f'boom-{k+1}', '#475569')}' stroke-width='{max(3.0, 14*s):.1f}' "
            "stroke-linecap='round'/>"
        )
        parts.append(
            f"<circle cx='{x:.1f}' cy='{y:.1f}' r='{prop_r * s:.1f}' fill='none' "
            f"stroke='{col(f'prop-{k+1}', '#94a3b8')}' stroke-dasharray='6 5' stroke-width='2'/>"
        )
        parts.append(
            f"<circle cx='{x:.1f}' cy='{y:.1f}' r='{max(5.0, 16*s):.1f}' "
            f"fill='{col(f'motor-{k+1}', '#334155')}'/>"
        )
        ex, ey = cx + r * 0.86 * s * math.cos(a), cy + r * 0.86 * s * math.sin(a)
        parts.append(
            f"<rect x='{ex-6:.1f}' y='{ey-4:.1f}' width='12' height='8' rx='2' "
            f"fill='{col(f'esc-{k+1}', '#64748b')}'/>"
        )
        parts.append(
            f"<text x='{x:.1f}' y='{y - prop_r * s - 4:.1f}' font-size='11' "
            f"fill='#334155' text-anchor='middle'>M{k+1}</text>"
        )
    hub_col = col("plates+hardware", col("center-stack+gear+canopy", "#e2e8f0"))
    parts.append(
        f"<rect x='{cx - hub/2*s:.1f}' y='{cy - hub/2*s:.1f}' width='{hub*s:.1f}' "
        f"height='{hub*s:.1f}' rx='8' fill='{hub_col}' stroke='#475569' stroke-width='2'/>"
    )
    batt_hl = any(h.startswith("battery") for h in hl)
    parts.append(
        f"<rect x='{cx - hub*0.32*s:.1f}' y='{cy - hub*0.2*s:.1f}' "
        f"width='{hub*0.64*s:.1f}' height='{hub*0.4*s:.1f}' rx='4' "
        f"fill='{'#f97316' if batt_hl else '#cbd5e0'}' stroke='#475569'/>"
    )
    parts.append(
        f"<text x='{cx:.1f}' y='{cy + 4:.1f}' font-size='11' fill='#1e293b' "
        "text-anchor='middle'>BATT</text>"
    )
    parts.append(
        f"<text x='{cx:.1f}' y='{size_px - 8:.1f}' font-size='11' fill='#64748b' "
        f"text-anchor='middle'>wheelbase {p.get('wheelbase_mm', 2*r):.0f} mm · +x forward</text>"
    )
    parts.append(f"<line x1='{cx:.1f}' y1='{cy - hub/2*s - 16:.1f}' x2='{cx:.1f}' "
                 f"y2='{cy - hub/2*s - 4:.1f}' stroke='#0f766e' stroke-width='3' "
                 "marker-end='none'/>")
    parts.append("</svg>")
    return "".join(parts)
