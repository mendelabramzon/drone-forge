import numpy as np
import pytest

from droneforge.core.units import Quantity, qty
from droneforge.kernels import battery, endurance, frequency, massprops, thermal


def test_ocv_interpolation_monotone():
    v20 = battery.ocv_per_cell(0.2)
    v50 = battery.ocv_per_cell(0.5)
    v80 = battery.ocv_per_cell(0.8)
    assert v20 < v50 < v80
    assert battery.ocv_per_cell(1.0) == pytest.approx(4.2)
    with pytest.raises(ValueError):
        battery.ocv_per_cell(1.2)


def test_sag_floor_margin_sign():
    ok = battery.sag_floor_margin(
        0.2, 12, qty("100 A"), qty("30 mohm"), qty("3.3 V")
    )
    bad = battery.sag_floor_margin(
        0.2, 12, qty("400 A"), qty("30 mohm"), qty("3.3 V")
    )
    assert ok.magnitude > bad.magnitude


def test_mission_endurance_segments():
    t, ledger = endurance.mission_endurance(
        500.0,
        [
            endurance.Segment("climb", 2000.0, 1.0),
            endurance.Segment("survey", 1000.0, None),
            endurance.Segment("rtl", 1500.0, 2.0),
        ],
    )
    used_fixed = 2000 / 60 + 1500 * 2 / 60
    assert t == pytest.approx((500 - used_fixed) / 1000 * 60)
    assert len(ledger) == 3
    with pytest.raises(ValueError):
        endurance.mission_endurance(1.0, [endurance.Segment("s", 6000.0, None),
                                          endurance.Segment("c", 6000.0, 10.0)])


def test_exclusion_bands_and_margins():
    bands = frequency.exclusion_bands(48.0, 2, 0.15)
    assert bands[0].lo_hz == pytest.approx(40.8)
    assert bands[0].hi_hz == pytest.approx(55.2)
    assert bands[1].lo_hz == pytest.approx(81.6)
    inside = frequency.check_mode(43.0, bands)
    assert not inside.ok and inside.worst_band == "1P hover dwell"
    below = frequency.check_mode(38.0, bands)
    assert below.ok
    above = frequency.check_mode(60.0, bands)
    assert above.ok and above.worst_margin < 0.10  # tight gap between bands


def test_notch_plan_harmonics():
    plan = frequency.notch_plan(57.8, 2)
    assert plan["INS_HNTCH_FREQ"] == 57.8
    assert plan["INS_HNTCH_HMNCS"] == 3  # 1P + 2P
    assert frequency.notch_plan(50.0, 3)["INS_HNTCH_HMNCS"] == 5  # 1P + 3P


def test_massprops_two_point_dumbbell():
    m = Quantity(np.array([1.0, 1.0]), "kg")
    r = Quantity(np.array([[0.5, 0, 0], [-0.5, 0, 0]]), "m")
    total, cg, inertia = massprops.mass_properties(m, r)
    assert total.magnitude == pytest.approx(2.0)
    assert np.allclose(cg.magnitude, 0.0)
    i = inertia.magnitude
    assert i[1, 1] == pytest.approx(0.5)  # 2 * m r^2
    assert i[2, 2] == pytest.approx(0.5)
    assert i[0, 0] == pytest.approx(0.0, abs=1e-12)


def test_thermal_steady_state():
    t = thermal.steady_state_temp(qty("313.15 K"), qty("10 W"), qty("2.5 delta_degC/W"))
    assert t.magnitude == pytest.approx(338.15)
    margin = thermal.temp_margin(qty("373.15 K"), t)
    assert margin.magnitude == pytest.approx(35.0)
