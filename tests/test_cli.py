import os

from typer.testing import CliRunner

from droneforge.cli.main import app

runner = CliRunner()


def test_new_and_db_list(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DF_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("COLUMNS", "260")  # keep rich from truncating ids
    r = runner.invoke(app, ["new", "proj"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "proj" / "mission.yaml").exists()

    r = runner.invoke(app, ["db", "init"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["db", "list", "motor"])
    assert r.exit_code == 0
    assert "mn705s" in r.output


def test_compile_requires_valid_mission(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DF_DB", str(tmp_path / "t.db"))
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "mission.yaml").write_text("mission: broken\n")
    r = runner.invoke(app, ["compile", "p"])
    assert r.exit_code != 0
