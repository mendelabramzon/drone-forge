"""Golden anchors: the GeoMag sizing calculator (xlsx) and the GEOMAG-H6
power budget must reproduce within stated tolerance (spec M0 exit criteria)."""

import pytest

from droneforge.core.units import qty
from droneforge.kernels import (
    atmosphere,
    battery,
    endurance,
    magnetics,
    powertrain,
    rotor,
    structure,
)


class TestGeoMagCalculatorAnchor:
    """GeoMag_Drone_BOM.xlsx 'Sizing Calculator' sheet, verbatim values."""

    def test_isa_density_4500m(self):
        rho = atmosphere.isa_density(qty("4500 m"))
        assert rho.magnitude == pytest.approx(0.776782, rel=1e-3)

    def test_full_chain(self):
        rho = atmosphere.isa_density(qty("4500 m"))
        t = rotor.hover_thrust_per_rotor(qty("14.44 kg"), 6)
        assert t.magnitude == pytest.approx(23.6013, rel=1e-4)
        a = rotor.disc_area(qty("28 in"))
        assert a.magnitude == pytest.approx(0.397259, rel=1e-4)
        p_ideal = rotor.ideal_power(t, rho, a).magnitude * 6
        assert p_ideal == pytest.approx(875.70, rel=1e-3)
        p_elec = p_ideal / (0.65 * 0.85)
        assert p_elec == pytest.approx(1584.98, rel=1e-3)
        p_total = p_elec * 1.15 + 60.0
        assert p_total == pytest.approx(1882.72, rel=1e-3)
        t_survey = endurance.survey_endurance(
            qty(976.8 * 0.8, "W*hr"), qty(p_total, "W"), qty("2 min")
        )
        assert t_survey.magnitude == pytest.approx(22.9035, rel=1e-3)


class TestGeomagH6Anchor:
    """GEOMAG-H6 design plan Appendix A / powertrain doc Table 2.1."""

    def test_hover_power_budget(self):
        t = rotor.hover_thrust_per_rotor(qty("13.5 kg"), 6)
        assert t.magnitude == pytest.approx(22.06, rel=1e-3)
        a = rotor.disc_area(qty("26 in"))
        p_ideal = rotor.ideal_power(t, qty("1.225 kg/m^3"), a).magnitude * 6
        p_elec = p_ideal / (0.70 * 0.85 * 0.97) + 60.0
        assert p_elec == pytest.approx(1230.0, rel=0.02)  # doc: ~1,230 W
        assert p_elec / 44.4 == pytest.approx(28.0, rel=0.02)  # doc: ~28 A

    def test_endurance_and_usable_energy(self):
        usable = battery.usable_energy(qty("16 A*hr"), 12, qty("3.7 V"), 0.8)
        assert usable.magnitude == pytest.approx(568.3, rel=1e-3)  # doc: ~570 Wh
        t = usable.magnitude / 1236.0 * 60.0
        assert t == pytest.approx(28.0, rel=0.03)  # doc: ~28 min


class TestStructureAnchors:
    """Airframe doc: O30x27 boom, landing case, formulas."""

    def test_tube_ei(self):
        i = structure.tube_area_moment(qty("30 mm"), qty("27 mm"))
        assert i.magnitude == pytest.approx(1.3673e-8, rel=1e-3)
        # EI ~1.4 kN m^2 at the doc's 90-110 GPa band
        assert 100e9 * i.magnitude == pytest.approx(1400, rel=0.05)

    def test_boom_first_mode_matches_doc_ballpark(self):
        i = structure.tube_area_moment(qty("30 mm"), qty("27 mm"))
        f1 = structure.cantilever_first_mode(
            qty("100 GPa"), i, qty("0.57 m"), qty("0.32 kg"), qty("0.11 kg")
        )
        assert f1.magnitude == pytest.approx(43.0, rel=0.10)  # doc: ~43 Hz

    def test_landing_load_factor(self):
        n = structure.landing_load_factor(qty("1.5 m/s"), qty("40 mm"))
        assert n == pytest.approx(3.9, rel=0.02)  # doc: ~3.9 g

    def test_one_arm_lift_stress_under_5pct_of_capability(self):
        # doc: flight M_root ~25 N*m -> ~28 MPa
        i = structure.tube_area_moment(qty("30 mm"), qty("27 mm"))
        sigma = structure.cantilever_root_stress(
            qty(25 / 0.57, "N"), qty("0.57 m"), qty("30 mm"), i
        )
        assert sigma.to("MPa").magnitude == pytest.approx(27.4, rel=0.05)


class TestMagneticsAnchor:
    def test_dipole_cube_law_500x(self):
        """Design plan: 0.5 m -> 4 m attenuates by ~500x (it's exactly 512)."""
        m = qty("0.157 A*m^2")
        b_05 = magnetics.dipole_field_axial(m, qty("0.5 m")).magnitude
        b_4 = magnetics.dipole_field_axial(m, qty("4 m")).magnitude
        assert b_05 / b_4 == pytest.approx(512.0, rel=1e-6)
        assert b_4 < 0.5  # "<0.4-0.5 nT at 4 m" class


class TestChainConsistency:
    def test_fom_identity_rev_based(self):
        """solve_chain shaft power == ideal/FM at the same point (sqrt(pi/2) form)."""
        c_t = 0.0404
        fom = 0.70
        c_p = rotor.c_p_for_fom(c_t, fom)
        t = qty("22 N")
        rho = qty("1.225 kg/m^3")
        d = qty("26 in")
        p_ideal = rotor.ideal_power(t, rho, rotor.disc_area(d))
        n = rotor.speed_for_thrust(t, rho, c_t, d)
        p_shaft = rotor.prop_shaft_power(n, rho, c_p, d)
        assert p_shaft.magnitude == pytest.approx(
            p_ideal.magnitude / fom, rel=1e-9
        )
        assert rotor.figure_of_merit(c_t, c_p) == pytest.approx(fom, rel=1e-12)

    def test_kt_from_kv(self):
        kt = powertrain.kt_from_kv(qty("125 rpm/V"))
        assert kt.magnitude == pytest.approx(60 / (2 * 3.141592653589793 * 125), rel=1e-9)

    def test_chain_solver_h6_like_point(self):
        c_t = 0.0404
        c_p = rotor.c_p_for_fom(c_t, 0.70)
        pt = powertrain.solve_chain(
            thrust_per_rotor=qty("22 N"), rho=qty("1.225 kg/m^3"),
            prop_diameter=qty("26 in"), c_t=c_t, c_p=c_p,
            kv=qty("125 rpm/V"), r_phase=qty("120 mohm"), i0=qty("0.7 A"),
            esc_efficiency=0.97, ocv_pack=qty("45.6 V"), r_pack=qty("30 mohm"),
            n_rotors=6, aux_power=qty("60 W"), capacity=qty("16 A*hr"),
        )
        assert pt.rotor_speed.magnitude == pytest.approx(2900, rel=0.02)  # doc ~2,900
        assert pt.electrical_power.magnitude == pytest.approx(1230, rel=0.05)
        assert 1.6 <= pt.c_rate <= 1.9  # doc quotes "1.8C" for 28 A / 16 Ah

    def test_infeasible_point_raises(self):
        with pytest.raises(ValueError):
            powertrain.solve_chain(
                thrust_per_rotor=qty("200 N"), rho=qty("1.225 kg/m^3"),
                prop_diameter=qty("26 in"), c_t=0.0404, c_p=0.00926,
                kv=qty("125 rpm/V"), r_phase=qty("120 mohm"), i0=qty("0.7 A"),
                esc_efficiency=0.97, ocv_pack=qty("45.6 V"),
                r_pack=qty("30 mohm"), n_rotors=6, aux_power=qty("60 W"),
            )
