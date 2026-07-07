"""L8: flight log -> hover power/endurance vs card F1 (§4.9) — the fly leg.

Accepts an ArduPilot dataflash `.bin` (via pymavlink's DFReader, part of the
`sitl` extra) or a GCS CSV export with columns (case-insensitive):
    time_s, voltage_v, current_a, altitude_m [, groundspeed_m_s]

The longest stable hover window (near-constant altitude, low ground speed,
motors loaded) yields mean electrical power and bus current; endurance is
extrapolated from the design's usable energy. Density corrections use ISA at
the window's mean altitude (AMSL): at fixed weight P ∝ 1/√ρ. Results are
vehicle-level, so they land in the project testlog (card F1), not in the
per-component measurements table.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path

from droneforge.core.testlog import (
    CorrelationRecord,
    TestLogEntry,
    append_entry,
    now_utc,
)
from droneforge.core.units import qty
from droneforge.ingest.thrust_stand import CorrelationRow, _card, _norm_row
from droneforge.kernels.atmosphere import RHO_SL, isa_density

HOVER_MIN_S = 60.0
HOVER_FALLBACK_S = 20.0
GS_MAX = 1.5  # m/s
ALT_TOL_M = 2.0
LOAD_FRAC = 0.25  # of max seen current: below this the motors aren't lifting


@dataclass
class FlightSample:
    t: float
    v: float
    i: float
    alt: float | None = None
    gs: float | None = None


@dataclass
class FlightIngestResult:
    n_samples: int
    hover_t0: float
    hover_t1: float
    mean_power_w: float
    mean_current_a: float
    mean_voltage_v: float
    mean_alt_m: float | None
    rho: float
    endurance_extrap_min: float | None = None
    correlation: list[CorrelationRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def duration_s(self) -> float:
        return self.hover_t1 - self.hover_t0

    @property
    def all_within_band(self) -> bool:
        return all(r.ok for r in self.correlation)


def read_flight_csv(path: str | Path) -> list[FlightSample]:
    out = []
    with open(path, newline="") as f:
        for raw in csv.DictReader(f):
            r = _norm_row(raw)
            if "time_s" in r and "voltage_v" in r and "current_a" in r:
                out.append(FlightSample(
                    t=r["time_s"], v=r["voltage_v"], i=r["current_a"],
                    alt=r.get("altitude_m"), gs=r.get("groundspeed_m_s"),
                ))
    if len(out) < 10:
        raise ValueError(
            f"{path}: need a time series with time_s + voltage_v + current_a"
        )
    return out


def read_dataflash(path: str | Path) -> list[FlightSample]:
    """ArduPilot .bin via pymavlink (ships with the `sitl` extra)."""
    try:
        from pymavlink import DFReader
    except ImportError as e:
        raise RuntimeError(
            "reading .bin dataflash logs needs pymavlink — "
            "`uv sync --extra sitl` (or export a CSV from your GCS)"
        ) from e

    log = DFReader.DFReader_binary(str(path))
    bat: list[FlightSample] = []
    alt_series: list[tuple[float, float]] = []
    gs_series: list[tuple[float, float]] = []
    while True:
        m = log.recv_match(type=["BAT", "CURR", "POS", "GPS"])
        if m is None:
            break
        kind = m.get_type()
        t = getattr(m, "_timestamp", None)
        if t is None:
            continue
        if kind in ("BAT", "CURR"):
            v = getattr(m, "Volt", None)
            i = getattr(m, "Curr", None)
            if v is not None and i is not None:
                bat.append(FlightSample(t=t, v=float(v), i=float(i)))
        elif kind == "POS":
            alt_series.append((t, float(m.Alt)))
        elif kind == "GPS":
            if getattr(m, "Alt", None) is not None:
                alt_series.append((t, float(m.Alt)))
            if getattr(m, "Spd", None) is not None:
                gs_series.append((t, float(m.Spd)))
    if not bat:
        raise ValueError(f"{path}: no BAT/CURR records in the log")

    def hold(series: list[tuple[float, float]], t: float) -> float | None:
        prev = None
        for ts, val in series:
            if ts > t:
                break
            prev = val
        return prev

    for s in bat:
        s.alt = hold(alt_series, s.t)
        s.gs = hold(gs_series, s.t)
    t0 = bat[0].t
    for s in bat:
        s.t -= t0
    return bat


def read_flight_log(path: str | Path) -> list[FlightSample]:
    p = Path(path)
    if p.suffix.lower() == ".bin":
        return read_dataflash(p)
    return read_flight_csv(p)


def find_hover(samples: list[FlightSample]) -> tuple[int, int, list[str]]:
    """Longest run that looks like a stable hover; (start, end) indices."""
    i_max = max(s.i for s in samples)
    notes: list[str] = []

    def hoverish(s: FlightSample, alt_ref: float | None) -> bool:
        if s.i < LOAD_FRAC * i_max:
            return False
        if s.gs is not None and s.gs > GS_MAX:
            return False
        if s.alt is not None and alt_ref is not None:
            return abs(s.alt - alt_ref) <= ALT_TOL_M
        return True

    best: tuple[float, int, int] | None = None
    k = 0
    n = len(samples)
    while k < n:
        if samples[k].i < LOAD_FRAC * i_max:
            k += 1
            continue
        alts: list[float] = []
        j = k
        while j < n:
            ref = sum(alts) / len(alts) if alts else samples[j].alt
            if not hoverish(samples[j], ref):
                break
            if samples[j].alt is not None:
                alts.append(samples[j].alt)
            j += 1
        dur = samples[j - 1].t - samples[k].t if j > k else 0.0
        if j > k and (best is None or dur > best[0]):
            best = (dur, k, j)
        k = max(j, k + 1)

    if best is None:
        raise ValueError("no hover-like segment found (loaded, level, slow)")
    dur, k, j = best
    if dur < HOVER_FALLBACK_S:
        raise ValueError(
            f"longest hover-like segment is {dur:.0f} s — need at least "
            f"{HOVER_FALLBACK_S:.0f} s of stable hover"
        )
    if dur < HOVER_MIN_S:
        notes.append(
            f"hover window is {dur:.0f} s (< {HOVER_MIN_S:.0f} s the card asks "
            "for) — treat the correlation as preliminary"
        )
    return k, j, notes


def ingest_flight_log(
    path: str | Path,
    cards: dict | None = None, *,
    usable_energy_wh: float | None = None,
    rho_design: float | None = None,
    design_hash: str | None = None,
    project: str | Path | None = None,
    operator: str | None = None,
) -> FlightIngestResult:
    samples = read_flight_log(path)
    k, j, notes = find_hover(samples)
    window = samples[k:j]

    powers = [s.v * s.i for s in window]
    mean_p = sum(powers) / len(powers)
    mean_i = sum(s.i for s in window) / len(window)
    mean_v = sum(s.v for s in window) / len(window)
    alts = [s.alt for s in window if s.alt is not None]
    mean_alt = sum(alts) / len(alts) if alts else None

    if mean_alt is not None and 0 <= mean_alt <= 11000:
        rho = isa_density(qty(mean_alt, "m")).magnitude
    else:
        rho = RHO_SL
        notes.append("no altitude data; assuming ISA sea level density")

    result = FlightIngestResult(
        n_samples=len(samples), hover_t0=window[0].t, hover_t1=window[-1].t,
        mean_power_w=round(mean_p, 1), mean_current_a=round(mean_i, 2),
        mean_voltage_v=round(mean_v, 2),
        mean_alt_m=round(mean_alt, 1) if mean_alt is not None else None,
        rho=round(rho, 4), notes=notes,
    )

    if usable_energy_wh is not None:
        rho_d = rho_design or RHO_SL
        p_dd = mean_p * math.sqrt(rho / rho_d)  # P ∝ 1/√ρ at fixed weight
        result.endurance_extrap_min = round(usable_energy_wh / p_dd * 60.0, 1)

    f1 = _card(cards, "F1")
    if f1:
        pred = (f1.get("predictions") or [{}])[0]
        band = float(f1["tolerances"].get("energy_pct", 8))
        s_sl = math.sqrt(rho / RHO_SL)

        def corr(name, p_val, m_val):
            delta = (m_val - p_val) / p_val * 100.0
            result.correlation.append(CorrelationRow(
                name, float(p_val), round(m_val, 1), round(delta, 1),
                band, abs(delta) <= band,
            ))

        if pred.get("hover_power_w"):
            corr("hover power SL-eq (W)", pred["hover_power_w"], mean_p * s_sl)
        if pred.get("hover_bus_current_a"):
            corr("hover bus current SL-eq (A)", pred["hover_bus_current_a"],
                 mean_i * s_sl)
        if pred.get("endurance_min_design_density") and result.endurance_extrap_min:
            corr("endurance @design rho (min)",
                 pred["endurance_min_design_density"],
                 result.endurance_extrap_min)

    if project is not None and design_hash is not None and result.correlation:
        append_entry(project, TestLogEntry(
            card_id="F1", design_hash=design_hash, rig="flight",
            measured={
                "hover_power_w": result.mean_power_w,
                "hover_bus_current_a": result.mean_current_a,
                "hover_s": round(result.duration_s, 1),
                "rho": result.rho,
                **({"endurance_extrap_min": result.endurance_extrap_min}
                   if result.endurance_extrap_min else {}),
            },
            correlation=[CorrelationRecord(**r.__dict__)
                         for r in result.correlation],
            verdict="pass" if result.all_within_band else "out_of_band",
            source=Path(path).name, operator=operator,
            recorded_utc=now_utc(),
        ))
    return result
