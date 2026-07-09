"""Tests for requirement change impact analysis."""

from droneforge.compiler.impact import (
    REQUIREMENT_GATE_MAP,
    analyze_impact,
    build_derivation_graph,
    compare_requirements,
)
from droneforge.core.requirements import (
    Requirement,
    RequirementCategory,
    RequirementSet,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CAT = RequirementCategory


def _req(
    id_,
    name="Test req",
    op="info",
    value="ok",
    category=_CAT.payload,
    derived_from=None,
):
    return Requirement(
        id=id_,
        name=name,
        op=op,
        value=value,
        category=category,
        derived_from=derived_from or [],
    )


def _rset(*reqs):
    return RequirementSet(mission_name="test", requirements=list(reqs))


# ---------------------------------------------------------------------------
# Derivation graph
# ---------------------------------------------------------------------------


def test_derivation_graph_basic():
    """Simple A -> B -> C chain."""
    rs = _rset(
        _req("REQ-A", "A"),
        _req("REQ-B", "B", derived_from=["REQ-A"]),
        _req("REQ-C", "C", derived_from=["REQ-B"]),
    )
    graph = build_derivation_graph(rs)
    assert "REQ-B" in graph["REQ-A"]
    assert "REQ-C" in graph["REQ-B"]
    # A's direct children do not include C (only transitive)
    assert "REQ-C" not in graph.get("REQ-A", [])


def test_derivation_graph_multiple_parents():
    """C derived from both A and B."""
    rs = _rset(
        _req("REQ-A", "A"),
        _req("REQ-B", "B"),
        _req("REQ-C", "C", derived_from=["REQ-A", "REQ-B"]),
    )
    graph = build_derivation_graph(rs)
    assert "REQ-C" in graph["REQ-A"]
    assert "REQ-C" in graph["REQ-B"]


# ---------------------------------------------------------------------------
# Gate map coverage
# ---------------------------------------------------------------------------


def test_requirement_gate_map_coverage():
    """Spot-check known requirement-to-gate bindings from gates.py."""
    assert "G2" in REQUIREMENT_GATE_MAP["REQ-PWR-001"]
    assert "G2" in REQUIREMENT_GATE_MAP["REQ-PRF-001"]
    assert "G1" in REQUIREMENT_GATE_MAP["REQ-MAS-001"]
    assert "G1" in REQUIREMENT_GATE_MAP["REQ-PAY-001"]
    assert "G5" in REQUIREMENT_GATE_MAP["REQ-ELC-001"]
    assert "G3" in REQUIREMENT_GATE_MAP["REQ-THM-001"]
    assert "G4" in REQUIREMENT_GATE_MAP["REQ-STR-001"]
    assert "G6" in REQUIREMENT_GATE_MAP["REQ-MAG-001"]
    assert "G10" in REQUIREMENT_GATE_MAP["REQ-ENV-001"]
    assert "G8" in REQUIREMENT_GATE_MAP["REQ-SIM-001"]
    assert "G9" in REQUIREMENT_GATE_MAP["REQ-MNT-001"]
    assert "G11" in REQUIREMENT_GATE_MAP["REQ-TRN-001"]


# ---------------------------------------------------------------------------
# analyze_impact
# ---------------------------------------------------------------------------


def test_analyze_impact_power_requirement():
    """Power requirement affects G2, battery sizing, and is critical."""
    rs = _rset(
        _req("REQ-PWR-001", "Hover throttle", "<=", 0.55,
             category=_CAT.power),
    )
    imp = analyze_impact("REQ-PWR-001", rs)
    assert "G2" in imp.affected_gates
    assert "battery capacity" in imp.affected_sizing
    assert "motor selection" in imp.affected_sizing
    assert imp.severity == "critical"


def test_analyze_impact_mass_requirement():
    """Mass requirement affects G1, MTOW sizing, and is critical."""
    rs = _rset(
        _req("REQ-MAS-001", "MTOW cap", "<=", 25.0,
             category=_CAT.mass),
    )
    imp = analyze_impact("REQ-MAS-001", rs)
    assert "G1" in imp.affected_gates
    assert "MTOW" in imp.affected_sizing
    assert "structural sizing" in imp.affected_sizing
    assert imp.severity == "critical"


def test_analyze_impact_info_requirement():
    """An informational requirement with no physics gate gets 'informational'."""
    rs = _rset(
        _req("REQ-INF-001", "Informational note", "info", "no impact",
             category=_CAT.regulatory),
    )
    imp = analyze_impact("REQ-INF-001", rs)
    assert imp.severity == "informational"
    assert imp.affected_gates == []


def test_analyze_impact_transitive():
    """Impact walks transitive derivation chains."""
    rs = _rset(
        _req("REQ-A", "Root"),
        _req("REQ-B", "Middle", derived_from=["REQ-A"]),
        _req("REQ-C", "Leaf", derived_from=["REQ-B"]),
    )
    imp = analyze_impact("REQ-A", rs)
    assert "REQ-B" in imp.affected_requirements
    assert "REQ-C" in imp.affected_requirements


# ---------------------------------------------------------------------------
# compare_requirements
# ---------------------------------------------------------------------------


def test_compare_requirements_added():
    """New requirement detected as addition."""
    old = _rset(_req("REQ-A", "A"))
    new = _rset(_req("REQ-A", "A"), _req("REQ-B", "B"))
    impacts = compare_requirements(old, new)
    assert len(impacts) == 1
    assert impacts[0].requirement_id == "REQ-B"
    assert "added" in impacts[0].change_description.lower()


def test_compare_requirements_removed():
    """Removed requirement detected."""
    old = _rset(_req("REQ-A", "A"), _req("REQ-B", "B"))
    new = _rset(_req("REQ-A", "A"))
    impacts = compare_requirements(old, new)
    assert len(impacts) == 1
    assert impacts[0].requirement_id == "REQ-B"
    assert "removed" in impacts[0].change_description.lower()


def test_compare_requirements_changed_value():
    """Value change detected with correct impact and severity."""
    old = _rset(
        _req("REQ-PWR-001", "Hover throttle", "<=", 0.55,
             category=_CAT.power),
    )
    new = _rset(
        _req("REQ-PWR-001", "Hover throttle", "<=", 0.50,
             category=_CAT.power),
    )
    impacts = compare_requirements(old, new)
    assert len(impacts) == 1
    assert impacts[0].requirement_id == "REQ-PWR-001"
    assert "changed" in impacts[0].change_description.lower()
    assert impacts[0].severity == "critical"
    assert "G2" in impacts[0].affected_gates


def test_compare_requirements_unchanged():
    """Identical requirement sets produce an empty impact list."""
    rs = _rset(
        _req("REQ-A", "A", "<=", 1.0),
        _req("REQ-B", "B", ">=", 2.0),
    )
    impacts = compare_requirements(rs, rs)
    assert len(impacts) == 0
