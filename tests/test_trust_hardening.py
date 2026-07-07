"""Tests for Month 1 trust-hardening features: requirement categories,
gate traceability, df audit, df diff, df requirements report."""

import json

from typer.testing import CliRunner

from droneforge.cli.main import app
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementCategory, RequirementStatus
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates
from droneforge.verify.gates import GateCheck
from tests.conftest import FPV_YAML

runner = CliRunner()


def test_requirement_categories(geomag_mission, geomag_reqs):
    by_cat = geomag_reqs.by_category()
    assert RequirementCategory.payload in by_cat
    assert RequirementCategory.power in by_cat
    assert RequirementCategory.magnetics in by_cat
    assert len(by_cat[RequirementCategory.power]) == 9
    assert len(by_cat[RequirementCategory.magnetics]) == 2


def test_requirement_status_defaults(geomag_reqs):
    for r in geomag_reqs.requirements:
        assert r.status == RequirementStatus.approved


def test_ids_for(geomag_reqs):
    mass_ids = geomag_reqs.ids_for(RequirementCategory.mass)
    assert "REQ-MAS-001" in mass_ids
    assert "REQ-MAS-002" in mass_ids
    assert "REQ-PWR-001" not in mass_ids


def test_non_magnetic_mission_has_no_mag_reqs():
    mission = MissionSpec.from_yaml(FPV_YAML)
    reqs = compile_requirements(mission)
    by_cat = reqs.by_category()
    assert RequirementCategory.magnetics not in by_cat


def test_gate_result_has_requirement_ids(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g1 = next(r for r in report.results if r.id == "G1")
    assert "REQ-MAS-002" in g1.requirement_ids
    assert "REQ-MAS-003" in g1.requirement_ids

    g2 = next(r for r in report.results if r.id == "G2")
    assert "REQ-PWR-001" in g2.requirement_ids
    assert "REQ-PRF-001" in g2.requirement_ids

    g3 = next(r for r in report.results if r.id == "G3")
    assert "REQ-THM-001" in g3.requirement_ids

    g5 = next(r for r in report.results if r.id == "G5")
    assert "REQ-ELC-001" in g5.requirement_ids

    g8 = next(r for r in report.results if r.id == "G8")
    assert "REQ-SIM-001" in g8.requirement_ids


def test_gate_result_has_structured_checks(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g1 = next(r for r in report.results if r.id == "G1")
    assert len(g1.checks) == 3
    for c in g1.checks:
        assert isinstance(c, GateCheck)
        assert c.passed is True
        assert c.measured

    g2 = next(r for r in report.results if r.id == "G2")
    assert len(g2.checks) >= 3
    endurance_check = next(c for c in g2.checks if c.name == "endurance")
    assert "min" in endurance_check.measured
    assert endurance_check.passed


def test_gate_check_serialization(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)
    j = json.loads(report.model_dump_json())
    for g in j["results"]:
        for c in g.get("checks", []):
            assert "name" in c
            assert "passed" in c
            assert "requirement_ids" in c


def test_audit_command(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "audit.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    result = runner.invoke(app, ["audit", str(proj), "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    assert "P0 hotspots" in result.output
    assert "missing test cards" in result.output

    result_json = runner.invoke(app, ["audit", str(proj), "--json",
                                      "--db", str(db_path)])
    assert result_json.exit_code == 0, result_json.output
    doc = json.loads(result_json.output)
    assert doc["p0_count"] > 0
    assert "B1" in doc["missing_cards"]


def test_diff_command(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "diff.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design_a = build_design("proj_a", geomag_mission, geomag_reqs, res.detail,
                            cdb, cdb.snapshot_hash())

    fpv_mission = MissionSpec.from_yaml(FPV_YAML)
    fpv_reqs = compile_requirements(fpv_mission)
    res_b = run_search(cdb, fpv_mission, fpv_reqs)
    design_b = build_design("proj_b", fpv_mission, fpv_reqs, res_b.detail,
                            cdb, cdb.snapshot_hash())

    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    (proj_a / "design.json").write_text(design_a.model_dump_json(indent=2))
    (proj_b / "design.json").write_text(design_b.model_dump_json(indent=2))

    result = runner.invoke(app, ["diff", str(proj_a), str(proj_b)])
    assert result.exit_code == 0, result.output
    assert "diff:" in result.output
    assert "Mission:" in result.output
    assert "Selections:" in result.output
    assert "Sizing:" in result.output


def test_diff_identical(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "diff2.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail,
                          cdb, cdb.snapshot_hash())
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))

    result = runner.invoke(app, ["diff", str(proj), str(proj)])
    assert result.exit_code == 0, result.output
    assert "identical" in result.output


def test_requirements_report_command(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "req.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail,
                          cdb, cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    result = runner.invoke(app, ["requirements", "report", str(proj),
                                 "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    assert "payload" in result.output
    assert "power" in result.output
    assert "magnetics" in result.output
    assert "verified by gates" in result.output

    result_json = runner.invoke(app, ["requirements", "report", str(proj),
                                      "--json", "--db", str(db_path)])
    assert result_json.exit_code == 0, result_json.output
    doc = json.loads(result_json.output)
    assert len(doc) == 33
    cats = {r["category"] for r in doc}
    assert "payload" in cats
    assert "power" in cats
    gated = [r for r in doc if r["gates"]]
    assert len(gated) > 0
