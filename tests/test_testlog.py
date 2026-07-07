from droneforge.core.testlog import (
    TestLog,
    TestLogEntry,
    append_entry,
    now_utc,
    vehicle_state,
)


def _entry(card, verdict="pass", design_hash="sha256:d1", **kw):
    return TestLogEntry(
        card_id=card, design_hash=design_hash, rig="manual",
        measured={"x": 1.0}, verdict=verdict, recorded_utc=now_utc(), **kw,
    )


def test_roundtrip_and_latest(tmp_path):
    append_entry(tmp_path, _entry("B1", "out_of_band"))
    append_entry(tmp_path, _entry("B1", "pass"))  # later entry wins
    append_entry(tmp_path, _entry("B2", "pass", design_hash="sha256:other"))
    log = TestLog.load(tmp_path)
    assert len(log.entries) == 3
    latest = log.latest("sha256:d1")
    assert set(latest) == {"B1"}  # other design's B2 excluded
    assert latest["B1"].verdict == "pass"
    assert len(log.for_card("B1", "sha256:d1")) == 2


def test_missing_file_is_empty(tmp_path):
    assert TestLog.load(tmp_path).entries == []


def test_vehicle_state_ladder():
    cards = ["B1", "B2", "B3", "F1", "F2", "F3"]

    def state(latest, gates_ok=True):
        return vehicle_state(cards, latest, gates_ok)

    assert state({}, gates_ok=False) == "designed"
    assert state({}) == "gated"
    # flying before benching does not advance the state
    assert state({"F1": _entry("F1")}) == "gated"
    bench = {"B1": _entry("B1"), "B2": _entry("B2")}
    assert state(bench) == "bench_tested"
    assert state({**bench, "B1": _entry("B1", "out_of_band")}) == "gated"
    flown = {**bench, "F1": _entry("F1")}
    assert state(flown) == "flight_tested"
    everything = {c: _entry(c) for c in cards}
    assert state(everything) == "released"
    everything["F3"] = _entry("F3", "out_of_band")
    assert state(everything) == "flight_tested"
