"""Waiver records — formal risk acceptance with traceability.

A waiver says: "we know this check fails or is marginal, and we accept
that risk for stated reasons, reviewed by a named person, until expiry."
Waivers live in `waivers.json` next to mission.yaml — a record, not an artifact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Waiver(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    gate_id: str
    check_name: str = ""
    requirement_ids: list[str] = Field(default_factory=list)
    status: Literal["active", "expired", "withdrawn"] = "active"
    rationale: str = ""
    conditions: str = ""
    reviewer: str = ""
    created_utc: str = Field(default_factory=_now_utc)
    expires_utc: str = ""
    design_hash: str = ""
    affected_artifacts: list[str] = Field(default_factory=list)

    @property
    def is_active(self) -> bool:
        if self.status != "active":
            return False
        if self.expires_utc:
            try:
                exp = datetime.fromisoformat(self.expires_utc)
                return datetime.now(UTC) < exp
            except ValueError:
                return True
        return True


class WaiverLog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    waivers: list[Waiver] = Field(default_factory=list)

    @classmethod
    def load(cls, project: Path) -> WaiverLog:
        path = project / "waivers.json"
        if not path.exists():
            return cls()
        return cls.model_validate_json(path.read_text())

    def save(self, project: Path) -> None:
        (project / "waivers.json").write_text(
            self.model_dump_json(indent=2) + "\n"
        )

    def active(self, gate_id: str | None = None) -> list[Waiver]:
        out = [w for w in self.waivers if w.is_active]
        if gate_id is not None:
            out = [w for w in out if w.gate_id == gate_id]
        return out

    def next_id(self) -> str:
        n = len(self.waivers) + 1
        return f"W{n:03d}"


def create_waiver(
    project: Path,
    gate_id: str,
    rationale: str,
    reviewer: str,
    check_name: str = "",
    requirement_ids: list[str] | None = None,
    conditions: str = "",
    expires_utc: str = "",
    design_hash: str = "",
) -> Waiver:
    log = WaiverLog.load(project)
    w = Waiver(
        id=log.next_id(),
        gate_id=gate_id,
        check_name=check_name,
        requirement_ids=requirement_ids or [],
        rationale=rationale,
        conditions=conditions,
        reviewer=reviewer,
        expires_utc=expires_utc,
        design_hash=design_hash,
    )
    log.waivers.append(w)
    log.save(project)
    return w
