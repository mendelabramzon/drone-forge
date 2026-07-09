"""Typed requirement set — output of the L2 compiler, input to search and gates."""

from __future__ import annotations

from collections import defaultdict
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from droneforge.core.pq import ProvQ


class RequirementCategory(str, Enum):
    payload = "payload"
    performance = "performance"
    environment = "environment"
    power = "power"
    mass = "mass"
    structure = "structure"
    electrical = "electrical"
    thermal = "thermal"
    magnetics = "magnetics"
    transport = "transport"
    assurance = "assurance"
    regulatory = "regulatory"
    manufacturing = "manufacturing"
    maintainability = "maintainability"
    safety = "safety"
    cost = "cost"
    schedule = "schedule"


class RequirementStatus(str, Enum):
    draft = "draft"
    approved = "approved"
    superseded = "superseded"
    waived = "waived"


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str  # "REQ-PWR-003"
    name: str
    category: RequirementCategory = RequirementCategory.payload
    status: RequirementStatus = RequirementStatus.approved
    op: Literal["<=", ">=", "==", "range", "info"]
    value: ProvQ | float | int | bool | str
    value_hi: ProvQ | None = None  # for op == "range"
    rationale: str = ""
    source: str = ""  # origin: "mission.yaml", "Appendix A", "regulatory", "derived"
    derived_from: list[str] = Field(default_factory=list)  # mission keys / REQ ids
    derivation: str = ""  # human-readable rule, printed in the report

    def describe(self) -> str:
        v = str(self.value)
        if self.op == "range" and self.value_hi is not None:
            return f"{v} .. {self.value_hi}"
        return f"{self.op} {v}"


class RequirementSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mission_name: str
    requirements: list[Requirement]

    def get(self, req_id: str) -> Requirement:
        for r in self.requirements:
            if r.id == req_id:
                return r
        raise KeyError(f"no requirement {req_id}")

    def value(self, req_id: str):
        r = self.get(req_id)
        return r.value.q if isinstance(r.value, ProvQ) else r.value

    def has(self, req_id: str) -> bool:
        return any(r.id == req_id for r in self.requirements)

    def by_category(self) -> dict[RequirementCategory, list[Requirement]]:
        groups: dict[RequirementCategory, list[Requirement]] = defaultdict(list)
        for r in self.requirements:
            groups[r.category].append(r)
        return dict(groups)

    def ids_for(self, *categories: RequirementCategory) -> list[str]:
        return [r.id for r in self.requirements if r.category in categories]
