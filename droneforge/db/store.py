"""L0 component database: SQLite first (§4.1), pydantic as the one schema.

The LLM-extraction path (ai.extractor) writes *candidates*; only `upsert` —
called from the review flow or seeding — actually inserts. Bench ingestion
(L8) upgrades individual parameters to P2 via `upgrade_param`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from droneforge.core.components import parse_component
from droneforge.core.hashing import content_hash
from droneforge.core.pq import ProvQ
from droneforge.core.provenance import Provenance

_SCHEMA = """
CREATE TABLE IF NOT EXISTS components (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    mpn TEXT NOT NULL,
    manufacturer TEXT NOT NULL,
    status TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS measurements (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id TEXT NOT NULL REFERENCES components(id),
    rig TEXT NOT NULL,
    design_hash TEXT,
    data_uri TEXT,
    created_utc TEXT NOT NULL,
    summary TEXT NOT NULL,
    operator TEXT,
    calibration_date TEXT,
    calibration_ref TEXT,
    environment TEXT
);
CREATE TABLE IF NOT EXISTS upgrade_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id TEXT NOT NULL,
    param TEXT NOT NULL,
    old_provenance TEXT NOT NULL,
    new_provenance TEXT NOT NULL,
    old_magnitude REAL NOT NULL,
    new_magnitude REAL NOT NULL,
    unit TEXT NOT NULL,
    source TEXT,
    upgraded_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

SEED_FILES = ("propulsion.json", "avionics.json", "structure.json")


_MIGRATIONS = [
    "ALTER TABLE measurements ADD COLUMN operator TEXT",
    "ALTER TABLE measurements ADD COLUMN calibration_date TEXT",
    "ALTER TABLE measurements ADD COLUMN calibration_ref TEXT",
    "ALTER TABLE measurements ADD COLUMN environment TEXT",
]


class ComponentDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.executescript(_SCHEMA)
        self._migrate()
        # parse cache for all(): search calls it per candidate (L3 hot path)
        self._all_cache: dict[tuple, list] = {}

    def _migrate(self) -> None:
        cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(measurements)").fetchall()
        }
        for stmt in _MIGRATIONS:
            col_name = stmt.split("ADD COLUMN ")[1].split()[0]
            if col_name not in cols:
                self.conn.execute(stmt)

    # -- lifecycle -----------------------------------------------------------

    @classmethod
    def open_or_seed(cls, path: str | Path) -> "ComponentDB":
        db = cls(path)
        if db.count() == 0:
            db.seed()
        return db

    def seed(self) -> int:
        n = 0
        for fname in SEED_FILES:
            raw = (
                resources.files("droneforge.db").joinpath("seed", fname).read_text()
            )
            for item in json.loads(raw):
                self.upsert(parse_component(item))
                n += 1
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('seeded_utc', ?)",
            (datetime.now(UTC).isoformat(),),
        )
        self.conn.commit()
        return n

    def close(self) -> None:
        self.conn.close()

    # -- queries -------------------------------------------------------------

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM components").fetchone()[0]

    def all(self, kind: str | None = None, include_obsolete: bool = False) -> list:
        key = (kind, include_obsolete)
        cached = self._all_cache.get(key)
        if cached is not None:
            return list(cached)
        q = "SELECT body FROM components"
        clauses, args = [], []
        if kind is not None:
            clauses.append("kind = ?")
            args.append(kind)
        if not include_obsolete:
            clauses.append("status NOT IN ('obsolete', 'substitute_available')")
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY id"
        out = [
            parse_component(json.loads(row[0]))
            for row in self.conn.execute(q, args).fetchall()
        ]
        self._all_cache[key] = out
        return list(out)

    def get(self, component_id: str):
        row = self.conn.execute(
            "SELECT body FROM components WHERE id = ?", (component_id,)
        ).fetchone()
        if row is None:
            resolved = self.resolve_alias(component_id)
            if resolved is None:
                raise KeyError(f"component '{component_id}' not in DB")
            row = self.conn.execute(
                "SELECT body FROM components WHERE id = ?", (resolved,)
            ).fetchone()
        return parse_component(json.loads(row[0]))

    def resolve_alias(self, alias: str) -> str | None:
        """Find a component ID that lists `alias` in its aliases field."""
        for row in self.conn.execute("SELECT id, body FROM components").fetchall():
            data = json.loads(row[1])
            if alias in data.get("aliases", []):
                return row[0]
        return None

    def find_substitutes(self, component_id: str) -> list:
        """Return all components that declare themselves as substitutes for `component_id`."""
        out = []
        for row in self.conn.execute("SELECT body FROM components").fetchall():
            comp = parse_component(json.loads(row[0]))
            if comp.substitute_for == component_id:
                out.append(comp)
        return out

    def snapshot_hash(self) -> str:
        rows = self.conn.execute(
            "SELECT body FROM components ORDER BY id"
        ).fetchall()
        return content_hash([json.loads(r[0]) for r in rows])

    # -- writes --------------------------------------------------------------

    def upsert(self, component) -> None:
        self._all_cache.clear()
        body = component.model_dump_json()
        self.conn.execute(
            "INSERT OR REPLACE INTO components(id, kind, mpn, manufacturer, status, body)"
            " VALUES (?,?,?,?,?,?)",
            (
                component.id, component.kind, component.mpn,
                component.manufacturer, component.status, body,
            ),
        )
        self.conn.commit()

    def upgrade_param(
        self,
        component_id: str,
        param: str,
        magnitude: float,
        unit: str,
        provenance: Provenance,
        source: str,
        uncertainty: float | None = None,
        n_samples: int | None = None,
    ):
        """Replace one ProvQ parameter with a measured value (the L8 upgrade path).

        Enforces non-regression: the new provenance must be >= the current level.
        Logs every upgrade in the upgrade_log table for audit trail.
        """
        comp = self.get(component_id)
        current = getattr(comp, param, None)
        if not isinstance(current, ProvQ):
            raise TypeError(
                f"{component_id}.{param} is not an upgradeable quantity parameter"
            )
        if provenance.rank < current.provenance.rank:
            raise ValueError(
                f"provenance regression: {component_id}.{param} is already "
                f"{current.provenance.value}, cannot downgrade to {provenance.value}"
            )
        new = ProvQ(
            magnitude=magnitude, unit=unit, provenance=provenance, source=source,
            uncertainty=uncertainty, n_samples=n_samples,
        ).to(current.unit)
        self.conn.execute(
            "INSERT INTO upgrade_log(component_id, param, old_provenance,"
            " new_provenance, old_magnitude, new_magnitude, unit, source,"
            " upgraded_utc) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                component_id, param, current.provenance.value, provenance.value,
                current.magnitude, new.magnitude, current.unit, source,
                datetime.now(UTC).isoformat(),
            ),
        )
        updated = comp.model_copy(update={param: new})
        self.upsert(updated)
        return updated

    def upgrade_log(self, component_id: str | None = None) -> list[dict]:
        q = "SELECT component_id, param, old_provenance, new_provenance," \
            " old_magnitude, new_magnitude, unit, source, upgraded_utc" \
            " FROM upgrade_log"
        args: list = []
        if component_id:
            q += " WHERE component_id = ?"
            args.append(component_id)
        q += " ORDER BY seq"
        return [
            {
                "component_id": r[0], "param": r[1],
                "old_provenance": r[2], "new_provenance": r[3],
                "old_magnitude": r[4], "new_magnitude": r[5],
                "unit": r[6], "source": r[7], "upgraded_utc": r[8],
            }
            for r in self.conn.execute(q, args).fetchall()
        ]

    def add_measurement(
        self,
        component_id: str,
        rig: str,
        summary: dict,
        design_hash: str | None = None,
        data_uri: str | None = None,
        operator: str | None = None,
        calibration_date: str | None = None,
        calibration_ref: str | None = None,
        environment: str | None = None,
    ) -> None:
        self.get(component_id)  # existence check
        self.conn.execute(
            "INSERT INTO measurements(component_id, rig, design_hash, data_uri,"
            " created_utc, summary, operator, calibration_date, calibration_ref,"
            " environment) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                component_id, rig, design_hash, data_uri,
                datetime.now(UTC).isoformat(),
                json.dumps(summary, sort_keys=True),
                operator, calibration_date, calibration_ref, environment,
            ),
        )
        self.conn.commit()

    def measurements(self, component_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT rig, design_hash, data_uri, created_utc, summary,"
            " operator, calibration_date, calibration_ref, environment"
            " FROM measurements WHERE component_id = ? ORDER BY seq",
            (component_id,),
        ).fetchall()
        return [
            {
                "rig": r[0], "design_hash": r[1], "data_uri": r[2],
                "created_utc": r[3], "summary": json.loads(r[4]),
                "operator": r[5], "calibration_date": r[6],
                "calibration_ref": r[7], "environment": r[8],
            }
            for r in rows
        ]
