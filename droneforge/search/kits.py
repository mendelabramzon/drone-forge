"""Deterministic avionics-kit selection (v1 policy: kit follows the template class).

Enumerating avionics with the powertrain would explode the combo space for no
sizing benefit — avionics mass/power is a small, class-stable fraction. The
kit is still a set of real DB parts with roles, so the BOM and harness stay
honest.
"""

from __future__ import annotations

HEAVY_KIT = [
    ("fc", "fc.cubepilot.cube-orange-plus"),
    ("gnss", "sensor.holybro.h-rtk-f9p"),
    ("gnss2", "sensor.holybro.m10"),
    ("radio", "radio.rfd.rfd900x"),
    ("power_module", "hardware.mauch.pl200"),
]
HEAVY_TOWED_EXTRA = [
    ("lidar", "sensor.lightware.lw20c"),
    ("tow", "hardware.custom.tow-winch"),
]
MINI_KIT = [
    ("fc", "fc.holybro.kakute-h7"),
    ("gnss", "sensor.holybro.m10"),
    ("radio", "radio.happymodel.elrs-900"),
]

AUX_OVERHEAD_W = 8.0  # logging, LEDs, margins beyond summed component draws


def kit_for(template_name: str, towed: bool) -> list[tuple[str, str]]:
    if template_name == "tube-hexa-heavy":
        kit = list(HEAVY_KIT)
        if towed:
            kit += HEAVY_TOWED_EXTRA
        return kit
    return list(MINI_KIT)


def kit_mass_kg(kit: list[tuple[str, str]], db) -> float:
    return sum(db.get(cid).mass.q.to("kg").magnitude for _, cid in kit)


def kit_power_w(kit: list[tuple[str, str]], db) -> float:
    total = AUX_OVERHEAD_W
    for _, cid in kit:
        comp = db.get(cid)
        draw = getattr(comp, "power_draw", None)
        if draw is not None:
            total += draw.q.to("W").magnitude
    return total


def kit_cost_usd(kit: list[tuple[str, str]], db) -> float:
    return sum(db.get(cid).cost_usd or 0.0 for _, cid in kit)
