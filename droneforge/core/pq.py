"""ProvQ: a serializable physical quantity carrying units and provenance.

``PQ["g"]`` is the schema-side counterpart of the kernel-side ``Q["g"]``:
an Annotated[ProvQ, ...] whose validator accepts "132 g", (132, "g"),
{"magnitude": 132, "unit": "g", ...} or a ProvQ/Quantity, checks
dimensionality against the declared unit and normalizes to it. A bare
number is rejected (§2.4).
"""

from __future__ import annotations

from typing import Annotated, Any

import pint
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic.functional_validators import BeforeValidator

from droneforge.core.provenance import Provenance
from droneforge.core.units import Quantity, UnitError, _UnitAnn, qty


class ProvQ(BaseModel):
    """value + unit + provenance + source, immutable."""

    model_config = ConfigDict(frozen=True)

    magnitude: float
    unit: str
    provenance: Provenance = Provenance.P0
    source: str | None = None
    uncertainty: float | None = None
    n_samples: int | None = None

    @field_validator("unit")
    @classmethod
    def _unit_parses(cls, v: str) -> str:
        try:
            Quantity(1.0, v)
        except Exception as e:
            raise ValueError(f"unparseable unit {v!r}: {e}") from e
        return v

    @property
    def q(self) -> pint.Quantity:
        return Quantity(self.magnitude, self.unit)

    @property
    def m(self) -> float:
        return self.magnitude

    def to(self, unit: str) -> "ProvQ":
        try:
            converted = self.q.to(unit)
        except pint.DimensionalityError as e:
            raise UnitError(str(e)) from e
        scale = float(converted.magnitude) / self.magnitude if self.magnitude else 1.0
        return ProvQ(
            magnitude=float(converted.magnitude),
            unit=unit,
            provenance=self.provenance,
            source=self.source,
            uncertainty=self.uncertainty * abs(scale) if self.uncertainty is not None else None,
            n_samples=self.n_samples,
        )

    def with_provenance(self, provenance: Provenance, source: str | None = None) -> "ProvQ":
        return ProvQ(
            magnitude=self.magnitude,
            unit=self.unit,
            provenance=provenance,
            source=source if source is not None else self.source,
            uncertainty=self.uncertainty,
            n_samples=self.n_samples,
        )

    def __str__(self) -> str:
        base = f"{self.magnitude:g} {self.unit} [{self.provenance.value}]"
        if self.uncertainty is not None:
            base += f" ±{self.uncertainty:g}"
        return base

    @classmethod
    def coerce(cls, value: Any) -> "ProvQ":
        if isinstance(value, ProvQ):
            return value
        if isinstance(value, dict):
            return cls.model_validate(value)
        if isinstance(value, Quantity):
            return cls(magnitude=float(value.magnitude), unit=str(value.units))
        if isinstance(value, str):
            q = qty(value)
            return cls(magnitude=float(q.magnitude), unit=str(q.units))
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return cls(magnitude=float(value[0]), unit=str(value[1]))
        raise UnitError(
            f"cannot interpret {value!r} as a provenanced quantity; a bare "
            "number needs an explicit unit (write '132 g', not 132)"
        )


def _pq_coercer(declared_unit: str):
    def validate(value: Any) -> ProvQ:
        # raise ValueError so pydantic aggregates it as a field ValidationError
        try:
            return ProvQ.coerce(value).to(declared_unit)
        except UnitError as e:
            raise ValueError(str(e)) from e

    return validate


class PQ:
    """``PQ["g"]`` → Annotated[ProvQ, coerce-and-normalize-to-grams]."""

    def __class_getitem__(cls, unit: str):
        return Annotated[ProvQ, BeforeValidator(_pq_coercer(unit)), _UnitAnn(unit)]
