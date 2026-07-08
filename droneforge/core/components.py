"""L0 component ontology: one typed record per purchasable part (§4.1).

Every physical parameter is a ProvQ (value + unit + provenance + source).
Curves/coefficient tables (OCV, C_T/C_P) are dimensionless or documented in
the field name; scalars always carry units.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from droneforge.core.pq import PQ, ProvQ

PortKind = Literal[
    "power_in", "power_out", "phase_in", "phase_out",
    "can", "uart", "i2c", "pwm_in", "pwm_out", "rc_in", "telemetry",
]

AttachmentKind = Literal[
    "datasheet", "bench_csv", "thrust_table", "photo",
    "calibration_cert", "test_report", "other",
]


class SourceAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: AttachmentKind
    uri: str
    description: str = ""
    added_utc: str = ""


class Port(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: PortKind
    connector: str | None = None
    notes: str = ""


class ComponentBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str  # e.g. "motor.tmotor.mn705s-kv125"
    mpn: str
    manufacturer: str
    status: Literal["active", "preferred", "risky", "obsolete", "substitute_available"] = "active"
    cost_usd: float | None = None
    mass: PQ["g"]
    ports: list[Port] = Field(default_factory=list)
    notes: str = ""
    vendor: str = ""
    region: str = ""
    lead_time_days: int | None = None
    moq: int | None = None
    price_timestamp: str = ""
    export_restrictions: str = ""
    datasheet_uri: str = ""
    attachments: list[SourceAttachment] = Field(default_factory=list)
    vehicle_classes: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    substitute_for: str = ""


class PropPoint(BaseModel):
    """One motor+prop operating point from a datasheet or bench run."""

    model_config = ConfigDict(extra="forbid")
    prop: str  # vendor designation, e.g. "G26x8.5"
    voltage: PQ["V"]
    throttle: float  # 0..1
    thrust: PQ["gf"]
    power: PQ["W"]
    current: PQ["A"] | None = None
    rpm: PQ["rpm"] | None = None


class Motor(ComponentBase):
    kind: Literal["motor"] = "motor"
    kv: PQ["rpm/V"]
    r_phase: PQ["ohm"]  # terminal resistance used in V = e + I*R
    i0: PQ["A"]  # no-load current
    max_current: PQ["A"]
    max_power: PQ["W"]
    s_min: int
    s_max: int
    prop_min: PQ["in"]
    prop_max: PQ["in"]
    stator: str = ""
    max_winding_temp: PQ["degC"]
    thrust_points: list[PropPoint] = Field(default_factory=list)
    # measured external leakage dipole at hover load, for the magnetic ledger
    ext_field_dipole: PQ["A*m^2"] | None = None

    def max_thrust_for(self, prop: str, s: int | None = None) -> ProvQ | None:
        """Best full-throttle datasheet/bench thrust for a prop designation."""
        pts = [p for p in self.thrust_points if p.prop == prop and p.throttle >= 0.99]
        if not pts:
            return None
        best = max(pts, key=lambda p: p.thrust.magnitude)
        return best.thrust


class ESC(ComponentBase):
    kind: Literal["esc"] = "esc"
    cont_current: PQ["A"]
    burst_current: PQ["A"]
    s_min: int
    s_max: int
    efficiency: float = 0.97  # at operating points; FOC 0.97-0.985
    control: Literal["FOC", "BLHeli32", "AM32", "other"] = "other"
    telemetry: bool = False
    max_case_temp: PQ["degC"]
    r_th_case_air: PQ["delta_degC/W"] | None = None  # in prop wash


class Battery(ComponentBase):
    kind: Literal["battery"] = "battery"
    chemistry: Literal["LiPo", "LiHV", "Li-ion"] = "LiPo"
    s: int
    p: int = 1
    capacity: PQ["mAh"]
    c_rate_cont: float
    c_rate_burst: float
    r_int: PQ["mohm"]  # full-pack DC-IR (R0 of the ECM)
    v_cell_max: PQ["V"]
    v_cell_nom: PQ["V"]
    v_cell_min_loaded: PQ["V"]  # sag floor under load
    # OCV curve, (state_of_charge 0..1, open-circuit volts per cell)
    ocv_soc_v_per_cell: list[tuple[float, float]] = Field(default_factory=list)
    max_cell_temp: PQ["degC"]
    connector: str = ""

    @property
    def energy_wh(self) -> float:
        return (
            self.capacity.to("Ah").magnitude
            * self.s
            * self.v_cell_nom.to("V").magnitude
        )

    @property
    def v_nominal(self) -> float:
        return self.s * self.v_cell_nom.to("V").magnitude

    @property
    def v_min_loaded(self) -> float:
        return self.s * self.v_cell_min_loaded.to("V").magnitude


class Propeller(ComponentBase):
    kind: Literal["prop"] = "prop"
    designation: str  # e.g. "MF2811" / "26x8.5"
    diameter: PQ["in"]
    pitch: PQ["in"]
    blades: int = 2
    folding: bool = False
    material: str = "CF"
    # Static, rev-based coefficients: T = C_T rho n^2 D^4 ; P = C_P rho n^3 D^5
    c_t: float
    c_p: float
    c_t_provenance: str = "P0"
    mass_per_prop: PQ["g"] | None = None

    @property
    def figure_of_merit(self) -> float:
        """FM from rev-based coefficients (see kernels.rotor.figure_of_merit);
        sanity band 0.65-0.75 for good CF props."""
        return self.c_t**1.5 / ((3.141592653589793 / 2.0) ** 0.5 * self.c_p)


class FlightController(ComponentBase):
    kind: Literal["fc"] = "fc"
    power_draw: PQ["W"]
    imu_count: int = 1
    pwm_outputs: int = 8
    uarts: int = 4
    cans: int = 0
    firmware: Literal["ardupilot", "px4", "both"] = "both"


class Radio(ComponentBase):
    kind: Literal["radio"] = "radio"
    power_draw: PQ["W"]
    band: str = ""
    range_km: float | None = None


class SensorComponent(ComponentBase):
    kind: Literal["sensor"] = "sensor"
    sensor_type: Literal["gnss", "gnss_rtk", "lidar", "radar", "magnetometer", "other"]
    power_draw: PQ["W"]


class TubeStock(ComponentBase):
    """Carbon tube stock for booms/gear (structure kernel consumes these)."""

    kind: Literal["tube"] = "tube"
    outer_diameter: PQ["mm"]
    inner_diameter: PQ["mm"]
    e_axial: PQ["GPa"]  # roll-wrapped bending modulus
    linear_mass: PQ["g/m"]
    sigma_allow: PQ["MPa"]  # allowable bending stress (with knockdowns)
    stock_length: PQ["mm"]

    @model_validator(mode="after")
    def _wall_positive(self):
        if self.inner_diameter.magnitude >= self.outer_diameter.magnitude:
            raise ValueError(f"{self.id}: inner diameter must be < outer diameter")
        return self


class OtherHardware(ComponentBase):
    kind: Literal["hardware"] = "hardware"
    category: str = ""  # pdb, winch, mount, fastener-kit, ...
    power_draw: PQ["W"] | None = None


Component = Annotated[
    Motor | ESC | Battery | Propeller | FlightController | Radio | SensorComponent | TubeStock | OtherHardware,
    Field(discriminator="kind"),
]

KINDS = ("motor", "esc", "battery", "prop", "fc", "radio", "sensor", "tube", "hardware")


class _ComponentParser(BaseModel):
    root: Component


def parse_component(data: dict) -> Motor | ESC | Battery | Propeller | FlightController | Radio | SensorComponent | TubeStock | OtherHardware:
    return _ComponentParser(root=data).root
