"""Gate G8: fly the generated vehicle in ArduPilot SITL before anything prints.

Requires (a) an `arducopter` SITL binary on PATH (build via ardupilot's
./waf copter or sim_vehicle.py toolchain) and (b) the `sitl` extra
(pymavlink). Absent either, the gate reports SKIP with instructions — it
never silently passes.

The virtual flight: boot SITL with the generated parameter file — home at
the mission's altitude_max so the density case the vehicle was sized for is
the one it flies — arm in GUIDED, take off to 10 m, hold 20 s, RTL, confirm
disarm. Wind and failsafe injection scripts extend this harness in M3.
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


def run_virtual_flight(design: Design, db) -> tuple[str, list[str], list[str]]:
    """Returns (status, margins, deltas) for the G8 GateResult."""
    ok, why = sitl_available()
    if not ok:
        return "SKIP", [f"SITL not available: {why}"], []

    from pymavlink import mavutil

    from droneforge.artifacts.params import ardupilot_params

    params = ardupilot_params(design, db)
    margins: list[str] = []
    with tempfile.TemporaryDirectory() as td:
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
        try:
            conn = mavutil.mavlink_connection(f"tcp:127.0.0.1:{port}", timeout=30)
            conn.wait_heartbeat(timeout=60)
            margins.append(
                f"SITL booted with generated parameters "
                f"(home at {home_alt:.0f} m — the design density case)"
            )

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
                FLIGHT_ALT_M,
            )
            reached = False
            while time.time() < deadline:
                msg = conn.recv_match(type="GLOBAL_POSITION_INT", blocking=True, timeout=10)
                if msg and msg.relative_alt / 1000.0 >= FLIGHT_ALT_M * 0.9:
                    reached = True
                    break
            if not reached:
                return "FAIL", margins, ["takeoff did not reach altitude in time"]
            margins.append(f"takeoff to {FLIGHT_ALT_M:.0f} m ok; holding {HOVER_HOLD_S:.0f} s")
            time.sleep(HOVER_HOLD_S / 4)  # speedup 4
            set_mode("RTL")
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
        except Exception as e:  # any harness failure is a gate failure, not a crash
            return "FAIL", margins, [f"SITL harness error: {e}"]
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
