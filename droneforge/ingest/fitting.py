"""Motor parameter identification from a thrust-stand sweep (L8, §4.9).

Fits the same steady-state PMSM model the chain solver uses (Powertrain ch. 3):

    I_m = Q / K_t + i0       Q = (C_P / 2π) ρ n_rev² D⁵     K_t = 60 / (2π Kv)
    V_m = n_rpm / Kv + I_m R

A bench rig logs *bus-side* volts/amps (ESC input), so motor current is
reconstructed per row from P_m = η_esc · V_bus · I_bus via the voltage
equation (R I² + E I − P_m = 0), then kv/i0 come from ordinary least squares
of I_m against prop torque, and R from the full-throttle row where
V_m ≈ V_bus. Three fixed-point sweeps converge (R and E corrections are
small). The fitted values are *effective string parameters* — they absorb
prop-map error so the chain model reproduces this exact motor+prop+ESC
string, which is what the test-card prediction contract needs. numpy only;
guardrails (`check_fit`) refuse upgrades rather than poison the DB.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# guardrails: an in-family part should not fit further than this from its
# datasheet; beyond it the stand, the CSV, or the component id is suspect
R2_MIN = 0.98
REL_BAND = 0.30
I0_ABS_BAND_A = 0.5  # i0 datasheet values are class priors; allow ±0.5 A floor

_ITERATIONS = 5


@dataclass
class MotorFit:
    kv_rpm_v: float
    i0_a: float
    r_phase_ohm: float | None  # None: no usable full-throttle row
    r2: float  # of the I_m-vs-Q regression
    n_points: int

    def summary(self) -> dict:
        return {
            "kv_rpm_v": round(self.kv_rpm_v, 2),
            "i0_a": round(self.i0_a, 3),
            "r_phase_ohm": round(self.r_phase_ohm, 4) if self.r_phase_ohm else None,
            "r2": round(self.r2, 5),
            "n_points": self.n_points,
        }


def _motor_current(e: float, r: float, p_m: float) -> float:
    """Positive root of R·I² + E·I − P_m = 0 (I = P/E when R ≈ 0)."""
    if r < 1e-6:
        return p_m / e if e > 0 else 0.0
    return (-e + math.sqrt(e * e + 4.0 * r * p_m)) / (2.0 * r)


def fit_motor(
    rows: list[dict],
    c_p: float,
    diameter_m: float,
    rho: float,
    esc_efficiency: float = 0.97,
    r_seed: float = 0.1,
) -> MotorFit | None:
    """Fit kv/i0 (+ r_phase when a full-throttle row exists) from sweep rows.

    Rows are normalized CSV dicts; usable ones carry rpm + current_a +
    voltage_v (bus side). Returns None when the sweep cannot support a fit
    (<3 usable points or a non-physical I-vs-Q slope).
    """
    pts = [
        r for r in rows
        if "rpm" in r and "current_a" in r and "voltage_v" in r and r["rpm"] > 0
    ]
    if len(pts) < 3:
        return None

    c_q = c_p / (2.0 * math.pi)
    q = np.array([c_q * rho * (r["rpm"] / 60.0) ** 2 * diameter_m**5 for r in pts])
    rpm = np.array([r["rpm"] for r in pts])
    p_m = np.array([esc_efficiency * r["voltage_v"] * r["current_a"] for r in pts])
    full = [
        r for r in pts if r.get("throttle", 0.0) >= 0.98 and r["current_a"] > 0
    ]
    top = max(full, key=lambda r: r["rpm"]) if full else None

    # initial guesses: kv from the fastest row ignoring the IR drop
    fastest = max(pts, key=lambda r: r["rpm"])
    kv = fastest["rpm"] / max(fastest["voltage_v"], 1e-6)
    r_phase = max(r_seed, 1e-4)
    i_m = np.zeros_like(q)
    slope = intercept = 0.0
    for _ in range(_ITERATIONS):
        e = rpm / kv
        i_m = np.array([
            _motor_current(e_j, r_phase, p_j) for e_j, p_j in zip(e, p_m, strict=True)
        ])
        slope, intercept = np.polyfit(q, i_m, 1)
        if slope <= 1e-9:
            return None  # current not increasing with torque: not a motor sweep
        kv = 60.0 * slope / (2.0 * math.pi)
        if top is not None:
            i_top = _motor_current(top["rpm"] / kv, r_phase,
                                   esc_efficiency * top["voltage_v"] * top["current_a"])
            r_new = (top["voltage_v"] - top["rpm"] / kv) / max(i_top, 1e-6)
            if r_new > 0:
                r_phase = r_new

    resid = i_m - (slope * q + intercept)
    ss_tot = float(np.sum((i_m - i_m.mean()) ** 2))
    r2 = 1.0 - float(np.sum(resid**2)) / ss_tot if ss_tot > 0 else 0.0

    return MotorFit(
        kv_rpm_v=float(kv),
        i0_a=float(intercept),
        r_phase_ohm=float(r_phase) if top is not None else None,
        r2=r2,
        n_points=len(pts),
    )


def check_fit(fit: MotorFit, motor) -> list[str]:
    """Sanity guardrails vs the datasheet. Empty list = upgrade is safe."""
    reasons: list[str] = []
    if fit.r2 < R2_MIN:
        reasons.append(f"I-vs-Q fit R²={fit.r2:.3f} < {R2_MIN} — noisy or wrong sweep")

    def band(name: str, fitted: float, sheet: float, abs_floor: float = 0.0):
        allow = max(abs(sheet) * REL_BAND, abs_floor)
        if abs(fitted - sheet) > allow:
            reasons.append(
                f"fitted {name} {fitted:.3g} vs datasheet {sheet:.3g} "
                f"(> ±{REL_BAND:.0%}) — check stand/CSV/component id"
            )

    band("kv", fit.kv_rpm_v, motor.kv.magnitude)
    if fit.i0_a < 0:
        reasons.append(f"fitted i0 {fit.i0_a:.2f} A is negative")
    else:
        band("i0", fit.i0_a, motor.i0.magnitude, abs_floor=I0_ABS_BAND_A)
    if fit.r_phase_ohm is not None:
        band("r_phase", fit.r_phase_ohm, motor.r_phase.magnitude)
    return reasons
