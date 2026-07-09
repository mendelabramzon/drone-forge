"""Tests for SITL scenario registry and G8 gate integration.

These tests do NOT require an actual ArduPilot SITL binary; they verify
the registry, skip behavior, filtering, and gate wiring via mocks.
"""

from unittest.mock import patch

from droneforge.verify.sitl import (
    SITL_SCENARIOS,
    run_battery_failsafe,
    run_gps_failsafe,
    run_sitl_scenarios,
    run_virtual_flight,
    run_wind_test,
)

# --- 1. Registry completeness ---


def test_sitl_scenarios_registry():
    """All four scenarios are registered with the correct functions."""
    assert "nominal" in SITL_SCENARIOS
    assert "wind" in SITL_SCENARIOS
    assert "battery_failsafe" in SITL_SCENARIOS
    assert "gps_failsafe" in SITL_SCENARIOS

    assert SITL_SCENARIOS["nominal"] is run_virtual_flight
    assert SITL_SCENARIOS["wind"] is run_wind_test
    assert SITL_SCENARIOS["battery_failsafe"] is run_battery_failsafe
    assert SITL_SCENARIOS["gps_failsafe"] is run_gps_failsafe


# --- 2-4. Skip behavior when SITL binary not on PATH ---


@patch("droneforge.verify.sitl.sitl_available", return_value=(False, "no binary"))
def test_wind_scenario_skips_without_sitl(_mock, geomag_design, db):
    status, margins, deltas = run_wind_test(geomag_design, db)
    assert status == "SKIP"
    assert any("not available" in m for m in margins)
    assert deltas == []


@patch("droneforge.verify.sitl.sitl_available", return_value=(False, "no binary"))
def test_battery_failsafe_skips_without_sitl(_mock, geomag_design, db):
    status, margins, deltas = run_battery_failsafe(geomag_design, db)
    assert status == "SKIP"
    assert any("not available" in m for m in margins)
    assert deltas == []


@patch("droneforge.verify.sitl.sitl_available", return_value=(False, "no binary"))
def test_gps_failsafe_skips_without_sitl(_mock, geomag_design, db):
    status, margins, deltas = run_gps_failsafe(geomag_design, db)
    assert status == "SKIP"
    assert any("not available" in m for m in margins)
    assert deltas == []


# --- 5. Scenario filtering ---


@patch("droneforge.verify.sitl.sitl_available", return_value=(False, "no binary"))
def test_run_sitl_scenarios_filters(_mock, geomag_design, db):
    """Passing specific scenario names runs only those scenarios."""
    results = run_sitl_scenarios(geomag_design, db, scenarios=["wind", "gps_failsafe"])
    assert set(results.keys()) == {"wind", "gps_failsafe"}
    # nominal and battery_failsafe should NOT be present
    assert "nominal" not in results
    assert "battery_failsafe" not in results


# --- 6. All skip gracefully ---


@patch("droneforge.verify.sitl.sitl_available", return_value=(False, "no binary"))
def test_run_sitl_scenarios_all_skip_gracefully(_mock, geomag_design, db):
    """When SITL is unavailable, every scenario returns SKIP."""
    results = run_sitl_scenarios(geomag_design, db)
    assert len(results) == len(SITL_SCENARIOS)
    for name, (status, _margins, _deltas) in results.items():
        assert status == "SKIP", f"scenario {name} should SKIP but got {status}"


# --- 7. G8 gate integration ---


def test_g8_includes_scenario_checks(geomag_design, db):
    """G8 creates GateChecks for each scenario with correct severities."""
    from droneforge.verify.gates import g8_sitl

    fake_results = {
        "nominal": ("PASS", ["nominal booted"], []),
        "wind": ("FAIL", ["wind booted"], ["position drift exceeded"]),
        "battery_failsafe": ("PASS", ["battery triggered RTL"], []),
        "gps_failsafe": ("SKIP", ["SITL not available"], []),
    }

    with patch("droneforge.verify.sitl.run_sitl_scenarios", return_value=fake_results):
        result = g8_sitl(geomag_design, db)

    # overall should PASS because nominal passed (wind fail is only a warning)
    assert result.status == "PASS"
    assert result.id == "G8"

    # check that there is one GateCheck per scenario
    check_names = [c.name for c in result.checks]
    assert "SITL scenario: nominal" in check_names
    assert "SITL scenario: wind" in check_names
    assert "SITL scenario: battery_failsafe" in check_names
    assert "SITL scenario: gps_failsafe" in check_names

    # severity: nominal is blocker, others are warnings
    for c in result.checks:
        if "nominal" in c.name:
            assert c.severity == "blocker"
        else:
            assert c.severity == "warning"

    # wind failed but is a warning, so it should be marked not-passed
    wind_check = [c for c in result.checks if "wind" in c.name][0]
    assert wind_check.passed is False
    assert wind_check.measured == "FAIL"
