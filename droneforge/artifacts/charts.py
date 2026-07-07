"""Trade study SVG charts: Pareto scatter, sensitivity tornado, scenario bars,
margin waterfall.

All output is self-contained inline SVG suitable for embedding in the design
report or saving as standalone files.  No external dependencies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from droneforge.artifacts.common import write_text
from droneforge.search.engine import Candidate, SearchResult
from droneforge.search.scenarios import ScenarioResult
from droneforge.search.sensitivity import SensitivityResult

G0 = 9.80665


# ── palette ────────────────────────────────────────────────────────────
_BG = "#f8fafc"
_AXIS = "#475569"
_GRID = "#e2e8f0"
_TEXT = "#334155"
_MUTED = "#94a3b8"
_BLUE = "#2563eb"
_TEAL = "#0d9488"
_ORANGE = "#ea580c"
_RED = "#dc2626"
_GREEN = "#16a34a"
_AMBER = "#d97706"

# ── helpers ────────────────────────────────────────────────────────────

def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    raw = span / max(target - 1, 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    best = None
    best_dist = 999
    for step in (1, 2, 2.5, 5, 10, 20):
        s = step * mag
        t0 = math.floor(lo / s) * s
        ticks = []
        v = t0
        while v <= hi + s * 0.5:
            if v >= lo - s * 0.5:
                ticks.append(round(v, 10))
            v += s
        dist = abs(len(ticks) - target)
        if dist < best_dist:
            best = ticks
            best_dist = dist
    return best or [lo, hi]


def _fmt(v: float, decimals: int = 1) -> str:
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 100:
        return f"{v:.0f}"
    if abs(v) >= 10:
        return f"{v:.{decimals}f}"
    return f"{v:.{min(decimals + 1, 3)}f}"


# ── 1. Pareto scatter ─────────────────────────────────────────────────

def pareto_scatter_svg(
    result: SearchResult,
    x_attr: str = "mtow_kg",
    y_attr: str = "endurance_min",
    x_label: str = "MTOW (kg)",
    y_label: str = "Endurance (min)",
    width: int = 640,
    height: int = 400,
) -> str:
    feasible = [c for c in result.candidates if c.feasible]
    if not feasible:
        return (
            f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}'>"
            f"<rect width='{width}' height='{height}' fill='{_BG}'/>"
            f"<text x='{width//2}' y='{height//2}' text-anchor='middle' "
            f"fill='{_MUTED}' font-size='14'>no feasible candidates</text></svg>"
        )

    pad_l, pad_r, pad_t, pad_b = 64, 24, 32, 48
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b

    xs = [getattr(c, x_attr) for c in feasible]
    ys = [getattr(c, y_attr) for c in feasible]

    x_lo, x_hi = min(xs), max(xs)
    y_lo, y_hi = min(ys), max(ys)
    x_margin = (x_hi - x_lo) * 0.08 or 0.5
    y_margin = (y_hi - y_lo) * 0.08 or 1.0
    x_lo -= x_margin
    x_hi += x_margin
    y_lo -= y_margin
    y_hi += y_margin

    def sx(v):
        return pad_l + (v - x_lo) / (x_hi - x_lo) * pw

    def sy(v):
        return pad_t + ph - (v - y_lo) / (y_hi - y_lo) * ph

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    x_ticks = _nice_ticks(x_lo, x_hi, 6)
    y_ticks = _nice_ticks(y_lo, y_hi, 6)
    if x_ticks:
        x_lo = min(x_lo, x_ticks[0])
        x_hi = max(x_hi, x_ticks[-1])
    if y_ticks:
        y_lo = min(y_lo, y_ticks[0])
        y_hi = max(y_hi, y_ticks[-1])

    for t in x_ticks:
        px = sx(t)
        parts.append(f"<line x1='{px:.1f}' y1='{pad_t}' x2='{px:.1f}' "
                     f"y2='{pad_t + ph}' stroke='{_GRID}' stroke-width='1'/>")
        parts.append(f"<text x='{px:.1f}' y='{height - 8}' text-anchor='middle' "
                     f"font-size='11' fill='{_MUTED}'>{_fmt(t)}</text>")
    for t in y_ticks:
        py = sy(t)
        parts.append(f"<line x1='{pad_l}' y1='{py:.1f}' x2='{pad_l + pw}' "
                     f"y2='{py:.1f}' stroke='{_GRID}' stroke-width='1'/>")
        parts.append(f"<text x='{pad_l - 8}' y='{py + 4:.1f}' text-anchor='end' "
                     f"font-size='11' fill='{_MUTED}'>{_fmt(t)}</text>")

    parts.append(f"<line x1='{pad_l}' y1='{pad_t + ph}' x2='{pad_l + pw}' "
                 f"y2='{pad_t + ph}' stroke='{_AXIS}' stroke-width='1.5'/>")
    parts.append(f"<line x1='{pad_l}' y1='{pad_t}' x2='{pad_l}' "
                 f"y2='{pad_t + ph}' stroke='{_AXIS}' stroke-width='1.5'/>")

    parts.append(f"<text x='{pad_l + pw // 2}' y='{height - 2}' text-anchor='middle' "
                 f"font-size='12' fill='{_TEXT}'>{_esc(x_label)}</text>")
    parts.append(f"<text x='12' y='{pad_t + ph // 2}' text-anchor='middle' "
                 f"font-size='12' fill='{_TEXT}' "
                 f"transform='rotate(-90 12 {pad_t + ph // 2})'>{_esc(y_label)}</text>")

    chosen = result.detail.candidate if result.detail else None
    for c in feasible:
        cx, cy = sx(getattr(c, x_attr)), sy(getattr(c, y_attr))
        if c is chosen:
            continue
        elif c.pareto:
            parts.append(
                f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='5' "
                f"fill='{_TEAL}' fill-opacity='0.7' stroke='{_TEAL}' stroke-width='1'/>"
            )
        else:
            parts.append(
                f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='3.5' "
                f"fill='{_MUTED}' fill-opacity='0.4'/>"
            )

    if chosen:
        cx, cy = sx(getattr(chosen, x_attr)), sy(getattr(chosen, y_attr))
        parts.append(
            f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='7' "
            f"fill='{_ORANGE}' stroke='white' stroke-width='2'/>"
        )
        parts.append(
            f"<text x='{cx + 10:.1f}' y='{cy + 4:.1f}' font-size='11' "
            f"fill='{_ORANGE}' font-weight='600'>selected</text>"
        )

    parts.append(
        f"<text x='{pad_l + 4}' y='{pad_t + 14}' font-size='11' fill='{_MUTED}'>"
        f"{len(feasible)} feasible · {sum(1 for c in feasible if c.pareto)} Pareto</text>"
    )

    legend_x = pad_l + pw - 130
    legend_y = pad_t + 8
    parts.append(f"<circle cx='{legend_x}' cy='{legend_y}' r='3.5' fill='{_MUTED}' fill-opacity='0.4'/>")
    parts.append(f"<text x='{legend_x + 8}' y='{legend_y + 4}' font-size='10' fill='{_MUTED}'>feasible</text>")
    parts.append(f"<circle cx='{legend_x}' cy='{legend_y + 16}' r='5' fill='{_TEAL}' fill-opacity='0.7'/>")
    parts.append(f"<text x='{legend_x + 8}' y='{legend_y + 20}' font-size='10' fill='{_TEAL}'>Pareto</text>")
    parts.append(f"<circle cx='{legend_x}' cy='{legend_y + 32}' r='6' fill='{_ORANGE}' stroke='white' stroke-width='1.5'/>")
    parts.append(f"<text x='{legend_x + 8}' y='{legend_y + 36}' font-size='10' fill='{_ORANGE}'>selected</text>")

    parts.append("</svg>")
    return "\n".join(parts)


# ── 2. Sensitivity tornado ────────────────────────────────────────────

_TORNADO_COLORS = [_BLUE, _TEAL, _ORANGE, _RED, _GREEN, _AMBER]


def sensitivity_tornado_svg(
    sr: SensitivityResult,
    metric: str = "endurance_min",
    metric_label: str = "Endurance (min)",
    width: int = 640,
    height: int | None = None,
) -> str:
    if not sr.axes:
        return ""

    row_h = 36
    pad_l, pad_r, pad_t, pad_b = 180, 24, 32, 36
    if height is None:
        height = pad_t + pad_b + len(sr.axes) * row_h

    nominal_vals = {}
    swings = []
    for axis in sr.axes:
        vals = getattr(axis, metric)
        nom_idx = None
        for i, d in enumerate(axis.deltas):
            if abs(d - axis.nominal) < 1e-9:
                nom_idx = i
                break
        if nom_idx is None:
            nom_idx = len(vals) // 2
        nom_val = vals[nom_idx] if nom_idx < len(vals) else vals[0]
        nominal_vals[axis.name] = nom_val

        lo = min(vals) if vals else nom_val
        hi = max(vals) if vals else nom_val
        swings.append((axis.name, axis.unit, lo, hi, nom_val))

    swings.sort(key=lambda s: -(s[3] - s[2]))

    nom = swings[0][4] if swings else 0
    all_lo = min(s[2] for s in swings)
    all_hi = max(s[3] for s in swings)
    x_margin = (all_hi - all_lo) * 0.08 or 1.0
    x_lo = all_lo - x_margin
    x_hi = all_hi + x_margin

    chart_w = width - pad_l - pad_r

    def sx(v):
        return pad_l + (v - x_lo) / (x_hi - x_lo) * chart_w

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    x_ticks = _nice_ticks(x_lo, x_hi, 6)
    if x_ticks:
        x_lo = min(x_lo, x_ticks[0])
        x_hi = max(x_hi, x_ticks[-1])

    for t in x_ticks:
        px = sx(t)
        parts.append(f"<line x1='{px:.1f}' y1='{pad_t}' x2='{px:.1f}' "
                     f"y2='{height - pad_b}' stroke='{_GRID}' stroke-width='1'/>")
        parts.append(f"<text x='{px:.1f}' y='{height - pad_b + 16}' text-anchor='middle' "
                     f"font-size='11' fill='{_MUTED}'>{_fmt(t)}</text>")

    nom_x = sx(nom)
    parts.append(f"<line x1='{nom_x:.1f}' y1='{pad_t - 4}' x2='{nom_x:.1f}' "
                 f"y2='{height - pad_b}' stroke='{_AXIS}' stroke-width='1.5' "
                 "stroke-dasharray='4 3'/>")
    parts.append(f"<text x='{nom_x:.1f}' y='{pad_t - 8}' text-anchor='middle' "
                 f"font-size='11' fill='{_TEXT}' font-weight='600'>"
                 f"nominal {_fmt(nom)}</text>")

    bar_h = row_h * 0.55
    for i, (name, unit, lo, hi, nv) in enumerate(swings):
        cy = pad_t + i * row_h + row_h / 2
        x1 = sx(lo)
        x2 = sx(hi)
        color = _TORNADO_COLORS[i % len(_TORNADO_COLORS)]

        parts.append(
            f"<rect x='{x1:.1f}' y='{cy - bar_h / 2:.1f}' "
            f"width='{max(x2 - x1, 1):.1f}' height='{bar_h:.1f}' "
            f"rx='3' fill='{color}' fill-opacity='0.7'/>"
        )

        label = name.replace("_", " ")
        parts.append(
            f"<text x='{pad_l - 8}' y='{cy + 4:.1f}' text-anchor='end' "
            f"font-size='11' fill='{_TEXT}'>{_esc(label)}</text>"
        )
        parts.append(
            f"<text x='{pad_l - 8}' y='{cy + 15:.1f}' text-anchor='end' "
            f"font-size='9' fill='{_MUTED}'>{_esc(unit)}</text>"
        )

        parts.append(
            f"<text x='{x1 - 4:.1f}' y='{cy + 4:.1f}' text-anchor='end' "
            f"font-size='10' fill='{color}'>{_fmt(lo)}</text>"
        )
        parts.append(
            f"<text x='{x2 + 4:.1f}' y='{cy + 4:.1f}' text-anchor='start' "
            f"font-size='10' fill='{color}'>{_fmt(hi)}</text>"
        )

    parts.append(f"<text x='{pad_l + chart_w // 2}' y='{height - 4}' "
                 f"text-anchor='middle' font-size='12' fill='{_TEXT}'>"
                 f"{_esc(metric_label)}</text>")

    parts.append("</svg>")
    return "\n".join(parts)


# ── 3. Scenario comparison bars ───────────────────────────────────────

_SCENARIO_COLORS = {
    "nominal": _TEAL,
    "hot_high": _RED,
    "cold_battery": _BLUE,
    "max_payload": _AMBER,
    "high_wind": _ORANGE,
    "degraded_prop": _MUTED,
}


def scenario_bars_svg(
    scenarios: list[ScenarioResult],
    metric: str = "endurance_min",
    metric_label: str = "Endurance (min)",
    width: int = 640,
    height: int | None = None,
) -> str:
    rows = []
    for s in scenarios:
        val = getattr(s.winner, metric, 0.0) if s.winner else 0.0
        rows.append((s.name, s.description, val, s.winner is not None))

    if not rows:
        return ""

    row_h = 44
    pad_l, pad_r, pad_t, pad_b = 140, 60, 28, 36
    if height is None:
        height = pad_t + pad_b + len(rows) * row_h

    vals = [r[2] for r in rows if r[3]]
    if not vals:
        vals = [0, 1]
    x_lo = 0
    x_hi = max(vals) * 1.12

    chart_w = width - pad_l - pad_r

    def sx(v):
        return pad_l + v / x_hi * chart_w if x_hi > 0 else pad_l

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    x_ticks = _nice_ticks(0, x_hi, 6)
    if x_ticks:
        x_hi = max(x_hi, x_ticks[-1])

    for t in x_ticks:
        px = sx(t)
        parts.append(f"<line x1='{px:.1f}' y1='{pad_t}' x2='{px:.1f}' "
                     f"y2='{height - pad_b}' stroke='{_GRID}' stroke-width='1'/>")
        parts.append(f"<text x='{px:.1f}' y='{height - pad_b + 16}' text-anchor='middle' "
                     f"font-size='11' fill='{_MUTED}'>{_fmt(t)}</text>")

    bar_h = row_h * 0.55
    for i, (name, desc, val, ok) in enumerate(rows):
        cy = pad_t + i * row_h + row_h / 2
        color = _SCENARIO_COLORS.get(name, _MUTED)

        label = name.replace("_", " ")
        parts.append(
            f"<text x='{pad_l - 8}' y='{cy + 4:.1f}' text-anchor='end' "
            f"font-size='12' fill='{_TEXT}'>{_esc(label)}</text>"
        )

        if ok:
            bar_w = max(sx(val) - pad_l, 2)
            parts.append(
                f"<rect x='{pad_l}' y='{cy - bar_h / 2:.1f}' "
                f"width='{bar_w:.1f}' height='{bar_h:.1f}' "
                f"rx='3' fill='{color}' fill-opacity='0.75'/>"
            )
            parts.append(
                f"<text x='{pad_l + bar_w + 6:.1f}' y='{cy + 4:.1f}' "
                f"font-size='11' fill='{color}' font-weight='600'>{_fmt(val)}</text>"
            )
        else:
            parts.append(
                f"<text x='{pad_l + 4}' y='{cy + 4:.1f}' font-size='11' "
                f"fill='{_RED}' font-style='italic'>infeasible</text>"
            )

    parts.append(f"<text x='{pad_l + chart_w // 2}' y='{height - 4}' "
                 f"text-anchor='middle' font-size='12' fill='{_TEXT}'>"
                 f"{_esc(metric_label)}</text>")

    parts.append("</svg>")
    return "\n".join(parts)


# ── mass budget donut ──────────────────────────────────────────────────

_MASS_COLORS = [_BLUE, _TEAL, _ORANGE, _GREEN, _AMBER, _RED,
                "#7c3aed", "#0ea5e9", "#84cc16", "#f43f5e", _MUTED]


def mass_donut_svg(
    design,
    width: int = 360,
    height: int = 360,
) -> str:
    from collections import defaultdict
    by_cat: dict[str, float] = defaultdict(float)
    for item in design.mass_ledger:
        by_cat[item.category] += item.mass.q.to("g").magnitude
    if not by_cat:
        return ""

    slices = sorted(by_cat.items(), key=lambda kv: -kv[1])
    total = sum(v for _, v in slices)
    if total <= 0:
        return ""

    cx, cy = width / 2, height / 2
    r_outer = min(cx, cy) - 40
    r_inner = r_outer * 0.55

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    angle = -math.pi / 2
    for i, (cat, mass) in enumerate(slices):
        frac = mass / total
        sweep = frac * 2 * math.pi
        if sweep < 0.01:
            angle += sweep
            continue

        x1_o = cx + r_outer * math.cos(angle)
        y1_o = cy + r_outer * math.sin(angle)
        x2_o = cx + r_outer * math.cos(angle + sweep)
        y2_o = cy + r_outer * math.sin(angle + sweep)
        x1_i = cx + r_inner * math.cos(angle + sweep)
        y1_i = cy + r_inner * math.sin(angle + sweep)
        x2_i = cx + r_inner * math.cos(angle)
        y2_i = cy + r_inner * math.sin(angle)
        large = 1 if sweep > math.pi else 0
        color = _MASS_COLORS[i % len(_MASS_COLORS)]

        parts.append(
            f"<path d='M{x1_o:.1f},{y1_o:.1f} "
            f"A{r_outer:.1f},{r_outer:.1f} 0 {large} 1 {x2_o:.1f},{y2_o:.1f} "
            f"L{x1_i:.1f},{y1_i:.1f} "
            f"A{r_inner:.1f},{r_inner:.1f} 0 {large} 0 {x2_i:.1f},{y2_i:.1f} Z' "
            f"fill='{color}' fill-opacity='0.8' stroke='{_BG}' stroke-width='1.5'/>"
        )

        mid = angle + sweep / 2
        lr = r_outer + 14
        lx = cx + lr * math.cos(mid)
        ly = cy + lr * math.sin(mid)
        anchor = "start" if math.cos(mid) >= 0 else "end"
        if frac >= 0.04:
            parts.append(
                f"<text x='{lx:.1f}' y='{ly + 4:.1f}' text-anchor='{anchor}' "
                f"font-size='10' fill='{_TEXT}'>{_esc(cat)} {frac:.0%}</text>"
            )

        angle += sweep

    parts.append(
        f"<text x='{cx}' y='{cy - 6}' text-anchor='middle' "
        f"font-size='16' fill='{_TEXT}' font-weight='700'>{total:.0f} g</text>"
    )
    parts.append(
        f"<text x='{cx}' y='{cy + 12}' text-anchor='middle' "
        f"font-size='11' fill='{_MUTED}'>MTOW</text>"
    )

    parts.append("</svg>")
    return "\n".join(parts)


# ── 5. Margin waterfall ──────────────────────────────────────────────

@dataclass
class DesignMargin:
    name: str
    measured: float
    limit: float
    margin_pct: float
    unit: str


def compute_margins(design, db) -> list[DesignMargin]:
    """Extract key design margins from design object + component DB."""
    from droneforge.core.units import qty
    from droneforge.kernels import powertrain

    reqs = design.requirements
    s = design.sizing
    margins: list[DesignMargin] = []

    motor = db.get(design.selection("motor").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    esc = db.get(design.selection("esc").component_id)
    series = design.selection("battery").qty

    tmax = powertrain.max_thrust_at_voltage(
        rho=s.rho_design.q, prop_diameter=prop.diameter.q,
        c_t=prop.c_t, c_p=prop.c_p, kv=motor.kv.q, r_phase=motor.r_phase.q,
        i0=motor.i0.q, bus_voltage=qty(battery.v_nominal * series, "V"),
        max_current=motor.max_current.q, max_power=motor.max_power.q,
    ).magnitude

    t_hover = s.hover_hot_high.thrust_per_rotor.q.to("N").magnitude
    throttle = t_hover / tmax
    throttle_max = float(reqs.value("REQ-PWR-001"))
    margins.append(DesignMargin(
        "Hover throttle", throttle, throttle_max,
        (throttle_max - throttle) / throttle_max * 100, "",
    ))

    ratio = tmax / t_hover
    ratio_min = float(reqs.value("REQ-PWR-002"))
    margins.append(DesignMargin(
        "Thrust ratio", ratio, ratio_min,
        (ratio - ratio_min) / ratio_min * 100, ":1",
    ))

    endurance = s.endurance.q.to("min").magnitude
    endurance_req = reqs.value("REQ-PRF-001").to("min").magnitude
    margins.append(DesignMargin(
        "Endurance", endurance, endurance_req,
        (endurance - endurance_req) / endurance_req * 100, "min",
    ))

    mtow = s.mtow.q.to("kg").magnitude
    mtow_cap = reqs.value("REQ-MAS-001").to("kg").magnitude
    margins.append(DesignMargin(
        "MTOW", mtow, mtow_cap,
        (mtow_cap - mtow) / mtow_cap * 100, "kg",
    ))

    tip = s.tip_speed.q.to("m/s").magnitude
    tip_max = reqs.value("REQ-PWR-009").to("m/s").magnitude
    margins.append(DesignMargin(
        "Tip speed", tip, tip_max,
        (tip_max - tip) / tip_max * 100, "m/s",
    ))

    c_rate = s.hover_hot_high.c_rate
    c_rate_cont = battery.c_rate_cont
    c_margin = c_rate_cont / c_rate if c_rate > 0 else 99.0
    c_margin_min = float(reqs.value("REQ-PWR-008"))
    margins.append(DesignMargin(
        "C-rate headroom", c_margin, c_margin_min,
        (c_margin - c_margin_min) / c_margin_min * 100, "x",
    ))

    esc_factor = float(reqs.value("REQ-ELC-001"))
    esc_cont = esc.cont_current.q.to("A").magnitude
    i_motor_max = s.max_continuous.motor_current.q.to("A").magnitude
    esc_needed = esc_factor * i_motor_max
    margins.append(DesignMargin(
        "ESC current", esc_cont, esc_needed,
        (esc_cont - esc_needed) / esc_needed * 100, "A",
    ))

    if s.n_rotors >= 6:
        mo_frac = mtow * G0 / (s.n_rotors - 1) / tmax
        mo_max = float(reqs.value("REQ-PWR-007"))
        margins.append(DesignMargin(
            "Motor-out", mo_frac, mo_max,
            (mo_max - mo_frac) / mo_max * 100, "",
        ))

    margins.sort(key=lambda m: m.margin_pct)
    return margins


def margin_waterfall_svg(
    margins: list[DesignMargin],
    width: int = 640,
    height: int | None = None,
) -> str:
    """Horizontal bar chart showing each design margin, tightest first."""
    if not margins:
        return ""

    row_h = 44
    pad_l, pad_r, pad_t, pad_b = 150, 60, 32, 36
    if height is None:
        height = pad_t + pad_b + len(margins) * row_h

    all_vals = [m.margin_pct for m in margins]
    x_lo = min(0.0, min(all_vals) * 1.15 - 2)
    x_hi = max(all_vals) * 1.15 + 5

    chart_w = width - pad_l - pad_r

    def sx(v: float) -> float:
        return pad_l + (v - x_lo) / (x_hi - x_lo) * chart_w if x_hi > x_lo else pad_l

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    x_ticks = _nice_ticks(x_lo, x_hi, 7)
    if x_ticks:
        x_lo = min(x_lo, x_ticks[0])
        x_hi = max(x_hi, x_ticks[-1])

    for t in x_ticks:
        px = sx(t)
        parts.append(
            f"<line x1='{px:.1f}' y1='{pad_t}' x2='{px:.1f}' "
            f"y2='{height - pad_b}' stroke='{_GRID}' stroke-width='1'/>"
        )
        parts.append(
            f"<text x='{px:.1f}' y='{height - pad_b + 16}' text-anchor='middle' "
            f"font-size='11' fill='{_MUTED}'>{_fmt(t, 0)}%</text>"
        )

    zero_x = sx(0)
    parts.append(
        f"<line x1='{zero_x:.1f}' y1='{pad_t - 4}' x2='{zero_x:.1f}' "
        f"y2='{height - pad_b}' stroke='{_AXIS}' stroke-width='1.5' "
        "stroke-dasharray='5 3'/>"
    )
    parts.append(
        f"<text x='{zero_x:.1f}' y='{pad_t - 8}' text-anchor='middle' "
        f"font-size='10' fill='{_TEXT}' font-weight='600'>limit</text>"
    )

    bar_h = row_h * 0.5
    for i, m in enumerate(margins):
        cy = pad_t + i * row_h + row_h / 2

        if m.margin_pct < 10:
            color = _RED
        elif m.margin_pct < 25:
            color = _AMBER
        else:
            color = _GREEN

        if m.margin_pct >= 0:
            x1 = sx(0)
            x2 = sx(m.margin_pct)
        else:
            x1 = sx(m.margin_pct)
            x2 = sx(0)
        bar_w = max(x2 - x1, 1)

        parts.append(
            f"<rect x='{x1:.1f}' y='{cy - bar_h / 2:.1f}' "
            f"width='{bar_w:.1f}' height='{bar_h:.1f}' "
            f"rx='3' fill='{color}' fill-opacity='0.75'/>"
        )

        parts.append(
            f"<text x='{pad_l - 8}' y='{cy + 1:.1f}' text-anchor='end' "
            f"font-size='12' fill='{_TEXT}'>{_esc(m.name)}</text>"
        )
        detail = f"{_fmt(m.measured, 1)}"
        if m.unit:
            detail += f" {m.unit}"
        detail += f" / {_fmt(m.limit, 1)}"
        if m.unit:
            detail += f" {m.unit}"
        parts.append(
            f"<text x='{pad_l - 8}' y='{cy + 13:.1f}' text-anchor='end' "
            f"font-size='9' fill='{_MUTED}'>{_esc(detail)}</text>"
        )

        val_x = max(x1, x2) + 4
        parts.append(
            f"<text x='{val_x:.1f}' y='{cy + 4:.1f}' text-anchor='start' "
            f"font-size='11' fill='{color}' font-weight='600'>"
            f"{m.margin_pct:+.0f}%</text>"
        )

    parts.append(
        f"<text x='{pad_l + chart_w // 2}' y='{height - 4}' "
        f"text-anchor='middle' font-size='12' fill='{_TEXT}'>Margin (%)</text>"
    )

    parts.append("</svg>")
    return "\n".join(parts)


# ── 6. Accuracy trend ────────────────────────────────────────────────

_CARD_COLORS = {
    "B1": _BLUE, "B2": _TEAL, "B3": _GREEN,
    "E1": _AMBER, "E2": _ORANGE,
    "F1": _RED, "F2": "#7c3aed", "F3": "#0ea5e9",
}


def accuracy_trend_svg(
    snapshots: list,
    width: int = 640,
    height: int = 300,
) -> str:
    """Scatter chart showing mean absolute prediction error over time."""
    if not snapshots:
        return ""

    pad_l, pad_r, pad_t, pad_b = 56, 24, 28, 56
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b

    vals = [s.mean_abs_error_pct for s in snapshots]
    y_hi = max(vals) * 1.2 + 1
    y_lo = 0.0
    n = len(snapshots)

    def sx(i: int) -> float:
        return pad_l + (i / max(n - 1, 1)) * pw

    def sy(v: float) -> float:
        return pad_t + ph - (v - y_lo) / (y_hi - y_lo) * ph if y_hi > y_lo else pad_t + ph / 2

    parts = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' "
        f"font-family='-apple-system,sans-serif'>",
        f"<rect width='{width}' height='{height}' fill='{_BG}'/>",
    ]

    y_ticks = _nice_ticks(y_lo, y_hi, 5)
    if y_ticks:
        y_hi = max(y_hi, y_ticks[-1])
    for t in y_ticks:
        py = sy(t)
        parts.append(
            f"<line x1='{pad_l}' y1='{py:.1f}' x2='{pad_l + pw}' "
            f"y2='{py:.1f}' stroke='{_GRID}' stroke-width='1'/>"
        )
        parts.append(
            f"<text x='{pad_l - 6}' y='{py + 4:.1f}' text-anchor='end' "
            f"font-size='11' fill='{_MUTED}'>{_fmt(t)}%</text>"
        )

    parts.append(
        f"<line x1='{pad_l}' y1='{pad_t + ph}' x2='{pad_l + pw}' "
        f"y2='{pad_t + ph}' stroke='{_AXIS}' stroke-width='1.5'/>"
    )
    parts.append(
        f"<line x1='{pad_l}' y1='{pad_t}' x2='{pad_l}' "
        f"y2='{pad_t + ph}' stroke='{_AXIS}' stroke-width='1.5'/>"
    )

    if n > 1:
        path_d = " ".join(
            f"{'M' if i == 0 else 'L'}{sx(i):.1f},{sy(snapshots[i].mean_abs_error_pct):.1f}"
            for i in range(n)
        )
        parts.append(
            f"<path d='{path_d}' fill='none' stroke='{_MUTED}' "
            f"stroke-width='1.5' stroke-dasharray='4 2'/>"
        )

    for i, s in enumerate(snapshots):
        cx, cy = sx(i), sy(s.mean_abs_error_pct)
        color = _CARD_COLORS.get(s.card_id, _MUTED)
        r = 5 if s.all_in_band else 6
        stroke = "" if s.all_in_band else f" stroke='{_RED}' stroke-width='2'"
        parts.append(
            f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='{r}' "
            f"fill='{color}' fill-opacity='0.8'{stroke}/>"
        )

    for i, s in enumerate(snapshots):
        cx = sx(i)
        label = s.recorded_utc[:10] if len(s.recorded_utc) >= 10 else s.recorded_utc
        parts.append(
            f"<text x='{cx:.1f}' y='{pad_t + ph + 16}' text-anchor='middle' "
            f"font-size='9' fill='{_MUTED}' "
            f"transform='rotate(30 {cx:.1f} {pad_t + ph + 16})'>{_esc(label)}</text>"
        )

    parts.append(
        f"<text x='14' y='{pad_t + ph // 2}' text-anchor='middle' "
        f"font-size='12' fill='{_TEXT}' "
        f"transform='rotate(-90 14 {pad_t + ph // 2})'>Mean |Δ| (%)</text>"
    )

    legend_x = pad_l + 4
    legend_y = pad_t + 4
    seen: set[str] = set()
    for s in snapshots:
        if s.card_id in seen:
            continue
        seen.add(s.card_id)
        color = _CARD_COLORS.get(s.card_id, _MUTED)
        parts.append(
            f"<circle cx='{legend_x + 5}' cy='{legend_y + 5}' r='4' "
            f"fill='{color}' fill-opacity='0.8'/>"
        )
        parts.append(
            f"<text x='{legend_x + 14}' y='{legend_y + 9}' "
            f"font-size='10' fill='{_TEXT}'>{_esc(s.card_id)}</text>"
        )
        legend_x += 42

    parts.append("</svg>")
    return "\n".join(parts)


# ── build trade study charts into artifact dir ─────────────────────────

def build_trade_charts(
    result: SearchResult,
    sensitivity: SensitivityResult | None,
    scenarios: list[ScenarioResult] | None,
    design,
    out_dir: Path,
    db=None,
) -> list[Path]:
    charts_dir = out_dir / "report" / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    svg = pareto_scatter_svg(result, "mtow_kg", "endurance_min",
                             "MTOW (kg)", "Endurance (min)")
    p = charts_dir / "pareto_endurance_vs_mass.svg"
    write_text(p, svg)
    files.append(p)

    svg = pareto_scatter_svg(result, "cost_usd", "endurance_min",
                             "System cost ($)", "Endurance (min)")
    p = charts_dir / "pareto_endurance_vs_cost.svg"
    write_text(p, svg)
    files.append(p)

    svg = mass_donut_svg(design)
    if svg:
        p = charts_dir / "mass_budget.svg"
        write_text(p, svg)
        files.append(p)

    if sensitivity:
        svg = sensitivity_tornado_svg(sensitivity)
        p = charts_dir / "sensitivity_endurance.svg"
        write_text(p, svg)
        files.append(p)

        svg = sensitivity_tornado_svg(
            sensitivity, metric="hover_throttle",
            metric_label="Hover throttle (fraction)")
        p = charts_dir / "sensitivity_throttle.svg"
        write_text(p, svg)
        files.append(p)

    if scenarios:
        svg = scenario_bars_svg(scenarios)
        p = charts_dir / "scenario_endurance.svg"
        write_text(p, svg)
        files.append(p)

    if db is not None:
        margins = compute_margins(design, db)
        svg = margin_waterfall_svg(margins)
        if svg:
            p = charts_dir / "margin_waterfall.svg"
            write_text(p, svg)
            files.append(p)

    return files
