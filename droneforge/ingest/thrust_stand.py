"""L8 test-loop ingestion: thrust-stand CSV -> correlation -> P2 upgrades (§4.9).

Expected CSV columns (Tyto/RCbenchmark-style, case-insensitive, extras ignored):
    throttle (0-1 or %), thrust_g (or thrust_gf), voltage_v, current_a, rpm
Optional density columns: rho (kg/m^3) or pressure_pa + temp_c; without them
ISA sea level is assumed (the B1 card asks the operator to record baro+temp).

Every run binds to a component (and optionally a design hash + test cards +
project). The whole B1 sweep is correlated — every predicted point, on
thrust/rpm/power axes (plus motor current at full throttle, where bus and
motor current agree). With a prop selection available the sweep also fits
kv/r_phase/i0 (ingest.fitting) and, when the fit passes its guardrails,
upgrades those parameters to P2 via `db.upgrade_param` — the values gates
and search actually consume. Measured runs land in the DB measurements
table and, when a project is given, in the project's testlog.json.
"""

from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from droneforge.core.components import PropPoint
from droneforge.core.provenance import Provenance
from droneforge.core.testlog import (
    CorrelationRecord,
    TestLogEntry,
    append_entry,
    now_utc,
)
from droneforge.ingest.fitting import MotorFit, check_fit, fit_motor
from droneforge.kernels.atmosphere import R_SPECIFIC, RHO_SL

# operator aimed for the predicted point; a partial point further off than
# this is "sweep didn't cover it", not a correlation result
MATCH_BAND = 0.15
B3_MATCH_BAND = 0.03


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
    rho: float = RHO_SL
    upgraded: list[str] = field(default_factory=list)
    correlation: list[CorrelationRow] = field(default_factory=list)  # B1
    correlation_b3: list[CorrelationRow] = field(default_factory=list)
    fit: MotorFit | None = None
    fit_refused: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def all_within_band(self) -> bool:
        return all(r.ok for r in self.correlation + self.correlation_b3)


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


def _air_density(rows: list[dict]) -> tuple[float, str | None]:
    """Mean density from rho or pressure_pa+temp_c columns; ISA SL fallback."""
    rho_vals = [r["rho"] for r in rows if "rho" in r]
    if rho_vals:
        return sum(rho_vals) / len(rho_vals), None
    pt = [(r["pressure_pa"], r["temp_c"]) for r in rows
          if "pressure_pa" in r and "temp_c" in r]
    if pt:
        rho = sum(p / (R_SPECIFIC * (t + 273.15)) for p, t in pt) / len(pt)
        return rho, None
    return RHO_SL, "no density columns; assuming ISA sea level (record baro+temp)"


def _sl_equivalent(row: dict, rho: float) -> dict:
    """Map a measured row to its ISA-sea-level equivalent operating point.

    Prop-map identities at a matched *thrust*: T ∝ ρ n² (so T_sl = T·ρ_sl/ρ
    at the measured rpm), n ∝ 1/√ρ, torque is density-invariant, and shaft/
    electrical power ∝ n ∝ 1/√ρ. Current (≈ Q/kt + i0) is left unscaled.
    """
    s_n = math.sqrt(rho / RHO_SL)
    out = {"thrust_gf": row["thrust_gf"] * RHO_SL / rho}
    if "rpm" in row:
        out["rpm"] = row["rpm"] * s_n
    if "current_a" in row:
        out["current_a"] = row["current_a"]
    if "voltage_v" in row and "current_a" in row:
        out["power_w"] = row["voltage_v"] * row["current_a"] * s_n
    return out


def _row(name: str, pred: float, meas: float, band: float) -> CorrelationRow:
    delta = (meas - pred) / pred * 100.0
    return CorrelationRow(name, pred, round(meas, 1), round(delta, 1),
                          band, abs(delta) <= band)


def _correlate_b1(
    rows: list[dict], rho: float, b1: dict
) -> tuple[list[CorrelationRow], list[str]]:
    """Correlate the full sweep: every predicted point, all measurable axes."""
    out: list[CorrelationRow] = []
    notes: list[str] = []
    tol = b1["tolerances"]
    band_tp = float(tol["thrust_power_pct"])
    band_i = float(tol["current_pct"])
    band_n = float(tol.get("rpm_pct", 5))
    sl = [(_sl_equivalent(r, rho), r) for r in rows]

    for pred in b1.get("predictions", []):
        frac = pred.get("thrust_frac_of_max", 1.0)
        target = float(pred["thrust_gf"])
        tag = f"@{frac:.0%}"
        if frac >= 0.999:
            # full throttle is whatever the string tops out at: max thrust IS
            # the measurand, so every axis is compared absolutely
            slk, raw = max(sl, key=lambda t: t[0]["thrust_gf"])
            out.append(_row(f"thrust {tag} (gf)", target,
                            slk["thrust_gf"], band_tp))
            scale = 1.0
        else:
            # partial points: the operator aimed near the target; judge the
            # model AT the matched thrust (rpm ∝ √T, P ∝ T^1.5 on the prop
            # map), not how precisely they aimed
            slk, raw = min(sl, key=lambda t: abs(t[0]["thrust_gf"] - target))
            if abs(slk["thrust_gf"] - target) > MATCH_BAND * target:
                notes.append(f"no measured point near the {tag} target "
                             f"({target:.0f} gf) — sweep did not cover it")
                continue
            scale = slk["thrust_gf"] / target
        if "rpm" in slk and pred.get("rpm"):
            out.append(_row(f"rpm {tag}", float(pred["rpm"]) * scale**0.5,
                            slk["rpm"], band_n))
        if "power_w" in slk and pred.get("electrical_power_w"):
            out.append(_row(f"elec power {tag} (W)",
                            float(pred["electrical_power_w"]) * scale**1.5,
                            slk["power_w"], band_tp))
        if frac >= 0.999 and "current_a" in raw and pred.get("motor_current_a"):
            # bus ≈ motor current only at duty ≈ 1; partial points are bus-side
            out.append(_row("current at max (A)",
                            float(pred["motor_current_a"]),
                            raw["current_a"], band_i))
    return out, notes


def _correlate_b3(rows: list[dict], rho: float, b3: dict) -> list[CorrelationRow]:
    """Hover-point string power, when the sweep passed close enough by rpm."""
    pred = (b3.get("predictions") or [{}])[0]
    if not pred.get("rpm") or not pred.get("electrical_power_w"):
        return []
    sl = [_sl_equivalent(r, rho) for r in rows if "rpm" in r]
    sl = [s for s in sl if "power_w" in s]
    if not sl:
        return []
    target_rpm = float(pred["rpm"])
    best = min(sl, key=lambda s: abs(s["rpm"] - target_rpm))
    if abs(best["rpm"] - target_rpm) > B3_MATCH_BAND * target_rpm:
        return []
    band = float(b3["tolerances"].get("power_pct", 5))
    scale = (best["rpm"] / target_rpm) ** 3  # P ∝ n³ at the matched point
    return [_row("B3 hover power (W)",
                 float(pred["electrical_power_w"]) * scale,
                 best["power_w"], band)]


def _card(cards: dict | None, card_id: str) -> dict | None:
    if not cards:
        return None
    return next((c for c in cards.get("cards", []) if c["id"] == card_id), None)


def ingest_thrust_csv(
    db, component_id: str, csv_path: str | Path,
    prop_designation: str, design_hash: str | None = None,
    cards: dict | None = None, *,
    prop_component_id: str | None = None,
    esc_efficiency: float = 0.97,
    project: str | Path | None = None,
    operator: str | None = None,
    calibration_date: str | None = None,
    calibration_ref: str | None = None,
    environment: str | None = None,
) -> IngestResult:
    motor = db.get(component_id)
    if motor.kind != "motor":
        raise TypeError(f"{component_id} is not a motor")
    rows = read_thrust_csv(csv_path)
    best = max(rows, key=lambda r: r["thrust_gf"])
    rho, rho_note = _air_density(rows)

    result = IngestResult(
        component_id=component_id, n_rows=len(rows),
        max_thrust_gf=best["thrust_gf"], rho=round(rho, 4),
    )
    if rho_note:
        result.notes.append(rho_note)

    b1 = _card(cards, "B1")
    if b1:
        result.correlation, match_notes = _correlate_b1(rows, rho, b1)
        result.notes.extend(match_notes)
    b3 = _card(cards, "B3")
    if b3:
        result.correlation_b3 = _correlate_b3(rows, rho, b3)

    # motor parameter fit -> P2 upgrades of the values gates actually consume
    if prop_component_id is not None:
        prop = db.get(prop_component_id)
        result.fit = fit_motor(
            rows, prop.c_p, prop.diameter.to("m").magnitude, rho,
            esc_efficiency=esc_efficiency,
            r_seed=motor.r_phase.to("ohm").magnitude,
        )
        if result.fit is None:
            result.notes.append(
                "motor fit skipped: need ≥3 rows with rpm+current+voltage and "
                "a torque-increasing sweep"
            )
        else:
            result.fit_refused = check_fit(result.fit, motor)
    else:
        result.notes.append(
            "no prop selection available (run with --project): "
            "kv/r_phase/i0 fit skipped"
        )

    src = f"thrust stand {Path(csv_path).name}"
    if result.fit and not result.fit_refused:
        for param, value, unit in (
            ("kv", result.fit.kv_rpm_v, "rpm/V"),
            ("r_phase", result.fit.r_phase_ohm, "ohm"),
            ("i0", result.fit.i0_a, "A"),
        ):
            if value is None:
                result.notes.append(
                    f"{param} not fitted (no full-throttle row with voltage)"
                )
                continue
            db.upgrade_param(component_id, param, value, unit, Provenance.P2, src)
            result.upgraded.append(f"{param} = {value:.4g} {unit} -> P2")

    # keep the raw full-throttle bench point in the thrust table
    motor = db.get(component_id)  # re-read: may carry fresh P2 params
    v = best.get("voltage_v", motor.s_max * 3.7)
    new_point = PropPoint(
        prop=prop_designation,
        voltage=f"{v} V",
        throttle=1.0,
        thrust={"magnitude": best["thrust_gf"], "unit": "gf",
                "provenance": "P2", "source": src},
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
            "prop": prop_designation, "rho": result.rho,
            "fit": result.fit.summary() if result.fit else None,
            "fit_refused": result.fit_refused,
            "correlation": [r.__dict__ for r in result.correlation],
        },
        design_hash=design_hash, data_uri=str(csv_path),
        operator=operator, calibration_date=calibration_date,
        calibration_ref=calibration_ref, environment=environment,
    )

    if project is not None and design_hash is not None:
        for card_id, corr in (("B1", result.correlation),
                              ("B3", result.correlation_b3)):
            if not corr:
                continue
            append_entry(project, TestLogEntry(
                card_id=card_id, design_hash=design_hash, rig="thrust_stand",
                measured={"max_thrust_gf": best["thrust_gf"], "rho": result.rho},
                correlation=[CorrelationRecord(**r.__dict__) for r in corr],
                verdict="pass" if all(r.ok for r in corr) else "out_of_band",
                source=Path(csv_path).name, operator=operator,
                calibration_date=calibration_date,
                calibration_ref=calibration_ref,
                environment=environment,
                recorded_utc=now_utc(),
            ))
    return result
