"""Tests for trade study SVG chart generators."""

import pytest

from droneforge.artifacts.charts import (
    mass_donut_svg,
    pareto_scatter_svg,
    scenario_bars_svg,
    sensitivity_tornado_svg,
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
