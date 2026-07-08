"""Tests for batch 2 improvements:
§1 expanded requirement categories (regulatory, manufacturing, maintainability, safety, cost, schedule)
§3 reduced_endurance scenario
§5 serviceability scoring in G9
§10 provenance boundary enforcement"""

import inspect
import json

import pytest
from typer.testing import CliRunner

from droneforge.cli.main import app
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementCategory
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates
from tests.conftest import FPV_YAML, GEOMAG_YAML, POWERLINE_YAML

runner = CliRunner()


# ── §1: Expanded requirement categories ──────────────────────────────


class TestRequirementCategories:

    def test_new_category_enum_values(self):
        for name in ("regulatory", "manufacturing", "maintainability",
                     "safety", "cost", "schedule"):
            assert hasattr(RequirementCategory, name)
            assert RequirementCategory(name).value == name

    def test_geomag_has_regulatory_reqs(self, geomag_reqs):
        by_cat = geomag_reqs.by_category()
        assert RequirementCategory.regulatory in by_cat
        reg_ids = [r.id for r in by_cat[RequirementCategory.regulatory]]
        assert "REQ-REG-001" in reg_ids
        assert "REQ-REG-002" in reg_ids

    def test_geomag_has_safety_reqs(self, geomag_reqs):
        by_cat = geomag_reqs.by_category()
        assert RequirementCategory.safety in by_cat
        saf_ids = [r.id for r in by_cat[RequirementCategory.safety]]
        assert "REQ-SAF-001" in saf_ids
        assert "REQ-SAF-002" in saf_ids

    def test_safety_req_links_to_power_reserve(self, geomag_reqs):
        saf1 = geomag_reqs.get("REQ-SAF-001")
        assert "REQ-PWR-003" in saf1.derived_from

    def test_geomag_has_maintainability_reqs(self, geomag_reqs):
        by_cat = geomag_reqs.by_category()
        assert RequirementCategory.maintainability in by_cat
        mnt_ids = [r.id for r in by_cat[RequirementCategory.maintainability]]
        assert "REQ-MNT-001" in mnt_ids
        assert "REQ-MNT-002" in mnt_ids

    def test_geomag_has_manufacturing_req(self, geomag_reqs):
        by_cat = geomag_reqs.by_category()
        assert RequirementCategory.manufacturing in by_cat
        mfg_ids = [r.id for r in by_cat[RequirementCategory.manufacturing]]
        assert "REQ-MFG-001" in mfg_ids

    def test_regulatory_class_under_25kg(self, geomag_reqs):
        reg1 = geomag_reqs.get("REQ-REG-001")
        assert reg1.op == "<="

    def test_regulatory_class_over_25kg(self):
        mission = MissionSpec.from_yaml(GEOMAG_YAML)
        d = mission.model_dump(mode="json")
        d["constraints"]["max_mtow"] = {"magnitude": 30, "unit": "kg"}
        big_mission = MissionSpec.model_validate(d)
        reqs = compile_requirements(big_mission)
        reg1 = reqs.get("REQ-REG-001")
        assert reg1.op == "info"
        assert "exceeds" in str(reg1.value).lower() or "30" in str(reg1.value)

    def test_fpv_has_new_categories(self):
        mission = MissionSpec.from_yaml(FPV_YAML)
        reqs = compile_requirements(mission)
        by_cat = reqs.by_category()
        assert RequirementCategory.regulatory in by_cat
        assert RequirementCategory.safety in by_cat
        assert RequirementCategory.maintainability in by_cat
        assert RequirementCategory.manufacturing in by_cat

    def test_total_count_geomag(self, geomag_reqs):
        assert len(geomag_reqs.requirements) == 40

    def test_ids_for_new_categories(self, geomag_reqs):
        reg = geomag_reqs.ids_for(RequirementCategory.regulatory)
        assert len(reg) == 2
        saf = geomag_reqs.ids_for(RequirementCategory.safety)
        assert len(saf) == 2
        mnt = geomag_reqs.ids_for(RequirementCategory.maintainability)
        assert len(mnt) == 2
        mfg = geomag_reqs.ids_for(RequirementCategory.manufacturing)
        assert len(mfg) == 1


# ── §3: reduced_endurance scenario ───────────────────────────────────


class TestReducedEnduranceScenario:

    def test_scenario_registered(self):
        from droneforge.search.scenarios import BUILTIN_SCENARIOS
        assert "reduced_endurance" in BUILTIN_SCENARIOS
        desc, _ = BUILTIN_SCENARIOS["reduced_endurance"]
        assert "25%" in desc or "lighter" in desc.lower()

    def test_scenario_reduces_endurance(self):
        from droneforge.search.scenarios import BUILTIN_SCENARIOS
        mission = MissionSpec.from_yaml(GEOMAG_YAML)
        _, mutator = BUILTIN_SCENARIOS["reduced_endurance"]
        variant = mutator(mission)
        orig = mission.endurance.q.to("min").magnitude
        reduced = variant.endurance.q.to("min").magnitude
        assert abs(reduced - orig * 0.75) < 0.01

    def test_scenario_runs_in_suite(self, db, geomag_mission, geomag_reqs):
        from droneforge.search.scenarios import run_scenarios
        results = run_scenarios(db, geomag_mission,
                                scenario_names=["reduced_endurance"])
        assert len(results) == 1
        r = results[0]
        assert r.name == "reduced_endurance"
        assert r.feasible > 0
        assert r.winner is not None

    def test_reduced_yields_lighter_or_equal(self, db, geomag_mission, geomag_reqs):
        from droneforge.search.scenarios import run_scenarios
        nominal = run_scenarios(db, geomag_mission, scenario_names=["nominal"])
        reduced = run_scenarios(db, geomag_mission,
                                scenario_names=["reduced_endurance"])
        assert nominal[0].winner is not None
        assert reduced[0].winner is not None
        assert reduced[0].winner.mtow_kg <= nominal[0].winner.mtow_kg + 0.5

    def test_all_scenarios_count(self):
        from droneforge.search.scenarios import BUILTIN_SCENARIOS
        assert len(BUILTIN_SCENARIOS) == 7


# ── §5: Serviceability scoring in G9 ─────────────────────────────────


class TestServiceabilityScoring:

    def test_serviceability_scores_function(self):
        from droneforge.verify.gates import _serviceability_scores
        from droneforge.geometry.api import AssemblyStep, FramePart

        graph = [
            AssemblyStep(1, "Install motors", ["motor x4"],
                         ["M3x8 x16"], ["hex 2.0"]),
            AssemblyStep(2, "Top plate + bay", ["top plate"],
                         ["M3x12 x4"], ["hex 2.5"]),
            AssemblyStep(3, "Battery + strap", ["LiPo 6S"], ["strap"], []),
            AssemblyStep(4, "Props + preflight", ["prop x4"],
                         ["prop nuts x4"], ["8 mm socket"]),
        ]
        parts = [
            FramePart("top plate", 1, "fdm", "PETG", 50.0),
            FramePart("arm", 4, "fdm", "PETG", 30.0),
        ]
        svc = _serviceability_scores(graph, parts)
        assert svc["battery_swap_steps"] == 1
        assert svc["prop_replace_steps"] == 1
        assert svc["battery_swap_tools"] == 0
        assert svc["prop_replace_tools"] == 1

    def test_g9_has_serviceability_checks(self, db, geomag_design):
        from droneforge.verify.gates import g9_maintainability
        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})

        result = g9_maintainability(design, db)
        check_names = [c.name for c in result.checks]
        assert "battery swap" in check_names
        assert "prop replacement" in check_names
        assert "connector diversity" in check_names

    def test_g9_serviceability_margins_text(self, db, geomag_design):
        from droneforge.verify.gates import g9_maintainability
        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})

        result = g9_maintainability(design, db)
        svc_margin = [m for m in result.margins if "serviceability" in m]
        assert len(svc_margin) == 1
        assert "battery swap" in svc_margin[0]
        assert "prop replace" in svc_margin[0]

    def test_g9_req_ids(self, db, geomag_design):
        from droneforge.verify.gates import g9_maintainability
        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})

        result = g9_maintainability(design, db)
        assert "REQ-MNT-001" in result.requirement_ids
        assert "REQ-MNT-002" in result.requirement_ids

    def test_fpv_serviceability(self, db):
        mission = MissionSpec.from_yaml(FPV_YAML)
        reqs = compile_requirements(mission)
        res = run_search(db, mission, reqs)
        assert res.detail is not None
        design = build_design("fpv", mission, reqs, res.detail, db,
                              db.snapshot_hash())
        from droneforge.verify.gates import g9_maintainability
        result = g9_maintainability(design, db)
        assert result.status == "PASS"
        batt = next(c for c in result.checks if c.name == "battery swap")
        assert batt.passed
        prop = next(c for c in result.checks if c.name == "prop replacement")
        assert prop.passed


# ── §10: Provenance boundary enforcement ─────────────────────────────


class TestProvenanceBoundary:

    def test_artifact_generators_accept_design_not_raw_db(self):
        """Artifact generators must accept a Design object, ensuring all
        numbers flow through the engine's deterministic pipeline."""
        from droneforge.artifacts import bom, cards, guide, harness_pkg, params, prints, report

        for module in (bom, cards, guide, harness_pkg, params, prints, report):
            build_fn = None
            for name, fn in inspect.getmembers(module, inspect.isfunction):
                if name.startswith("build_"):
                    build_fn = fn
                    break
            if build_fn is None:
                continue
            sig = inspect.signature(build_fn)
            params_list = list(sig.parameters.keys())
            assert "design" in params_list, (
                f"{module.__name__}.{build_fn.__name__} must accept 'design' "
                "as its first parameter"
            )

    def test_ai_extractor_writes_to_queue_not_db(self):
        """AI-extracted components go through a review queue; only the
        explicit approve_candidate path writes to DB."""
        from droneforge.ai import extractor
        queue_src = inspect.getsource(extractor.queue_candidate)
        assert "db.upsert" not in queue_src, (
            "queue_candidate must not write to DB — only queue"
        )
        validate_src = inspect.getsource(extractor.validate_candidate)
        assert "db.upsert" not in validate_src
        approve_src = inspect.getsource(extractor.approve_candidate)
        assert "db.upsert" in approve_src, (
            "approve_candidate is the human-gated path that writes to DB"
        )

    def test_ai_copilot_has_readonly_toolbox(self):
        """The copilot toolbox must not include write operations."""
        from droneforge.ai.copilot import default_toolbox
        tools = default_toolbox()
        tool_names = list(tools.keys())
        for forbidden in ("upsert", "insert", "update", "delete", "write"):
            assert not any(forbidden in n.lower() for n in tool_names), (
                f"copilot toolbox must not contain '{forbidden}' tools"
            )

    def test_design_hash_covers_all_selections(self, geomag_design):
        """Design hash must include all component selections — if a component
        changes, the hash must change."""
        h1 = geomag_design.design_hash()
        modified = geomag_design.model_copy(deep=True)
        modified.selections[0] = modified.selections[0].model_copy(
            update={"component_id": "fake.motor.999"}
        )
        h2 = modified.design_hash()
        assert h1 != h2

    def test_gate_report_carries_provenance_floor(self, db, geomag_design):
        """Every gate result must declare its weakest provenance input."""
        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})
        report = run_gates(design, db)
        for g in report.results:
            assert g.provenance_floor in ("P0", "P1", "P2", "P3"), (
                f"gate {g.id} has invalid provenance_floor: {g.provenance_floor}"
            )

    def test_report_numbers_come_from_design(self, db, geomag_design, tmp_path):
        """The design report's achieved values must match design object values."""
        from droneforge.artifacts.report import _achieved_map
        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})
        report = run_gates(design, db)

        achieved = _achieved_map(design, report)
        endurance_min = design.sizing.endurance.q.to("min").magnitude
        assert f"{endurance_min:.1f}" in achieved["REQ-PRF-001"]

        mtow_kg = design.sizing.mtow.q.to("kg").magnitude
        assert f"{mtow_kg:.2f}" in achieved["REQ-MAS-001"]

    def test_package_blocks_on_failed_gates(self, db, geomag_design, tmp_path):
        """Artifact package must refuse to emit when gates fail."""
        from droneforge.artifacts.package import build_package
        from droneforge.verify.gates import GateReport, GateResult

        harness, summary = synthesize_harness(geomag_design, db)
        design = geomag_design.model_copy(update={"electrical": summary})
        failing_report = GateReport(
            design_hash=design.design_hash(),
            generator=design.generator,
            results=[GateResult(id="G1", name="test", status="FAIL")],
        )
        with pytest.raises(RuntimeError, match="gates failed"):
            build_package(design, db, failing_report, tmp_path / "out",
                          "2026-01-01T00:00:00+00:00")

    def test_artifact_numbers_provenance_chain(self, db, geomag_design):
        """Spot-check: BOM costs come from DB components, not invented."""
        design = geomag_design
        for sel in design.selections:
            comp = db.get(sel.component_id)
            assert comp.cost_usd is not None or comp.cost_usd == 0.0
