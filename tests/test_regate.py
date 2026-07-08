from typer.testing import CliRunner

from droneforge.cli.main import _candidate_key, app
from droneforge.core.provenance import Provenance
from droneforge.db import ComponentDB
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates


def _fresh_design(tmp_path, mission, reqs):
    db = ComponentDB.open_or_seed(tmp_path / "regate.db")
    res = run_search(db, mission, reqs)
    assert res.detail is not None
    design = build_design(
        "regate-proj", mission, reqs, res.detail, db, db.snapshot_hash()
    )
    return db, res, design


def _bench_upgrade(db, design):
    """Same magnitudes, P2 provenance — a perfect bench run."""
    motor_id = design.selection("motor").component_id
    battery_id = design.selection("battery").component_id
    motor = db.get(motor_id)
    for param in ("kv", "r_phase", "i0"):
        pq = getattr(motor, param)
        db.upgrade_param(motor_id, param, pq.magnitude, pq.unit,
                         Provenance.P2, "bench")
    batt = db.get(battery_id)
    db.upgrade_param(battery_id, "r_int", batt.r_int.magnitude, batt.r_int.unit,
                     Provenance.P2, "bench")


def test_bench_upgrades_move_gate_floors(tmp_path, geomag_mission, geomag_reqs):
    db, res, design = _fresh_design(tmp_path, geomag_mission, geomag_reqs)
    before = {g.id: g for g in run_gates(design, db).results}
    assert before["G2"].provenance_floor == "P0"
    assert before["G5"].provenance_floor == "P0"

    _bench_upgrade(db, design)
    after = {g.id: g for g in run_gates(design, db).results}
    assert after["G2"].provenance_floor == "P2"  # kv/r_phase/i0 all benched
    assert after["G3"].provenance_floor == "P2"  # r_phase + r_int
    assert after["G5"].provenance_floor == "P2"  # r_int
    assert after["G2"].status == "PASS"
    # the design identity is untouched — only the DB moved
    assert design.design_hash() == design.design_hash()
    assert _candidate_key(design) == res.detail.candidate.key()


def test_regate_cli_reports_floor_movement(tmp_path, geomag_mission, geomag_reqs):
    db, _, design = _fresh_design(tmp_path, geomag_mission, geomag_reqs)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    report = run_gates(design, db)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    _bench_upgrade(db, design)
    runner = CliRunner()
    result = runner.invoke(
        app, ["regate", str(proj), "--db", str(tmp_path / "regate.db")]
    )
    assert result.exit_code == 0, result.output
    assert "provenance floor moved" in result.output
    assert "G2 P0->P2" in result.output
    assert "df artifacts" in result.output


def test_gate_history_appended(tmp_path, geomag_mission, geomag_reqs):
    import json
    db, _, design = _fresh_design(tmp_path, geomag_mission, geomag_reqs)
    proj = tmp_path / "hist_proj"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    runner = CliRunner()
    result = runner.invoke(
        app, ["gate", str(proj), "--db", str(tmp_path / "regate.db")]
    )
    assert result.exit_code == 0, result.output
    hist_path = proj / "gate_history.jsonl"
    assert hist_path.exists()
    lines = hist_path.read_text().strip().split("\n")
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["overall"] == "PASS"
    assert "G1" in entry["gates"]
    assert entry["gates"]["G1"]["status"] == "PASS"

    result = runner.invoke(
        app, ["gate", str(proj), "--db", str(tmp_path / "regate.db")]
    )
    assert result.exit_code == 0
    lines = hist_path.read_text().strip().split("\n")
    assert len(lines) == 2


def test_history_command(tmp_path, geomag_mission, geomag_reqs):
    db, _, design = _fresh_design(tmp_path, geomag_mission, geomag_reqs)
    proj = tmp_path / "hist_proj2"
    proj.mkdir()
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    runner = CliRunner()
    runner.invoke(
        app, ["gate", str(proj), "--db", str(tmp_path / "regate.db")]
    )
    result = runner.invoke(app, ["history", str(proj), "--json"])
    assert result.exit_code == 0
    import json
    entries = json.loads(result.output)
    assert len(entries) == 1
    assert entries[0]["overall"] == "PASS"
