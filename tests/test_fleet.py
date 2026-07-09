"""Fleet-level P3 aggregation tests."""

from __future__ import annotations

import pytest

from droneforge.core.provenance import Provenance
from droneforge.db.fleet import (
    FleetRecord,
    fleet_statistics,
    upgrade_to_p3,
)
from droneforge.db.store import ComponentDB

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_records(
    component_id: str = "motor.tmotor.u8ii-kv100",
    param: str = "kv",
    unit: str = "rpm/V",
    vehicles: dict[str, list[float]] | None = None,
) -> list[FleetRecord]:
    """Build FleetRecords from {vehicle_id: [magnitudes]}."""
    if vehicles is None:
        vehicles = {"v1": [100.0]}
    records = []
    for vid, mags in vehicles.items():
        for m in mags:
            records.append(FleetRecord(
                component_id=component_id,
                param=param,
                vehicle_id=vid,
                magnitude=m,
                unit=unit,
                source=f"{vid}/B1",
            ))
    return records


def _fresh_db(tmp_path, name: str = "fleet.db") -> ComponentDB:
    return ComponentDB.open_or_seed(tmp_path / name)


# ---------------------------------------------------------------------------
# 1. FleetRecord creation
# ---------------------------------------------------------------------------

def test_fleet_record_creation():
    r = FleetRecord(
        component_id="motor.tmotor.u8ii-kv100",
        param="kv",
        vehicle_id="proj-alpha",
        magnitude=101.5,
        unit="rpm/V",
        source="proj-alpha/B1",
    )
    assert r.component_id == "motor.tmotor.u8ii-kv100"
    assert r.param == "kv"
    assert r.vehicle_id == "proj-alpha"
    assert r.magnitude == 101.5
    assert r.unit == "rpm/V"
    assert r.source == "proj-alpha/B1"


# ---------------------------------------------------------------------------
# 2. Fleet statistics — single vehicle
# ---------------------------------------------------------------------------

def test_fleet_statistics_single_vehicle():
    records = _make_records(vehicles={"v1": [100.0, 102.0]})
    stats = fleet_statistics(records)

    assert len(stats) == 1
    s = stats[0]
    assert s.component_id == "motor.tmotor.u8ii-kv100"
    assert s.param == "kv"
    assert s.n_vehicles == 1
    assert s.n_measurements == 2
    assert s.mean == pytest.approx(101.0)
    assert s.std > 0
    assert s.unit == "rpm/V"


# ---------------------------------------------------------------------------
# 3. Fleet statistics — multiple vehicles (convergence)
# ---------------------------------------------------------------------------

def test_fleet_statistics_multiple_vehicles():
    records = _make_records(vehicles={
        "v1": [100.0, 101.0],
        "v2": [100.5, 101.5],
        "v3": [100.2, 100.8],
    })
    stats = fleet_statistics(records)

    assert len(stats) == 1
    s = stats[0]
    assert s.n_vehicles == 3
    assert s.n_measurements == 6
    assert s.mean == pytest.approx(100.667, abs=0.01)
    assert s.std < 1.0  # tight cluster -> small std
    assert s.confidence_pct < 5.0  # narrow CI


# ---------------------------------------------------------------------------
# 4. Fleet statistics — empty input
# ---------------------------------------------------------------------------

def test_fleet_statistics_empty():
    assert fleet_statistics([]) == []


# ---------------------------------------------------------------------------
# 5. Upgrade to P3 — sufficient data
# ---------------------------------------------------------------------------

def test_upgrade_to_p3_sufficient_data(tmp_path):
    db = _fresh_db(tmp_path)
    records = _make_records(vehicles={
        "v1": [101.0],
        "v2": [101.5],
        "v3": [100.5],
    })
    stats = fleet_statistics(records)
    results = upgrade_to_p3(db, stats, min_vehicles=3, max_cv=0.10)

    assert len(results) == 1
    assert results[0]["status"] == "UPGRADE"
    assert results[0]["n_vehicles"] == 3

    # Verify the DB was actually updated
    comp = db.get("motor.tmotor.u8ii-kv100")
    assert comp.kv.provenance is Provenance.P3
    assert comp.kv.magnitude == pytest.approx(101.0, abs=0.01)


# ---------------------------------------------------------------------------
# 6. Upgrade to P3 — insufficient vehicles
# ---------------------------------------------------------------------------

def test_upgrade_to_p3_insufficient_vehicles(tmp_path):
    db = _fresh_db(tmp_path)
    records = _make_records(vehicles={
        "v1": [101.0],
        "v2": [101.5],
    })
    stats = fleet_statistics(records)
    results = upgrade_to_p3(db, stats, min_vehicles=3, max_cv=0.10)

    assert len(results) == 1
    assert results[0]["status"] == "SKIP"
    assert "insufficient vehicles" in results[0]["reason"]

    # DB unchanged
    comp = db.get("motor.tmotor.u8ii-kv100")
    assert comp.kv.provenance is Provenance.P0


# ---------------------------------------------------------------------------
# 7. Upgrade to P3 — high variance
# ---------------------------------------------------------------------------

def test_upgrade_to_p3_high_variance(tmp_path):
    db = _fresh_db(tmp_path)
    # Wide spread: values 50, 100, 150 -> CV ~= 0.408
    records = _make_records(vehicles={
        "v1": [50.0],
        "v2": [100.0],
        "v3": [150.0],
    })
    stats = fleet_statistics(records)
    results = upgrade_to_p3(db, stats, min_vehicles=3, max_cv=0.10)

    assert len(results) == 1
    assert results[0]["status"] == "SKIP"
    assert "high variance" in results[0]["reason"]

    # DB unchanged
    comp = db.get("motor.tmotor.u8ii-kv100")
    assert comp.kv.provenance is Provenance.P0


# ---------------------------------------------------------------------------
# 8. Upgrade to P3 — dry run (no DB changes)
# ---------------------------------------------------------------------------

def test_upgrade_to_p3_dry_run(tmp_path):
    db = _fresh_db(tmp_path)
    records = _make_records(vehicles={
        "v1": [101.0],
        "v2": [101.5],
        "v3": [100.5],
    })
    stats = fleet_statistics(records)
    results = upgrade_to_p3(db, stats, min_vehicles=3, max_cv=0.10,
                            dry_run=True)

    assert len(results) == 1
    assert results[0]["status"] == "UPGRADE"
    assert results[0]["reason"] == "dry-run"

    # DB must NOT have changed
    comp = db.get("motor.tmotor.u8ii-kv100")
    assert comp.kv.provenance is Provenance.P0
    assert comp.kv.magnitude == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 9. Upgrade to P3 — non-regression (already P2)
# ---------------------------------------------------------------------------

def test_upgrade_to_p3_non_regression(tmp_path):
    db = _fresh_db(tmp_path)

    # First upgrade kv to P2
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 102.0, "rpm/V",
        Provenance.P2, "bench run 1",
    )
    comp = db.get("motor.tmotor.u8ii-kv100")
    assert comp.kv.provenance is Provenance.P2
    assert comp.kv.magnitude == pytest.approx(102.0)

    # Fleet data agrees around 101 — P3 > P2, so upgrade should proceed
    records = _make_records(vehicles={
        "v1": [101.0],
        "v2": [101.5],
        "v3": [100.5],
    })
    stats = fleet_statistics(records)
    results = upgrade_to_p3(db, stats, min_vehicles=3, max_cv=0.10)

    assert len(results) == 1
    assert results[0]["status"] == "UPGRADE"

    comp_after = db.get("motor.tmotor.u8ii-kv100")
    assert comp_after.kv.provenance is Provenance.P3
    assert comp_after.kv.magnitude == pytest.approx(101.0, abs=0.01)
