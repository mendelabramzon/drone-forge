"""MAVLink log health checks: vibration, GPS quality, motor balance, failsafe events.

Parses ArduPilot DataFlash `.bin` logs (via pymavlink's DFReader, part of the
`sitl` extra) and evaluates vehicle health metrics. Each check produces a
structured result with status, measured value, threshold, and detail.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

VIBE_ACCEL_MAX = 30.0
VIBE_CLIP_MAX = 0
GPS_HDOP_MAX = 2.0
GPS_SATS_MIN = 10
GPS_FIX_MIN = 3
MOTOR_SPREAD_MAX_PCT = 15.0

FAILSAFE_EVENTS = {
    9: "battery_failsafe",
    17: "gps_glitch",
    28: "rc_failsafe",
    29: "rc_failsafe_cleared",
    31: "fence_breach",
    45: "ekf_failsafe",
    82: "vibration_failsafe",
}


@dataclass
class LogCheck:
    """One health check result from a flight log."""
    name: str
    passed: bool
    measured: float | str | None = None
    threshold: float | str | None = None
    detail: str = ""
    severity: str = "warning"


@dataclass
class LogCheckReport:
    """Combined health check report from a single flight log."""
    source: str
    n_checks: int = 0
    checks: list[LogCheck] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def failed(self) -> list[LogCheck]:
        return [c for c in self.checks if not c.passed]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["all_passed"] = self.all_passed
        return d


def _check_vibration(messages: list) -> list[LogCheck]:
    if not messages:
        return [LogCheck("vibration_level", True, detail="no VIBE messages in log")]

    vibes = []
    clips_total = 0
    for m in messages:
        vx = float(getattr(m, "VibeX", 0))
        vy = float(getattr(m, "VibeY", 0))
        vz = float(getattr(m, "VibeZ", 0))
        vibes.append((vx, vy, vz))
        for attr in ("Clip0", "Clip1", "Clip2"):
            clips_total = max(clips_total, int(getattr(m, attr, 0)))

    peaks = [max(abs(v[i]) for v in vibes) for i in range(3)]
    peak = max(peaks)

    checks = [LogCheck(
        "vibration_level",
        peak <= VIBE_ACCEL_MAX,
        measured=round(peak, 1),
        threshold=VIBE_ACCEL_MAX,
        detail=f"peak vibration X={peaks[0]:.1f} Y={peaks[1]:.1f} Z={peaks[2]:.1f} m/s²",
    )]
    checks.append(LogCheck(
        "accel_clipping",
        clips_total <= VIBE_CLIP_MAX,
        measured=clips_total,
        threshold=VIBE_CLIP_MAX,
        detail=f"accelerometer clipping events: {clips_total}",
        severity="blocker" if clips_total > 0 else "warning",
    ))
    return checks


def _check_gps(messages: list) -> list[LogCheck]:
    if not messages:
        return [LogCheck("gps_quality", True, detail="no GPS messages in log")]

    hdops, sats, fixes = [], [], []
    for m in messages:
        h = getattr(m, "HDop", None)
        if h is not None:
            hdops.append(float(h))
        n = getattr(m, "NSats", None)
        if n is not None:
            sats.append(int(n))
        s = getattr(m, "Status", None)
        if s is not None:
            fixes.append(int(s))

    checks = []
    if hdops:
        worst = max(hdops)
        mean = sum(hdops) / len(hdops)
        checks.append(LogCheck(
            "gps_hdop", worst <= GPS_HDOP_MAX,
            measured=round(worst, 2), threshold=GPS_HDOP_MAX,
            detail=f"HDop worst={worst:.2f} mean={mean:.2f}",
        ))
    if sats:
        low = min(sats)
        mean = sum(sats) / len(sats)
        checks.append(LogCheck(
            "gps_satellites", low >= GPS_SATS_MIN,
            measured=low, threshold=GPS_SATS_MIN,
            detail=f"satellites min={low} mean={mean:.0f}",
        ))
    if fixes:
        low = min(fixes)
        checks.append(LogCheck(
            "gps_fix_type", low >= GPS_FIX_MIN,
            measured=low, threshold=GPS_FIX_MIN,
            detail=f"fix type min={low} (3=3D, 4=DGPS, 5=RTK float, 6=RTK fix)",
        ))
    return checks


def _check_motor_balance(messages: list) -> list[LogCheck]:
    if not messages:
        return [LogCheck("motor_balance", True, detail="no RCOU messages in log")]

    hover_spreads = []
    for m in messages:
        vals = []
        for i in range(1, 9):
            v = getattr(m, f"C{i}", None)
            if v is not None and float(v) > 1100:
                vals.append(float(v))
        if len(vals) < 3:
            continue
        mean_v = sum(vals) / len(vals)
        if not (1300 < mean_v < 1700):
            continue
        spread = (max(vals) - min(vals)) / mean_v * 100
        hover_spreads.append(spread)

    if not hover_spreads:
        return [LogCheck("motor_balance", True, detail="insufficient hover motor data")]

    peak = max(hover_spreads)
    mean = sum(hover_spreads) / len(hover_spreads)
    return [LogCheck(
        "motor_balance",
        peak <= MOTOR_SPREAD_MAX_PCT,
        measured=round(peak, 1),
        threshold=MOTOR_SPREAD_MAX_PCT,
        detail=f"PWM spread: mean={mean:.1f}% peak={peak:.1f}% ({len(hover_spreads)} samples)",
    )]


def _check_failsafe_events(messages: list) -> list[LogCheck]:
    events = []
    for m in messages:
        ev_id = getattr(m, "Id", None)
        if ev_id is not None and int(ev_id) in FAILSAFE_EVENTS:
            events.append(FAILSAFE_EVENTS[int(ev_id)])

    if not events:
        return [LogCheck(
            "failsafe_events", True, measured=0, threshold=0,
            detail="no failsafe events detected",
        )]

    return [LogCheck(
        "failsafe_events", False,
        measured=len(events), threshold=0,
        detail=f"failsafe events: {', '.join(events)}",
        severity="blocker",
    )]


def analyze_log(path: str | Path) -> LogCheckReport:
    """Run all health checks on an ArduPilot DataFlash log."""
    try:
        from pymavlink import DFReader
    except ImportError as e:
        raise RuntimeError(
            "log checks require pymavlink — `uv sync --extra sitl`"
        ) from e

    p = Path(path)
    log = DFReader.DFReader_binary(str(p))

    buckets: dict[str, list] = {"VIBE": [], "GPS": [], "RCOU": [], "EV": []}
    while True:
        m = log.recv_match(type=list(buckets.keys()))
        if m is None:
            break
        buckets[m.get_type()].append(m)

    report = LogCheckReport(source=p.name)
    report.checks.extend(_check_vibration(buckets["VIBE"]))
    report.checks.extend(_check_gps(buckets["GPS"]))
    report.checks.extend(_check_motor_balance(buckets["RCOU"]))
    report.checks.extend(_check_failsafe_events(buckets["EV"]))
    report.n_checks = len(report.checks)
    return report
