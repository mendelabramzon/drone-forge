import pytest

from droneforge.core.provenance import Provenance
from droneforge.core.testlog import TestLog
from droneforge.db import ComponentDB
from droneforge.ingest import ingest_battery_csv

BATT = "battery.tattu.12s-22000-25c"  # 22 Ah, r_int 30 mohm datasheet


def _pulse_csv(r0_ohm: float, ocv: float = 50.4, i_1c: float = 22.0) -> str:
    """Rest -> 1C pulse -> rest -> 5C pulse -> rest, pure-ohmic ECM."""
    lines = ["time_s,voltage_v,current_a"]
    t = 0.0

    def seg(current, seconds):
        nonlocal t
        for _ in range(int(seconds)):
            v = ocv - current * r0_ohm
            lines.append(f"{t:.1f},{v:.4f},{current:.2f}")
            t += 1.0

    seg(0.0, 5)
    seg(1.0 * i_1c, 10)
    seg(0.0, 5)
    seg(5.0 * i_1c, 10)
    seg(0.0, 5)
    return "\n".join(lines) + "\n"


def _cards(r0_mohm: float, i_1c: float = 22.0, cells: int = 12) -> dict:
    return {"cards": [{
        "id": "B2",
        "predictions": [{
            "r0_mohm_pack": round(r0_mohm, 1),
            "sag_v_at_1c": round(i_1c * 1.0 * r0_mohm / 1000.0, 2),
            "sag_v_at_5c": round(i_1c * 5.0 * r0_mohm / 1000.0, 2),
        }],
        "tolerances": {"v_per_cell_mv": 30},
        "pass": f"within ±30 mV/cell x {cells} cells",
    }]}


@pytest.fixture
def fresh_db(tmp_path):
    return ComponentDB.open_or_seed(tmp_path / "batt.db")


def test_battery_ingest_in_band_upgrades(fresh_db, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    p = tmp_path / "pulse.csv"
    p.write_text(_pulse_csv(r0_ohm=0.030))  # exactly the datasheet
    res = ingest_battery_csv(
        fresh_db, BATT, p, design_hash="sha256:x", cards=_cards(30.0),
        project=proj, operator="iv",
    )
    assert res.r0_mohm_pack == pytest.approx(30.0, rel=0.02)
    assert res.sag_v[1.0] == pytest.approx(0.66, abs=0.02)
    assert res.sag_v[5.0] == pytest.approx(3.30, abs=0.05)
    assert res.all_within_band, [r for r in res.correlation if not r.ok]
    assert len(res.correlation) == 3  # R0 + sag@1C + sag@5C
    batt = fresh_db.get(BATT)
    assert batt.r_int.provenance is Provenance.P2
    assert batt.r_int.magnitude == pytest.approx(30.0, rel=0.02)
    assert TestLog.load(proj).latest("sha256:x")["B2"].verdict == "pass"


def test_battery_ingest_out_of_band_and_guardrail(fresh_db, tmp_path):
    p = tmp_path / "pulse.csv"
    p.write_text(_pulse_csv(r0_ohm=0.060))  # 2x the datasheet: tired pack
    res = ingest_battery_csv(fresh_db, BATT, p, cards=_cards(30.0))
    assert not res.all_within_band
    # +100% is beyond the ±50% guardrail: refuse the upgrade, keep P0
    assert not res.upgraded
    assert fresh_db.get(BATT).r_int.provenance is Provenance.P0
    assert any("not upgraded" in n for n in res.notes)


def test_battery_ingest_needs_edges(fresh_db, tmp_path):
    p = tmp_path / "flat.csv"
    p.write_text("time_s,voltage_v,current_a\n" +
                 "\n".join(f"{t},50.4,0.0" for t in range(10)) + "\n")
    with pytest.raises(ValueError, match="no pulse edges"):
        ingest_battery_csv(fresh_db, BATT, p)
