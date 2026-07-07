"""L8 test-loop ingestion: thrust-stand CSV -> correlation -> P2 upgrades (§4.9).

Expected CSV columns (Tyto/RCbenchmark-style, case-insensitive, extras ignored):
    throttle (0-1 or %), thrust_g (or thrust_gf), voltage_v, current_a, rpm

Every run binds to a component (and optionally a design hash + test card).
Full-throttle points upgrade the motor's thrust table to P2; the measured
electrical numbers are stored as a measurement row and compared against the
card's predictions.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from droneforge.core.components import PropPoint
from droneforge.core.provenance import Provenance


@dataclass
class CorrelationRow:
    name: str
    predicted: float
    measured: float
    delta_pct: float
    band_pct: float
    ok: bool


@dataclass
class IngestResult:
    component_id: str
    n_rows: int
    max_thrust_gf: float
    upgraded: list[str] = field(default_factory=list)
    correlation: list[CorrelationRow] = field(default_factory=list)

    @property
    def all_within_band(self) -> bool:
        return all(r.ok for r in self.correlation)


def _norm_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if k is None or v in (None, ""):
            continue
        key = re.sub(r"\(.*?\)", "", k).strip().lower().replace(" ", "_").strip("_")
        try:
            out[key] = float(v)
        except ValueError:
            continue
    return out


def read_thrust_csv(path: str | Path) -> list[dict]:
    rows = []
    with open(path, newline="") as f:
        for raw in csv.DictReader(f):
            r = _norm_row(raw)
            if not r:
                continue
            thr = r.get("throttle")
            if thr is not None and thr > 1.5:  # percent form
                r["throttle"] = thr / 100.0
            thrust = r.get("thrust_gf", r.get("thrust_g"))
            if thrust is not None:
                r["thrust_gf"] = thrust
            if "thrust_gf" in r and "throttle" in r:
                rows.append(r)
    if not rows:
        raise ValueError(f"{path}: no usable rows (need throttle + thrust_g columns)")
    return rows


def ingest_thrust_csv(
    db, component_id: str, csv_path: str | Path,
    prop_designation: str, design_hash: str | None = None,
    cards: dict | None = None,
) -> IngestResult:
    motor = db.get(component_id)
    if motor.kind != "motor":
        raise TypeError(f"{component_id} is not a motor")
    rows = read_thrust_csv(csv_path)
    best = max(rows, key=lambda r: r["thrust_gf"])

    result = IngestResult(
        component_id=component_id, n_rows=len(rows),
        max_thrust_gf=best["thrust_gf"],
    )

    # correlation vs the B1 card, when provided
    if cards:
        b1 = next((c for c in cards.get("cards", []) if c["id"] == "B1"), None)
        if b1:
            band = float(b1["tolerances"]["thrust_power_pct"])
            pred_full = next(
                (p for p in b1["predictions"] if p["thrust_frac_of_max"] == 1.0), None
            )
            if pred_full:
                meas = best["thrust_gf"]
                pred = float(pred_full["thrust_gf"])
                delta = (meas - pred) / pred * 100.0
                result.correlation.append(
                    CorrelationRow("max thrust (gf)", pred, meas, round(delta, 1),
                                   band, abs(delta) <= band)
                )
                if "current_a" in best and pred_full.get("motor_current_a"):
                    band_i = float(b1["tolerances"]["current_pct"])
                    pi, mi = float(pred_full["motor_current_a"]), best["current_a"]
                    di = (mi - pi) / pi * 100.0
                    result.correlation.append(
                        CorrelationRow("current at max (A)", pi, mi,
                                       round(di, 1), band_i, abs(di) <= band_i)
                    )

    # provenance upgrade: replace/append the full-throttle bench point at P2
    v = best.get("voltage_v", motor.s_max * 3.7)
    new_point = PropPoint(
        prop=prop_designation,
        voltage=f"{v} V",
        throttle=1.0,
        thrust={"magnitude": best["thrust_gf"], "unit": "gf",
                "provenance": "P2", "source": f"thrust stand {Path(csv_path).name}"},
        power=f"{best.get('current_a', 0.0) * v} W",
        current=f"{best['current_a']} A" if "current_a" in best else None,
        rpm=f"{best['rpm']} rpm" if "rpm" in best else None,
    )
    points = [
        p for p in motor.thrust_points
        if not (p.prop == prop_designation and p.throttle >= 0.99)
    ] + [new_point]
    db.upsert(motor.model_copy(update={"thrust_points": points}))
    result.upgraded.append(f"thrust_points[{prop_designation} @100%] -> P2")

    db.add_measurement(
        component_id, rig="thrust_stand",
        summary={
            "rows": len(rows), "max_thrust_gf": best["thrust_gf"],
            "prop": prop_designation,
            "correlation": [r.__dict__ for r in result.correlation],
        },
        design_hash=design_hash, data_uri=str(csv_path),
    )
    return result
