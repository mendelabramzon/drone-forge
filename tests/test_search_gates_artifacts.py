"""End-to-end: search golden picks, gates, artifact determinism (M1/M3 exit criteria)."""

import pytest

from droneforge.artifacts import build_package, verify_package
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.search.build import build_design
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
