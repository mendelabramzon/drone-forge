"""Project test ledger (L8): card results keyed to design hashes (§4.9).

`testlog.json` lives in the project directory next to mission.yaml — it is a
*record*, like a lab notebook, not an artifact: `out/` regenerates, the ledger
never does. Every ingest path (thrust stand, cycler, flight log, manual
`df test record`) appends an entry here; `df status` folds the latest entry
per card into the vehicle state machine:

    designed -> gated -> bench_tested -> flight_tested -> released
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VEHICLE_STATES = ("designed", "gated", "bench_tested", "flight_tested", "released")

# cards that must pass (when emitted) before the state may advance
_BENCH_CARDS = ("B1", "B2", "E1")
_FLIGHT_CARD = "F1"


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class CorrelationRecord(BaseModel):
    """One predicted-vs-measured axis (mirrors ingest.CorrelationRow)."""

    model_config = ConfigDict(extra="forbid")
    name: str
    predicted: float
    measured: float
    delta_pct: float
    band_pct: float
    ok: bool


class TestLogEntry(BaseModel):
    __test__ = False  # domain class, not a pytest suite
    model_config = ConfigDict(extra="forbid")
    card_id: str  # B1/B2/B3/F1/F2/F3
    design_hash: str
    rig: str  # thrust_stand | cycler | flight | shaker | signature | manual
    measured: dict[str, float]
    correlation: list[CorrelationRecord] = Field(default_factory=list)
    verdict: Literal["pass", "out_of_band"]
    source: str | None = None  # data file the numbers came from
    operator: str | None = None
    calibration_date: str | None = None
    calibration_ref: str | None = None
    environment: str | None = None
    recorded_utc: str


class TestLog(BaseModel):
    __test__ = False  # domain class, not a pytest suite
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    entries: list[TestLogEntry] = Field(default_factory=list)

    @classmethod
    def path(cls, project: str | Path) -> Path:
        return Path(project) / "testlog.json"

    @classmethod
    def load(cls, project: str | Path) -> "TestLog":
        p = cls.path(project)
        if not p.exists():
            return cls()
        return cls.model_validate_json(p.read_text())

    def save(self, project: str | Path) -> Path:
        p = self.path(project)
        p.write_text(self.model_dump_json(indent=2) + "\n")
        return p

    def latest(self, design_hash: str) -> dict[str, TestLogEntry]:
        """Latest entry per card for this design (append order breaks ties)."""
        out: dict[str, TestLogEntry] = {}
        for e in self.entries:
            if e.design_hash == design_hash:
                out[e.card_id] = e
        return out

    def for_card(self, card_id: str, design_hash: str | None = None) -> list[TestLogEntry]:
        return [
            e for e in self.entries
            if e.card_id == card_id
            and (design_hash is None or e.design_hash == design_hash)
        ]


def append_entry(project: str | Path, entry: TestLogEntry) -> TestLog:
    log = TestLog.load(project)
    log.entries.append(entry)
    log.save(project)
    return log


def vehicle_state(
    card_ids: list[str],
    latest: dict[str, TestLogEntry],
    gates_ok: bool,
) -> str:
    """Fold card verdicts into the §4.9 state machine.

    `card_ids` are the cards emitted for this design (F3 only when
    magnetic_clean); `latest` is TestLog.latest(design_hash). Progression is
    strictly linear — a passing F1 without B1/B2 leaves the vehicle at
    `gated`: fly-before-bench is exactly the mistake the ladder exists to
    catch.
    """

    def passed(card: str) -> bool:
        e = latest.get(card)
        return e is not None and e.verdict == "pass"

    if not gates_ok:
        return "designed"
    if not all(passed(c) for c in _BENCH_CARDS if c in card_ids):
        return "gated"
    if _FLIGHT_CARD in card_ids and not passed(_FLIGHT_CARD):
        return "bench_tested"
    if not all(passed(c) for c in card_ids):
        return "flight_tested"
    return "released"
