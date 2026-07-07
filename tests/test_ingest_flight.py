import math

import pytest

from droneforge.core.testlog import TestLog
from droneforge.ingest import ingest_flight_log
from droneforge.ingest.flight_log import find_hover, read_flight_csv
from droneforge.kernels.atmosphere import RHO_SL, isa_density
from droneforge.core.units import qty

HOVER_W = 1200.0
HOVER_V = 47.0
HOVER_I = HOVER_W / HOVER_V
ALT_M = 500.0


def _flight_csv(hover_s=120.0, alt=ALT_M) -> str:
    """Idle -> climb -> hover -> descent, 1 Hz samples."""
    lines = ["time_s,voltage_v,current_a,altitude_m,groundspeed_m_s"]
    t = 0.0

    def seg(seconds, v, i, alt_fn, gs=0.0):
        nonlocal t
        for _ in range(int(seconds)):
            lines.append(f"{t:.0f},{v:.2f},{i:.2f},{alt_fn(t):.2f},{gs:.1f}")
            t += 1.0

    seg(20, 50.4, 1.5, lambda _: alt - 50)                     # armed idle
    t0 = t
    seg(25, 48.5, HOVER_I * 1.5, lambda x: alt - 50 + 2 * (x - t0))  # climb
    seg(hover_s, HOVER_V, HOVER_I,
        lambda x: alt + 0.4 * math.sin(x / 7.0))               # hover
    t1 = t
    seg(20, 48.0, HOVER_I * 0.6, lambda x: alt - 2.5 * (x - t1), gs=0.5)
    return "\n".join(lines) + "\n"


def test_hover_detection_picks_the_hover(tmp_path):
    p = tmp_path / "flight.csv"
    p.write_text(_flight_csv())
    samples = read_flight_csv(p)
    k, j, _ = find_hover(samples)
    window = samples[k:j]
    dur = window[-1].t - window[0].t
    assert 110 <= dur <= 130
    mean_p = sum(s.v * s.i for s in window) / len(window)
    assert mean_p == pytest.approx(HOVER_W, rel=0.01)


def test_flight_correlates_and_records(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    p = tmp_path / "flight.csv"
    p.write_text(_flight_csv())
    rho = isa_density(qty(ALT_M, "m")).magnitude
    s_sl = math.sqrt(rho / RHO_SL)
    usable_wh = 800.0
    rho_d = 0.9
    pred_endur = usable_wh / (HOVER_W * math.sqrt(rho / rho_d)) * 60.0
    cards = {"cards": [{
        "id": "F1",
        "predictions": [{
            "hover_power_w": round(HOVER_W * s_sl, 0),
            "hover_bus_current_a": round(HOVER_I * s_sl, 1),
            "endurance_min_design_density": round(pred_endur, 1),
        }],
        "tolerances": {"energy_pct": 8},
    }]}
    res = ingest_flight_log(
        p, cards, usable_energy_wh=usable_wh, rho_design=rho_d,
        design_hash="sha256:x", project=proj, operator="iv",
    )
    assert res.all_within_band, [r for r in res.correlation if not r.ok]
    assert len(res.correlation) == 3
    entry = TestLog.load(proj).latest("sha256:x")["F1"]
    assert entry.verdict == "pass"
    assert entry.rig == "flight"
    assert entry.measured["hover_s"] >= 110


def test_flight_out_of_band_flags(tmp_path):
    p = tmp_path / "flight.csv"
    p.write_text(_flight_csv())
    cards = {"cards": [{
        "id": "F1",
        "predictions": [{"hover_power_w": HOVER_W * 0.80}],  # model 20% optimistic
        "tolerances": {"energy_pct": 8},
    }]}
    res = ingest_flight_log(p, cards)
    assert res.correlation and not res.all_within_band


def test_flight_needs_a_real_hover(tmp_path):
    p = tmp_path / "hop.csv"
    p.write_text(_flight_csv(hover_s=10.0))
    with pytest.raises(ValueError, match="stable hover"):
        ingest_flight_log(p)
