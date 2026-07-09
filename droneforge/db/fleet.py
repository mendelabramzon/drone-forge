"""Fleet-level P3 aggregation: correlate measurements across vehicles (§2.5).

When the same component+parameter has been measured on multiple independent
vehicles (distinct design hashes / project names), the fleet-correlated mean
is trustworthy enough for P3.  This module collects test-log correlation data
from several project directories, computes fleet statistics, and upgrades DB
parameters when the data meet minimum-vehicle and max-CV thresholds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from droneforge.core.provenance import Provenance
from droneforge.core.testlog import TestLog
from droneforge.db.store import ComponentDB

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class FleetRecord:
    """One measured value for a component parameter from a single vehicle."""

    component_id: str
    param: str
    vehicle_id: str          # design hash or project name
    magnitude: float
    unit: str
    source: str              # test log source reference


@dataclass
class FleetStat:
    """Aggregated statistics for one (component, param) across vehicles."""

    component_id: str
    param: str
    n_vehicles: int
    n_measurements: int
    mean: float
    std: float
    unit: str
    confidence_pct: float    # 95 % CI half-width as % of mean


# ---------------------------------------------------------------------------
# Correlation-axis -> (component_id, param, unit) mapping heuristics
# ---------------------------------------------------------------------------

# Map (rig, correlation axis name pattern) to (selection role, param, unit).
# The rig field on TestLogEntry tells us what kind of test produced the data;
# the correlation record name tells us which physical axis was compared.

_AXIS_MAP: list[tuple[str, str, str, str, str]] = [
    # (rig, axis_substring, role, param, unit)
    ("thrust_stand", "thrust",    "motor", "kv",      "rpm/V"),
    ("thrust_stand", "kv",        "motor", "kv",      "rpm/V"),
    ("thrust_stand", "current",   "motor", "i0",      "A"),
    ("thrust_stand", "i0",        "motor", "i0",      "A"),
    ("thrust_stand", "power",     "motor", "r_phase", "ohm"),
    ("thrust_stand", "r_phase",   "motor", "r_phase", "ohm"),
    ("cycler",       "capacity",  "battery", "capacity", "mAh"),
    ("cycler",       "r_int",     "battery", "r_int",   "mohm"),
    ("cycler",       "ir",        "battery", "r_int",   "mohm"),
    ("cycler",       "resistance","battery", "r_int",   "mohm"),
    ("flight",       "endurance", "battery", "capacity", "mAh"),
    ("flight",       "power",     "motor", "kv",      "rpm/V"),
    ("flight",       "hover",     "motor", "kv",      "rpm/V"),
]


def _resolve_axis(
    rig: str,
    axis_name: str,
    db: ComponentDB,
    design_hash: str | None,
) -> tuple[str, str, str] | None:
    """Try to map a correlation axis to (component_id, param, unit).

    Returns None when no mapping is found.
    """
    axis_lower = axis_name.lower()
    for map_rig, substr, role, param, unit in _AXIS_MAP:
        if map_rig in rig and substr in axis_lower:
            return _component_for_role(role, db), param, unit
    return None


def _component_for_role(role: str, db: ComponentDB) -> str:
    """Return the first component id in the DB matching the role/kind."""
    comps = db.all(kind=role)
    if comps:
        return comps[0].id
    raise KeyError(f"no {role} component in the database")


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def collect_fleet_data(
    projects: list[Path],
    db: ComponentDB,
) -> list[FleetRecord]:
    """Scan project test logs and extract fleet records.

    Each project directory should contain a ``testlog.json``.  Correlation
    records from passing entries are converted to FleetRecords when they can
    be mapped to a component parameter.
    """
    records: list[FleetRecord] = []
    for project in projects:
        log = TestLog.load(project)
        if not log.entries:
            continue
        vehicle_id = project.name
        for entry in log.entries:
            if entry.verdict != "pass":
                continue
            if not entry.correlation:
                continue
            for cr in entry.correlation:
                mapping = _resolve_axis(entry.rig, cr.name, db, entry.design_hash)
                if mapping is None:
                    continue
                comp_id, param, unit = mapping
                records.append(FleetRecord(
                    component_id=comp_id,
                    param=param,
                    vehicle_id=vehicle_id,
                    magnitude=cr.measured,
                    unit=unit,
                    source=entry.source or f"{vehicle_id}/{entry.card_id}",
                ))
    return records


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def fleet_statistics(records: list[FleetRecord]) -> list[FleetStat]:
    """Compute per-(component, param) fleet statistics.

    Returns one FleetStat per unique (component_id, param) pair.
    """
    if not records:
        return []

    # Group by (component_id, param)
    groups: dict[tuple[str, str], list[FleetRecord]] = {}
    for r in records:
        key = (r.component_id, r.param)
        groups.setdefault(key, []).append(r)

    stats: list[FleetStat] = []
    for (comp_id, param), recs in sorted(groups.items()):
        values = [r.magnitude for r in recs]
        vehicle_ids = {r.vehicle_id for r in recs}
        n = len(values)
        mean = sum(values) / n
        if n > 1:
            variance = sum((v - mean) ** 2 for v in values) / (n - 1)
            std = math.sqrt(variance)
        else:
            std = 0.0

        # 95 % CI half-width as % of mean  (t ~ 1.96 for large n, use 2.0
        # as a conservative small-sample approximation)
        if mean != 0.0 and n > 0:
            se = std / math.sqrt(n) if n > 1 else 0.0
            confidence_pct = abs(2.0 * se / mean) * 100.0
        else:
            confidence_pct = 0.0

        stats.append(FleetStat(
            component_id=comp_id,
            param=param,
            n_vehicles=len(vehicle_ids),
            n_measurements=n,
            mean=mean,
            std=std,
            unit=recs[0].unit,
            confidence_pct=confidence_pct,
        ))

    return stats


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------

def upgrade_to_p3(
    db: ComponentDB,
    stats: list[FleetStat],
    min_vehicles: int = 3,
    max_cv: float = 0.10,
    dry_run: bool = False,
) -> list[dict]:
    """Upgrade qualifying parameters to P3 with fleet-correlated values.

    A parameter qualifies when:
    - ``n_vehicles >= min_vehicles``
    - coefficient of variation (std / |mean|) <= ``max_cv``

    Returns a list of upgrade dicts (component_id, param, old_value,
    new_value, n_vehicles, status, reason).
    """
    results: list[dict] = []
    for st in stats:
        cv = st.std / abs(st.mean) if st.mean != 0 else float("inf")
        record: dict = {
            "component_id": st.component_id,
            "param": st.param,
            "n_vehicles": st.n_vehicles,
            "n_measurements": st.n_measurements,
            "mean": st.mean,
            "std": st.std,
            "cv": cv,
        }

        if st.n_vehicles < min_vehicles:
            record["status"] = "SKIP"
            record["reason"] = (
                f"insufficient vehicles ({st.n_vehicles} < {min_vehicles})"
            )
            results.append(record)
            continue

        if cv > max_cv:
            record["status"] = "SKIP"
            record["reason"] = f"high variance (CV {cv:.3f} > {max_cv})"
            results.append(record)
            continue

        # Fetch current value for old/new reporting
        try:
            comp = db.get(st.component_id)
            current = getattr(comp, st.param, None)
        except KeyError:
            record["status"] = "SKIP"
            record["reason"] = f"component {st.component_id} not found in DB"
            results.append(record)
            continue

        from droneforge.core.pq import ProvQ

        old_value = current.magnitude if isinstance(current, ProvQ) else None
        record["old_value"] = old_value
        record["new_value"] = st.mean

        if not dry_run:
            try:
                db.upgrade_param(
                    st.component_id,
                    st.param,
                    st.mean,
                    st.unit,
                    Provenance.P3,
                    f"fleet-correlated ({st.n_vehicles} vehicles, "
                    f"{st.n_measurements} measurements)",
                    n_samples=st.n_measurements,
                )
                record["status"] = "UPGRADE"
                record["reason"] = "ok"
            except (ValueError, TypeError) as exc:
                record["status"] = "SKIP"
                record["reason"] = str(exc)
        else:
            record["status"] = "UPGRADE"
            record["reason"] = "dry-run"

        results.append(record)

    return results
