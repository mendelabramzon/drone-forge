"""Requirement change impact analysis — answers 'what breaks if I change this?'

Given a requirement ID, reports which gates, downstream requirements, and
sizing parameters are affected, and classifies the severity of the change.
Given two requirement sets, diffs them and reports impacts for every change.
"""

from __future__ import annotations

from dataclasses import dataclass

from droneforge.core.requirements import RequirementCategory, RequirementSet

# ---------------------------------------------------------------------------
# Static requirement-to-gate map, built from gates.py requirement_ids bindings.
# ---------------------------------------------------------------------------

REQUIREMENT_GATE_MAP: dict[str, list[str]] = {
    # G1 — Mass & CG
    "REQ-PAY-001": ["G1"],
    "REQ-PAY-002": ["G1"],
    "REQ-MAS-001": ["G1"],
    "REQ-MAS-002": ["G1"],
    "REQ-MAS-003": ["G1"],
    # G2 — Power & endurance
    "REQ-PWR-001": ["G2"],
    "REQ-PWR-002": ["G2"],
    "REQ-PWR-003": ["G2"],
    "REQ-PWR-004": ["G2"],
    "REQ-PWR-005": ["G2"],
    "REQ-PWR-006": ["G2"],
    "REQ-PWR-007": ["G2"],
    "REQ-PWR-009": ["G2"],
    "REQ-PRF-001": ["G2"],
    # G3 — Thermal
    "REQ-THM-001": ["G3"],
    # G4 — Frequency placement
    "REQ-STR-001": ["G4"],
    "REQ-STR-002": ["G4"],
    # G5 — Electrical margins
    "REQ-ELC-001": ["G5"],
    "REQ-ELC-002": ["G5"],
    "REQ-ELC-003": ["G5"],
    "REQ-ELC-004": ["G5"],
    "REQ-PWR-008": ["G5"],
    # G6 — Harness & magnetics
    "REQ-MAG-001": ["G6"],
    "REQ-MAG-002": ["G6"],
    # G7 — DFM & printability
    "REQ-MFG-001": ["G7"],
    "REQ-REG-003": ["G7"],
    # G8 — SITL
    "REQ-SIM-001": ["G8"],
    # G9 — Maintainability
    "REQ-MNT-001": ["G9"],
    "REQ-MNT-002": ["G9"],
    # G10 — Environmental
    "REQ-ENV-001": ["G10"],
    "REQ-ENV-002": ["G10"],
    "REQ-ENV-003": ["G10"],
    "REQ-ENV-004": ["G10"],
    # G11 — Operations & transport
    "REQ-TRN-001": ["G11"],
}

# ---------------------------------------------------------------------------
# Sizing parameters influenced by each requirement category.
# ---------------------------------------------------------------------------

CATEGORY_SIZING_MAP: dict[RequirementCategory, list[str]] = {
    RequirementCategory.power: ["battery capacity", "motor selection", "ESC selection"],
    RequirementCategory.mass: ["MTOW", "structural sizing"],
    RequirementCategory.environment: ["air density", "thermal limits"],
    RequirementCategory.performance: ["endurance", "speed"],
    RequirementCategory.electrical: ["harness sizing", "wire gauge"],
    RequirementCategory.thermal: ["thermal limits"],
    RequirementCategory.structure: ["structural sizing"],
    RequirementCategory.magnetics: ["harness routing"],
}

# Core feasibility constraints whose change threatens design viability.
CRITICAL_REQS = frozenset({"REQ-PWR-001", "REQ-PWR-002", "REQ-MAS-001"})

# Gates that enforce physics-based constraints.
PHYSICS_GATES = frozenset({"G1", "G2", "G3", "G4", "G5", "G6", "G10"})


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class RequirementImpact:
    requirement_id: str
    requirement_name: str
    change_description: str
    affected_gates: list[str]
    affected_requirements: list[str]
    affected_sizing: list[str]
    severity: str  # "critical" | "significant" | "informational"


# ---------------------------------------------------------------------------
# Analysis helpers
# ---------------------------------------------------------------------------

def build_derivation_graph(req_set: RequirementSet) -> dict[str, list[str]]:
    """Reverse the derived_from links: parent -> list of downstream children.

    Only entries that look like requirement IDs (start with ``REQ-``) are
    included; mission-key references (e.g. ``payload.mass``) are ignored.
    """
    graph: dict[str, list[str]] = {}
    for r in req_set.requirements:
        for parent in r.derived_from:
            if parent.startswith("REQ-"):
                graph.setdefault(parent, []).append(r.id)
    return graph


def _walk_downstream(req_id: str, graph: dict[str, list[str]]) -> list[str]:
    """BFS from *req_id* through the derivation graph, returning all
    transitively downstream requirement IDs (excluding *req_id* itself)."""
    visited: set[str] = set()
    queue = list(graph.get(req_id, []))
    while queue:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        queue.extend(graph.get(current, []))
    return sorted(visited)


def _gate_sort_key(gate_id: str) -> int:
    """Numeric sort key for gate IDs: G1 < G2 < ... < G12."""
    try:
        return int(gate_id[1:])
    except (ValueError, IndexError):
        return 99


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------

def analyze_impact(
    req_id: str,
    req_set: RequirementSet,
    change_description: str = "",
) -> RequirementImpact:
    """Compute the impact of changing *req_id* within *req_set*.

    Parameters
    ----------
    req_id:
        The requirement being changed (must exist in *req_set*).
    req_set:
        The full requirement set (used for derivation graph).
    change_description:
        Human-readable description of the change.  Defaults to the
        requirement's name and target description.
    """
    req = req_set.get(req_id)  # raises KeyError if missing

    if not change_description:
        change_description = f"{req.name}: {req.describe()}"

    # 1. Affected gates (direct)
    direct_gates = set(REQUIREMENT_GATE_MAP.get(req_id, []))

    # 2. Downstream requirements (transitive via derivation graph)
    graph = build_derivation_graph(req_set)
    downstream = _walk_downstream(req_id, graph)

    # Include gates from downstream requirements
    all_gates = set(direct_gates)
    for d_id in downstream:
        all_gates.update(REQUIREMENT_GATE_MAP.get(d_id, []))

    # 3. Sizing parameters (category-based)
    affected_sizing = list(CATEGORY_SIZING_MAP.get(req.category, []))

    # 4. Severity classification
    all_req_ids = {req_id} | set(downstream)
    if all_req_ids & CRITICAL_REQS:
        severity = "critical"
    elif all_gates & PHYSICS_GATES:
        severity = "significant"
    else:
        severity = "informational"

    return RequirementImpact(
        requirement_id=req_id,
        requirement_name=req.name,
        change_description=change_description,
        affected_gates=sorted(all_gates, key=_gate_sort_key),
        affected_requirements=downstream,
        affected_sizing=affected_sizing,
        severity=severity,
    )


def compare_requirements(
    old_set: RequirementSet,
    new_set: RequirementSet,
) -> list[RequirementImpact]:
    """Compare two requirement sets and return impacts for all changes.

    Detects added, removed, and value-changed requirements.
    """
    old_map = {r.id: r for r in old_set.requirements}
    new_map = {r.id: r for r in new_set.requirements}

    impacts: list[RequirementImpact] = []

    # Added requirements
    for rid in sorted(set(new_map) - set(old_map)):
        desc = f"added: {new_map[rid].name}"
        impacts.append(analyze_impact(rid, new_set, desc))

    # Removed requirements
    for rid in sorted(set(old_map) - set(new_map)):
        desc = f"removed: {old_map[rid].name}"
        impacts.append(analyze_impact(rid, old_set, desc))

    # Changed requirements (op, value, or value_hi differ)
    for rid in sorted(set(old_map) & set(new_map)):
        old_r, new_r = old_map[rid], new_map[rid]
        if (
            old_r.op != new_r.op
            or old_r.value != new_r.value
            or old_r.value_hi != new_r.value_hi
        ):
            desc = f"value changed: {old_r.describe()} -> {new_r.describe()}"
            impacts.append(analyze_impact(rid, new_set, desc))

    return impacts
