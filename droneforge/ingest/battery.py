"""L8: battery cycler pulse CSV -> DC-IR + sag correlation -> r_int at P2 (§4.9).

CSV columns (case-insensitive, extras ignored): time_s, voltage_v, current_a
(discharge positive). Procedure per card B2: rest, then 10 s discharge pulses
at ~1C and ~5C. R0 comes from the voltage step across every current edge
(the ECM's ohmic term); sag per pulse is rest-voltage minus plateau mean.

The bench tests ONE pack; when the design flies `series` packs in series the
string-equivalent values (×series) are what the B2 card predicts, so
correlation scales the measurement up while the DB upgrade stores the
per-pack r_int. Sag bands are the card's ±30 mV/cell × cell count.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from droneforge.core.provenance import Provenance
from droneforge.core.testlog import (
    CorrelationRecord,
    TestLogEntry,
    append_entry,
    now_utc,
)
from droneforge.ingest.thrust_stand import CorrelationRow, _card, _norm_row

REST_FRAC = 0.10  # below this fraction of 1C the pack is "at rest"
EDGE_FRAC = 0.50  # a step bigger than this fraction of 1C is a pulse edge
PLATEAU_MATCH = 0.25  # a plateau within ±25% of k·1C is "the kC pulse"
R_GUARD_BAND = 0.50  # refuse r_int upgrades further than ±50% from datasheet


@dataclass
class BatteryIngestResult:
    component_id: str
    n_rows: int
    r0_mohm_pack: float | None = None  # one bench pack
    sag_v: dict[float, float] = field(default_factory=dict)  # c-rate -> volts
    upgraded: list[str] = field(default_factory=list)
    correlation: list[CorrelationRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def all_within_band(self) -> bool:
        return all(r.ok for r in self.correlation)


def read_cycler_csv(path: str | Path) -> list[dict]:
    rows = []
    with open(path, newline="") as f:
        for raw in csv.DictReader(f):
            r = _norm_row(raw)
            if "voltage_v" in r and "current_a" in r:
                rows.append(r)
    if len(rows) < 5:
        raise ValueError(f"{path}: need a time series with voltage_v + current_a")
    return rows


def _r0_from_edges(rows: list[dict], i_1c: float) -> tuple[float | None, int]:
    """Mean −dV/dI over every pulse edge; ohmic term of the ECM."""
    vals = []
    for prev, cur in zip(rows, rows[1:], strict=False):
        di = cur["current_a"] - prev["current_a"]
        if abs(di) < EDGE_FRAC * i_1c:
            continue
        r0 = -(cur["voltage_v"] - prev["voltage_v"]) / di
        if 0.0 < r0 < 1.0:  # ohms; anything else is sensor noise
            vals.append(r0)
    if not vals:
        return None, 0
    return sum(vals) / len(vals), len(vals)


def _pulse_sags(rows: list[dict], i_1c: float) -> dict[float, float]:
    """rest-V minus plateau-mean-V for each ~kC pulse (k = 1, 5)."""
    sags: dict[float, float] = {}
    v_rest = None
    k = 0
    n = len(rows)
    while k < n:
        i_k = rows[k]["current_a"]
        if i_k < REST_FRAC * i_1c:
            v_rest = rows[k]["voltage_v"]
            k += 1
            continue
        # a pulse starts: collect the plateau (near-constant current)
        j = k
        while j < n and abs(rows[j]["current_a"] - i_k) < 0.15 * max(i_k, i_1c):
            j += 1
        plateau = rows[k:j]
        if len(plateau) >= 3 and v_rest is not None:
            i_mean = sum(r["current_a"] for r in plateau) / len(plateau)
            v_mean = sum(r["voltage_v"] for r in plateau) / len(plateau)
            for c_rate in (1.0, 5.0):
                if abs(i_mean - c_rate * i_1c) <= PLATEAU_MATCH * c_rate * i_1c:
                    sags.setdefault(c_rate, v_rest - v_mean)
        k = j
    return sags


def ingest_battery_csv(
    db, component_id: str, csv_path: str | Path,
    design_hash: str | None = None, cards: dict | None = None, *,
    series: int = 1,
    project: str | Path | None = None,
    operator: str | None = None,
    calibration_date: str | None = None,
    calibration_ref: str | None = None,
    environment: str | None = None,
) -> BatteryIngestResult:
    battery = db.get(component_id)
    if battery.kind != "battery":
        raise TypeError(f"{component_id} is not a battery")
    rows = read_cycler_csv(csv_path)
    i_1c = battery.capacity.to("Ah").magnitude

    result = BatteryIngestResult(component_id=component_id, n_rows=len(rows))
    r0_ohm, n_edges = _r0_from_edges(rows, i_1c)
    if r0_ohm is None:
        raise ValueError(
            f"{csv_path}: no pulse edges found (steps must exceed "
            f"{EDGE_FRAC:.0%} of 1C = {EDGE_FRAC * i_1c:.1f} A)"
        )
    result.r0_mohm_pack = r0_ohm * 1000.0
    result.notes.append(f"R0 from {n_edges} pulse edge(s)")
    result.sag_v = _pulse_sags(rows, i_1c)

    b2 = _card(cards, "B2")
    if b2:
        pred = (b2.get("predictions") or [{}])[0]
        cells = battery.s * series
        allow_v = float(b2["tolerances"].get("v_per_cell_mv", 30)) / 1000.0 * cells
        if pred.get("r0_mohm_pack"):
            p = float(pred["r0_mohm_pack"])  # string-equivalent mOhm
            m = result.r0_mohm_pack * series
            # the ±30 mV/cell allowance at the 5C point, expressed on R0
            band_pct = allow_v / (5.0 * i_1c * p / 1000.0) * 100.0
            delta = (m - p) / p * 100.0
            result.correlation.append(CorrelationRow(
                "R0 string (mOhm)", p, round(m, 2), round(delta, 1),
                round(band_pct, 1), abs(delta) <= band_pct,
            ))
        for c_rate, key in ((1.0, "sag_v_at_1c"), (5.0, "sag_v_at_5c")):
            if c_rate in result.sag_v and pred.get(key):
                p = float(pred[key])
                m = result.sag_v[c_rate] * series
                band_pct = allow_v / p * 100.0
                delta = (m - p) / p * 100.0
                result.correlation.append(CorrelationRow(
                    f"sag @{c_rate:.0f}C (V)", p, round(m, 3), round(delta, 1),
                    round(band_pct, 1), abs(delta) <= band_pct,
                ))

    # provenance upgrade: per-pack DC-IR is what the ECM consumes
    sheet = battery.r_int.to("mohm").magnitude
    src = f"cycler {Path(csv_path).name}"
    if abs(result.r0_mohm_pack - sheet) <= R_GUARD_BAND * sheet:
        db.upgrade_param(component_id, "r_int", result.r0_mohm_pack, "mohm",
                         Provenance.P2, src)
        result.upgraded.append(f"r_int = {result.r0_mohm_pack:.1f} mohm -> P2")
    else:
        result.notes.append(
            f"r_int not upgraded: measured {result.r0_mohm_pack:.1f} mohm vs "
            f"datasheet {sheet:.1f} (> ±{R_GUARD_BAND:.0%}) — "
            "check pack id / connections"
        )

    db.add_measurement(
        component_id, rig="cycler",
        summary={
            "rows": len(rows), "r0_mohm_pack": round(result.r0_mohm_pack, 2),
            "sag_v": {f"{k:.0f}C": round(v, 3) for k, v in result.sag_v.items()},
            "edges": n_edges,
            "correlation": [r.__dict__ for r in result.correlation],
        },
        design_hash=design_hash, data_uri=str(csv_path),
        operator=operator, calibration_date=calibration_date,
        calibration_ref=calibration_ref, environment=environment,
    )

    if project is not None and design_hash is not None and result.correlation:
        append_entry(project, TestLogEntry(
            card_id="B2", design_hash=design_hash, rig="cycler",
            measured={"r0_mohm_pack": round(result.r0_mohm_pack, 2),
                      **{f"sag_v_at_{k:.0f}c": round(v, 3)
                         for k, v in result.sag_v.items()}},
            correlation=[CorrelationRecord(**r.__dict__)
                         for r in result.correlation],
            verdict="pass" if result.all_within_band else "out_of_band",
            source=Path(csv_path).name, operator=operator,
            calibration_date=calibration_date,
            calibration_ref=calibration_ref,
            environment=environment,
            recorded_utc=now_utc(),
        ))
    return result
