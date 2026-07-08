"""Tests for trust-hardening features: requirement categories, gate traceability,
waivers, db audit, supplier metadata, df audit/diff/verify/correlation/requirements report."""

import json

from typer.testing import CliRunner

from droneforge.cli.main import app
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementCategory, RequirementStatus
from droneforge.core.waiver import WaiverLog, create_waiver
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates
from droneforge.verify.gates import GateCheck, GateResult
from tests.conftest import FPV_YAML, POWERLINE_YAML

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
    assert len(g1.checks) == 5
    for c in g1.checks:
        assert isinstance(c, GateCheck)
        assert c.passed is True
        assert c.measured

    g2 = next(r for r in report.results if r.id == "G2")
    assert len(g2.checks) >= 8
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
    assert len(doc) == 40
    cats = {r["category"] for r in doc}
    assert "payload" in cats
    assert "power" in cats
    gated = [r for r in doc if r["gates"]]
    assert len(gated) > 0


# --- Waiver schema & CLI ------------------------------------------------


def test_waiver_create_and_withdraw(tmp_path):
    w = create_waiver(tmp_path, "G4", "test rationale", "tester",
                      check_name="mode placement", requirement_ids=["REQ-STR-001"])
    assert w.id == "W001"
    assert w.is_active

    log = WaiverLog.load(tmp_path)
    assert len(log.active()) == 1
    assert len(log.active("G4")) == 1
    assert len(log.active("G1")) == 0

    log.waivers[0].status = "withdrawn"
    log.save(tmp_path)
    log2 = WaiverLog.load(tmp_path)
    assert len(log2.active()) == 0


def test_waiver_flips_failing_gate(db, geomag_design):
    fake_gate = GateResult(
        id="G99", name="test gate", status="FAIL",
        checks=[
            GateCheck(name="check_a", passed=False, measured="bad"),
            GateCheck(name="check_b", passed=True, measured="good"),
        ],
    )
    wlog = WaiverLog(waivers=[])
    from droneforge.core.waiver import Waiver
    wlog.waivers.append(Waiver(
        id="W001", gate_id="G99", check_name="check_a",
        rationale="test", reviewer="test",
    ))
    from droneforge.verify.gates import _apply_waivers
    result = _apply_waivers(fake_gate, wlog.waivers)
    assert result.status == "PASS"
    assert result.severity == "waived"


def test_waiver_does_not_flip_uncovered_failure():
    from droneforge.core.waiver import Waiver
    from droneforge.verify.gates import _apply_waivers

    gate = GateResult(
        id="G99", name="test", status="FAIL",
        checks=[
            GateCheck(name="check_a", passed=False),
            GateCheck(name="check_b", passed=False),
        ],
    )
    waivers = [Waiver(id="W1", gate_id="G99", check_name="check_a",
                       rationale="partial", reviewer="me")]
    result = _apply_waivers(gate, waivers)
    assert result.status == "FAIL"


def test_waiver_cli_commands(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "w.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))

    result = runner.invoke(app, ["waiver", "list", str(proj)])
    assert result.exit_code == 0
    assert "no active waivers" in result.output

    result = runner.invoke(app, [
        "waiver", "create", str(proj), "G4",
        "--rationale", "mode coupling concern",
        "--reviewer", "Eng Lead",
    ])
    assert result.exit_code == 0
    assert "W001" in result.output

    result = runner.invoke(app, ["waiver", "list", str(proj)])
    assert "G4" in result.output

    result = runner.invoke(app, ["waiver", "withdraw", str(proj), "W001"])
    assert result.exit_code == 0
    assert "withdrawn" in result.output


# --- Verify command ------------------------------------------------------


def test_verify_command(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "v.db"
    from droneforge.core.design import DesignLock
    from droneforge.core.hashing import content_hash
    from droneforge.db import ComponentDB
    from droneforge.electrical import synthesize_harness as synth

    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synth(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    (proj / "mission.yaml").write_text(
        open("projects/geomag-survey/mission.yaml").read()
    )
    lock = DesignLock(
        design_hash=design.design_hash(), generator="test",
        mission_hash=content_hash(geomag_mission.model_dump(mode="json")),
        db_snapshot=cdb.snapshot_hash(),
        template=design.template, template_version=design.template_version,
        created_utc="2026-01-01T00:00:00+00:00",
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))

    result = runner.invoke(app, ["verify", str(proj), "--json",
                                  "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert doc["status"] == "PASS"
    assert doc["design_hash_match"] is True


# --- Correlation command -------------------------------------------------


def test_correlation_command_no_data(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "c.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))

    result = runner.invoke(app, ["correlation", str(proj), "--db", str(db_path)])
    assert result.exit_code == 0
    assert "P0: 7 params" in result.output
    assert "no bench/flight data" in result.output

    result_json = runner.invoke(app, ["correlation", str(proj), "--json",
                                      "--db", str(db_path)])
    assert result_json.exit_code == 0
    doc = json.loads(result_json.output)
    assert doc["provenance_summary"]["P0"] == 7
    assert doc["correlation_axes"] == 0


# --- Audit coverage section -----------------------------------------------


def test_audit_has_requirement_coverage(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "rc.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    from droneforge.electrical import synthesize_harness as synth
    harness, summary = synth(design, cdb)
    design = design.model_copy(update={"electrical": summary})
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    result_json = runner.invoke(app, ["audit", str(proj), "--json",
                                      "--db", str(db_path)])
    assert result_json.exit_code == 0
    doc = json.loads(result_json.output)
    rc = doc["requirement_coverage"]
    assert rc["total"] == 40
    assert rc["covered"] > 0
    assert rc["coverage_pct"] > 0
    assert len(rc["uncovered_ids"]) > 0
    assert "REQ-PAY-001" not in rc["uncovered_ids"]
    assert "REQ-PRF-002" in rc["uncovered_ids"]


# --- FPV scout golden values -------------------------------------------


def test_fpv_categories_and_gates(db):
    mission = MissionSpec.from_yaml(FPV_YAML)
    reqs = compile_requirements(mission)

    by_cat = reqs.by_category()
    assert RequirementCategory.magnetics not in by_cat
    assert RequirementCategory.power in by_cat

    res = run_search(db, mission, reqs)
    assert res.detail is not None
    design = build_design("fpv", mission, reqs, res.detail, db, db.snapshot_hash())
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    report = run_gates(design, db)
    for g in report.results:
        if g.id != "G8":
            assert g.status == "PASS", f"FPV {g.id} failed: {g.deltas}"
    g2 = next(r for r in report.results if r.id == "G2")
    assert any(c.name == "endurance" for c in g2.checks)
    g6 = next(r for r in report.results if r.id == "G6")
    assert not g6.requirement_ids


# --- Powerline inspection golden values --------------------------------


def test_powerline_categories_and_gates(db):
    mission = MissionSpec.from_yaml(POWERLINE_YAML)
    reqs = compile_requirements(mission)

    by_cat = reqs.by_category()
    assert RequirementCategory.magnetics not in by_cat
    assert RequirementCategory.performance in by_cat

    res = run_search(db, mission, reqs)
    assert res.detail is not None
    design = build_design("pwr", mission, reqs, res.detail, db, db.snapshot_hash())
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    report = run_gates(design, db)
    for g in report.results:
        if g.id != "G8":
            assert g.status == "PASS", f"Powerline {g.id} failed: {g.deltas}"
    assert len(report.results) == 12


# --- DB audit command ---------------------------------------------------


def test_db_audit_command(tmp_path):
    db_path = tmp_path / "audit.db"
    from droneforge.db import ComponentDB
    ComponentDB.open_or_seed(db_path)

    result = runner.invoke(app, ["db", "audit", "--db", str(db_path)])
    assert result.exit_code == 0
    assert "component database" in result.output
    assert "provenance distribution" in result.output
    assert "P0:" in result.output
    assert "bench test priority" in result.output


def test_db_audit_json(tmp_path):
    db_path = tmp_path / "audit.db"
    from droneforge.db import ComponentDB
    ComponentDB.open_or_seed(db_path)

    result = runner.invoke(app, ["db", "audit", "--json", "--db", str(db_path)])
    assert result.exit_code == 0
    doc = json.loads(result.output)
    assert doc["total_components"] == 49
    assert doc["by_kind"]["motor"] == 11
    assert doc["provenance_totals"]["P0"] == 276
    assert len(doc["bench_priority"]) == 10
    assert len(doc["motor_prop_gaps"]) > 0
    assert all(c["p0_count"] > 0 for c in doc["components"])


# --- Supplier metadata ---------------------------------------------------


def test_supplier_metadata_fields():
    from droneforge.core.components import Motor

    m = Motor(
        id="test.motor", mpn="TEST-1", manufacturer="TestCo",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        vendor="GetFPV",
        region="US",
        lead_time_days=5,
        moq=1,
        price_timestamp="2026-07-01",
        datasheet_uri="https://store.tmotor.com/test.pdf",
    )
    assert m.vendor == "GetFPV"
    assert m.region == "US"
    assert m.lead_time_days == 5
    assert m.moq == 1
    assert m.price_timestamp == "2026-07-01"
    assert m.datasheet_uri == "https://store.tmotor.com/test.pdf"

    d = m.model_dump()
    assert d["vendor"] == "GetFPV"
    assert d["lead_time_days"] == 5


def test_supplier_metadata_defaults():
    from droneforge.core.components import Battery

    b = Battery(
        id="test.batt", mpn="TEST-B1", manufacturer="TestBatt",
        mass={"magnitude": 500, "unit": "g"},
        chemistry="LiPo", s=6, p=1,
        capacity={"magnitude": 5000, "unit": "mAh"},
        c_rate_cont=25.0, c_rate_burst=50.0,
        r_int={"magnitude": 10, "unit": "mohm"},
        v_cell_max={"magnitude": 4.2, "unit": "V"},
        v_cell_nom={"magnitude": 3.7, "unit": "V"},
        v_cell_min_loaded={"magnitude": 3.3, "unit": "V"},
        max_cell_temp={"magnitude": 60, "unit": "degC"},
    )
    assert b.vendor == ""
    assert b.region == ""
    assert b.lead_time_days is None
    assert b.moq is None
    assert b.price_timestamp == ""
    assert b.datasheet_uri == ""


# --- Calibration metadata in measurements --------------------------------


def test_measurement_calibration_metadata(tmp_path):
    db_path = tmp_path / "cal.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)

    motor_id = "motor.tmotor.mn705s-kv125"
    cdb.add_measurement(
        motor_id, rig="thrust_stand",
        summary={"test": True},
        operator="test_pilot",
        calibration_date="2026-06-15",
        calibration_ref="CAL-2026-042",
        environment="indoor, 22C, 1013 hPa",
    )

    meas = cdb.measurements(motor_id)
    assert len(meas) == 1
    m = meas[0]
    assert m["operator"] == "test_pilot"
    assert m["calibration_date"] == "2026-06-15"
    assert m["calibration_ref"] == "CAL-2026-042"
    assert m["environment"] == "indoor, 22C, 1013 hPa"


def test_measurement_calibration_defaults(tmp_path):
    db_path = tmp_path / "cal2.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)

    cdb.add_measurement("motor.tmotor.mn705s-kv125", rig="thrust_stand",
                        summary={"test": True})
    m = cdb.measurements("motor.tmotor.mn705s-kv125")[0]
    assert m["operator"] is None
    assert m["calibration_date"] is None
    assert m["calibration_ref"] is None
    assert m["environment"] is None


def test_db_migration_adds_columns(tmp_path):
    """Existing DBs without calibration columns should migrate transparently."""
    import sqlite3
    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
    CREATE TABLE components (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, mpn TEXT NOT NULL,
        manufacturer TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL
    );
    CREATE TABLE measurements (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        component_id TEXT NOT NULL, rig TEXT NOT NULL,
        design_hash TEXT, data_uri TEXT,
        created_utc TEXT NOT NULL, summary TEXT NOT NULL
    );
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)
    conn.close()

    from droneforge.db import ComponentDB
    cdb = ComponentDB(db_path)
    cols = {
        r[1] for r in cdb.conn.execute("PRAGMA table_info(measurements)").fetchall()
    }
    assert "operator" in cols
    assert "calibration_date" in cols
    assert "calibration_ref" in cols
    assert "environment" in cols


# --- G9-G12 new gates ---------------------------------------------------


def test_g9_maintainability(db, geomag_design):
    from droneforge.verify.gates import g9_maintainability

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g9_maintainability(design, db)
    assert result.status == "PASS"
    assert result.id == "G9"
    assert len(result.checks) >= 8
    for c in result.checks:
        assert c.severity == "warning"
    step_check = next(c for c in result.checks if c.name == "assembly step count")
    assert step_check.measured.isdigit()
    batt_check = next(c for c in result.checks if c.name == "battery swap")
    assert "step" in batt_check.measured
    prop_check = next(c for c in result.checks if c.name == "prop replacement")
    assert "step" in prop_check.measured
    assert "REQ-MNT-001" in result.requirement_ids
    assert "REQ-MNT-002" in result.requirement_ids


def test_g10_environmental(db, geomag_design):
    from droneforge.verify.gates import g10_environmental

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g10_environmental(design, db)
    assert result.status == "PASS"
    assert result.id == "G10"
    assert "REQ-ENV-003" in result.requirement_ids
    temp_check = next(c for c in result.checks if c.name == "battery temperature floor")
    assert temp_check.passed
    alt_check = next(c for c in result.checks if c.name == "altitude ceiling")
    assert alt_check.passed


def test_g11_operations(db, geomag_design):
    from droneforge.verify.gates import g11_operations

    design = geomag_design
    result = g11_operations(design)
    assert result.status == "PASS"
    assert result.id == "G11"
    mass_check = next(c for c in result.checks if c.name == "transport mass")
    assert mass_check.passed


def test_g12_compliance(db, geomag_design):
    from droneforge.verify.gates import g12_compliance

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g12_compliance(design)
    assert result.status == "PASS"
    assert result.id == "G12"
    assert len(result.checks) >= 5
    reqs_check = next(c for c in result.checks if c.name == "requirements defined")
    assert reqs_check.passed
    hash_check = next(c for c in result.checks if c.name == "design hash")
    assert hash_check.passed


def test_new_gates_in_full_report(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    report = run_gates(design, db)
    gate_ids = [g.id for g in report.results]
    assert "G9" in gate_ids
    assert "G10" in gate_ids
    assert "G11" in gate_ids
    assert "G12" in gate_ids
    assert report.ok


# --- Verification coverage matrix ----------------------------------------


def test_coverage_matrix_methods(db, geomag_design):
    from droneforge.verify.recompute import build_coverage_matrix

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    matrix = build_coverage_matrix(design, gates=report)
    assert matrix.total == 40
    assert matrix.coverage_pct > 0
    methods = {e.method for e in matrix.entries}
    assert "analysis" in methods
    assert "open" in methods

    for e in matrix.entries:
        if e.method == "analysis":
            assert len(e.gates) > 0
        if e.method == "open":
            assert len(e.gates) == 0


def test_coverage_matrix_card_linkage(db, geomag_design):
    from droneforge.verify.recompute import build_coverage_matrix

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    matrix = build_coverage_matrix(design, gates=report)

    pwr001 = next(e for e in matrix.entries if e.req_id == "REQ-PWR-001")
    assert "analysis" in pwr001.method
    assert len(pwr001.cards) > 0
    assert "B1" in pwr001.cards or "B3" in pwr001.cards

    mag001 = next(e for e in matrix.entries if e.req_id == "REQ-MAG-001")
    assert "analysis" in mag001.method
    assert "F3" in mag001.cards

    sim001 = next(e for e in matrix.entries if e.req_id == "REQ-SIM-001")
    assert sim001.method == "open"  # G8 skips (no SITL installed)


def test_coverage_matrix_without_gates(db, geomag_design):
    from droneforge.verify.recompute import build_coverage_matrix

    matrix = build_coverage_matrix(geomag_design)
    assert matrix.total > 0
    assert all(e.method in ("open", "test") for e in matrix.entries)


def test_coverage_cli_command(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "cov.db"
    from droneforge.db import ComponentDB
    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    result = runner.invoke(app, ["requirements", "coverage", str(proj),
                                  "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    assert "Verification coverage matrix" in result.output
    assert "analysis" in result.output
    assert "coverage:" in result.output

    result_json = runner.invoke(app, ["requirements", "coverage", str(proj),
                                      "--json", "--db", str(db_path)])
    assert result_json.exit_code == 0, result_json.output
    doc = json.loads(result_json.output)
    assert doc["total"] == 40
    assert doc["coverage_pct"] > 0
    assert "analysis" in doc["by_method"]
    assert len(doc["entries"]) == 40


# --- Design lock gate verification ----------------------------------------


def test_verify_lock_matching(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "vl.db"
    from droneforge.core.design import DesignLock
    from droneforge.core.hashing import content_hash
    from droneforge.db import ComponentDB

    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    lock = DesignLock(
        design_hash=design.design_hash(), generator="test",
        mission_hash=content_hash(geomag_mission.model_dump(mode="json")),
        db_snapshot=cdb.snapshot_hash(),
        template=design.template, template_version=design.template_version,
        created_utc="2026-01-01T00:00:00+00:00",
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))

    result = runner.invoke(app, ["verify-lock", str(proj),
                                  "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    assert "reproduce exactly" in result.output or "deterministic" in result.output


def test_verify_lock_hash_mismatch(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "vlm.db"
    from droneforge.core.design import DesignLock
    from droneforge.db import ComponentDB

    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    lock = DesignLock(
        design_hash="wrong_hash", generator="test",
        mission_hash="wrong", db_snapshot=cdb.snapshot_hash(),
        template=design.template, template_version=design.template_version,
        created_utc="2026-01-01T00:00:00+00:00",
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))

    result = runner.invoke(app, ["verify-lock", str(proj),
                                  "--db", str(db_path)])
    assert result.exit_code == 1
    assert "does NOT match" in result.output


def test_verify_lock_json_output(tmp_path, geomag_mission, geomag_reqs):
    db_path = tmp_path / "vlj.db"
    from droneforge.core.design import DesignLock
    from droneforge.core.hashing import content_hash
    from droneforge.db import ComponentDB

    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    lock = DesignLock(
        design_hash=design.design_hash(), generator="test",
        mission_hash=content_hash(geomag_mission.model_dump(mode="json")),
        db_snapshot=cdb.snapshot_hash(),
        template=design.template, template_version=design.template_version,
        created_utc="2026-01-01T00:00:00+00:00",
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))

    result = runner.invoke(app, ["verify-lock", str(proj), "--json",
                                  "--db", str(db_path)])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert doc["ok"] is True
    assert doc["hash_match"] is True
    assert doc["gate_diffs"] == []


# --- Component lifecycle, aliases, substitutes, export --------------------


def test_component_lifecycle_statuses():
    from droneforge.core.components import Motor

    for status in ("active", "preferred", "risky", "obsolete", "substitute_available"):
        m = Motor(
            id="test.m", mpn="T1", manufacturer="X", status=status,
            mass={"magnitude": 100, "unit": "g"},
            kv={"magnitude": 380, "unit": "rpm/V"},
            r_phase={"magnitude": 0.1, "unit": "ohm"},
            i0={"magnitude": 0.5, "unit": "A"},
            max_current={"magnitude": 30, "unit": "A"},
            max_power={"magnitude": 500, "unit": "W"},
            s_min=4, s_max=6,
            prop_min={"magnitude": 10, "unit": "in"},
            prop_max={"magnitude": 16, "unit": "in"},
            max_winding_temp={"magnitude": 120, "unit": "degC"},
        )
        assert m.status == status


def test_export_restrictions_field():
    from droneforge.core.components import Motor

    m = Motor(
        id="test.m", mpn="T1", manufacturer="X",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        export_restrictions="ITAR Cat. IV",
    )
    assert m.export_restrictions == "ITAR Cat. IV"
    assert m.model_dump()["export_restrictions"] == "ITAR Cat. IV"


def test_aliases_field():
    from droneforge.core.components import Motor

    m = Motor(
        id="motor.tmotor.mn705s-kv125", mpn="MN705S", manufacturer="T-Motor",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 125, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=12,
        prop_min={"magnitude": 20, "unit": "in"},
        prop_max={"magnitude": 28, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        aliases=["motor.tmotor.antigravity-mn705s", "motor.navigator.705s-125"],
    )
    assert len(m.aliases) == 2
    assert "motor.tmotor.antigravity-mn705s" in m.aliases


def test_substitute_for_field():
    from droneforge.core.components import Motor

    m = Motor(
        id="motor.tmotor.mn705s-v2-kv125", mpn="MN705S-V2", manufacturer="T-Motor",
        status="substitute_available",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 125, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=12,
        prop_min={"magnitude": 20, "unit": "in"},
        prop_max={"magnitude": 28, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        substitute_for="motor.tmotor.mn705s-kv125",
    )
    assert m.substitute_for == "motor.tmotor.mn705s-kv125"
    assert m.status == "substitute_available"


def test_db_alias_resolution(tmp_path):
    from droneforge.core.components import Motor
    from droneforge.db import ComponentDB

    db = ComponentDB(tmp_path / "alias.db")
    m = Motor(
        id="motor.main.a", mpn="A", manufacturer="X",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        aliases=["motor.alt.a", "motor.brand2.a"],
    )
    db.upsert(m)

    found = db.get("motor.alt.a")
    assert found.id == "motor.main.a"

    found2 = db.get("motor.brand2.a")
    assert found2.id == "motor.main.a"

    import pytest
    with pytest.raises(KeyError):
        db.get("motor.nonexistent.x")


def test_db_find_substitutes(tmp_path):
    from droneforge.core.components import Motor
    from droneforge.db import ComponentDB

    db = ComponentDB(tmp_path / "sub.db")
    primary = Motor(
        id="motor.primary", mpn="P1", manufacturer="X", status="risky",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
    )
    sub = Motor(
        id="motor.substitute", mpn="S1", manufacturer="X",
        status="substitute_available",
        mass={"magnitude": 105, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        substitute_for="motor.primary",
    )
    db.upsert(primary)
    db.upsert(sub)

    subs = db.find_substitutes("motor.primary")
    assert len(subs) == 1
    assert subs[0].id == "motor.substitute"

    assert db.find_substitutes("motor.nonexistent") == []


def test_substitute_excluded_from_search(tmp_path):
    from droneforge.core.components import Motor
    from droneforge.db import ComponentDB

    db = ComponentDB(tmp_path / "excl.db")
    active = Motor(
        id="motor.active", mpn="A1", manufacturer="X", status="active",
        mass={"magnitude": 100, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
    )
    sub = Motor(
        id="motor.sub", mpn="S1", manufacturer="X",
        status="substitute_available",
        mass={"magnitude": 105, "unit": "g"},
        kv={"magnitude": 380, "unit": "rpm/V"},
        r_phase={"magnitude": 0.1, "unit": "ohm"},
        i0={"magnitude": 0.5, "unit": "A"},
        max_current={"magnitude": 30, "unit": "A"},
        max_power={"magnitude": 500, "unit": "W"},
        s_min=4, s_max=6,
        prop_min={"magnitude": 10, "unit": "in"},
        prop_max={"magnitude": 16, "unit": "in"},
        max_winding_temp={"magnitude": 120, "unit": "degC"},
        substitute_for="motor.active",
    )
    db.upsert(active)
    db.upsert(sub)

    all_motors = db.all("motor")
    ids = [m.id for m in all_motors]
    assert "motor.active" in ids
    assert "motor.sub" not in ids

    all_inc = db.all("motor", include_obsolete=True)
    ids_inc = [m.id for m in all_inc]
    assert "motor.sub" in ids_inc


# --- G5 FC IO port checks ------------------------------------------------


def test_g5_fc_uart_check(db, geomag_design):
    from droneforge.verify.gates import g5_electrical

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g5_electrical(design, db)
    uart_check = next(
        (c for c in result.checks if c.name == "FC UART count"), None
    )
    assert uart_check is not None
    assert uart_check.passed
    assert "gnss" in uart_check.limit
    assert "radio" in uart_check.limit


def test_g5_wire_temp_per_net_detail(db, geomag_design):
    from droneforge.verify.gates import g5_electrical

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g5_electrical(design, db)
    temp_check = next(c for c in result.checks if c.name == "wire temperature rise")
    assert temp_check.passed
    assert "I²R" in temp_check.detail or "I" in temp_check.detail


def test_g5_pwm_check_present(db, geomag_design):
    from droneforge.verify.gates import g5_electrical

    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    result = g5_electrical(design, db)
    pwm_check = next(c for c in result.checks if c.name == "FC PWM outputs")
    assert pwm_check.passed
