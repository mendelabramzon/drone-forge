"""Rebuild a SizingContext from a stored Design (gates re-derive, never trust).

Also: verification coverage matrix and design-lock reproducibility checks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from droneforge.core.design import Design
from droneforge.core.pq import ProvQ
from droneforge.core.testlog import TestLog
from droneforge.geometry.api import SizingContext
from droneforge.verify.gates import GateReport

AUDIT_PARAMS = (
    "kv", "r_phase", "i0", "capacity", "r_int", "e_axial", "ext_field_dipole",
)

VerificationMethod = Literal["analysis", "test", "analysis+test", "simulation", "open"]

CARD_REQUIREMENT_MAP: dict[str, list[str]] = {
    "B1": ["REQ-PWR-001", "REQ-PWR-002", "REQ-PWR-009"],
    "B2": ["REQ-PWR-008", "REQ-ELC-004"],
    "B3": ["REQ-PWR-001", "REQ-PRF-001"],
    "E1": ["REQ-ELC-001", "REQ-ELC-002", "REQ-ELC-003"],
    "E2": ["REQ-ELC-001"],
    "F1": ["REQ-PRF-001"],
    "F2": ["REQ-STR-001"],
    "F3": ["REQ-MAG-001", "REQ-MAG-002"],
}


class CoverageEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    req_id: str
    name: str
    category: str
    method: VerificationMethod = "open"
    gates: list[str] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    cards: list[str] = Field(default_factory=list)
    card_status: str = ""
    margin: str = ""
    notes: str = ""


class CoverageMatrix(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[CoverageEntry] = Field(default_factory=list)
    total: int = 0
    by_method: dict[str, int] = Field(default_factory=dict)

    @property
    def coverage_pct(self) -> float:
        if not self.total:
            return 0.0
        return (self.total - self.by_method.get("open", 0)) / self.total * 100.0


def build_coverage_matrix(
    design: Design,
    gates: GateReport | None = None,
    testlog: TestLog | None = None,
) -> CoverageMatrix:
    req_to_gates: dict[str, list[str]] = {}
    req_to_checks: dict[str, list[str]] = {}
    req_to_margin: dict[str, str] = {}
    sim_reqs: set[str] = set()

    if gates:
        for g in gates.results:
            if g.status == "SKIP":
                continue
            for rid in g.requirement_ids:
                req_to_gates.setdefault(rid, []).append(g.id)
            if g.id == "G8":
                sim_reqs.update(g.requirement_ids)
            for c in g.checks:
                for rid in c.requirement_ids:
                    req_to_checks.setdefault(rid, []).append(
                        f"{g.id}.{c.name}")
                    if c.margin and c.passed and rid not in req_to_margin:
                        req_to_margin[rid] = c.margin

    latest = {}
    if testlog and testlog.entries:
        latest = testlog.latest(design.design_hash())

    req_to_cards: dict[str, list[str]] = {}
    req_card_status: dict[str, str] = {}
    for card_id, req_ids in CARD_REQUIREMENT_MAP.items():
        for rid in req_ids:
            req_to_cards.setdefault(rid, []).append(card_id)
            if card_id in latest:
                entry = latest[card_id]
                prev = req_card_status.get(rid, "")
                if entry.verdict == "pass":
                    req_card_status[rid] = "pass"
                elif prev != "pass":
                    req_card_status[rid] = entry.verdict
            elif rid not in req_card_status:
                req_card_status[rid] = "pending"

    entries = []
    for r in design.requirements.requirements:
        has_gate = r.id in req_to_gates
        has_test = r.id in req_to_cards
        has_sim = r.id in sim_reqs

        if has_sim:
            method: VerificationMethod = "simulation"
        elif has_gate and has_test:
            method = "analysis+test"
        elif has_gate:
            method = "analysis"
        elif has_test:
            method = "test"
        else:
            method = "open"

        card_status = req_card_status.get(r.id, "")
        if has_test and not card_status:
            card_status = "pending"

        entries.append(CoverageEntry(
            req_id=r.id,
            name=r.name,
            category=r.category.value,
            method=method,
            gates=req_to_gates.get(r.id, []),
            checks=req_to_checks.get(r.id, []),
            cards=req_to_cards.get(r.id, []),
            card_status=card_status,
            margin=req_to_margin.get(r.id, ""),
        ))

    by_method: dict[str, int] = {}
    for e in entries:
        by_method[e.method] = by_method.get(e.method, 0) + 1

    return CoverageMatrix(
        entries=entries, total=len(entries), by_method=by_method,
    )


# ---------------------------------------------------------------------------
# Design-lock reproducibility verification
# ---------------------------------------------------------------------------

class LockCheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool = True
    hash_match: bool = True
    gate_diffs: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def verify_lock(design: Design, db, project_path: str | Path | None = None) -> LockCheckResult:
    """Re-run gates from design and compare with stored gates.json."""
    from droneforge.verify.gates import run_gates

    result = LockCheckResult()
    proj = Path(project_path) if project_path else Path(design.project)

    lock_path = proj / "design.lock"
    if not lock_path.exists():
        result.ok = False
        result.notes.append("no design.lock found")
        return result

    from droneforge.core.design import DesignLock
    lock = DesignLock.model_validate_json(lock_path.read_text())

    computed_hash = design.design_hash()
    if computed_hash != lock.design_hash:
        result.hash_match = False
        result.ok = False
        result.notes.append(
            f"hash mismatch: computed {computed_hash[:16]} "
            f"vs lock {lock.design_hash[:16]}"
        )

    gates_path = proj / "gates.json"
    if not gates_path.exists():
        result.notes.append("no stored gates.json to compare against")
        return result

    stored = GateReport.model_validate_json(gates_path.read_text())
    fresh = run_gates(design, db)

    if len(stored.results) != len(fresh.results):
        result.gate_diffs.append(
            f"gate count changed: {len(stored.results)} -> {len(fresh.results)}")
        result.ok = False
    for sg, fg in zip(stored.results, fresh.results, strict=False):
        if sg.id != fg.id:
            result.gate_diffs.append(f"{sg.id}: gate id mismatch ({fg.id})")
            result.ok = False
            continue
        if sg.status != fg.status:
            result.gate_diffs.append(
                f"{sg.id}: status {sg.status} -> {fg.status}")
            result.ok = False
        if sg.margins != fg.margins:
            if len(sg.margins) != len(fg.margins):
                result.gate_diffs.append(
                    f"{sg.id}: margin count changed: "
                    f"{len(sg.margins)} -> {len(fg.margins)}")
                result.ok = False
            for sm, fm in zip(sg.margins, fg.margins, strict=False):
                if sm != fm:
                    result.gate_diffs.append(
                        f"{sg.id}: margin changed: {sm} -> {fm}")
                    result.ok = False

    if not result.gate_diffs:
        result.notes.append("all gates reproduce exactly")

    return result


def audit_provenance(design: Design, db) -> list[dict]:
    """Every chain-consumed ProvQ across the selections, with its provenance."""
    out = []
    for sel in design.selections:
        comp = db.get(sel.component_id)
        for fname in AUDIT_PARAMS:
            v = getattr(comp, fname, None)
            if isinstance(v, ProvQ):
                out.append({
                    "component": comp.id, "param": fname, "value": str(v),
                    "provenance": v.provenance.value, "source": v.source or "",
                })
    return out


def rebuild_context(design: Design, db) -> SizingContext:
    from droneforge.verify.gates import _t_max_n

    motor = db.get(design.selection("motor").component_id)
    esc = db.get(design.selection("esc").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    return SizingContext(
        mtow_kg=design.sizing.mtow.q.to("kg").magnitude,
        n_rotors=design.sizing.n_rotors,
        motor=motor, esc=esc, prop=prop, battery=battery,
        battery_series=design.selection("battery").qty,
        hover_1p_hz=design.sizing.hover_hot_high.rotor_speed.q.to("rpm").magnitude / 60.0,
        t_max_per_rotor_n=_t_max_n(design, db),
        towed_payload=design.mission.payload.carriage == "towed",
        payload_mass_kg=design.mission.payload.mass.q.to("kg").magnitude,
    )
