from droneforge.templates.printed_quad_mini import PrintedQuadMini
from droneforge.templates.tube_hexa_heavy import TubeHexaHeavy

REGISTRY = {
    t.name: t
    for t in (PrintedQuadMini(), TubeHexaHeavy())
}


def get_template(name: str):
    try:
        return REGISTRY[name]
    except KeyError:
        raise KeyError(
            f"unknown template '{name}'; available: {sorted(REGISTRY)}"
        ) from None


def templates_for(mtow_kg: float, n_rotors: int, preferred: str | None = None):
    if preferred is not None:
        return [get_template(preferred)]
    return [t for t in REGISTRY.values() if t.fits(mtow_kg, n_rotors)]
