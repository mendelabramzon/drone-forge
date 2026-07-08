"""Tests for Phase 2 trade study features: selection policies, sensitivity, scenarios, rejections."""

import pytest

from droneforge.core.mission import MissionSpec
from droneforge.search import SELECTION_POLICIES, run_search
from droneforge.search.scenarios import BUILTIN_SCENARIOS, run_scenarios
from droneforge.search.sensitivity import run_sensitivity
from tests.conftest import FPV_YAML


def test_selection_policies_exist():
    assert "max_endurance" in SELECTION_POLICIES
    assert "lowest_mass" in SELECTION_POLICIES
    assert "lowest_cost" in SELECTION_POLICIES
    assert "highest_margin" in SELECTION_POLICIES
    assert "highest_efficiency" in SELECTION_POLICIES


def test_policy_changes_selection(db, geomag_mission, geomag_reqs):
    res_end = run_search(db, geomag_mission, geomag_reqs, policy="max_endurance")
    res_cost = run_search(db, geomag_mission, geomag_reqs, policy="lowest_cost")
    assert res_end.detail is not None
    assert res_cost.detail is not None
    assert res_cost.detail.candidate.cost_usd <= res_end.detail.candidate.cost_usd


def test_unknown_policy_raises(db, geomag_mission, geomag_reqs):
    with pytest.raises(ValueError, match="unknown policy"):
        run_search(db, geomag_mission, geomag_reqs, policy="nonexistent")


def test_sensitivity_geomag(db, geomag_mission, geomag_reqs):
    res = run_search(db, geomag_mission, geomag_reqs)
    assert res.detail is not None
    sr = run_sensitivity(res.detail, geomag_mission, geomag_reqs, db)
    assert len(sr.axes) == 6

    payload_axis = next(a for a in sr.axes if a.name == "payload_mass_kg")
    assert len(payload_axis.endurance_min) == len(payload_axis.deltas)
    endurances = payload_axis.endurance_min
    assert endurances[0] > endurances[-1], "more payload should reduce endurance"
    assert payload_axis.mtow_kg[0] < payload_axis.mtow_kg[-1], "more payload should increase MTOW"


def test_sensitivity_density(db, geomag_mission, geomag_reqs):
    res = run_search(db, geomag_mission, geomag_reqs)
    sr = run_sensitivity(res.detail, geomag_mission, geomag_reqs, db)
    density_axis = next(a for a in sr.axes if a.name == "air_density_kg_m3")
    endurances = density_axis.endurance_min
    assert endurances[-1] > endurances[0], "denser air should improve endurance"


def test_scenarios_builtin_set():
    assert "nominal" in BUILTIN_SCENARIOS
    assert "hot_high" in BUILTIN_SCENARIOS
    assert "cold_battery" in BUILTIN_SCENARIOS
    assert "max_payload" in BUILTIN_SCENARIOS
    assert "high_wind" in BUILTIN_SCENARIOS
    assert "degraded_prop" in BUILTIN_SCENARIOS


def test_scenarios_geomag(db, geomag_mission):
    results = run_scenarios(db, geomag_mission)
    assert len(results) == len(BUILTIN_SCENARIOS)
    nominal = next(r for r in results if r.name == "nominal")
    assert nominal.winner is not None
    assert nominal.feasible > 0


def test_scenarios_fpv(db):
    mission = MissionSpec.from_yaml(FPV_YAML)
    results = run_scenarios(db, mission)
    for r in results:
        assert r.winner is not None, f"FPV scout should pass {r.name}"


def test_scenarios_max_payload_harder(db, geomag_mission):
    results = run_scenarios(db, geomag_mission, scenario_names=["nominal", "max_payload"])
    nominal = next(r for r in results if r.name == "nominal")
    heavy = next(r for r in results if r.name == "max_payload")
    assert heavy.feasible <= nominal.feasible


def test_scenarios_unknown_name(db, geomag_mission):
    results = run_scenarios(db, geomag_mission, scenario_names=["bogus"])
    assert len(results) == 1
    assert results[0].winner is None
    assert "not defined" in results[0].fail_reasons[0]


def test_supply_chain_check(db, geomag_mission, geomag_reqs):
    from droneforge.search.build import build_design
    from droneforge.search.scenarios import run_supply_chain_check

    res = run_search(db, geomag_mission, geomag_reqs)
    design = build_design(
        "test", geomag_mission, geomag_reqs,
        res.detail, db, db.snapshot_hash(),
    )
    results = run_supply_chain_check(db, design)
    assert len(results) > 0
    for r in results:
        assert r.role
        assert r.excluded_id
    roles = {r.role for r in results}
    assert "motor" in roles
    assert "prop" in roles


def test_supply_chain_exclusion_works(db, geomag_mission, geomag_reqs):
    res_full = run_search(db, geomag_mission, geomag_reqs)
    motor_id = res_full.detail.candidate.motor_id
    res_excl = run_search(db, geomag_mission, geomag_reqs, exclude_ids={motor_id})
    if res_excl.detail:
        assert res_excl.detail.candidate.motor_id != motor_id
