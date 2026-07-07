import pytest

from droneforge.core.testlog import TestLog
from droneforge.ingest.manual import record_card_result

F3_CARDS = {"cards": [
    {"id": "F3", "rig": "signature",
     "predictions": [{"b_at_standoff_nt": "see gate G6 margins",
                      "budget_nt": 0.5}],
     "tolerances": {"model_accuracy": "factor 2 pre-correlation"}},
    {"id": "F2", "rig": "shaker",
     "predictions": [{"boom_f1_hz": 26.7, "notch_center_hz": 57.8}],
     "tolerances": {"frequency_pct": 5}},
    {"id": "B1", "rig": "thrust_stand",
     "predictions": [{"thrust_gf": 1}, {"thrust_gf": 2}],
     "tolerances": {"thrust_power_pct": 5}},
]}


def test_f3_budget_check_pass_and_fail(tmp_path):
    entry, rows, _ = record_card_result(
        tmp_path, "F3", {"b_at_standoff_nt": 0.4}, F3_CARDS, "sha256:d",
        operator="iv",
    )
    assert entry.verdict == "pass" and rows[0].ok
    entry, rows, _ = record_card_result(
        tmp_path, "F3", {"b_at_standoff_nt": 0.8}, F3_CARDS, "sha256:d",
    )
    assert entry.verdict == "out_of_band" and not rows[0].ok
    log = TestLog.load(tmp_path)
    assert len(log.entries) == 2
    assert log.latest("sha256:d")["F3"].verdict == "out_of_band"  # latest wins


def test_f2_numeric_correlation(tmp_path):
    entry, rows, _ = record_card_result(
        tmp_path, "F2", {"boom_f1_hz": 27.5}, F3_CARDS, "sha256:d",
    )
    assert entry.verdict == "pass"  # +3% within the 5% band
    assert rows[0].band_pct == 5
    assert entry.rig == "shaker"


def test_bad_key_and_sweep_card_rejected(tmp_path):
    with pytest.raises(ValueError, match="no numeric prediction 'nope'"):
        record_card_result(tmp_path, "F2", {"nope": 1.0}, F3_CARDS, "d")
    with pytest.raises(ValueError, match="sweep"):
        record_card_result(tmp_path, "B1", {"thrust_gf": 1.0}, F3_CARDS, "d")
    with pytest.raises(ValueError, match="no card 'F9'"):
        record_card_result(tmp_path, "F9", {"x": 1.0}, F3_CARDS, "d")
