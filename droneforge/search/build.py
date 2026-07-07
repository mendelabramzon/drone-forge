"""Assemble the Design object from a sized search winner."""

from __future__ import annotations

from droneforge import GENERATOR
from droneforge.core.design import (
    Design,
    MassItem,
    OperatingPoint,
    Selection,
    Sizing,
)
from droneforge.core.mission import MissionSpec
from droneforge.core.requirements import RequirementSet
from droneforge.core.units import qty
from droneforge.kernels.powertrain import ChainPoint
from droneforge.search.engine import SizedDetail
from droneforge.templates import get_template

# hub-frame placement of avionics roles at heavy-class scale (mm, +z down);
# scaled by wheelbase so a mini doesn't inherit a 150 mm GNSS mast.
_KIT_PLACEMENT = {
    "fc": (0.0, 0.0, -8.0),
    "gnss": (0.0, 0.0, -150.0),  # mast, away from power runs
    "gnss2": (35.0, 0.0, -60.0),
    "radio": (0.0, 45.0, -10.0),
    "power_module": (0.0, 0.0, 28.0),
    "lidar": (40.0, 0.0, 60.0),  # looks down
    "tow": (0.0, 0.0, 85.0),  # winch under battery bay at CG
}
_PLACEMENT_REF_WHEELBASE_MM = 1550.0


def _op(name: str, p: ChainPoint) -> OperatingPoint:
    return OperatingPoint(
        name=name,
        thrust_per_rotor=qty(p.thrust_per_rotor.magnitude, "N"),
        rotor_speed=qty(p.rotor_speed.magnitude, "rpm"),
        motor_current=qty(p.motor_current.magnitude, "A"),
        motor_voltage=qty(p.motor_voltage.magnitude, "V"),
        throttle=round(p.throttle, 4),
        bus_voltage=qty(p.bus_voltage.magnitude, "V"),
        bus_current=qty(p.bus_current.magnitude, "A"),
        electrical_power=qty(p.electrical_power.magnitude, "W"),
        shaft_power_per_rotor=qty(p.shaft_power.magnitude, "W"),
        c_rate=round(p.c_rate, 3),
    )


def build_design(
    project: str,
    mission: MissionSpec,
    reqs: RequirementSet,
    detail: SizedDetail,
    db,
    db_snapshot: str,
) -> Design:
    cand = detail.candidate
    ctx = detail.ctx
    fit = detail.fit
    template = get_template(cand.template)

    selections = [
        Selection(role="motor", component_id=cand.motor_id, qty=cand.n_rotors),
        Selection(role="esc", component_id=cand.esc_id, qty=cand.n_rotors),
        Selection(role="prop", component_id=cand.prop_id, qty=cand.n_rotors),
        Selection(role="battery", component_id=cand.battery_id, qty=cand.battery_series),
    ]
    selections += [
        Selection(role=role, component_id=cid, qty=1) for role, cid in detail.kit
    ]
    if fit.boom is not None and fit.boom.tube_id:
        selections.append(
            Selection(role="tube_boom", component_id=fit.boom.tube_id, qty=cand.n_rotors)
        )

    # extra ledger items: avionics kit, payload, harness
    scale = min(1.0, max(0.15, fit.wheelbase_mm / _PLACEMENT_REF_WHEELBASE_MM))
    extra: list[MassItem] = []
    for role, cid in detail.kit:
        comp = db.get(cid)
        x, y, z = (v * scale for v in _KIT_PLACEMENT.get(role, (0.0, 0.0, 0.0)))
        extra.append(
            MassItem(
                name=role, mass=comp.mass, x=qty(x, "mm"), y=qty(y, "mm"),
                z=qty(z, "mm"), category="avionics",
                provenance=comp.mass.provenance.value,
            )
        )
    payload_z = (120.0 if mission.payload.carriage == "towed" else 60.0) * scale
    extra.append(
        MassItem(name="payload", mass=mission.payload.mass, x=qty(0, "mm"),
                 y=qty(0, "mm"), z=qty(payload_z, "mm"), category="payload")
    )
    extra.append(
        MassItem(name="harness+pdb", mass=qty(detail.harness_mass_kg * 1000.0, "g"),
                 x=qty(0, "mm"), y=qty(0, "mm"), z=qty(22, "mm"), category="harness")
    )

    ledger = template.layout(fit, ctx, extra)

    sizing = Sizing(
        mtow=qty(cand.mtow_kg, "kg"),
        n_rotors=cand.n_rotors,
        rho_design=qty(detail.rho_design, "kg/m^3"),
        rho_sl=qty(detail.rho_sl, "kg/m^3"),
        disc_loading=qty(cand.disc_loading_nm2, "N/m^2"),
        hover=_op("hover SL ISA", detail.hover_sl),
        hover_hot_high=_op("hover design-density hot-day", detail.hover_design),
        max_continuous=_op("max continuous (2x hover)", detail.max_cont),
        motor_out=_op("motor-out hover", detail.motor_out) if detail.motor_out else None,
        endurance=qty(cand.endurance_min, "min"),
        usable_energy=qty(detail.usable_wh, "W*hr"),
        mission_energy=qty(detail.mission_wh, "W*hr"),
        hover_efficiency=qty(cand.hover_eff_gfw, "gf/W"),
        tip_speed=qty(cand.tip_speed_ms, "m/s"),
        cost_usd=cand.cost_usd,
    )

    params = dict(fit.params)
    params["wheelbase_mm"] = round(fit.wheelbase_mm, 1)
    params["hub_radius_mm"] = round(fit.hub_radius_mm, 1)
    params["foldable"] = params.get("fold", "rigid") != "rigid"

    return Design(
        generator=GENERATOR,
        project=project,
        mission=mission,
        requirements=reqs,
        template=template.name,
        template_version=template.version,
        template_params=params,
        selections=selections,
        sizing=sizing,
        mass_ledger=ledger,
        db_snapshot=db_snapshot,
        notes=list(fit.notes),
    )
