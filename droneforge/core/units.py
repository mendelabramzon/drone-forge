"""Unit layer (§2.4: units or it doesn't compile).

Single application-wide pint registry. Physical quantities cross every public
API as pint Quantities; a bare float for a physical quantity raises UnitError.
Kernels declare units in their signatures via ``Q["kg"]`` annotations and are
wrapped with @unit_checked, which

  * rejects non-Quantity arguments for Quantity-annotated parameters,
  * converts arguments to the declared units (dimensionality check), and
  * converts the return value to the declared return unit.

Inside a kernel, arguments are therefore guaranteed to be in the declared
units, so implementations may safely drop to magnitudes for speed.
"""

from __future__ import annotations

import functools
import inspect
import re
from typing import Annotated, Any, get_args, get_origin, get_type_hints

import pint

ureg = pint.UnitRegistry()
pint.set_application_registry(ureg)

# Datasheet thrust tables are quoted in gram-force.
try:
    ureg.Unit("gf")
except Exception:  # pragma: no cover - depends on pint version
    ureg.define("gram_force = gram * g_0 = gf")

Quantity = ureg.Quantity


class UnitError(TypeError):
    """A physical quantity was passed without units, or with wrong dimensions."""


_NUM_UNIT = re.compile(
    r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s+(.+?)\s*$"
)


def _parse_quantity_str(value: str) -> "pint.Quantity":
    """Parse '<number> <unit>' via the two-arg constructor so offset units
    ('155 degC') work; fall back to expression parsing for anything else."""
    m = _NUM_UNIT.match(value)
    if m:
        try:
            return Quantity(float(m.group(1)), m.group(2))
        except Exception as e:
            raise UnitError(f"cannot parse quantity string {value!r}: {e}") from e
    try:
        parsed = ureg(value)
    except Exception as e:
        raise UnitError(f"cannot parse quantity string {value!r}: {e}") from e
    if not isinstance(parsed, Quantity):
        parsed = Quantity(parsed, "dimensionless")
    return parsed


def qty(value: Any, unit: str | None = None) -> pint.Quantity:
    """Coerce ``value`` into a pint Quantity, optionally converting to ``unit``.

    Accepts a Quantity, a string like ``"800 g"``, a ``(magnitude, unit)``
    pair, or a bare number *only* when ``unit`` is given explicitly.
    """
    if isinstance(value, Quantity):
        q = value
    elif isinstance(value, str):
        q = _parse_quantity_str(value)
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        q = Quantity(float(value[0]), str(value[1]))
    elif isinstance(value, (int, float)) and unit is not None:
        q = Quantity(float(value), unit)
    else:
        raise UnitError(
            f"cannot interpret {value!r} as a physical quantity; "
            "pass a pint Quantity, '<value> <unit>' string, or (value, unit)"
        )
    if unit is not None:
        try:
            q = q.to(unit)
        except pint.DimensionalityError as e:
            raise UnitError(str(e)) from e
    return q


class _UnitAnn:
    """Annotation metadata carrying a declared unit."""

    __slots__ = ("unit",)

    def __init__(self, unit: str) -> None:
        self.unit = str(unit)

    def __repr__(self) -> str:  # pragma: no cover
        return f"Unit({self.unit!r})"


# Public alias so schemas can write Annotated[..., Unit("rpm/V")].
Unit = _UnitAnn


class Q:
    """``Q["kg"]`` → Annotated[Quantity, Unit("kg")] for kernel signatures."""

    def __class_getitem__(cls, unit: str):
        return Annotated[Quantity, _UnitAnn(unit)]


def _unit_of(hint) -> str | None:
    """Extract a declared unit from Q[...] or Optional[Q[...]] annotations."""
    origin = get_origin(hint)
    if origin is Annotated:
        args = get_args(hint)
        if args and args[0] in (Quantity, pint.Quantity):
            for meta in args[1:]:
                if isinstance(meta, _UnitAnn):
                    return meta.unit
        return None
    if origin is not None and str(origin) in ("typing.Union", "<class 'types.UnionType'>"):
        for arm in get_args(hint):
            unit = _unit_of(arm)
            if unit is not None:
                return unit
    return None


def _declared_units(fn) -> dict[str, str]:
    hints = get_type_hints(fn, include_extras=True)
    out: dict[str, str] = {}
    for name, hint in hints.items():
        unit = _unit_of(hint)
        if unit is not None:
            out[name] = unit
    return out


def unit_checked(fn):
    """Enforce Q[...] annotations at call time (see module docstring)."""
    units = _declared_units(fn)
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        for name, declared in units.items():
            if name == "return" or name not in bound.arguments:
                continue
            val = bound.arguments[name]
            if val is None:
                continue
            if not isinstance(val, Quantity):
                raise UnitError(
                    f"{fn.__qualname__}: parameter '{name}' expects a quantity "
                    f"in [{declared}]; got bare {type(val).__name__} {val!r}"
                )
            try:
                bound.arguments[name] = val.to(declared)
            except pint.DimensionalityError as e:
                raise UnitError(
                    f"{fn.__qualname__}: parameter '{name}' expects [{declared}]; {e}"
                ) from e
        result = fn(*bound.args, **bound.kwargs)
        if "return" in units:
            if not isinstance(result, Quantity):
                raise UnitError(
                    f"{fn.__qualname__} must return a Quantity in [{units['return']}]"
                )
            result = result.to(units["return"])
        return result

    wrapper.__df_units__ = units
    return wrapper
