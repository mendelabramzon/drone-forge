import pytest

from droneforge.ai import approve_candidate, queue_candidate, review_queue
from droneforge.core.provenance import Provenance


def test_requirements_compiled(geomag_reqs):
    ids = {r.id for r in geomag_reqs.requirements}
    for expected in (
        "REQ-PRF-001", "REQ-ENV-004", "REQ-PWR-001", "REQ-PWR-002",
        "REQ-MAG-001", "REQ-MAG-002", "REQ-MAS-002", "REQ-ELC-002",
        "REQ-SIM-001", "REQ-TRN-001",
    ):
        assert expected in ids
    # derived hot-high density at 4500 m, +35 C mission (offset above ISA)
    rho = float(geomag_reqs.value("REQ-ENV-004").magnitude)
    assert rho < 0.777  # hot day must be thinner than ISA 0.7768
    assert rho == pytest.approx(0.65, rel=0.05)
    # H6-style override arrived
    assert float(geomag_reqs.value("REQ-PWR-001")) == 0.50


def test_db_seed_and_upgrade(db):
    assert db.count() >= 40
    snap0 = db.snapshot_hash()
    m = db.get("motor.tmotor.u8ii-kv100")
    assert m.kv.provenance is Provenance.P0
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "r_phase", 180.0, "mohm", Provenance.P2,
        "bench",
    )
    m2 = db.get("motor.tmotor.u8ii-kv100")
    assert m2.r_phase.provenance is Provenance.P2
    assert m2.r_phase.magnitude == pytest.approx(0.18)  # normalized to ohm
    assert db.snapshot_hash() != snap0


def test_review_queue_flow(db):
    candidate = {
        "kind": "motor", "id": "motor.test.extracted", "mpn": "TEST-1",
        "manufacturer": "TestCo", "mass": "100 g", "kv": "500 rpm/V",
        "r_phase": "50 mohm", "i0": "0.5 A", "max_current": "30 A",
        "max_power": "600 W", "s_min": 4, "s_max": 6, "prop_min": "10 in",
        "prop_max": "13 in", "max_winding_temp": "155 degC",
    }
    queue_candidate(db, candidate)
    assert any(e["candidate"]["id"] == "motor.test.extracted" for e in review_queue(db))
    with pytest.raises(KeyError):
        db.get("motor.test.extracted")  # queued, NOT inserted
    approve_candidate(db, "motor.test.extracted", approver="test")
    assert db.get("motor.test.extracted").mpn == "TEST-1"
    assert not any(
        e["candidate"]["id"] == "motor.test.extracted" for e in review_queue(db)
    )


def test_invalid_candidate_rejected(db):
    bad = {"kind": "motor", "id": "motor.bad", "mpn": "X", "manufacturer": "Y",
           "mass": 100}  # bare number
    with pytest.raises(ValueError):
        queue_candidate(db, bad)
