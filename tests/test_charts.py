"""Tests for trade study SVG chart generators."""

from itertools import pairwise

import pytest

from droneforge.artifacts.charts import (
    accuracy_trend_svg,
    compute_margins,
    margin_waterfall_svg,
    mass_donut_svg,
    pareto_scatter_svg,
    scenario_bars_svg,
    sensitivity_tornado_svg,
)
from droneforge.artifacts.correlation import (
    AccuracySnapshot,
    accuracy_trend,
    check_regression,
)
from droneforge.search import run_search
from droneforge.search.scenarios import run_scenarios
from droneforge.search.sensitivity import run_sensitivity


@pytest.fixture(scope="module")
def search_result(db, geomag_mission, geomag_reqs):
    return run_search(db, geomag_mission, geomag_reqs)


@pytest.fixture(scope="module")
def sensitivity_result(search_result, geomag_mission, geomag_reqs, db):
    assert search_result.detail is not None
    return run_sensitivity(search_result.detail, geomag_mission, geomag_reqs, db)


@pytest.fixture(scope="module")
def scenario_results(db, geomag_mission):
    return run_scenarios(db, geomag_mission)


def test_pareto_scatter_produces_svg(search_result):
    svg = pareto_scatter_svg(search_result)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "circle" in svg
    assert "selected" in svg


def test_pareto_scatter_cost_axis(search_result):
    svg = pareto_scatter_svg(search_result, x_attr="cost_usd", x_label="Cost ($)")
    assert "Cost ($)" in svg


def test_pareto_empty_result():
    from droneforge.search.engine import SearchResult
    empty = SearchResult(candidates=[], pareto=[], detail=None)
    svg = pareto_scatter_svg(empty)
    assert "no feasible" in svg


def test_sensitivity_tornado_produces_svg(sensitivity_result):
    svg = sensitivity_tornado_svg(sensitivity_result)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "nominal" in svg
    assert "rect" in svg


def test_sensitivity_tornado_throttle(sensitivity_result):
    svg = sensitivity_tornado_svg(
        sensitivity_result, metric="hover_throttle",
        metric_label="Hover throttle")
    assert "Hover throttle" in svg


def test_scenario_bars_produces_svg(scenario_results):
    svg = scenario_bars_svg(scenario_results)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "nominal" in svg


def test_mass_donut_produces_svg(geomag_design):
    svg = mass_donut_svg(geomag_design)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "path" in svg
    assert "MTOW" in svg


def test_compute_margins_returns_sorted(geomag_design, db):
    margins = compute_margins(geomag_design, db)
    assert len(margins) >= 7
    for m in margins:
        assert m.margin_pct >= 0, f"{m.name} has negative margin in a passing design"
    for a, b in pairwise(margins):
        assert a.margin_pct <= b.margin_pct, "margins should be sorted tightest first"


def test_compute_margins_quad_no_motor_out(db, geomag_mission, geomag_reqs):
    from droneforge.search.build import build_design
    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design("t", geomag_mission, geomag_reqs, res.detail, db,
                          db.snapshot_hash())
    margins = compute_margins(design, db)
    names = [m.name for m in margins]
    if design.sizing.n_rotors < 6:
        assert "Motor-out" not in names
    else:
        assert "Motor-out" in names


def test_margin_waterfall_produces_svg(geomag_design, db):
    margins = compute_margins(geomag_design, db)
    svg = margin_waterfall_svg(margins)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "rect" in svg
    assert "limit" in svg
    assert "Margin (%)" in svg


def test_margin_waterfall_contains_all_bars(geomag_design, db):
    margins = compute_margins(geomag_design, db)
    svg = margin_waterfall_svg(margins)
    for m in margins:
        assert m.name in svg, f"{m.name} should appear as a label"


def test_margin_waterfall_empty():
    svg = margin_waterfall_svg([])
    assert svg == ""


def test_build_trade_charts(search_result, sensitivity_result,
                            scenario_results, geomag_design, tmp_path):
    from droneforge.artifacts.charts import build_trade_charts
    files = build_trade_charts(
        search_result, sensitivity_result, scenario_results,
        geomag_design, tmp_path)
    assert len(files) == 6
    for f in files:
        assert f.exists()
        content = f.read_text()
        assert content.startswith("<svg")


def test_build_trade_charts_with_db(search_result, sensitivity_result,
                                    scenario_results, geomag_design,
                                    db, tmp_path):
    from droneforge.artifacts.charts import build_trade_charts
    out = tmp_path / "charts_db"
    files = build_trade_charts(
        search_result, sensitivity_result, scenario_results,
        geomag_design, out, db=db)
    assert len(files) == 7
    margin_file = [f for f in files if "margin_waterfall" in f.name]
    assert len(margin_file) == 1
    assert margin_file[0].read_text().startswith("<svg")


# ── accuracy trend & regression tracking ─────────────────────────────

def _make_snapshots(maes, card="B1"):
    return [
        AccuracySnapshot(
            recorded_utc=f"2026-07-0{i+1}T00:00:00+00:00",
            card_id=card, n_axes=4,
            mean_abs_error_pct=mae, max_abs_error_pct=mae * 1.5,
            all_in_band=mae < 10, rig="thrust_stand",
        )
        for i, mae in enumerate(maes)
    ]


def test_accuracy_trend_from_testlog():
    from droneforge.core.testlog import CorrelationRecord, TestLog, TestLogEntry

    log = TestLog(entries=[
        TestLogEntry(
            card_id="B1", design_hash="abc", rig="thrust_stand",
            measured={"x": 1.0}, verdict="pass", recorded_utc="2026-07-01T00:00:00+00:00",
            correlation=[
                CorrelationRecord(name="thrust", predicted=100, measured=95,
                                  delta_pct=-5.0, band_pct=10, ok=True),
                CorrelationRecord(name="rpm", predicted=5000, measured=5200,
                                  delta_pct=4.0, band_pct=5, ok=True),
            ],
        ),
        TestLogEntry(
            card_id="B1", design_hash="abc", rig="thrust_stand",
            measured={"x": 2.0}, verdict="pass", recorded_utc="2026-07-02T00:00:00+00:00",
            correlation=[
                CorrelationRecord(name="thrust", predicted=100, measured=98,
                                  delta_pct=-2.0, band_pct=10, ok=True),
                CorrelationRecord(name="rpm", predicted=5000, measured=5050,
                                  delta_pct=1.0, band_pct=5, ok=True),
            ],
        ),
    ])
    snapshots = accuracy_trend(log, "abc")
    assert len(snapshots) == 2
    assert snapshots[0].mean_abs_error_pct == 4.5  # (5+4)/2
    assert snapshots[1].mean_abs_error_pct == 1.5  # (2+1)/2
    assert snapshots[0].card_id == "B1"


def test_accuracy_trend_filters_by_design_hash():
    from droneforge.core.testlog import CorrelationRecord, TestLog, TestLogEntry

    log = TestLog(entries=[
        TestLogEntry(
            card_id="B1", design_hash="abc", rig="thrust_stand",
            measured={"x": 1.0}, verdict="pass", recorded_utc="2026-07-01T00:00:00+00:00",
            correlation=[CorrelationRecord(name="t", predicted=100, measured=95,
                                            delta_pct=-5.0, band_pct=10, ok=True)],
        ),
        TestLogEntry(
            card_id="B1", design_hash="other", rig="thrust_stand",
            measured={"x": 1.0}, verdict="pass", recorded_utc="2026-07-02T00:00:00+00:00",
            correlation=[CorrelationRecord(name="t", predicted=100, measured=90,
                                            delta_pct=-10.0, band_pct=10, ok=True)],
        ),
    ])
    assert len(accuracy_trend(log, "abc")) == 1
    assert len(accuracy_trend(log)) == 2


def test_check_regression_detects_worsening():
    good = _make_snapshots([3.0, 2.5, 2.0])
    assert check_regression(good) is None

    bad = _make_snapshots([3.0, 2.5, 12.0])
    warning = check_regression(bad)
    assert warning is not None
    assert "regression" in warning


def test_check_regression_ignores_minor_change():
    snapshots = _make_snapshots([3.0, 3.5])
    assert check_regression(snapshots) is None


def test_check_regression_needs_at_least_two():
    assert check_regression(_make_snapshots([5.0])) is None
    assert check_regression([]) is None


def test_accuracy_trend_svg_produces_chart():
    snapshots = _make_snapshots([5.0, 3.5, 2.0, 4.0])
    svg = accuracy_trend_svg(snapshots)
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "circle" in svg
    assert "Mean" in svg


def test_accuracy_trend_svg_empty():
    assert accuracy_trend_svg([]) == ""


def test_accuracy_trend_svg_single_point():
    svg = accuracy_trend_svg(_make_snapshots([3.0]))
    assert svg.startswith("<svg")
    assert "circle" in svg


def test_accuracy_trend_svg_out_of_band_stroke():
    snapshots = _make_snapshots([15.0])
    svg = accuracy_trend_svg(snapshots)
    assert "stroke" in svg
