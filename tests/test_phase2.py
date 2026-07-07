"""Phase 2 tests: provenance policies, ProvQ uncertainty, source attachments,
upgrade audit log, correlation report artifact, vehicle-class tagging."""

import pytest

from droneforge.core.components import Motor, SourceAttachment, parse_component
from droneforge.core.pq import ProvQ
from droneforge.core.provenance import Provenance
from droneforge.db import ComponentDB

# --- ProvQ uncertainty -------------------------------------------------------


def test_provq_uncertainty_round_trip():
    pq = ProvQ(magnitude=125.0, unit="rpm/V", provenance=Provenance.P2,
               source="bench", uncertainty=2.5, n_samples=10)
    assert pq.uncertainty == 2.5
    assert pq.n_samples == 10
    assert "±2.5" in str(pq)


def test_provq_uncertainty_survives_unit_conversion():
    pq = ProvQ(magnitude=1000.0, unit="g", uncertainty=50.0)
    converted = pq.to("kg")
    assert converted.magnitude == pytest.approx(1.0)
    assert converted.uncertainty == pytest.approx(0.05)


def test_provq_uncertainty_survives_with_provenance():
    pq = ProvQ(magnitude=125.0, unit="rpm/V", uncertainty=2.5, n_samples=10)
    upgraded = pq.with_provenance(Provenance.P2, source="bench")
    assert upgraded.uncertainty == 2.5
    assert upgraded.n_samples == 10
    assert upgraded.provenance is Provenance.P2


def test_provq_none_uncertainty_default():
    pq = ProvQ(magnitude=125.0, unit="rpm/V")
    assert pq.uncertainty is None
    assert pq.n_samples is None
    converted = pq.to("rpm/V")
    assert converted.uncertainty is None


def test_provq_serialization_with_uncertainty():
    pq = ProvQ(magnitude=125.0, unit="rpm/V", provenance=Provenance.P2,
               source="bench", uncertainty=2.5, n_samples=10)
    d = pq.model_dump()
    assert d["uncertainty"] == 2.5
    assert d["n_samples"] == 10
    restored = ProvQ.model_validate(d)
    assert restored.uncertainty == 2.5


# --- Source attachments ------------------------------------------------------


def test_source_attachment_on_component():
    m = Motor(
        id="test.motor", mpn="TEST-1", manufacturer="TestCo",
        mass="100 g", kv="380 rpm/V", r_phase="0.1 ohm", i0="0.5 A",
        max_current="30 A", max_power="600 W", s_min=4, s_max=6,
        prop_min="10 in", prop_max="13 in", max_winding_temp="155 degC",
        attachments=[
            SourceAttachment(kind="datasheet", uri="https://example.com/ds.pdf",
                             description="Motor datasheet"),
            SourceAttachment(kind="bench_csv", uri="file:///data/bench.csv"),
        ],
    )
    assert len(m.attachments) == 2
    assert m.attachments[0].kind == "datasheet"
    d = m.model_dump()
    assert len(d["attachments"]) == 2
    restored = parse_component(d)
    assert len(restored.attachments) == 2


def test_vehicle_class_tagging():
    m = Motor(
        id="test.motor", mpn="TEST-1", manufacturer="TestCo",
        mass="100 g", kv="380 rpm/V", r_phase="0.1 ohm", i0="0.5 A",
        max_current="30 A", max_power="600 W", s_min=4, s_max=6,
        prop_min="10 in", prop_max="13 in", max_winding_temp="155 degC",
        vehicle_classes=["15-inch", "heavy-quad"],
    )
    assert "15-inch" in m.vehicle_classes
    d = m.model_dump()
    restored = parse_component(d)
    assert restored.vehicle_classes == ["15-inch", "heavy-quad"]


def test_seed_vehicle_classes(db):
    motor = db.get("motor.scorpion.4025-390")
    assert "15-inch" in motor.vehicle_classes


# --- Provenance non-regression -----------------------------------------------


def test_upgrade_param_non_regression(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "nr.db")
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 102.0, "rpm/V",
        Provenance.P2, "bench run 1",
    )
    m = db.get("motor.tmotor.u8ii-kv100")
    assert m.kv.provenance is Provenance.P2

    with pytest.raises(ValueError, match="provenance regression"):
        db.upgrade_param(
            "motor.tmotor.u8ii-kv100", "kv", 100.0, "rpm/V",
            Provenance.P0, "datasheet",
        )
    m2 = db.get("motor.tmotor.u8ii-kv100")
    assert m2.kv.provenance is Provenance.P2
    assert m2.kv.magnitude == pytest.approx(102.0)


def test_upgrade_param_same_level_ok(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "sl.db")
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 102.0, "rpm/V",
        Provenance.P2, "bench run 1",
    )
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 101.5, "rpm/V",
        Provenance.P2, "bench run 2",
    )
    m = db.get("motor.tmotor.u8ii-kv100")
    assert m.kv.magnitude == pytest.approx(101.5)


# --- Upgrade audit log -------------------------------------------------------


def test_upgrade_audit_log(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "log.db")
    assert db.upgrade_log() == []

    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 102.0, "rpm/V",
        Provenance.P2, "bench run 1",
    )
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "r_phase", 190.0, "mohm",
        Provenance.P2, "bench run 1",
    )

    log = db.upgrade_log()
    assert len(log) == 2
    assert log[0]["param"] == "kv"
    assert log[0]["old_provenance"] == "P0"
    assert log[0]["new_provenance"] == "P2"
    assert log[0]["old_magnitude"] == pytest.approx(100.0)
    assert log[0]["new_magnitude"] == pytest.approx(102.0)
    assert log[0]["source"] == "bench run 1"
    assert log[0]["upgraded_utc"]

    per_comp = db.upgrade_log("motor.tmotor.u8ii-kv100")
    assert len(per_comp) == 2
    assert db.upgrade_log("motor.tmotor.mn705s-kv125") == []


def test_upgrade_with_uncertainty(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "unc.db")
    db.upgrade_param(
        "motor.tmotor.u8ii-kv100", "kv", 102.0, "rpm/V",
        Provenance.P2, "bench run 1", uncertainty=1.5, n_samples=5,
    )
    m = db.get("motor.tmotor.u8ii-kv100")
    assert m.kv.uncertainty == pytest.approx(1.5)
    assert m.kv.n_samples == 5


# --- Correlation report artifact ---------------------------------------------


def test_correlation_report_artifact(db, geomag_design, tmp_path):
    from droneforge.artifacts.correlation import build_correlation_report

    out = tmp_path / "out"
    files = build_correlation_report(geomag_design, db, out)
    assert len(files) == 1
    report_path = files[0]
    assert report_path.name == "correlation_report.html"
    content = report_path.read_text()
    assert "Provenance burn-down" in content
    assert "P0 hotspots" in content


def test_correlation_report_in_package(db, geomag_design, tmp_path):
    from droneforge.artifacts import build_package
    from droneforge.verify import run_gates

    gates = run_gates(geomag_design, db)
    out = tmp_path / "out"
    files = build_package(geomag_design, db, gates, out,
                          "2026-07-07T00:00:00+00:00")
    rel_paths = [str(f.relative_to(out)) for f in files]
    assert "correlation/correlation_report.html" in rel_paths


# --- Expanded seed DB --------------------------------------------------------


def test_expanded_seed_coverage(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "exp.db")
    assert db.count() == 49

    manufacturers = {c.manufacturer for c in db.all()}
    assert "Scorpion" in manufacturers
    assert "SunnySky" in manufacturers
    assert "KDE Direct" in manufacturers

    motors = db.all("motor")
    assert len(motors) == 11

    props = db.all("prop")
    assert len(props) == 9


def test_asian_market_metadata_on_seed_parts(tmp_path):
    db = ComponentDB.open_or_seed(tmp_path / "meta.db")
    for cid in (
        "motor.tmotor.u8ii-kv100",
        "motor.tmotor.mn4006-kv380",
        "battery.tattu.12s-22000-25c",
        "esc.hobbywing.xrotor-40a",
        "fc.holybro.pixhawk6x",
        "sensor.holybro.h-rtk-f9p",
    ):
        comp = db.get(cid)
        assert comp.vendor
        assert comp.region
        assert comp.datasheet_uri.startswith("https://")
        assert comp.attachments
