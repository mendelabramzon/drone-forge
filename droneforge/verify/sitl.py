"""Gate G8: fly the generated vehicle in ArduPilot SITL before anything prints.

Requires (a) an `arducopter` SITL binary on PATH (build via ardupilot's
./waf copter or sim_vehicle.py toolchain) and (b) the `sitl` extra
(pymavlink). Absent either, the gate reports SKIP with instructions — it
never silently passes.

The virtual flight: boot SITL with the generated parameter file — home at
the mission's altitude_max so the density case the vehicle was sized for is
the one it flies — arm in GUIDED, take off to 10 m, hold 20 s, RTL, confirm
disarm.

Extended scenarios (M3): wind injection, battery failsafe, GPS failsafe.
Each scenario boots its own SITL instance, injects the relevant condition,
and checks the autopilot response.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from droneforge.core.design import Design

SITL_BINARY = "arducopter"
FLIGHT_ALT_M = 10.0
HOVER_HOLD_S = 20.0
TIMEOUT_S = 180.0
BASE_PORT = 5760  # +10 per SITL instance (-I), the ArduPilot convention

# Wind scenario thresholds
WIND_ALT_TOLERANCE_M = 2.0
WIND_POS_TOLERANCE_M = 5.0
WIND_HOLD_S = 30.0
WIND_DIRECTION_DEG = 90.0  # crosswind — worst case for hover stability

# ArduCopter mode numbers (custom_mode in HEARTBEAT)
_MODE_RTL = 6
_MODE_LAND = 9


def _free_instance() -> tuple[int, int]:
    """First SITL instance whose TCP port is free (parallel runs, stale sims)."""
    for inst in range(10):
        port = BASE_PORT + 10 * inst
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return inst, port
    raise RuntimeError("no free SITL port in 5760..5850")


def sitl_available() -> tuple[bool, str]:
    if shutil.which(SITL_BINARY) is None:
        return False, (
            f"'{SITL_BINARY}' not on PATH — build ArduPilot SITL "
            "(./waf configure --board sitl && ./waf copter) or install via "
            "sim_vehicle.py toolchain"
        )
    try:
        import pymavlink  # noqa: F401
    except ImportError:
        return False, "pymavlink missing — install with: uv sync --extra sitl"
    return True, ""


def _set_param(conn, param_id: str, value: float) -> None:
    """Set a parameter on the SITL instance via MAVLink PARAM_SET."""
    from pymavlink import mavutil

    conn.mav.param_set_send(
        conn.target_system, conn.target_component,
        param_id.encode("utf-8").ljust(16, b"\x00"),
        value, mavutil.mavlink.MAV_PARAM_TYPE_REAL32,
    )


def _boot_and_takeoff(
    design: Design, db, *, alt_m: float = FLIGHT_ALT_M,
    extra_params: dict[str, float] | None = None,
) -> tuple[subprocess.Popen, object, list[str], str]:
    """Boot SITL, connect, arm, take off to *alt_m*.

    Returns ``(proc, conn, margins, td)`` where *td* is the path to the
    temporary directory (the caller's ``finally`` block must terminate *proc*
    and clean up).  On any failure the function raises; the caller converts
    exceptions to FAIL status.

    *extra_params* are injected via PARAM_SET after the heartbeat arrives —
    they take effect before arming.
    """
    from pymavlink import mavutil

    from droneforge.artifacts.params import ardupilot_params

    params = ardupilot_params(design, db)
    margins: list[str] = []
    td = tempfile.mkdtemp()
    pfile = Path(td) / "gate.parm"
    pfile.write_text(
        "".join(f"{k}\t{v}\n" for k, v in sorted(params.items()))
    )
    frame = "hexa" if design.sizing.n_rotors == 6 else (
        "octa" if design.sizing.n_rotors == 8 else "quad"
    )
    home_alt = design.mission.environment.altitude_max.q.to("m").magnitude
    instance, port = _free_instance()
    proc = subprocess.Popen(
        [
            SITL_BINARY, "--model", frame, "--defaults", str(pfile),
            "--home", f"47.0,8.0,{home_alt:.0f},0", "--speedup", "4",
            "-I", str(instance),
        ],
        cwd=td, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    conn = mavutil.mavlink_connection(f"tcp:127.0.0.1:{port}", timeout=30)
    conn.wait_heartbeat(timeout=60)
    margins.append(
        f"SITL booted with generated parameters "
        f"(home at {home_alt:.0f} m — the design density case)"
    )

    # inject any extra params before arming
    if extra_params:
        for k, v in extra_params.items():
            _set_param(conn, k, v)
        margins.append(f"injected params: {extra_params}")

    def set_mode(mode: str):
        conn.set_mode_apm(conn.mode_mapping()[mode])

    deadline = time.time() + TIMEOUT_S
    set_mode("GUIDED")
    conn.arducopter_arm()
    conn.motors_armed_wait()
    margins.append("armed in GUIDED")
    conn.mav.command_long_send(
        conn.target_system, conn.target_component,
        mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, 0,
        alt_m,
    )
    reached = False
    while time.time() < deadline:
        msg = conn.recv_match(
            type="GLOBAL_POSITION_INT", blocking=True, timeout=10,
        )
        if msg and msg.relative_alt / 1000.0 >= alt_m * 0.9:
            reached = True
            break
    if not reached:
        raise RuntimeError("takeoff did not reach altitude in time")
    margins.append(f"takeoff to {alt_m:.0f} m ok")
    return proc, conn, margins, td


def _cleanup_proc(proc: subprocess.Popen) -> None:
    """Terminate (or kill) a SITL process."""
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


# ---------------------------------------------------------------------------
# Scenario: nominal virtual flight
# ---------------------------------------------------------------------------


def run_virtual_flight(design: Design, db) -> tuple[str, list[str], list[str]]:
    """Returns (status, margins, deltas) for the G8 GateResult."""
    ok, why = sitl_available()
    if not ok:
        return "SKIP", [f"SITL not available: {why}"], []

    from pymavlink import mavutil

    proc = None
    td = None
    try:
        proc, conn, margins, td = _boot_and_takeoff(design, db)
        margins.append(f"holding {HOVER_HOLD_S:.0f} s")
        time.sleep(HOVER_HOLD_S / 4)  # speedup 4

        def set_mode(mode: str):
            conn.set_mode_apm(conn.mode_mapping()[mode])

        set_mode("RTL")
        deadline = time.time() + TIMEOUT_S
        disarmed = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb and not (hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED):
                disarmed = True
                break
        if not disarmed:
            return "FAIL", margins, ["RTL did not land+disarm in time"]
        margins.append("RTL landed and disarmed — scripted mission complete")
        return "PASS", margins, []
    except Exception as e:
        margins_so_far = [] if proc is None else []
        return "FAIL", margins_so_far, [f"SITL harness error: {e}"]
    finally:
        if proc is not None:
            _cleanup_proc(proc)
        if td is not None:
            import shutil as _shutil
            _shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scenario: wind injection
# ---------------------------------------------------------------------------


def run_wind_test(design: Design, db) -> tuple[str, list[str], list[str]]:
    """Inject crosswind at the mission's wind requirement and hold hover.

    PASS if altitude stays within +/-2 m, position within +/-5 m, and RTL
    completes afterward.
    """
    ok, why = sitl_available()
    if not ok:
        return "SKIP", [f"SITL not available: {why}"], []

    from pymavlink import mavutil

    wind_mps = design.mission.environment.wind.q.to("m/s").magnitude

    proc = None
    td = None
    try:
        proc, conn, margins, td = _boot_and_takeoff(
            design, db,
            extra_params={
                "SIM_WIND_SPD": wind_mps,
                "SIM_WIND_DIR": WIND_DIRECTION_DEG,
            },
        )
        margins.append(
            f"wind injected: {wind_mps:.1f} m/s at {WIND_DIRECTION_DEG:.0f} deg; "
            f"holding {WIND_HOLD_S:.0f} s"
        )

        # record position at start of hold
        msg0 = conn.recv_match(
            type="GLOBAL_POSITION_INT", blocking=True, timeout=10,
        )
        if msg0 is None:
            return "FAIL", margins, ["no position data at hold start"]
        ref_alt = msg0.relative_alt / 1000.0
        ref_lat = msg0.lat / 1e7
        ref_lon = msg0.lon / 1e7

        hold_end = time.time() + WIND_HOLD_S / 4  # speedup 4
        alt_ok = True
        pos_ok = True
        while time.time() < hold_end:
            msg = conn.recv_match(
                type="GLOBAL_POSITION_INT", blocking=True, timeout=10,
            )
            if msg is None:
                continue
            alt = msg.relative_alt / 1000.0
            if abs(alt - ref_alt) > WIND_ALT_TOLERANCE_M:
                alt_ok = False
            lat = msg.lat / 1e7
            lon = msg.lon / 1e7
            # approximate distance in metres (small angle)
            import math
            dlat = (lat - ref_lat) * 111_320.0
            dlon = (lon - ref_lon) * 111_320.0 * math.cos(math.radians(ref_lat))
            dist = math.hypot(dlat, dlon)
            if dist > WIND_POS_TOLERANCE_M:
                pos_ok = False

        deltas: list[str] = []
        if not alt_ok:
            deltas.append(
                f"altitude deviated more than +/-{WIND_ALT_TOLERANCE_M:.0f} m "
                f"in {wind_mps:.0f} m/s wind"
            )
        if not pos_ok:
            deltas.append(
                f"position drifted more than {WIND_POS_TOLERANCE_M:.0f} m "
                f"in {wind_mps:.0f} m/s wind"
            )

        # RTL after wind hold
        def set_mode(mode: str):
            conn.set_mode_apm(conn.mode_mapping()[mode])

        set_mode("RTL")
        deadline = time.time() + TIMEOUT_S
        disarmed = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb and not (hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED):
                disarmed = True
                break
        if not disarmed:
            deltas.append("RTL did not complete after wind hold")

        if deltas:
            return "FAIL", margins, deltas
        margins.append(
            f"held position within {WIND_POS_TOLERANCE_M:.0f} m, "
            f"altitude within +/-{WIND_ALT_TOLERANCE_M:.0f} m in "
            f"{wind_mps:.0f} m/s crosswind; RTL completed"
        )
        return "PASS", margins, []
    except Exception as e:
        return "FAIL", [], [f"SITL harness error: {e}"]
    finally:
        if proc is not None:
            _cleanup_proc(proc)
        if td is not None:
            import shutil as _shutil
            _shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scenario: battery failsafe
# ---------------------------------------------------------------------------

BATT_FAILSAFE_HOLD_S = 10.0
BATT_FAILSAFE_LOW_VOLTAGE = 3.3  # per-cell voltage that triggers low-battery


def run_battery_failsafe(design: Design, db) -> tuple[str, list[str], list[str]]:
    """Inject low-battery condition mid-flight, verify autopilot triggers RTL.

    After takeoff and a short hover, sets SIM_BATT_VOLTAGE low to simulate
    battery drain.  PASS if the autopilot transitions to RTL mode and lands.
    """
    ok, why = sitl_available()
    if not ok:
        return "SKIP", [f"SITL not available: {why}"], []

    from pymavlink import mavutil

    proc = None
    td = None
    try:
        proc, conn, margins, td = _boot_and_takeoff(design, db)
        margins.append(f"hovering {BATT_FAILSAFE_HOLD_S:.0f} s before battery injection")
        time.sleep(BATT_FAILSAFE_HOLD_S / 4)  # speedup 4

        # inject low battery voltage
        battery = db.get(design.selection("battery").component_id)
        series = design.selection("battery").qty
        low_pack_voltage = BATT_FAILSAFE_LOW_VOLTAGE * battery.s * series
        _set_param(conn, "SIM_BATT_VOLTAGE", low_pack_voltage)
        margins.append(
            f"injected SIM_BATT_VOLTAGE={low_pack_voltage:.1f} V "
            f"({BATT_FAILSAFE_LOW_VOLTAGE:.1f} V/cell x {battery.s * series}S)"
        )

        # wait for mode transition to RTL (mode 6)
        deadline = time.time() + TIMEOUT_S
        entered_rtl = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb is None:
                continue
            if hb.custom_mode == _MODE_RTL:
                entered_rtl = True
                break

        if not entered_rtl:
            return "FAIL", margins, [
                "autopilot did not transition to RTL after battery failsafe"
            ]
        margins.append("autopilot entered RTL on low battery")

        # wait for disarm (landing)
        disarmed = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb and not (hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED):
                disarmed = True
                break
        if not disarmed:
            return "FAIL", margins, ["battery failsafe RTL did not land+disarm"]
        margins.append("battery failsafe RTL landed and disarmed")
        return "PASS", margins, []
    except Exception as e:
        return "FAIL", [], [f"SITL harness error: {e}"]
    finally:
        if proc is not None:
            _cleanup_proc(proc)
        if td is not None:
            import shutil as _shutil
            _shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scenario: GPS failsafe
# ---------------------------------------------------------------------------

GPS_FAILSAFE_HOLD_S = 10.0
GPS_FAILSAFE_TIMEOUT_S = 30.0


def run_gps_failsafe(design: Design, db) -> tuple[str, list[str], list[str]]:
    """Disable GPS mid-flight, verify autopilot enters LAND mode.

    After takeoff and a short hover, sets SIM_GPS_DISABLE=1.  PASS if the
    autopilot enters LAND mode (or stays stable) within 30 s of GPS loss
    rather than flying away uncontrolled.
    """
    ok, why = sitl_available()
    if not ok:
        return "SKIP", [f"SITL not available: {why}"], []

    from pymavlink import mavutil

    proc = None
    td = None
    try:
        proc, conn, margins, td = _boot_and_takeoff(design, db)
        margins.append(f"hovering {GPS_FAILSAFE_HOLD_S:.0f} s before GPS disable")
        time.sleep(GPS_FAILSAFE_HOLD_S / 4)  # speedup 4

        # disable GPS
        _set_param(conn, "SIM_GPS_DISABLE", 1)
        margins.append("SIM_GPS_DISABLE=1 injected")

        # wait for mode change to LAND (mode 9) within GPS_FAILSAFE_TIMEOUT_S
        deadline = time.time() + GPS_FAILSAFE_TIMEOUT_S
        entered_land = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb is None:
                continue
            if hb.custom_mode == _MODE_LAND:
                entered_land = True
                break

        if not entered_land:
            return "FAIL", margins, [
                f"autopilot did not enter LAND mode within "
                f"{GPS_FAILSAFE_TIMEOUT_S:.0f} s of GPS loss"
            ]
        margins.append("autopilot entered LAND mode on GPS loss")

        # wait for disarm
        deadline = time.time() + TIMEOUT_S
        disarmed = False
        while time.time() < deadline:
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
            if hb and not (hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED):
                disarmed = True
                break
        if not disarmed:
            return "FAIL", margins, ["GPS failsafe LAND did not complete"]
        margins.append("GPS failsafe LAND completed and disarmed")
        return "PASS", margins, []
    except Exception as e:
        return "FAIL", [], [f"SITL harness error: {e}"]
    finally:
        if proc is not None:
            _cleanup_proc(proc)
        if td is not None:
            import shutil as _shutil
            _shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scenario registry
# ---------------------------------------------------------------------------


SITL_SCENARIOS: dict[str, callable] = {
    "nominal": run_virtual_flight,
    "wind": run_wind_test,
    "battery_failsafe": run_battery_failsafe,
    "gps_failsafe": run_gps_failsafe,
}


def run_sitl_scenarios(
    design: Design, db, scenarios: list[str] | None = None,
) -> dict[str, tuple[str, list[str], list[str]]]:
    """Run selected SITL scenarios (default: all) and return results by name.

    Each value is ``(status, margins, deltas)`` — the same triple every
    individual scenario function returns.
    """
    names = scenarios if scenarios is not None else list(SITL_SCENARIOS)
    results: dict[str, tuple[str, list[str], list[str]]] = {}
    for name in names:
        fn = SITL_SCENARIOS.get(name)
        if fn is None:
            results[name] = ("FAIL", [], [f"unknown scenario: {name}"])
            continue
        results[name] = fn(design, db)
    return results
