"""Phase 2 extension tests: availability_first policy, harness topologies,
DB coverage audit, shielding enforcement."""

import json

import pytest

from droneforge.db import ComponentDB
from droneforge.electrical import synthesize_harness, TOPOLOGIES
from droneforge.electrical.rules import (
    ShieldCheck,
    check_shielding,
    _shares_routing_path,
    SHIELD_CURRENT_THRESHOLD_A,
)
from droneforge.search.engine import (
    SELECTION_POLICIES,
    _component_availability,
    _STATUS_SCORE,
)


# ---------------------------------------------------------------------------
# §3: availability_first selection policy
# ---------------------------------------------------------------------------


def test_availability_first_in_policies():
    assert "availability_first" in SELECTION_POLICIES


def test_component_availability_preferred():
    class FakeComp:
        status = "preferred"
        lead_time_days = 3
        export_restrictions = ""
    score = _component_availability(FakeComp())
    assert score == _STATUS_SCORE["preferred"] + 2  # preferred + short lead


def test_component_availability_risky_long_lead():
    class FakeComp:
        status = "risky"
        lead_time_days = 60
        export_restrictions = ""
    score = _component_availability(FakeComp())
    assert score == _STATUS_SCORE["risky"]  # no lead bonus


def test_component_availability_export_restricted():
    class FakeComp:
        status = "active"
        lead_time_days = 5
        export_restrictions = "ITAR"
    score = _component_availability(FakeComp())
    assert score == _STATUS_SCORE["active"] + 2 - 1  # export penalty


def test_component_availability_no_lead_time():
    class FakeComp:
        status = "active"
        lead_time_days = None
        export_restrictions = ""
    score = _component_availability(FakeComp())
    assert score == _STATUS_SCORE["active"]


def test_availability_score_on_candidate(db, geomag_mission, geomag_reqs):
    from droneforge.search import run_search
    res = run_search(db, geomag_mission, geomag_reqs)
    for c in res.candidates:
        if c.feasible:
            assert isinstance(c.availability_score, (int, float))


def test_availability_first_selects(db, geomag_mission, geomag_reqs):
    from droneforge.search import run_search
    res_default = run_search(db, geomag_mission, geomag_reqs, policy="max_endurance")
    res_avail = run_search(db, geomag_mission, geomag_reqs, policy="availability_first")
    assert res_default.detail is not None
    assert res_avail.detail is not None


# ---------------------------------------------------------------------------
# §5: harness topology selection
# ---------------------------------------------------------------------------


def test_topologies_constant():
    assert "star" in TOPOLOGIES
    assert "trunk" in TOPOLOGIES
    assert "distributed" in TOPOLOGIES


def test_star_topology_is_default(geomag_design, db):
    harness, _ = synthesize_harness(geomag_design, db)
    assert harness.topology == "star"
    feed_nets = [n for n in harness.nets if n.kind == "feed"]
    assert len(feed_nets) > 0
    assert all("esc-feed" in n.name for n in feed_nets)


def test_trunk_topology(geomag_design, db):
    harness, _ = synthesize_harness(geomag_design, db, topology="trunk")
    assert harness.topology == "trunk"
    trunk_bus = [n for n in harness.nets if n.name == "trunk-bus"]
    assert len(trunk_bus) == 1
    taps = [n for n in harness.nets if "trunk-tap" in n.name]
    n_rotors = geomag_design.sizing.n_rotors
    assert len(taps) == n_rotors
    phases = [n for n in harness.nets if n.kind == "phase"]
    assert len(phases) == n_rotors


def test_distributed_topology(geomag_design, db):
    harness, _ = synthesize_harness(geomag_design, db, topology="distributed")
    assert harness.topology == "distributed"
    dist_trunk = [n for n in harness.nets if n.name == "dist-trunk"]
    assert len(dist_trunk) == 1
    pm_feeds = [n for n in harness.nets if "pm-feed" in n.name]
    esc_feeds = [n for n in harness.nets if "esc-feed" in n.name]
    n_rotors = geomag_design.sizing.n_rotors
    assert len(pm_feeds) == n_rotors
    assert len(esc_feeds) == n_rotors


def test_invalid_topology_raises(geomag_design, db):
    with pytest.raises(ValueError, match="unknown topology"):
        synthesize_harness(geomag_design, db, topology="ring")


def test_all_topologies_produce_continuity_checklist(geomag_design, db):
    for topo in TOPOLOGIES:
        harness, _ = synthesize_harness(geomag_design, db, topology=topo)
        checklist = harness.continuity_checklist()
        assert len(checklist) > 0, f"{topo} produced empty checklist"


def test_all_topologies_have_signal_nets(geomag_design, db):
    for topo in TOPOLOGIES:
        harness, _ = synthesize_harness(geomag_design, db, topology=topo)
        signal = [n for n in harness.nets if n.kind == "signal"]
        assert len(signal) >= 3, f"{topo} missing signal nets"


# ---------------------------------------------------------------------------
# §5: shielding enforcement
# ---------------------------------------------------------------------------


def test_shielding_check_detects_unshielded():
    from dataclasses import dataclass

    @dataclass
    class MockNet:
        name: str
        kind: str
        from_node: str
        to_node: str
        current_peak_a: float
        shielded: bool = False

    nets = [
        MockNet("esc-feed-1", "feed", "PDB", "esc-1", 30.0),
        MockNet("esc-signal", "signal", "fc", "esc-1..n", 0.1),
    ]
    results = check_shielding(nets)
    assert len(results) > 0
    assert any(not sc.ok for sc in results)


def test_shielding_check_passes_when_shielded():
    from dataclasses import dataclass

    @dataclass
    class MockNet:
        name: str
        kind: str
        from_node: str
        to_node: str
        current_peak_a: float
        shielded: bool = False

    nets = [
        MockNet("esc-feed-1", "feed", "PDB", "esc-1", 30.0),
        MockNet("esc-signal", "signal", "fc", "esc-1..n", 0.1, shielded=True),
    ]
    results = check_shielding(nets)
    assert all(sc.ok for sc in results)


def test_shielding_ignores_low_current():
    from dataclasses import dataclass

    @dataclass
    class MockNet:
        name: str
        kind: str
        from_node: str
        to_node: str
        current_peak_a: float
        shielded: bool = False

    nets = [
        MockNet("fc-power", "aux", "PDB", "fc", 1.5),
        MockNet("gnss-mast", "signal", "fc", "gnss", 0.3),
    ]
    results = check_shielding(nets)
    assert len(results) == 0


def test_shielding_warnings_in_harness(geomag_design, db):
    harness, _ = synthesize_harness(geomag_design, db)
    shield_warnings = [w for w in harness.warnings if "shielding" in w]
    assert len(shield_warnings) >= 1


def test_net_has_shielded_field(geomag_design, db):
    harness, _ = synthesize_harness(geomag_design, db)
    for net in harness.nets:
        assert hasattr(net, "shielded")
        assert isinstance(net.shielded, bool)


# ---------------------------------------------------------------------------
# §2: DB coverage audit by vehicle class
# ---------------------------------------------------------------------------


def test_db_audit_json_has_coverage(tmp_path):
    from unittest.mock import patch
    from io import StringIO

    db = ComponentDB.open_or_seed(tmp_path / "audit.db")

    from droneforge.cli.main import db_audit
    captured = StringIO()
    with patch("builtins.print", side_effect=lambda s: captured.write(s)):
        db_audit(as_json=True, db=str(tmp_path / "audit.db"))

    data = json.loads(captured.getvalue())
    assert "class_coverage" in data
    assert "coverage_gaps" in data
    assert isinstance(data["class_coverage"], dict)
    assert "28-inch" in data["class_coverage"]
    assert "motor" in data["class_coverage"]["28-inch"]


def test_db_audit_coverage_detects_gaps(tmp_path):
    from unittest.mock import patch
    from io import StringIO

    db = ComponentDB.open_or_seed(tmp_path / "gaps.db")

    from droneforge.cli.main import db_audit
    captured = StringIO()
    with patch("builtins.print", side_effect=lambda s: captured.write(s)):
        db_audit(as_json=True, db=str(tmp_path / "gaps.db"))

    data = json.loads(captured.getvalue())
    gaps = data["coverage_gaps"]
    assert len(gaps) > 0
    gap_classes = {g["class"] for g in gaps}
    assert "7-inch" in gap_classes or "10-inch" in gap_classes


def test_db_audit_coverage_counts_tagged(tmp_path):
    from unittest.mock import patch
    from io import StringIO

    db = ComponentDB.open_or_seed(tmp_path / "tagged.db")

    from droneforge.cli.main import db_audit
    captured = StringIO()
    with patch("builtins.print", side_effect=lambda s: captured.write(s)):
        db_audit(as_json=True, db=str(tmp_path / "tagged.db"))

    data = json.loads(captured.getvalue())
    coverage_28 = data["class_coverage"]["28-inch"]
    assert len(coverage_28["motor"]) >= 2
