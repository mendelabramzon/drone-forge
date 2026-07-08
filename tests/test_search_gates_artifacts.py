"""End-to-end: search golden picks, gates, artifact determinism (M1/M3 exit criteria)."""

import pytest

from droneforge.artifacts import build_package, verify_package
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.verify import run_gates
from tests.conftest import FPV_YAML, POWERLINE_YAML


def test_geomag_search_golden(db, geomag_mission, geomag_reqs):
    res = run_search(db, geomag_mission, geomag_reqs)
    feasible = [c for c in res.candidates if c.feasible]
    assert feasible, "geomag mission must have at least one feasible candidate"
    w = res.detail.candidate
    assert w.template == "tube-hexa-heavy"
    assert w.n_rotors == 6
    assert w.battery_id == "battery.tattu.12s-22000-25c"
    assert 20.0 <= w.endurance_min <= 26.0  # calculator says ~23 at the doc AUW
    assert w.hover_throttle <= 0.50
    assert 12.0 <= w.mtow_kg <= 15.0


def test_powerline_and_fpv_feasible(db):
    for path, template in ((POWERLINE_YAML, "tube-hexa-heavy"),
                           (FPV_YAML, "printed-quad-mini")):
        mission = MissionSpec.from_yaml(path)
        reqs = compile_requirements(mission)
        res = run_search(db, mission, reqs)
        assert res.detail is not None, f"{path} infeasible"
        assert res.detail.candidate.template == template


def test_infeasible_mission_reports_reasons(db):
    mission = MissionSpec.from_yaml(POWERLINE_YAML)
    mission = mission.model_copy(update={"endurance": mission.endurance.to("min").model_copy(update={"magnitude": 90.0})})
    reqs = compile_requirements(mission)
    res = run_search(db, mission, reqs)
    assert res.detail is None
    reasons = [r for c in res.candidates for r in c.fail_reasons]
    assert any("endurance" in r for r in reasons)


def test_gates_and_artifact_determinism(tmp_path, db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})

    report = run_gates(design, db)
    statuses = {r.id: r.status for r in report.results}
    for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G7"):
        assert statuses[gid] == "PASS", f"{gid}: {[r.deltas for r in report.results if r.id == gid]}"
    assert statuses["G8"] in ("PASS", "SKIP")  # SKIP without a SITL binary

    out = tmp_path / "out"
    created = "2026-07-07T00:00:00+00:00"
    files = build_package(design, db, report, out, created)
    assert (out / "MANIFEST.json").exists()
    assert len(files) >= 15
    mismatches = verify_package(design, db, report, out, created)
    assert mismatches == [], f"regeneration not byte-identical: {mismatches}"


def test_failed_gate_blocks_artifacts(tmp_path, db, geomag_design):
    from droneforge.verify.gates import GateReport, GateResult

    fake = GateReport(
        design_hash=geomag_design.design_hash(), generator="test",
        results=[GateResult(id="G2", name="x", status="FAIL", deltas=["d"])],
    )
    with pytest.raises(RuntimeError, match="cannot emit artifacts"):
        build_package(geomag_design, db, fake, tmp_path / "o", "t")


def test_mass_ledger_closes(geomag_design):
    total = sum(i.mass.q.to("kg").magnitude for i in geomag_design.mass_ledger)
    mtow = geomag_design.sizing.mtow.q.to("kg").magnitude
    assert total == pytest.approx(mtow, rel=0.02)


def test_harness_rules(db, geomag_design):
    harness, summary = synthesize_harness(geomag_design, db)
    mains = next(n for n in harness.nets if n.name == "mains")
    assert mains.awg <= 10  # heavy 12S mains: 8-10 AWG per Table 8.1
    assert mains.twisted
    feeds = [n for n in harness.nets if n.kind == "feed"]
    assert len(feeds) == 6
    assert all(f.twisted for f in feeds)
    assert summary.b_at_sensor is not None  # magnetic_clean mission


def test_g4_prop_tip_clearance(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    from droneforge.verify.gates import g4_frequency
    result = g4_frequency(design, db)
    tip_check = next(
        (c for c in result.checks if c.name == "prop tip clearance"), None
    )
    assert tip_check is not None, "G4 should include prop tip clearance check"
    assert tip_check.passed, f"geomag tip clearance should pass: {tip_check.margin}"
    assert tip_check.severity == "warning"


def test_g5_fc_pwm_outputs(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    from droneforge.verify.gates import g5_electrical
    result = g5_electrical(design, db)
    pwm_check = next(
        (c for c in result.checks if c.name == "FC PWM outputs"), None
    )
    assert pwm_check is not None, "G5 should include FC PWM outputs check"
    assert pwm_check.passed
    assert "14" in pwm_check.measured  # Cube Orange has 14 PWM outputs


def test_g5_fc_firmware(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    from droneforge.verify.gates import g5_electrical
    result = g5_electrical(design, db)
    fw_check = next(
        (c for c in result.checks if c.name == "FC firmware"), None
    )
    assert fw_check is not None, "G5 should include FC firmware check"
    assert fw_check.passed


def test_g5_esc_protocol_warning_for_low_kv(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    from droneforge.verify.gates import g5_electrical
    result = g5_electrical(design, db)
    proto_check = next(
        (c for c in result.checks if c.name == "ESC protocol"), None
    )
    motor = db.get(design.selection("motor").component_id)
    kv = motor.kv.q.to("rpm/V").magnitude
    if kv < 200:
        esc = db.get(design.selection("esc").component_id)
        if esc.control != "FOC":
            assert proto_check is not None, "low-kv + non-FOC should warn"
            assert proto_check.severity == "warning"


def test_magnetic_clean_policy(db, geomag_mission, geomag_reqs):
    from droneforge.search.engine import SELECTION_POLICIES
    assert "magnetic_clean" in SELECTION_POLICIES
    res = run_search(db, geomag_mission, geomag_reqs, policy="magnetic_clean")
    assert res.detail is not None
    w = res.detail.candidate
    assert w.hover_power_w > 0


def test_fix_deltas_near_miss(db, geomag_mission, geomag_reqs):
    from droneforge.search.engine import fix_deltas
    res = run_search(db, geomag_mission, geomag_reqs)
    failed = [c for c in res.candidates if not c.feasible and c.fail_reasons]
    near = [c for c in failed if len(c.fail_reasons) == 1]
    if near:
        fixes = fix_deltas(near[0], geomag_reqs)
        assert len(fixes) == 1
        assert isinstance(fixes[0], str)
        assert len(fixes[0]) > 5


def test_fix_deltas_feasible_returns_empty(db, geomag_mission, geomag_reqs):
    from droneforge.search.engine import fix_deltas
    res = run_search(db, geomag_mission, geomag_reqs)
    feasible = [c for c in res.candidates if c.feasible]
    if feasible:
        assert fix_deltas(feasible[0], geomag_reqs) == []


def test_g2_confidence_bands(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    from droneforge.verify.gates import g2_power_endurance
    result = g2_power_endurance(design, db)
    for check in result.checks:
        if check.name in ("hover throttle", "thrust ratio", "endurance", "motor-out demand"):
            assert check.confidence, f"{check.name} should have confidence band"
            assert "worst-case" in check.confidence
            assert "P0" in check.confidence
    assert any("confidence band" in m for m in result.margins)
