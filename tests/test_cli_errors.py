"""First-party input mistakes exit 2 with a message — never a traceback."""

from pathlib import Path

from typer.testing import CliRunner

from droneforge import __version__
from droneforge.cli.main import app
from tests.conftest import GEOMAG_YAML

runner = CliRunner()


def _no_traceback(r):
    assert "Traceback" not in r.output, r.output


def test_version_flag():
    r = runner.invoke(app, ["--version"])
    assert r.exit_code == 0
    assert f"droneforge {__version__}" in r.output


def test_new_existing_dir(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    r = runner.invoke(app, ["new", str(proj)])
    assert r.exit_code == 2
    assert "already exists" in r.output
    _no_traceback(r)


def test_compile_missing_mission(tmp_path):
    proj = tmp_path / "empty"
    proj.mkdir()
    r = runner.invoke(app, ["compile", str(proj),
                            "--db", str(tmp_path / "t.db")])
    assert r.exit_code == 2
    assert "no mission.yaml" in r.output
    _no_traceback(r)


def test_compile_bad_yaml(tmp_path):
    proj = tmp_path / "bad"
    proj.mkdir()
    (proj / "mission.yaml").write_text("mission: [unclosed\n")
    r = runner.invoke(app, ["compile", str(proj),
                            "--db", str(tmp_path / "t.db")])
    assert r.exit_code == 2
    assert "not valid YAML" in r.output
    _no_traceback(r)


def test_error_is_one_line_however_long_the_path(tmp_path):
    csv = tmp_path / ("long-" * 40) / "nope.csv"
    r = runner.invoke(app, ["ingest", "battery", str(csv),
                            "--component", "battery.tattu.12s-22000-25c",
                            "--db", str(tmp_path / "t.db")])
    assert r.exit_code == 2
    assert f"{csv}: no such file" in r.output


def test_compile_invalid_schema(tmp_path):
    proj = tmp_path / "inv"
    proj.mkdir()
    (proj / "mission.yaml").write_text("mission: x\nnot_a_field: 1\n")
    r = runner.invoke(app, ["compile", str(proj),
                            "--db", str(tmp_path / "t.db")])
    assert r.exit_code == 2
    assert "failed validation" in r.output
    _no_traceback(r)


def test_compile_bad_pick(tmp_path):
    proj = tmp_path / "geo"
    proj.mkdir()
    (proj / "mission.yaml").write_text(Path(GEOMAG_YAML).read_text())
    r = runner.invoke(app, ["compile", str(proj), "--pick", "nope/6r/x/y/1xz",
                            "--db", str(tmp_path / "t.db")])
    assert r.exit_code == 2
    assert "does not match" in r.output
    _no_traceback(r)


def test_ingest_unknown_component(tmp_path):
    csv = tmp_path / "run.csv"
    csv.write_text("throttle,thrust_g\n1.0,100\n")
    r = runner.invoke(app, [
        "ingest", "thrust", str(csv), "--component", "motor.not.real",
        "--prop", "X", "--db", str(tmp_path / "t.db"),
    ])
    assert r.exit_code == 2
    assert "not in DB" in r.output
    _no_traceback(r)


def test_ingest_battery_missing_file(tmp_path):
    r = runner.invoke(app, [
        "ingest", "battery", str(tmp_path / "nope.csv"),
        "--component", "battery.tattu.12s-22000-25c",
        "--db", str(tmp_path / "t.db"),
    ])
    assert r.exit_code == 2
    assert "no such file" in r.output
    _no_traceback(r)
