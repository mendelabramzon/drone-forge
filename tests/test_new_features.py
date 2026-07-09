"""Tests for MAVLink log checks (§7), SITL report artifacts (§7),
AI extraction eval framework (§10), and keepout volume enforcement (§4).
"""

import json
import math
from types import SimpleNamespace

from droneforge.ai.eval import (
    BUILTIN_EVAL_SET,
    EvalCase,
    EvalResult,
    FieldResult,
    _compare_field,
    _parse_magnitude,
    eval_summary,
    evaluate_case,
    load_eval_set,
    run_eval,
)
from droneforge.artifacts.sitl_report import build_sitl_report
from droneforge.geometry.api import KeepoutVolume
from droneforge.verify.log_checks import (
    LogCheck,
    LogCheckReport,
    _check_failsafe_events,
    _check_gps,
    _check_motor_balance,
    _check_vibration,
)

# ==========================================================================
# §7 — MAVLink log checks
# ==========================================================================


# --- LogCheck / LogCheckReport dataclass behavior ---

def test_log_check_report_all_passed():
    r = LogCheckReport(source="test.bin", checks=[
        LogCheck("a", True), LogCheck("b", True),
    ], n_checks=2)
    assert r.all_passed
    assert r.failed == []


def test_log_check_report_some_failed():
    r = LogCheckReport(source="test.bin", checks=[
        LogCheck("a", True), LogCheck("b", False, detail="bad"),
    ], n_checks=2)
    assert not r.all_passed
    assert len(r.failed) == 1
    assert r.failed[0].name == "b"


def test_log_check_report_to_dict():
    r = LogCheckReport(source="test.bin", checks=[
        LogCheck("a", True, measured=1.0, threshold=5.0),
    ], n_checks=1)
    d = r.to_dict()
    assert d["all_passed"] is True
    assert d["source"] == "test.bin"
    assert d["n_checks"] == 1
    assert len(d["checks"]) == 1


# --- Vibration checks ---

def test_vibration_no_messages():
    checks = _check_vibration([])
    assert len(checks) == 1
    assert checks[0].passed


def test_vibration_within_limits():
    msgs = [SimpleNamespace(VibeX=5.0, VibeY=8.0, VibeZ=10.0, Clip0=0, Clip1=0, Clip2=0)]
    checks = _check_vibration(msgs)
    level = next(c for c in checks if c.name == "vibration_level")
    clip = next(c for c in checks if c.name == "accel_clipping")
    assert level.passed
    assert level.measured == 10.0
    assert clip.passed


def test_vibration_exceeds_threshold():
    msgs = [SimpleNamespace(VibeX=35.0, VibeY=40.0, VibeZ=20.0, Clip0=0, Clip1=0, Clip2=0)]
    checks = _check_vibration(msgs)
    level = next(c for c in checks if c.name == "vibration_level")
    assert not level.passed
    assert level.measured == 40.0


def test_vibration_clipping_detected():
    msgs = [SimpleNamespace(VibeX=5.0, VibeY=5.0, VibeZ=5.0, Clip0=3, Clip1=0, Clip2=0)]
    checks = _check_vibration(msgs)
    clip = next(c for c in checks if c.name == "accel_clipping")
    assert not clip.passed
    assert clip.severity == "blocker"


# --- GPS checks ---

def test_gps_no_messages():
    checks = _check_gps([])
    assert len(checks) == 1
    assert checks[0].passed


def test_gps_good_quality():
    msgs = [SimpleNamespace(HDop=1.2, NSats=14, Status=4)]
    checks = _check_gps(msgs)
    hdop = next(c for c in checks if c.name == "gps_hdop")
    sats = next(c for c in checks if c.name == "gps_satellites")
    fix = next(c for c in checks if c.name == "gps_fix_type")
    assert hdop.passed
    assert sats.passed
    assert fix.passed


def test_gps_bad_hdop():
    msgs = [SimpleNamespace(HDop=3.5, NSats=12, Status=3)]
    checks = _check_gps(msgs)
    hdop = next(c for c in checks if c.name == "gps_hdop")
    assert not hdop.passed
    assert hdop.measured == 3.5


def test_gps_low_satellites():
    msgs = [SimpleNamespace(HDop=1.0, NSats=5, Status=3)]
    checks = _check_gps(msgs)
    sats = next(c for c in checks if c.name == "gps_satellites")
    assert not sats.passed
    assert sats.measured == 5


def test_gps_bad_fix():
    msgs = [SimpleNamespace(HDop=1.0, NSats=12, Status=2)]
    checks = _check_gps(msgs)
    fix = next(c for c in checks if c.name == "gps_fix_type")
    assert not fix.passed


# --- Motor balance checks ---

def test_motor_balance_no_messages():
    checks = _check_motor_balance([])
    assert len(checks) == 1
    assert checks[0].passed


def test_motor_balance_good():
    # PWM values in hover range (1300-1700), well balanced
    msgs = [SimpleNamespace(C1=1500, C2=1505, C3=1498, C4=1502, C5=None, C6=None, C7=None, C8=None)]
    checks = _check_motor_balance(msgs)
    assert len(checks) == 1
    assert checks[0].passed


def test_motor_balance_imbalanced():
    # Large spread in PWM
    msgs = [SimpleNamespace(C1=1350, C2=1650, C3=1400, C4=1600, C5=None, C6=None, C7=None, C8=None)]
    checks = _check_motor_balance(msgs)
    assert len(checks) == 1
    assert not checks[0].passed


# --- Failsafe event checks ---

def test_failsafe_no_events():
    checks = _check_failsafe_events([])
    assert len(checks) == 1
    assert checks[0].passed


def test_failsafe_battery_event():
    msgs = [SimpleNamespace(Id=9)]  # battery_failsafe
    checks = _check_failsafe_events(msgs)
    assert len(checks) == 1
    assert not checks[0].passed
    assert "battery_failsafe" in checks[0].detail
    assert checks[0].severity == "blocker"


def test_failsafe_unknown_event_ignored():
    msgs = [SimpleNamespace(Id=99)]  # not a known failsafe
    checks = _check_failsafe_events(msgs)
    assert checks[0].passed


def test_failsafe_multiple_events():
    msgs = [SimpleNamespace(Id=9), SimpleNamespace(Id=45)]
    checks = _check_failsafe_events(msgs)
    assert not checks[0].passed
    assert checks[0].measured == 2


# ==========================================================================
# §7 — SITL report artifact
# ==========================================================================


def test_sitl_report_no_g8(geomag_design, tmp_path):
    from droneforge.verify.gates import GateReport, GateResult
    report = GateReport(
        design_hash="abc", generator="test", results=[
            GateResult(id="G1", name="Mass", status="PASS"),
        ],
    )
    paths = build_sitl_report(geomag_design, report, tmp_path)
    assert paths == []


def test_sitl_report_with_g8(geomag_design, tmp_path):
    from droneforge.verify.gates import GateCheck, GateReport, GateResult
    g8 = GateResult(
        id="G8", name="SITL", status="PASS",
        checks=[
            GateCheck(name="nominal", passed=True, detail="hover + RTL complete"),
            GateCheck(name="wind", passed=True, severity="warning",
                      detail="held position in 10 m/s crosswind"),
        ],
        margins=["booted with generated params", "takeoff to 10 m ok"],
    )
    report = GateReport(
        design_hash=geomag_design.design_hash(), generator="test",
        results=[g8],
    )
    paths = build_sitl_report(geomag_design, report, tmp_path)
    assert len(paths) == 1
    assert paths[0].exists()
    html = paths[0].read_text()
    assert "SITL report" in html
    assert "nominal" in html
    assert "wind" in html
    assert "PASS" in html


def test_sitl_report_with_failures(geomag_design, tmp_path):
    from droneforge.verify.gates import GateCheck, GateReport, GateResult
    g8 = GateResult(
        id="G8", name="SITL", status="FAIL",
        checks=[
            GateCheck(name="nominal", passed=True),
            GateCheck(name="battery_failsafe", passed=False, severity="warning",
                      detail="did not enter RTL"),
        ],
        margins=["booted"],
        deltas=["autopilot did not RTL on low battery"],
    )
    report = GateReport(
        design_hash="abc123", generator="test", results=[g8],
    )
    paths = build_sitl_report(geomag_design, report, tmp_path)
    assert len(paths) == 1
    html = paths[0].read_text()
    assert "FAIL" in html
    assert "battery_failsafe" in html
    assert "did not RTL" in html


# ==========================================================================
# §10 — AI extraction eval framework
# ==========================================================================


# --- _parse_magnitude ---

def test_parse_magnitude_number():
    assert _parse_magnitude(42.0) == 42.0
    assert _parse_magnitude(7) == 7.0


def test_parse_magnitude_string_with_units():
    assert _parse_magnitude("132 g") == 132.0
    assert _parse_magnitude("400 rpm/V") == 400.0


def test_parse_magnitude_dict():
    assert _parse_magnitude({"magnitude": 0.045, "unit": "ohm"}) == 0.045


def test_parse_magnitude_non_numeric():
    assert _parse_magnitude("LiPo") is None
    assert _parse_magnitude(None) is None


# --- _compare_field ---

def test_compare_exact_numeric():
    r = _compare_field("kv", "400 rpm/V", "400 rpm/V", 5.0)
    assert r.status == "exact"


def test_compare_within_tolerance():
    r = _compare_field("mass", "132 g", "135 g", 5.0)
    assert r.status == "within_tolerance"
    assert r.delta_pct is not None
    assert r.delta_pct < 5.0


def test_compare_wrong_numeric():
    r = _compare_field("mass", "132 g", "200 g", 5.0)
    assert r.status == "wrong"


def test_compare_missing():
    r = _compare_field("kv", "400 rpm/V", None, 5.0)
    assert r.status == "missing"


def test_compare_exact_string():
    r = _compare_field("chemistry", "LiPo", "lipo", 5.0)
    assert r.status == "exact"


def test_compare_wrong_string():
    r = _compare_field("chemistry", "LiPo", "LiFePO4", 5.0)
    assert r.status == "wrong"


# --- EvalResult properties ---

def test_eval_result_properties():
    r = EvalResult(component_id="m1", kind="motor", fields=[
        FieldResult("a", 1, 1, "exact"),
        FieldResult("b", 2, 2.05, "within_tolerance", 2.5),
        FieldResult("c", 3, None, "missing"),
        FieldResult("d", 4, 10, "wrong", 150.0),
        FieldResult("extra_field", None, 99, "extra"),
    ])
    assert r.total == 4  # excludes "extra"
    assert r.exact == 1
    assert r.within_tolerance == 2  # exact + within_tolerance
    assert r.missing == 1
    assert r.wrong == 1
    assert r.extra == 1
    assert r.accuracy == 0.5  # 2/4


# --- evaluate_case ---

def test_evaluate_case_all_exact():
    case = EvalCase("m1", "motor", {"kv": "400 rpm/V", "mass": "132 g"})
    extracted = {"kv": "400 rpm/V", "mass": "132 g"}
    result = evaluate_case(case, extracted)
    assert result.exact == 2
    assert result.accuracy == 1.0


def test_evaluate_case_all_missing():
    case = EvalCase("m1", "motor", {"kv": "400 rpm/V", "mass": "132 g"})
    result = evaluate_case(case, {})
    assert result.missing == 2
    assert result.accuracy == 0.0


def test_evaluate_case_extra_fields():
    case = EvalCase("m1", "motor", {"kv": "400 rpm/V"})
    extracted = {"kv": "400 rpm/V", "max_power": "960 W"}
    result = evaluate_case(case, extracted)
    assert result.exact == 1
    assert result.extra == 1


# --- run_eval / eval_summary ---

def test_run_eval_multiple_cases():
    cases = [
        EvalCase("m1", "motor", {"kv": "400 rpm/V"}),
        EvalCase("b1", "battery", {"s": 6}),
    ]
    extracted = {"m1": {"kv": "400 rpm/V"}, "b1": {"s": 6}}
    results = run_eval(cases, extracted)
    assert len(results) == 2
    assert all(r.accuracy == 1.0 for r in results)


def test_eval_summary_structure():
    cases = [EvalCase("m1", "motor", {"kv": "400 rpm/V", "mass": "132 g"})]
    extracted = {"m1": {"kv": "400 rpm/V"}}
    results = run_eval(cases, extracted)
    s = eval_summary(results)
    assert s["n_cases"] == 1
    assert s["total_fields"] == 2
    assert s["exact_matches"] == 1
    assert s["missing"] == 1
    assert "per_case" in s
    assert len(s["per_case"]) == 1


# --- Builtin eval set ---

def test_builtin_eval_set_exists():
    assert len(BUILTIN_EVAL_SET) >= 3
    kinds = {c.kind for c in BUILTIN_EVAL_SET}
    assert "motor" in kinds
    assert "battery" in kinds
    assert "prop" in kinds


def test_builtin_eval_set_ground_truth_populated():
    for case in BUILTIN_EVAL_SET:
        assert case.component_id
        assert case.kind
        assert len(case.ground_truth) >= 3


# --- load_eval_set ---

def test_load_eval_set_from_file(tmp_path):
    data = [
        {
            "component_id": "test.motor.1",
            "kind": "motor",
            "ground_truth": {"kv": "400 rpm/V", "mass": "132 g"},
            "source": "test",
        }
    ]
    p = tmp_path / "eval.json"
    p.write_text(json.dumps(data))
    cases = load_eval_set(p)
    assert len(cases) == 1
    assert cases[0].component_id == "test.motor.1"
    assert cases[0].ground_truth["kv"] == "400 rpm/V"


# ==========================================================================
# §4 — Keepout volume enforcement
# ==========================================================================


def test_keepout_volume_contains_inside():
    kz = KeepoutVolume("prop_disc_1", x_mm=100, y_mm=0, z_mm=0, radius_mm=50)
    assert kz.contains(100, 0)  # center
    assert kz.contains(130, 0)  # within radius
    assert kz.contains(100, 40)  # within radius


def test_keepout_volume_contains_outside():
    kz = KeepoutVolume("prop_disc_1", x_mm=100, y_mm=0, z_mm=0, radius_mm=50)
    assert not kz.contains(200, 0)  # far away
    assert not kz.contains(0, 0)    # at origin, 100mm away


def test_keepout_volume_boundary():
    kz = KeepoutVolume("prop_disc_1", x_mm=0, y_mm=0, z_mm=0, radius_mm=100)
    assert kz.contains(100, 0)     # exactly on boundary
    assert not kz.contains(101, 0)  # just outside


def test_keepout_volume_fields():
    kz = KeepoutVolume("gps_zone", x_mm=0, y_mm=50, z_mm=-20,
                       radius_mm=80, height_mm=40, reason="GPS ground plane")
    assert kz.label == "gps_zone"
    assert kz.reason == "GPS ground plane"
    assert kz.height_mm == 40


# --- Template keepouts method ---

def test_template_generates_keepouts(geomag_design, db):
    from droneforge.templates import get_template
    from droneforge.verify.recompute import rebuild_context

    template = get_template(geomag_design.template)
    ctx = rebuild_context(geomag_design, db)
    fit = template.size(ctx, geomag_design.requirements, db)
    zones = template.keepouts(fit, ctx)
    assert len(zones) == geomag_design.sizing.n_rotors
    for kz in zones:
        assert kz.label.startswith("prop_disc_")
        assert kz.radius_mm > 0
        assert kz.reason == "propeller rotation zone"


def test_keepout_zones_at_motor_positions(geomag_design, db):
    from droneforge.templates import get_template
    from droneforge.verify.recompute import rebuild_context

    template = get_template(geomag_design.template)
    ctx = rebuild_context(geomag_design, db)
    fit = template.size(ctx, geomag_design.requirements, db)
    zones = template.keepouts(fit, ctx)
    r_circle = fit.params["motor_circle_radius_mm"]
    prop_r = ctx.prop.diameter.q.to("mm").magnitude / 2.0
    for i, kz in enumerate(zones):
        dist = math.hypot(kz.x_mm, kz.y_mm)
        assert abs(dist - r_circle) < 0.1, f"zone {i} not at motor circle"
        assert abs(kz.radius_mm - prop_r) < 0.1, f"zone {i} radius wrong"


# --- G7 keepout gate integration ---

def test_g7_includes_keepout_check(geomag_design, db):
    from droneforge.verify.gates import g7_dfm
    result = g7_dfm(geomag_design, db)
    keepout_margins = [m for m in result.margins if "keepout" in m.lower()]
    assert len(keepout_margins) > 0


def test_g7_keepout_zones_clear(geomag_design, db):
    """In the geomag design, no non-propulsion items should violate keepout zones."""
    from droneforge.verify.gates import g7_dfm
    result = g7_dfm(geomag_design, db)
    keepout_violations = [c for c in result.checks
                          if c.name.startswith("keepout:") and not c.passed]
    assert len(keepout_violations) == 0


# ==========================================================================
# §7 — CLI integration smoke tests
# ==========================================================================


def test_cli_log_check_help():
    from typer.testing import CliRunner

    from droneforge.cli.main import app
    runner = CliRunner()
    result = runner.invoke(app, ["log-check", "--help"])
    assert result.exit_code == 0
    assert "flight log" in result.output.lower() or "log" in result.output.lower()


def test_cli_sitl_report_help():
    from typer.testing import CliRunner

    from droneforge.cli.main import app
    runner = CliRunner()
    result = runner.invoke(app, ["sitl-report", "--help"])
    assert result.exit_code == 0


def test_cli_ai_eval_help():
    from typer.testing import CliRunner

    from droneforge.cli.main import app
    runner = CliRunner()
    result = runner.invoke(app, ["ai", "eval", "--help"])
    assert result.exit_code == 0
    assert "eval" in result.output.lower()


def test_cli_ai_eval_builtin_json():
    from typer.testing import CliRunner

    from droneforge.cli.main import app
    runner = CliRunner()
    result = runner.invoke(app, ["ai", "eval", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["n_cases"] == 3
    assert data["total_fields"] > 0
