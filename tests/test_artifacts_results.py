from droneforge.artifacts import build_package, verify_package
from droneforge.artifacts.cards import make_cards
from droneforge.core.testlog import (
    CorrelationRecord,
    TestLog,
    TestLogEntry,
    now_utc,
)
from droneforge.verify import run_gates


def _testlog_for(design):
    return TestLog(entries=[TestLogEntry(
        card_id="B1", design_hash=design.design_hash(), rig="thrust_stand",
        measured={"max_thrust_gf": 8800.0},
        correlation=[CorrelationRecord(
            name="thrust @100% (gf)", predicted=9071.0, measured=8800.0,
            delta_pct=-3.0, band_pct=5.0, ok=True,
        )],
        verdict="pass", source="run.csv", operator="iv",
        recorded_utc=now_utc(),
    )])


def test_cards_carry_gate_numerics_and_commands(db, geomag_design):
    gates = run_gates(geomag_design, db)
    cards = {c["id"]: c for c in make_cards(geomag_design, db, gates=gates)}
    f2 = cards["F2"]["predictions"][0]
    assert isinstance(f2["boom_f1_hz"], float)  # was "see gate G4 margins"
    f3 = cards["F3"]["predictions"][0]
    assert isinstance(f3["b_at_standoff_nt"], float)
    assert f3["b_at_standoff_nt"] > 0
    # without gates the string fallback survives
    old = {c["id"]: c for c in make_cards(geomag_design, db)}
    assert old["F2"]["predictions"][0]["boom_f1_hz"] == "see gate G4 margins"


def test_package_embeds_commands_and_results(db, geomag_design, tmp_path):
    gates = run_gates(geomag_design, db)
    out = tmp_path / "out"
    testlog = _testlog_for(geomag_design)
    build_package(geomag_design, db, gates, out, "2026-07-07T00:00:00+00:00",
                  testlog=testlog)

    cards_html = (out / "test_cards" / "cards.html").read_text()
    assert "df ingest thrust" in cards_html
    assert "df ingest battery" in cards_html
    assert "df test record" in cards_html

    report = (out / "report" / "design_report.html").read_text()
    assert "Measured results" in report
    assert "thrust @100%" in report

    # determinism holds with a testlog in the mix
    assert verify_package(geomag_design, db, gates, out,
                          "2026-07-07T00:00:00+00:00", testlog=testlog) == []
    # and the section is absent without one
    out2 = tmp_path / "out2"
    build_package(geomag_design, db, gates, out2, "2026-07-07T00:00:00+00:00")
    assert "Measured results" not in (
        out2 / "report" / "design_report.html").read_text()
