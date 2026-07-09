"""mission.yaml schema — the only human-authored design input (§4.3)."""

from __future__ import annotations

from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from droneforge.core.pq import PQ


class PayloadSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mass: PQ["g"]
    power: PQ["W"]
    carriage: Literal["mounted", "towed"] = "mounted"
    standoff: PQ["m"] | None = None  # towed: drift-line length
    keepouts: list[str] = Field(default_factory=list)


class EnvironmentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wind: PQ["m/s"]
    gusts: PQ["m/s"] | None = None
    temp_min: PQ["degC"]
    temp_max: PQ["degC"]
    altitude_max: PQ["m"]


class SpeedSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    survey: PQ["m/s"]
    transit: PQ["m/s"] | None = None


class ConstraintSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    noise_sensitive: bool = False
    magnetic_clean: bool = False
    mag_budget: PQ["nT"] | None = None  # total at sensor; default 0.5 nT if clean
    max_mtow: PQ["kg"] | None = None


class MarginOverrides(BaseModel):
    """Mission-level overrides of the Appendix-A defaults."""

    model_config = ConfigDict(extra="forbid")
    hover_throttle_max: float | None = None  # default 0.55 (H6 used 0.50)
    thrust_ratio_min: float | None = None  # default 2.0 (T_max/T_hover per rotor)
    reserve_energy_frac: float | None = None  # default 0.20
    reserve_time: PQ["min"] | None = None  # extra fixed reserve (climb/RTL)
    survey_power_factor: float | None = None  # default 1.15 (wind, motion)
    dod_usable: float | None = None  # default 0.80


class PreferenceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n_rotors: list[int] = Field(default_factory=lambda: [4, 6])
    template: str | None = None  # None = auto-select by class
    voltage_classes_s: list[int] = Field(default_factory=lambda: [4, 6, 12])
    allow_risky: bool = False  # include status=risky parts (e.g. self-build packs)


class MissionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mission: str
    payload: PayloadSpec
    endurance: PQ["min"]
    environment: EnvironmentSpec
    speeds: SpeedSpec | None = None
    transport: Literal["none", "single_case_23kg", "two_cases_23kg"] = "none"
    constraints: ConstraintSpec = Field(default_factory=ConstraintSpec)
    avionics_power: PQ["W"] | None = None  # None -> derived default
    operating_region: str = ""  # e.g. "EU", "US", "ITAR-free"
    margins: MarginOverrides = Field(default_factory=MarginOverrides)
    preferences: PreferenceSpec = Field(default_factory=PreferenceSpec)

    @classmethod
    def from_yaml(cls, path) -> "MissionSpec":
        with open(path) as f:
            raw = yaml.safe_load(f)
        return cls.model_validate(_normalize(raw))


def _normalize(raw: dict) -> dict:
    """Allow the compact YAML forms from the spec (§4.3) as sugar."""
    data = dict(raw)
    env = data.get("environment")
    if isinstance(env, dict) and "temp" in env:
        env = dict(env)
        lo, hi = env.pop("temp")
        env["temp_min"] = lo if isinstance(lo, str) else f"{lo} degC"
        env["temp_max"] = hi if isinstance(hi, str) else f"{hi} degC"
        data["environment"] = env
    return data
