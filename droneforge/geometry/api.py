"""L4 template API (§4.5): a template is a parametric airframe family plus
slots, DFM rules, an embedded assembly graph, and physics hooks.

v1 templates synthesize at *layout* fidelity: parametric placements, boom/tube
selection driven by the structure & frequency kernels, exact cut lists, a
preview mesh, and the assembly graph. Print-grade build123d part generation is
the M2 milestone and slots behind the same API (see `frame_parts`).
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from droneforge.core.components import ESC, Battery, Motor, Propeller
from droneforge.core.design import MassItem
from droneforge.core.requirements import RequirementSet


@dataclass(frozen=True)
class SizingContext:
    """What the search engine knows when it asks a template to size itself."""

    mtow_kg: float
    n_rotors: int
    motor: Motor
    esc: ESC
    prop: Propeller
    battery: Battery
    hover_1p_hz: float  # rotor rev frequency at hover, design density
    t_max_per_rotor_n: float
    towed_payload: bool
    payload_mass_kg: float
    battery_series: int = 1  # packs in series (H6: 2x6S)

    def battery_total_mass_g(self) -> float:
        return self.battery.mass.q.to("g").magnitude * self.battery_series

    def tip_mass_kg(self) -> float:
        """Boom tip mass: motor + prop + arm-mounted ESC (H6: ~0.32 kg)."""
        return (
            self.motor.mass.q.to("kg").magnitude
            + self.prop.mass.q.to("kg").magnitude
            + self.esc.mass.q.to("kg").magnitude
        )


@dataclass
class BoomSpec:
    kind: str  # "tube" | "printed"
    count: int
    length_m: float
    tip_mass_kg: float  # motor + prop + esc at the tip
    tube_id: str | None = None  # DB tube stock id when kind == "tube"
    section_note: str = ""
    mass_each_kg: float = 0.0
    f1_hz: float = 0.0
    stress_sf: float = 0.0
    tip_deflection_mm: float = 0.0


@dataclass
class DfmViolation:
    rule: str
    detail: str


@dataclass
class FramePart:
    name: str
    qty: int
    process: str  # fdm | sls | cnc | waterjet | tube-cut | cots
    material: str
    mass_g_each: float
    notes: str = ""


@dataclass
class AssemblyStep:
    seq: int
    title: str
    parts: list[str]
    fasteners: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    torque: str = ""
    notes: str = ""
    highlights: list[str] = field(default_factory=list)  # layout item names to highlight


@dataclass
class CutItem:
    part: str
    stock_id: str
    length_mm: float
    qty: int


@dataclass(frozen=True)
class KeepoutVolume:
    """A spatial zone where components must not be placed (prop disc, GPS ground plane, etc.).

    Cylindrical exclusion zone centered at (x, y, z) in mm with a horizontal
    radius and vertical half-extent. The ``contains`` check is 2D (XY plane)
    by default — adequate for multirotor prop-disc and antenna keepouts.
    """

    label: str
    x_mm: float
    y_mm: float
    z_mm: float
    radius_mm: float
    height_mm: float = 0.0
    reason: str = ""

    def contains(self, px: float, py: float) -> bool:
        """True if point (px, py) falls within the horizontal keepout radius."""
        dx = px - self.x_mm
        dy = py - self.y_mm
        return (dx * dx + dy * dy) <= self.radius_mm ** 2


@dataclass
class TemplateFit:
    params: dict
    frame_mass_kg: float
    boom: BoomSpec | None
    wheelbase_mm: float
    hub_radius_mm: float
    dfm: list[DfmViolation]
    notes: list[str] = field(default_factory=list)


def motor_circle_radius_m(prop_d_m: float, n_rotors: int, tip_gap_frac: float = 0.10) -> float:
    """Smallest motor-circle radius giving adjacent tip-to-tip gap >= frac*D.

    Adjacent motor spacing 2 R sin(pi/n) >= D (1 + frac).
    H6 check: 26 in, n=6 -> spacing 0.727 m -> R ~0.73 m (doc: ~0.73)."""
    return prop_d_m * (1.0 + tip_gap_frac) / (2.0 * math.sin(math.pi / n_rotors))


class AirframeTemplate(ABC):
    name: str
    version: str
    process: str
    mtow_min_kg: float
    mtow_max_kg: float
    n_rotors_allowed: tuple[int, ...]
    prop_min_in: float = 0.0
    prop_max_in: float = 99.0

    def fits(self, mtow_kg: float, n_rotors: int) -> bool:
        return (
            self.mtow_min_kg <= mtow_kg <= self.mtow_max_kg
            and n_rotors in self.n_rotors_allowed
        )

    @abstractmethod
    def frame_mass_prior_kg(self, mtow_kg: float, n_rotors: int, prop_d_m: float) -> float:
        """Fast prior used inside the MTOW fixed point; refined by size()."""

    @abstractmethod
    def size(self, ctx: SizingContext, reqs: RequirementSet, db) -> TemplateFit:
        """Instantiate parameters, select boom/tube via kernels, run DFM rules."""

    @abstractmethod
    def layout(self, fit: TemplateFit, ctx: SizingContext, extra_items: list[MassItem]) -> list[MassItem]:
        """Placed masses for G1 (CG/inertia); origin hub center, +z down, mm/g."""

    @abstractmethod
    def frame_parts(self, fit: TemplateFit, ctx: SizingContext) -> list[FramePart]:
        ...

    @abstractmethod
    def assembly_graph(self, fit: TemplateFit, ctx: SizingContext) -> list[AssemblyStep]:
        ...

    def cutlist(self, fit: TemplateFit, ctx: SizingContext) -> list[CutItem]:
        return []

    def keepouts(self, fit: TemplateFit, ctx: SizingContext) -> list[KeepoutVolume]:
        """Spatial keepout zones (prop discs, antenna ground planes, etc.).

        Default: one cylindrical keepout per rotor at the motor position,
        radius = prop_diameter / 2.  Templates may override to add
        GPS/magnetometer/antenna keepouts.
        """
        prop_r_mm = ctx.prop.diameter.q.to("mm").magnitude / 2.0
        r_circle = fit.params.get("motor_circle_radius_mm", 0)
        n = ctx.n_rotors
        zones: list[KeepoutVolume] = []
        for k in range(n):
            a = 2.0 * math.pi * k / n + math.pi / n
            zones.append(KeepoutVolume(
                label=f"prop_disc_{k + 1}",
                x_mm=r_circle * math.cos(a),
                y_mm=r_circle * math.sin(a),
                z_mm=0.0,
                radius_mm=prop_r_mm,
                reason="propeller rotation zone",
            ))
        return zones
