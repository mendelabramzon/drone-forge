import pytest

from droneforge.core.pq import PQ, ProvQ
from droneforge.core.provenance import Provenance, weakest
from droneforge.core.units import Q, Quantity, UnitError, qty, unit_checked
from pydantic import BaseModel


def test_qty_parses_strings():
    assert qty("800 g").to("kg").magnitude == pytest.approx(0.8)
    assert qty("10 m/s").magnitude == 10
    assert qty("-15 degC").to("K").magnitude == pytest.approx(258.15)
    assert qty("22 Ah").to("mAh").magnitude == pytest.approx(22000)
    assert qty("125 rpm/V").magnitude == 125


def test_bare_float_is_a_type_error():
    @unit_checked
    def f(m: Q["kg"]) -> Q["N"]:
        return Quantity(m.magnitude * 9.80665, "N")

    with pytest.raises(UnitError):
        f(1.5)
    assert f(qty("1500 g")).magnitude == pytest.approx(14.71, rel=1e-3)


def test_unit_checked_converts_and_rejects_dimension_mismatch():
    @unit_checked
    def f(v: Q["m/s"]) -> Q["km/hr"]:
        return Quantity(v.magnitude * 3.6, "km/hr")

    assert f(qty("36 km/hr")).magnitude == pytest.approx(36)
    with pytest.raises(UnitError):
        f(qty("5 kg"))


def test_provq_roundtrip_and_normalization():
    class M(BaseModel):
        mass: PQ["g"]

    m = M(mass="1.5 kg")
    assert m.mass.magnitude == pytest.approx(1500)
    assert m.mass.unit == "g"
    m2 = M.model_validate_json(m.model_dump_json())
    assert m2.mass.q == m.mass.q
    with pytest.raises(Exception):
        M(mass=1500)  # bare number rejected
    with pytest.raises(Exception):
        M(mass="15 volt")  # wrong dimension


def test_provenance_ordering():
    assert weakest(Provenance.P2, Provenance.P0, Provenance.P3) is Provenance.P0
    assert Provenance.P2.at_least(Provenance.P1)
    assert not Provenance.P0.at_least(Provenance.P2)
