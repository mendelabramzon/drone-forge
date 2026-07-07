"""Tests for electrical test cards (E1/E2), connector derating, fuse sizing,
and harness package expansion."""

import json

import pytest

from droneforge.electrical.rules import (
    DeratingResult,
    FuseSpec,
    check_connector_derating,
    fuse_for,
)


# --- connector derating ------------------------------------------------------


def test_connector_derating_passes():
    r = check_connector_derating("mains", "XT60", 40.0)
    assert r.ok
    assert r.utilisation < 1.0
    assert r.rating_a == 60.0


def test_connector_derating_fails():
    r = check_connector_derating("mains", "XT30", 28.0)
    assert not r.ok
    assert r.utilisation > 1.0


def test_connector_derating_unknown_connector():
    r = check_connector_derating("x", "UnknownConn", 10.0)
    assert not r.ok
    assert r.utilisation == pytest.approx(999.0, abs=1)


def test_connector_derating_at_boundary():
    r = check_connector_derating("feed", "XT60", 48.0)
    assert r.ok
    assert r.utilisation == pytest.approx(1.0)


# --- fuse sizing --------------------------------------------------------------


def test_fuse_for_low_current():
    f = fuse_for(3.0, 5.0)
    assert isinstance(f, FuseSpec)
    assert f.rating_a >= 3.0 * 1.25
    assert f.rating_a <= 5.0 * 2.0


def test_fuse_for_high_current():
    f = fuse_for(50.0, 80.0)
    assert f.rating_a >= 50.0 * 1.25


def test_fuse_for_signal_current():
    f = fuse_for(0.5, 1.5)
    assert f.rating_a >= 1


# --- harness continuity checklist & power-up ----------------------------------


def test_continuity_checklist(geomag_mission, geomag_reqs):
    """The harness produces a non-empty continuity checklist."""
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    from droneforge.electrical import synthesize_harness

    harness, _ = synthesize_harness(design, db)
    checklist = harness.continuity_checklist()
    assert len(checklist) > 0
    continuity = [c for c in checklist if c["test"] == "continuity"]
    isolation = [c for c in checklist if c["test"] == "isolation"]
    assert len(continuity) == len(harness.nets)
    assert len(isolation) > 0
    for c in checklist:
        assert c["seq"] > 0
        assert c["net"]
        assert c["expect"]


def test_powerup_sequence(geomag_mission, geomag_reqs):
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    from droneforge.electrical import synthesize_harness

    harness, _ = synthesize_harness(design, db)
    steps = harness.powerup_sequence()
    assert len(steps) >= 5
    assert steps[0]["action"] == "Pre-power inspection"
    assert any("battery" in s["action"].lower() for s in steps)
    for s in steps:
        assert s["seq"] > 0
        assert s["expect"]


def test_derating_populated(geomag_mission, geomag_reqs):
    """Harness synthesis populates derating and fuse_recs."""
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    from droneforge.electrical import synthesize_harness

    harness, _ = synthesize_harness(design, db)
    assert len(harness.derating) == len(harness.nets)
    assert len(harness.fuse_recs) > 0
    for d in harness.derating:
        assert isinstance(d, DeratingResult)
    for name, f in harness.fuse_recs:
        assert isinstance(f, FuseSpec)
        assert f.rating_a > 0


# --- E1/E2 test cards ---------------------------------------------------------


def test_e1_e2_cards_generated(geomag_mission, geomag_reqs):
    """make_cards() includes E1 and E2."""
    from droneforge.artifacts.cards import make_cards
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    cards = make_cards(design, db)
    ids = [c["id"] for c in cards]
    assert "E1" in ids
    assert "E2" in ids


def test_e1_card_has_checklist(geomag_mission, geomag_reqs):
    from droneforge.artifacts.cards import make_cards
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    cards = make_cards(design, db)
    e1 = next(c for c in cards if c["id"] == "E1")
    assert "checklist" in e1
    assert len(e1["checklist"]) > 0
    assert e1["rig"] == "dmm"


def test_e2_card_has_powerup(geomag_mission, geomag_reqs):
    from droneforge.artifacts.cards import make_cards
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    cards = make_cards(design, db)
    e2 = next(c for c in cards if c["id"] == "E2")
    assert "powerup_sequence" in e2
    assert len(e2["powerup_sequence"]) >= 5
    assert e2["rig"] == "bench"


# --- harness package artifacts ------------------------------------------------


def test_harness_package_emits_new_files(tmp_path, geomag_mission, geomag_reqs):
    from droneforge.artifacts.harness_pkg import build_harness
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    db = ComponentDB.open_or_seed(tmp_path / "h.db")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    out = tmp_path / "out"
    files = build_harness(design, db, out)
    names = {f.name for f in files}
    assert "continuity_checklist.csv" in names
    assert "powerup_sequence.csv" in names
    assert "derating.csv" in names
    assert "fuse_recommendations.csv" in names
    assert "wireviz.yaml" in names
    assert "cutcrimp.csv" in names


# --- G5 derating checks in gate -----------------------------------------------


def test_g5_includes_derating(geomag_mission, geomag_reqs):
    from droneforge.db import ComponentDB
    from droneforge.search import run_search
    from droneforge.search.build import build_design
    from droneforge.verify.gates import g5_electrical

    db = ComponentDB.open_or_seed(":memory:")
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("test", geomag_mission, geomag_reqs,
                          res.detail, db, db.snapshot_hash())
    result = g5_electrical(design, db)
    assert "derating_fails" in result.details
    assert "fuse_recs" in result.details
    derating_checks = [c for c in result.checks if "derating" in c.name]
    assert len(derating_checks) >= 1
