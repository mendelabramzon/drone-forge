import json

from typer.testing import CliRunner

from droneforge.artifacts.cards import build_cards
from droneforge.cli.main import app
from droneforge.cli.status import collect_status
from droneforge.core.design import DesignLock
from droneforge.core.hashing import content_hash
from droneforge.core.provenance import Provenance
from droneforge.core.testlog import TestLogEntry, append_entry, now_utc
from droneforge.db import ComponentDB
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates

MISSION_MIN = """mission: status_test
payload: {mass: 500 g, power: 10 W}
endurance: 20 min
environment: {wind: 8 m/s, temp: [-10, 40], altitude_max: 1500 m}
"""


def _project(tmp_path, mission, reqs):
    """A fully-built project dir + its own DB, without running the CLI."""
    db = ComponentDB.open_or_seed(tmp_path / "status.db")
    res = run_search(db, mission, reqs)
    design = build_design("proj", mission, reqs, res.detail, db,
                          db.snapshot_hash())
    proj = tmp_path / "proj"
    proj.mkdir()
    # the real human-authored YAML, so the reparse hash matches the fixture
    from pathlib import Path

    from tests.conftest import GEOMAG_YAML

    (proj / "mission.yaml").write_text(Path(GEOMAG_YAML).read_text())
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    gates = run_gates(design, db)
    (proj / "gates.json").write_text(gates.model_dump_json(indent=2))
    lock = DesignLock(
        design_hash=design.design_hash(), generator=design.generator,
        mission_hash=content_hash(mission.model_dump(mode="json")),
        db_snapshot=db.snapshot_hash(), template=design.template,
        template_version=design.template_version,
        created_utc=now_utc(),
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))
    out = proj / "out"
    build_cards(design, db, out)
    (out / "MANIFEST.json").write_text(json.dumps(
        {"design_hash": design.design_hash(), "files": {}}))
    return db, proj, design


def _pass(proj, design, card_id, rig="manual"):
    append_entry(proj, TestLogEntry(
        card_id=card_id, design_hash=design.design_hash(), rig=rig,
        measured={"x": 1.0}, verdict="pass", recorded_utc=now_utc(),
    ))


def test_fresh_project_points_to_compile(tmp_path):
    proj = tmp_path / "fresh"
    proj.mkdir()
    (proj / "mission.yaml").write_text(MISSION_MIN)
    db = ComponentDB.open_or_seed(tmp_path / "fresh.db")
    st = collect_status(proj, db)
    states = {r["stage"]: r["state"] for r in st["pipeline"]}
    assert states["mission"] == "ok"
    assert states["design"] == "missing"
    assert "df compile" in st["next"]


def test_full_ladder(tmp_path, geomag_mission, geomag_reqs):
    db, proj, design = _project(tmp_path, geomag_mission, geomag_reqs)
    st = collect_status(proj, db)
    states = {r["stage"]: r["state"] for r in st["pipeline"]}
    assert set(states.values()) == {"ok"}
    assert st["provenance"]["p0"] > 0
    assert st["vehicle_state"] == "gated"
    assert "df ingest thrust" in st["next"]  # B1 first
    assert "--component motor." in st["next"]

    _pass(proj, design, "B1", "thrust_stand")
    _pass(proj, design, "B2", "cycler")
    st = collect_status(proj, db)
    assert st["vehicle_state"] == "gated"  # E1 not yet done

    _pass(proj, design, "E1", "dmm")
    _pass(proj, design, "B3", "thrust_stand")
    _pass(proj, design, "E2", "bench")
    st = collect_status(proj, db)
    assert st["vehicle_state"] == "bench_tested"
    assert "df ingest flight" in st["next"]

    for cid in ("F1", "F2", "F3"):
        _pass(proj, design, cid)
    st = collect_status(proj, db)
    assert st["vehicle_state"] == "released"
    assert "released" in st["next"]


def test_db_drift_points_to_regate(tmp_path, geomag_mission, geomag_reqs):
    db, proj, design = _project(tmp_path, geomag_mission, geomag_reqs)
    motor_id = design.selection("motor").component_id
    kv = db.get(motor_id).kv
    db.upgrade_param(motor_id, "kv", kv.magnitude, kv.unit,
                     Provenance.P2, "bench")
    st = collect_status(proj, db)
    assert st["db_drift"] is True
    assert "df regate" in st["next"]


def test_edited_mission_goes_stale(tmp_path, geomag_mission, geomag_reqs):
    db, proj, design = _project(tmp_path, geomag_mission, geomag_reqs)
    m = proj / "mission.yaml"
    assert "wind: 10 m/s" in m.read_text()
    m.write_text(m.read_text().replace("wind: 10 m/s", "wind: 12 m/s"))
    st = collect_status(proj, db)
    states = {r["stage"]: r["state"] for r in st["pipeline"]}
    assert states["design"] == "stale"
    assert "df compile" in st["next"]


def test_status_json_cli(tmp_path, geomag_mission, geomag_reqs):
    _, proj, _ = _project(tmp_path, geomag_mission, geomag_reqs)
    runner = CliRunner()
    result = runner.invoke(
        app, ["status", str(proj), "--json", "--db", str(tmp_path / "status.db")]
    )
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert doc["vehicle_state"] == "gated"
    assert doc["gates"]["fail"] == 0
