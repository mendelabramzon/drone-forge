"""Tests for release packaging, accuracy trend in report, and hardened G12."""

import json
import zipfile

from typer.testing import CliRunner

from droneforge.cli.main import app
from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.electrical import synthesize_harness
from droneforge.search import run_search
from droneforge.search.build import build_design
from droneforge.verify import run_gates
from tests.conftest import GEOMAG_YAML

runner = CliRunner()


def _setup_project(tmp_path, geomag_mission, geomag_reqs, *, with_artifacts=False):
    """Create a project directory with design, lock, gates, and optionally artifacts."""
    db_path = tmp_path / "test.db"
    from datetime import UTC, datetime

    from droneforge.core.design import DesignLock
    from droneforge.core.hashing import content_hash
    from droneforge.db import ComponentDB

    cdb = ComponentDB.open_or_seed(db_path)
    res = run_search(cdb, geomag_mission, geomag_reqs)
    assert res.detail is not None
    design = build_design("proj", geomag_mission, geomag_reqs, res.detail, cdb,
                          cdb.snapshot_hash())
    harness, summary = synthesize_harness(design, cdb)
    design = design.model_copy(update={"electrical": summary})

    proj = tmp_path / "proj"
    proj.mkdir()
    import shutil
    shutil.copy(GEOMAG_YAML, proj / "mission.yaml")
    (proj / "design.json").write_text(design.model_dump_json(indent=2))
    (proj / "requirements.json").write_text(
        geomag_reqs.model_dump_json(indent=2))

    lock = DesignLock(
        design_hash=design.design_hash(),
        generator=design.generator,
        mission_hash=content_hash(geomag_mission.model_dump(mode="json")),
        db_snapshot=cdb.snapshot_hash(),
        template=design.template,
        template_version=design.template_version,
        created_utc=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    (proj / "design.lock").write_text(lock.model_dump_json(indent=2))

    report = run_gates(design, cdb)
    (proj / "gates.json").write_text(report.model_dump_json(indent=2))

    if with_artifacts:
        from droneforge.artifacts import build_package
        build_package(design, cdb, report, proj / "out", lock.created_utc)

    return proj, design, cdb, db_path, report


# ── Release packaging ────────────────────────────────────────────────


def test_build_release_zip(tmp_path, geomag_mission, geomag_reqs):
    proj, design, cdb, db_path, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=True)

    from droneforge.artifacts.release import build_release_zip

    zip_path = build_release_zip(proj)
    assert zip_path.exists()
    assert zip_path.suffix == ".zip"

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert any("RELEASE_MANIFEST.json" in n for n in names)
        assert any("design.json" in n for n in names)
        assert any("design.lock" in n for n in names)
        assert any("gates.json" in n for n in names)

        manifest_name = [n for n in names if "RELEASE_MANIFEST.json" in n][0]
        manifest = json.loads(zf.read(manifest_name))
        assert manifest["design_hash"] == design.design_hash()
        assert manifest["file_count"] > 5
        assert "files" in manifest


def test_verify_release_zip_roundtrip(tmp_path, geomag_mission, geomag_reqs):
    proj, _, _, _, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=True)

    from droneforge.artifacts.release import build_release_zip, verify_release_zip

    zip_path = build_release_zip(proj)
    issues = verify_release_zip(zip_path)
    assert issues == [], f"verification failed: {issues}"


def test_verify_detects_corruption(tmp_path, geomag_mission, geomag_reqs):
    proj, _, _, _, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=True)

    from droneforge.artifacts.release import build_release_zip, verify_release_zip

    zip_path = build_release_zip(proj)

    # corrupt one file in the zip
    corrupted = tmp_path / "corrupted.zip"
    with zipfile.ZipFile(zip_path, "r") as src, \
         zipfile.ZipFile(corrupted, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename.endswith("design.json"):
                data = b"corrupted content"
            dst.writestr(item, data)

    issues = verify_release_zip(corrupted)
    assert len(issues) >= 1
    assert any("design.json" in i for i in issues)


def test_package_cli_build(tmp_path, geomag_mission, geomag_reqs):
    proj, _, _, db_path, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=True)

    result = runner.invoke(app, ["package", str(proj)])
    assert result.exit_code == 0, result.output
    assert "release package" in result.output


def test_package_cli_verify(tmp_path, geomag_mission, geomag_reqs):
    proj, _, _, db_path, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=True)

    from droneforge.artifacts.release import build_release_zip
    zip_path = build_release_zip(proj)

    result = runner.invoke(app, ["package", str(proj), "--verify", str(zip_path)])
    assert result.exit_code == 0, result.output
    assert "verified" in result.output


def test_package_missing_artifacts(tmp_path, geomag_mission, geomag_reqs):
    proj, _, _, _, _ = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=False)

    from droneforge.artifacts.release import build_release_zip

    try:
        build_release_zip(proj)
        assert False, "should have raised"
    except FileNotFoundError as e:
        assert "out/" in str(e)


# ── Accuracy trend in design report ──────────────────────────────────


def test_report_includes_accuracy_trend(tmp_path, geomag_mission, geomag_reqs):
    proj, design, cdb, db_path, report = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=False)

    from droneforge.artifacts.report import build_report
    from droneforge.core.testlog import CorrelationRecord, TestLog, TestLogEntry

    testlog = TestLog(entries=[
        TestLogEntry(
            card_id="B1", rig="thrust_stand", verdict="pass",
            measured={"thrust_gf": 1180, "power_w": 460},
            design_hash=design.design_hash(),
            recorded_utc="2026-07-01T10:00:00+00:00",
            correlation=[
                CorrelationRecord(name="thrust_gf", predicted=1200, measured=1180,
                                  delta_pct=-1.7, band_pct=5, ok=True),
                CorrelationRecord(name="power_w", predicted=450, measured=460,
                                  delta_pct=2.2, band_pct=5, ok=True),
            ],
        ),
    ])

    out = proj / "out_report"
    files = build_report(design, cdb, report, out, "2026-07-01T00:00:00+00:00",
                         testlog=testlog)
    assert len(files) > 0
    html = files[0].read_text()
    assert "Accuracy trend" in html
    assert "Mean |Δ|" in html or "MAE" in html


def test_report_no_trend_without_testlog(tmp_path, geomag_mission, geomag_reqs):
    proj, design, cdb, db_path, report = _setup_project(
        tmp_path, geomag_mission, geomag_reqs, with_artifacts=False)

    from droneforge.artifacts.report import build_report

    out = proj / "out_report"
    files = build_report(design, cdb, report, out, "2026-07-01T00:00:00+00:00")
    html = files[0].read_text()
    assert "Accuracy trend" not in html


# ── G12 compliance gate hardening ────────────────────────────────────


def test_g12_source_traceability(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g12 = next(r for r in report.results if r.id == "G12")
    assert g12.status == "PASS"

    check_names = [c.name for c in g12.checks]
    assert "requirement source traceability" in check_names
    assert "requirement category breadth" in check_names
    assert "derived requirement traceability" in check_names
    assert "generator version" in check_names


def test_g12_category_breadth(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g12 = next(r for r in report.results if r.id == "G12")
    breadth = next(c for c in g12.checks if c.name == "requirement category breadth")
    assert breadth.passed
    categories = {r.category for r in design.requirements.requirements}
    assert len(categories) >= 3


def test_g12_source_traceability_check_content(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g12 = next(r for r in report.results if r.id == "G12")
    source_check = next(c for c in g12.checks
                        if c.name == "requirement source traceability")
    # geomag requirements all have sources from the compiler
    n_reqs = len(design.requirements.requirements)
    assert f"/{n_reqs}" in source_check.measured


def test_g12_margins_include_traceability_info(db, geomag_design):
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g12 = next(r for r in report.results if r.id == "G12")
    margin_text = " ".join(g12.margins)
    assert "source traceability" in margin_text
    assert "requirement categories" in margin_text


def test_g12_still_passes_existing_checks(db, geomag_design):
    """Ensure the existing blocker checks still work after hardening."""
    design = geomag_design
    harness, summary = synthesize_harness(design, db)
    design = design.model_copy(update={"electrical": summary})
    report = run_gates(design, db)

    g12 = next(r for r in report.results if r.id == "G12")
    assert g12.status == "PASS"

    old_checks = ["requirements defined", "mass ledger populated",
                  "component selections", "design hash",
                  "operating points computed"]
    for name in old_checks:
        check = next(c for c in g12.checks if c.name == name)
        assert check.passed, f"{name} should pass"
