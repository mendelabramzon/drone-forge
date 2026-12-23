"""The Design object — everything downstream layers read; nothing else feeds artifacts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from droneforge.core.hashing import content_hash
from droneforge.core.mission import MissionSpec
from droneforge.core.pq import PQ
from droneforge.core.requirements import RequirementSet


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str  # motor / esc / battery / prop / fc / gnss / radio / tube_boom ...
    component_id: str
    qty: int = 1


class OperatingPoint(BaseModel):
    """One solved chain point (battery -> ESC -> motor -> prop)."""

    model_config = ConfigDict(extra="forbid")
    name: str
    thrust_per_rotor: PQ["N"]
    rotor_speed: PQ["rpm"]
    motor_current: PQ["A"]
    motor_voltage: PQ["V"]
    throttle: float  # mean duty = V_motor / V_bus
    bus_voltage: PQ["V"]
    bus_current: PQ["A"]
    electrical_power: PQ["W"]  # total from battery incl. aux
    shaft_power_per_rotor: PQ["W"]
    c_rate: float


class MassItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    mass: PQ["g"]
    x: PQ["mm"]  # +x forward, +y right, +z down, origin = hub top-plate center
    y: PQ["mm"]
    z: PQ["mm"]
    category: str  # propulsion / power / structure / avionics / payload / harness
    provenance: str = "P0"


class Sizing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mtow: PQ["kg"]
    n_rotors: int
    rho_design: PQ["kg/m^3"]  # density at mission altitude_max, hot day
    rho_sl: PQ["kg/m^3"]
    disc_loading: PQ["N/m^2"]
    hover: OperatingPoint  # sea-level ISA (bench-comparable)
    hover_hot_high: OperatingPoint  # design density (mission margins, endurance)
    max_continuous: OperatingPoint
    motor_out: OperatingPoint | None = None  # n-1 rotors carry MTOW (n>=6)
    endurance: PQ["min"]
    usable_energy: PQ["W*hr"]
    mission_energy: PQ["W*hr"]
    hover_efficiency: PQ["gf/W"]
    tip_speed: PQ["m/s"]
    cost_usd: float


class ElectricalSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bus_voltage_nom: PQ["V"]
    net_count: int
    harness_mass_est: PQ["g"]
    loop_dipole_total: PQ["A*m^2"]
    b_at_sensor: PQ["nT"] | None = None  # populated when magnetic_clean


class Design(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    generator: str
    project: str
    mission: MissionSpec
    requirements: RequirementSet
    template: str
    template_version: str
    template_params: dict[str, float | int | str]
    selections: list[Selection]
    sizing: Sizing
    mass_ledger: list[MassItem] = Field(default_factory=list)
    electrical: ElectricalSummary | None = None
    db_snapshot: str = ""
    notes: list[str] = Field(default_factory=list)

    def selection(self, role: str) -> Selection:
        for s in self.selections:
            if s.role == role:
                return s
        raise KeyError(f"design has no selection for role '{role}'")

    def design_hash(self) -> str:
        """Content hash over regeneration inputs (§8)."""
        payload = {
            "schema_version": self.schema_version,
            "generator": self.generator,
            "mission": self.mission.model_dump(mode="json"),
            "template": self.template,
            "template_version": self.template_version,
            "template_params": self.template_params,
            "selections": [s.model_dump(mode="json") for s in self.selections],
            "db_snapshot": self.db_snapshot,
        }
        return content_hash(payload)


class DesignLock(BaseModel):
    """design.lock — pinned identity of a compiled design (§8)."""

    model_config = ConfigDict(extra="forbid")
    design_hash: str
    generator: str
    mission_hash: str
    db_snapshot: str
    template: str
    template_version: str
    created_utc: str  # stamped once at compile; artifacts reuse it (determinism)
    kernel_anchors: Literal["geomag-h6", "none"] = "geomag-h6"
    # how the candidate was chosen, so `df verify` replays the same choice
    policy: str = "max_endurance"
    pick: str | None = None  # candidate key pinned by --pick / --keep-selections
