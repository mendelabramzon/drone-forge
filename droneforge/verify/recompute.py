"""Rebuild a SizingContext from a stored Design (gates re-derive, never trust)."""

from __future__ import annotations

from droneforge.core.design import Design
from droneforge.geometry.api import SizingContext


def rebuild_context(design: Design, db) -> SizingContext:
    from droneforge.verify.gates import _t_max_n

    motor = db.get(design.selection("motor").component_id)
    esc = db.get(design.selection("esc").component_id)
    prop = db.get(design.selection("prop").component_id)
    battery = db.get(design.selection("battery").component_id)
    return SizingContext(
        mtow_kg=design.sizing.mtow.q.to("kg").magnitude,
        n_rotors=design.sizing.n_rotors,
        motor=motor, esc=esc, prop=prop, battery=battery,
        battery_series=design.selection("battery").qty,
        hover_1p_hz=design.sizing.hover_hot_high.rotor_speed.q.to("rpm").magnitude / 60.0,
        t_max_per_rotor_n=_t_max_n(design, db),
        towed_payload=design.mission.payload.carriage == "towed",
        payload_mass_kg=design.mission.payload.mass.q.to("kg").magnitude,
    )
