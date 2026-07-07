from droneforge.core.provenance import Provenance
from droneforge.ingest import ingest_thrust_csv

CSV = """Throttle (%),Thrust_g,Voltage_V,Current_A,RPM
25,1600,44.4,2.1,1900
50,3200,44.3,5.4,2650
100,6400,44.0,15.9,3800
"""


def test_thrust_ingest_upgrades_and_correlates(db, tmp_path):
    csv_path = tmp_path / "bench.csv"
    csv_path.write_text(CSV)
    cards = {
        "cards": [{
            "id": "B1",
            "predictions": [
                {"thrust_frac_of_max": 1.0, "thrust_gf": 9000.0,
                 "motor_current_a": 33.0},
            ],
            "tolerances": {"thrust_power_pct": 5, "current_pct": 10},
        }]
    }
    res = ingest_thrust_csv(
        db, "motor.tmotor.mn705s-kv125", csv_path, "MF2811",
        design_hash="sha256:test", cards=cards,
    )
    assert res.max_thrust_gf == 6400
    assert not res.all_within_band  # -29% vs the optimistic P0 model
    motor = db.get("motor.tmotor.mn705s-kv125")
    pt = [p for p in motor.thrust_points if p.prop == "MF2811"]
    assert len(pt) == 1
    assert pt[0].thrust.provenance is Provenance.P2
    assert db.measurements("motor.tmotor.mn705s-kv125")
