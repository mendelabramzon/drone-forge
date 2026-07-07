"""printed-quad-mini: fully printed airframe, <=2 kg MTOW, FDM process.

Arms are printed cantilevers; the frequency hook sweeps arm height until the
first bending mode clears the 1P/blade-pass dwell bands (small quads really
do fight arm resonance near 1P). Material priors are P0 for CF-PETG.
"""

from __future__ import annotations

import math

from droneforge.core.design import MassItem
from droneforge.core.requirements import RequirementSet
from droneforge.core.units import qty
from droneforge.geometry.api import (
    AirframeTemplate,
    AssemblyStep,
    BoomSpec,
    DfmViolation,
    FramePart,
    SizingContext,
    TemplateFit,
    motor_circle_radius_m,
)
from droneforge.kernels import frequency, structure

# CF-PETG print priors (P0; coupon-test to upgrade)
E_PRINT_PA = 4.0e9
RHO_PRINT = 1250.0  # kg/m^3
SHELL_FILL = 0.60  # effective solid fraction of the arm section
SECTION_I_FACTOR = 0.55  # shelled rectangular section vs solid
SIGMA_ALLOW_PA = 38e6  # with layer-adhesion knockdown

# FDM ruleset (framework defaults; per-printer profiles refine)
FDM_MIN_WALL_MM = 2.0
FDM_MAX_OVERHANG_DEG = 45.0
FDM_MAX_BRIDGE_MM = 30.0

ARM_WIDTH_MM = 12.0
ARM_HEIGHTS_MM = (14.0, 16.0, 18.0, 20.0, 22.0)
HUB_RADIUS_M = 0.045
PLATE_T_MM = 3.5


class PrintedQuadMini(AirframeTemplate):
    name = "printed-quad-mini"
    version = "0.1.0"
    process = "fdm"
    mtow_min_kg = 0.3
    mtow_max_kg = 2.0
    n_rotors_allowed = (4,)
    prop_min_in = 3.0
    prop_max_in = 7.0  # printed-arm family stays a mini (wheelbase <= ~300 mm)

    slots = {
        "motor": "arm tip boss, 4x M3 on 16 mm circle, wire channel in arm",
        "esc": "recessed arm pocket behind motor, airflow slots",
        "battery": "top strap bay between rails, XT60 aft",
        "fc": "30.5x30.5 mm stack posts, soft-mount grommets, arrow forward",
        "gnss": "printed mast boss aft, 2x M2",
    }

    def frame_mass_prior_kg(self, mtow_kg: float, n_rotors: int, prop_d_m: float) -> float:
        return 0.16 * mtow_kg

    def size(self, ctx: SizingContext, reqs: RequirementSet, db) -> TemplateFit:
        prop_d = ctx.prop.diameter.q.to("m").magnitude
        r_circle = motor_circle_radius_m(prop_d, 4)
        arm_len = r_circle - HUB_RADIUS_M
        dfm: list[DfmViolation] = []
        notes: list[str] = []

        excl = float(reqs.value("REQ-STR-001"))
        bands = frequency.exclusion_bands(ctx.hover_1p_hz, ctx.prop.blades, excl)

        chosen: BoomSpec | None = None
        chosen_h = ARM_HEIGHTS_MM[0]
        best: BoomSpec | None = None
        best_h = ARM_HEIGHTS_MM[0]
        for h_mm in ARM_HEIGHTS_MM:
            w, h = ARM_WIDTH_MM / 1000.0, h_mm / 1000.0
            i_sec = SECTION_I_FACTOR * w * h**3 / 12.0
            m_arm = w * h * SHELL_FILL * arm_len * RHO_PRINT
            f1 = structure.cantilever_first_mode(
                qty(E_PRINT_PA, "Pa"), qty(i_sec, "m^4"), qty(arm_len, "m"),
                qty(ctx.tip_mass_kg(), "kg"), qty(m_arm, "kg"),
            ).magnitude
            m_root = ctx.t_max_per_rotor_n * arm_len
            sf = SIGMA_ALLOW_PA / (m_root * (h / 2.0) / i_sec)
            spec = BoomSpec(
                kind="printed", count=4, length_m=arm_len,
                tip_mass_kg=ctx.tip_mass_kg(), mass_each_kg=m_arm,
                f1_hz=f1, stress_sf=sf,
                tip_deflection_mm=structure.cantilever_tip_deflection(
                    qty(ctx.t_max_per_rotor_n, "N"), qty(arm_len, "m"),
                    qty(E_PRINT_PA, "Pa"), qty(i_sec, "m^4"),
                ).to("mm").magnitude,
                section_note=(
                    f"printed arm {ARM_WIDTH_MM:.0f}x{h_mm:.0f} mm: "
                    f"f1 {f1:.0f} Hz, SF {sf:.1f}"
                ),
            )
            if sf >= 2.0:  # printed parts carry a bigger knockdown
                if best is None or f1 > best.f1_hz:
                    best, best_h = spec, h_mm
                if frequency.check_mode(f1, bands).ok:
                    chosen, chosen_h = spec, h_mm
                    break

        if chosen is None:
            if best is None:
                raise ValueError(
                    f"{self.name}: no arm section carries T_max "
                    f"{ctx.t_max_per_rotor_n:.0f} N at {arm_len*1000:.0f} mm"
                )
            chosen, chosen_h = best, best_h
            worst = frequency.check_mode(chosen.f1_hz, bands)
            dfm.append(
                DfmViolation(
                    rule="frequency-placement",
                    detail=(
                        f"arm f1 {chosen.f1_hz:.0f} Hz inside '{worst.worst_band}' "
                        f"(margin {worst.worst_margin:+.0%}); change prop or arm section"
                    ),
                )
            )
        notes.append(chosen.section_note)

        if ARM_WIDTH_MM / 2.0 < FDM_MIN_WALL_MM:
            dfm.append(DfmViolation("fdm-min-wall", "arm shell below 2.0 mm"))

        wheelbase = 2.0 * r_circle * 1000.0
        frame_mass = self._frame_mass_kg(chosen, wheelbase)
        params = {
            "n_rotors": 4,
            "motor_circle_radius_mm": round(r_circle * 1000.0, 1),
            "arm_length_mm": round(arm_len * 1000.0, 1),
            "arm_section_mm": f"{ARM_WIDTH_MM:.0f}x{chosen_h:.0f}",
            "arm_f1_hz": round(chosen.f1_hz, 1),
            "plate_thickness_mm": PLATE_T_MM,
            "hub_radius_mm": HUB_RADIUS_M * 1000.0,
            "gear_height_mm": 40.0,
            "material": "CF-PETG",
        }
        return TemplateFit(
            params=params, frame_mass_kg=frame_mass, boom=chosen,
            wheelbase_mm=wheelbase, hub_radius_mm=HUB_RADIUS_M * 1000.0,
            dfm=dfm, notes=notes,
        )

    def _frame_mass_kg(self, arm: BoomSpec, wheelbase_mm: float) -> float:
        arms = 4 * arm.mass_each_kg
        side = 2 * HUB_RADIUS_M
        plate = side * side * (PLATE_T_MM / 1000.0) * RHO_PRINT * 0.7
        hardware = 0.030  # stack bolts, straps, grommets, feet
        return arms + 2 * plate + hardware

    def layout(self, fit: TemplateFit, ctx: SizingContext, extra_items: list[MassItem]) -> list[MassItem]:
        items: list[MassItem] = list(extra_items)
        r = fit.params["motor_circle_radius_mm"]
        for k in range(4):
            a = math.pi / 4.0 + k * math.pi / 2.0  # X quad
            x, y = r * math.cos(a), r * math.sin(a)
            items += [
                MassItem(name=f"motor-{k+1}", mass=ctx.motor.mass,
                         x=qty(x, "mm"), y=qty(y, "mm"), z=qty(0, "mm"),
                         category="propulsion"),
                MassItem(name=f"prop-{k+1}", mass=ctx.prop.mass,
                         x=qty(x, "mm"), y=qty(y, "mm"), z=qty(-8, "mm"),
                         category="propulsion"),
                MassItem(name=f"esc-{k+1}", mass=ctx.esc.mass,
                         x=qty(x * 0.75, "mm"), y=qty(y * 0.75, "mm"), z=qty(4, "mm"),
                         category="propulsion"),
                MassItem(name=f"arm-{k+1}", mass=qty(fit.boom.mass_each_kg * 1000.0, "g"),
                         x=qty(x * 0.55, "mm"), y=qty(y * 0.55, "mm"), z=qty(2, "mm"),
                         category="structure"),
            ]
        frame_rest = (fit.frame_mass_kg - 4 * fit.boom.mass_each_kg) * 1000.0
        items += [
            MassItem(name="plates+hardware", mass=qty(frame_rest, "g"),
                     x=qty(0, "mm"), y=qty(0, "mm"), z=qty(5, "mm"),
                     category="structure"),
            MassItem(name=f"battery x{ctx.battery_series}",
                     mass=qty(ctx.battery_total_mass_g(), "g"),
                     x=qty(0, "mm"), y=qty(0, "mm"), z=qty(-18, "mm"),
                     category="power"),
        ]
        return items

    def frame_parts(self, fit: TemplateFit, ctx: SizingContext) -> list[FramePart]:
        return [
            FramePart("arm", 4, "fdm", "CF-PETG", fit.boom.mass_each_kg * 1000.0,
                      "print flat, seam on underside, 6 walls; motor boss up"),
            FramePart("top plate", 1, "fdm", "CF-PETG",
                      (fit.frame_mass_kg - 4 * fit.boom.mass_each_kg) * 500.0 - 15.0,
                      "battery rails integrated"),
            FramePart("bottom plate", 1, "fdm", "CF-PETG",
                      (fit.frame_mass_kg - 4 * fit.boom.mass_each_kg) * 500.0 - 15.0,
                      "arm sockets keyed; 45 deg chamfers, no supports"),
            FramePart("gnss mast + feet kit", 1, "fdm", "TPU/PETG", 30.0, ""),
        ]

    def assembly_graph(self, fit: TemplateFit, ctx: SizingContext) -> list[AssemblyStep]:
        tq_m3 = "M3: 0.8 N*m"
        return [
            AssemblyStep(1, "Arms into bottom plate", ["arm x4", "bottom plate"],
                         ["M3x12 x8"], ["hex 2.5"], tq_m3,
                         "Keyed sockets; arms seat flush before torquing.",
                         [f"arm-{i+1}" for i in range(4)]),
            AssemblyStep(2, "Motors on arm tips", [f"{ctx.motor.mpn} x4"],
                         ["M3x8 x16"], ["hex 2.0", "torque driver"], tq_m3,
                         "Wires through arm channel.",
                         [f"motor-{i+1}" for i in range(4)]),
            AssemblyStep(3, "ESCs in arm pockets", [f"{ctx.esc.mpn} x4"],
                         ["zip x4"], [], "",
                         "Phase leads short; DC pair twisted to hub.",
                         [f"esc-{i+1}" for i in range(4)]),
            AssemblyStep(4, "FC stack", ["FC + soft-mount grommets"],
                         ["M3 stack bolts x4"], ["hex 2.0"], "finger-tight + nylock",
                         "Arrow forward; grommets uncompressed.",
                         []),
            AssemblyStep(5, "Top plate + battery bay", ["top plate"],
                         ["M3x12 x8"], ["hex 2.5"], tq_m3, "",
                         ["plates+hardware"]),
            AssemblyStep(6, "Radio + GNSS", ["RC rx", "GNSS on mast"],
                         ["M2x6 x2"], ["hex 1.5"], "",
                         "Antennas clear of power leads.",
                         []),
            AssemblyStep(7, "Battery + strap", [ctx.battery.mpn], ["strap"], [], "",
                         "CG check: pack position per layout sheet.",
                         ["battery"]),
            AssemblyStep(8, "Props + preflight", [f"{ctx.prop.mpn} x4"],
                         ["prop nuts x4"], ["8 mm socket"], "prop: 1.0 N*m",
                         "Motor order/direction per param sheet; then bench card B1.",
                         [f"prop-{i+1}" for i in range(4)]),
        ]
