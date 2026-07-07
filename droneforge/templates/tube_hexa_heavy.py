"""tube-hexa-heavy: printed/CNC joints + carbon tubes, 5-25 kg (the GEOMAG-H6 pattern).

Geometry rules, mass priors and load cases are calibrated to the H6 airframe
doc (Table 2.3 mass ledger, LC1-LC7, O30x27 baseline boom). Priors are P0
until a build weighs in through L8.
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
    CutItem,
    DfmViolation,
    FramePart,
    SizingContext,
    TemplateFit,
    motor_circle_radius_m,
)
from droneforge.kernels import frequency, structure

G0 = 9.80665


class TubeHexaHeavy(AirframeTemplate):
    name = "tube-hexa-heavy"
    version = "0.1.0"
    process = "cnc-joints + carbon tubes + sls/fdm secondary"
    mtow_min_kg = 5.0
    mtow_max_kg = 25.0
    n_rotors_allowed = (6, 8)
    prop_min_in = 14.0
    prop_max_in = 32.0

    HUB_RADIUS_M = 0.16  # boom clamp plane offset from center (H6: R 0.73, exposed 0.57)
    MIN_TUBE_OD_MM = 20.0
    STRESS_SF_MIN = 1.5  # limit->ultimate factor on the one-arm-lift case
    ONE_ARM_LIFT = True  # LC6 is the boom sizing case (3x flight moment)

    slots = {
        "motor": "top of boom tip mount, 4x M3 on 16/19 mm circle, wires aft",
        "esc": "under motor mount in prop wash, zip-plate, DC pair enters boom",
        "battery": "between center plates, strap bay, connector aft",
        "fc": "top plate center, elastomer IMU island, arrow forward",
        "gnss": "mast above top plate, >=150 mm from power runs",
        "payload_towed": "gimbal ring hardpoint at CG, elastomer isolator + load cell",
        "payload_mounted": "under-slung rail below battery bay",
    }

    # -- priors ---------------------------------------------------------------

    def frame_mass_prior_kg(self, mtow_kg: float, n_rotors: int, prop_d_m: float) -> float:
        # H6 Table 2.3: 2.30 kg of 13.5 kg MTOW
        return 0.17 * mtow_kg

    # -- sizing ----------------------------------------------------------------

    def size(self, ctx: SizingContext, reqs: RequirementSet, db) -> TemplateFit:
        prop_d = ctx.prop.diameter.q.to("m").magnitude
        r_circle = motor_circle_radius_m(prop_d, ctx.n_rotors)
        boom_len = r_circle - self.HUB_RADIUS_M
        dfm: list[DfmViolation] = []
        notes: list[str] = []

        excl = float(reqs.value("REQ-STR-001"))
        bands = frequency.exclusion_bands(ctx.hover_1p_hz, ctx.prop.blades, excl)

        tubes = [
            t for t in db.all("tube")
            if t.outer_diameter.q.to("mm").magnitude >= self.MIN_TUBE_OD_MM
        ]
        tubes.sort(key=lambda t: t.linear_mass.q.to("kg/m").magnitude)

        chosen = None
        fallback = None
        for t in tubes:
            od = t.outer_diameter.q.to("m")
            id_ = t.inner_diameter.q.to("m")
            e = t.e_axial.q.to("Pa")
            i = structure.tube_area_moment(od, id_)
            m_boom = t.linear_mass.q.to("kg/m").magnitude * boom_len
            f1 = structure.cantilever_first_mode(
                e, i, qty(boom_len, "m"), qty(ctx.tip_mass_kg(), "kg"), qty(m_boom, "kg")
            ).magnitude
            # LC6 one-arm lift: full weight at one boom tip (H6 boom sizing case)
            m_lc6 = ctx.mtow_kg * G0 * boom_len
            sigma = m_lc6 * (od.magnitude / 2.0) / i.magnitude
            sf = t.sigma_allow.q.to("Pa").magnitude / sigma
            defl = structure.cantilever_tip_deflection(
                qty(ctx.t_max_per_rotor_n, "N"), qty(boom_len, "m"), e, i
            ).to("mm").magnitude
            placement = frequency.check_mode(f1, bands)
            spec = BoomSpec(
                kind="tube", count=ctx.n_rotors, length_m=boom_len,
                tip_mass_kg=ctx.tip_mass_kg(), tube_id=t.id,
                mass_each_kg=m_boom, f1_hz=f1, stress_sf=sf,
                tip_deflection_mm=defl,
                section_note=f"{t.mpn}: f1 {f1:.1f} Hz, SF {sf:.1f}, tip defl {defl:.1f} mm",
            )
            if sf >= self.STRESS_SF_MIN:
                if fallback is None or f1 > fallback.f1_hz:
                    fallback = spec
                if placement.ok:
                    chosen = spec
                    break

        if chosen is None:
            if fallback is None:
                raise ValueError(
                    f"{self.name}: no tube stock carries the one-arm-lift case at "
                    f"MTOW {ctx.mtow_kg:.1f} kg, boom {boom_len:.2f} m"
                )
            chosen = fallback
            worst = frequency.check_mode(chosen.f1_hz, bands)
            dfm.append(
                DfmViolation(
                    rule="frequency-placement",
                    detail=(
                        f"no stock tube clears exclusion bands: best f1 "
                        f"{chosen.f1_hz:.1f} Hz sits in '{worst.worst_band}' "
                        f"(margin {worst.worst_margin:+.0%}); add stiffer stock, "
                        f"shorten boom, or change prop diameter"
                    ),
                )
            )
        notes.append(chosen.section_note)

        gear_h = 0.35 if ctx.towed_payload else 0.25
        frame_mass = self._frame_mass_kg(ctx, chosen, gear_h)
        wheelbase = 2.0 * r_circle * 1000.0

        params = {
            "n_rotors": ctx.n_rotors,
            "motor_circle_radius_mm": round(r_circle * 1000.0, 1),
            "boom_length_mm": round(boom_len * 1000.0, 1),
            "boom_tube": chosen.tube_id,
            "hub_radius_mm": self.HUB_RADIUS_M * 1000.0,
            "gear_height_mm": gear_h * 1000.0,
            "plate_span_mm": round(self.HUB_RADIUS_M * 2000.0 * 1.05, 0),
            "fold": "arms swing aft" if ctx.mtow_kg > 9 else "rigid",
        }
        return TemplateFit(
            params=params, frame_mass_kg=frame_mass, boom=chosen,
            wheelbase_mm=wheelbase, hub_radius_mm=self.HUB_RADIUS_M * 1000.0,
            dfm=dfm, notes=notes,
        )

    def _frame_mass_kg(self, ctx: SizingContext, boom: BoomSpec, gear_h: float) -> float:
        booms = boom.count * boom.mass_each_kg
        clamps = 0.035 * ctx.n_rotors  # CNC 7075 hinge+clamp, H6: 6x0.035
        mounts = 0.025 * ctx.n_rotors  # CNC 6061 motor mounts w/ ESC pad
        stack = 0.041 * ctx.mtow_kg  # sandwich plates + spacers (0.55 @ 13.5)
        canopy = 0.013 * ctx.mtow_kg  # 0.18 @ 13.5
        gear = max(0.026 * ctx.mtow_kg * (gear_h / 0.35), 0.15)
        misc = 0.10  # fasteners, bonding, sealing
        return booms + clamps + mounts + stack + canopy + gear + misc

    # -- layout ------------------------------------------------------------------

    def layout(self, fit: TemplateFit, ctx: SizingContext, extra_items: list[MassItem]) -> list[MassItem]:
        items: list[MassItem] = list(extra_items)
        r = fit.params["motor_circle_radius_mm"]
        n = ctx.n_rotors
        m_motor = ctx.motor.mass.q.to("g").magnitude
        m_esc = ctx.esc.mass.q.to("g").magnitude
        m_prop = ctx.prop.mass.q.to("g").magnitude
        boom = fit.boom
        for k in range(n):
            a = 2.0 * math.pi * k / n + math.pi / n  # H6: booms between body axes
            x, y = r * math.cos(a), r * math.sin(a)
            items += [
                MassItem(name=f"motor-{k+1}", mass=qty(m_motor, "g"),
                         x=qty(x, "mm"), y=qty(y, "mm"), z=qty(0, "mm"),
                         category="propulsion"),
                MassItem(name=f"prop-{k+1}", mass=qty(m_prop, "g"),
                         x=qty(x, "mm"), y=qty(y, "mm"), z=qty(-15, "mm"),
                         category="propulsion"),
                MassItem(name=f"esc-{k+1}", mass=qty(m_esc, "g"),
                         x=qty(x * 0.92, "mm"), y=qty(y * 0.92, "mm"), z=qty(18, "mm"),
                         category="propulsion"),
            ]
            bx = (fit.hub_radius_mm + r) / 2.0
            items.append(
                MassItem(name=f"boom-{k+1}", mass=qty(boom.mass_each_kg * 1000.0, "g"),
                         x=qty(bx * math.cos(a), "mm"), y=qty(bx * math.sin(a), "mm"),
                         z=qty(8, "mm"), category="structure")
            )
        frame_rest = (fit.frame_mass_kg - boom.count * boom.mass_each_kg) * 1000.0
        items += [
            MassItem(name="center-stack+gear+canopy", mass=qty(frame_rest, "g"),
                     x=qty(0, "mm"), y=qty(0, "mm"), z=qty(45, "mm"),
                     category="structure"),
            MassItem(name=f"battery x{ctx.battery_series}",
                     mass=qty(ctx.battery_total_mass_g(), "g"),
                     x=qty(0, "mm"), y=qty(0, "mm"), z=qty(40, "mm"),
                     category="power"),
        ]
        return items

    # -- build outputs -------------------------------------------------------------

    def frame_parts(self, fit: TemplateFit, ctx: SizingContext) -> list[FramePart]:
        n = ctx.n_rotors
        boom = fit.boom
        return [
            FramePart("boom tube", n, "tube-cut", boom.tube_id or "CF tube",
                      boom.mass_each_kg * 1000.0,
                      f"cut {fit.params['boom_length_mm']:.0f} mm + bonded clamp plugs"),
            FramePart("boom clamp + fold hinge", n, "cnc", "7075-T6 hard-anodized", 35.0,
                      "internal bonded plug carries clamp pressure; hard stop +/-0.1 deg"),
            FramePart("motor mount + ESC pad", n, "cnc", "6061-T6", 25.0,
                      "in prop wash; no steel screws near magnet ring"),
            FramePart("center plate", 2, "waterjet", "CFRP sandwich 1.0 mm faces / 8 mm core",
                      0.041 * ctx.mtow_kg * 500.0, "potted inserts at every bolt"),
            FramePart("landing gear leg", 4, "tube-cut", "tube.cf.16x14",
                      max(0.026 * ctx.mtow_kg, 0.15) * 250.0,
                      f"height {fit.params['gear_height_mm']:.0f} mm, replaceable crush feet"),
            FramePart("canopy", 1, "sls", "PA12 (non-structural)", 0.013 * ctx.mtow_kg * 1000.0,
                      "gasketed, ESD bleed to structure ground"),
        ]

    def assembly_graph(self, fit: TemplateFit, ctx: SizingContext) -> list[AssemblyStep]:
        n = ctx.n_rotors
        tq_m3 = "M3: 1.2 N*m (thread-locker)"
        tq_m4 = "M4: 2.8 N*m (thread-locker)"
        return [
            AssemblyStep(1, "Center stack", ["center plate x2", "spacers", "potted inserts"],
                         ["M4x12 A4 x12"], ["hex 3.0", "torque driver"], tq_m4,
                         "Battery bay between plates; check insert seating before bolting.",
                         ["center-stack+gear+canopy"]),
            AssemblyStep(2, "Boom clamps to stack", [f"boom clamp x{n}"],
                         [f"M4x16 A4 x{2*n}"], ["hex 3.0", "torque driver"], tq_m4,
                         "Hinges aft for fold; do not final-torque until step 4 alignment.",
                         []),
            AssemblyStep(3, "Bond clamp plugs into booms", [f"boom tube x{n}", "internal plugs"],
                         [], ["epoxy", "abrade+solvent prep"], "",
                         "Shear bond, overlap >= 10x wall; witness coupon per session.",
                         [f"boom-{i+1}" for i in range(n)]),
            AssemblyStep(4, "Booms into clamps, align", [f"boom tube x{n}"],
                         [], ["alignment gauge"], "",
                         "Prop planes parallel within 1 deg; then final-torque clamps.",
                         [f"boom-{i+1}" for i in range(n)]),
            AssemblyStep(5, "Motor mounts + motors", [f"motor mount x{n}", f"{ctx.motor.mpn} x{n}"],
                         [f"M3x8 Ti x{4*n}"], ["hex 2.5", "torque driver"], tq_m3,
                         "Wires exit aft along boom; torque-paint every fastener.",
                         [f"motor-{i+1}" for i in range(n)]),
            AssemblyStep(6, "ESCs under motors", [f"{ctx.esc.mpn} x{n}"],
                         ["zip plate", "silicone pad"], [], "",
                         "Short phase leads flat against boom; DC pair twisted ~1 turn/50 mm.",
                         [f"esc-{i+1}" for i in range(n)]),
            AssemblyStep(7, "Landing gear", ["gear leg x4", "crush feet x4"],
                         ["M4x16 A4 x8"], ["hex 3.0"], tq_m4,
                         "Feet replaceable; check tip-over angle > 45 deg with worst CG.",
                         []),
            AssemblyStep(8, "Harness runs", ["PDB", "battery leads", "ESC feeds"],
                         [], ["crimper (gas-tight)", "loop-area ledger sheet"], "",
                         "Twisted pairs per harness sheet; equal dressing on all arms.",
                         []),
            AssemblyStep(9, "Avionics island", ["FC on elastomer island", "GNSS mast", "radios"],
                         ["M3x6 nylon x8"], ["hex 2.5"], "",
                         "IMU island f_n 12-15 Hz; service loops so cables don't short-circuit isolators.",
                         []),
            AssemblyStep(10, "Battery + connectors", [ctx.battery.mpn],
                          ["strap x2", "AS150U"], [], "",
                          "Keyed connectors; balance leads never flown connected.",
                          ["battery"]),
            AssemblyStep(11, "Props on, canopy on", [f"{ctx.prop.mpn} x{n}", "canopy"],
                          [f"prop bolts x{2*n}"], ["torque driver"], "prop: per vendor card",
                          "Matched balanced pairs; any impact retires the prop.",
                          [f"prop-{i+1}" for i in range(n)]),
            AssemblyStep(12, "ATP: weigh & balance", [],
                          [], ["scale", "CG jig", "fold gauge"], "",
                          "CG within +/-5 mm of ledger; fold repeatability; torque-stripe audit.",
                          []),
        ]

    def cutlist(self, fit: TemplateFit, ctx: SizingContext) -> list[CutItem]:
        gear_len = fit.params["gear_height_mm"] * 1.15
        return [
            CutItem("boom", fit.boom.tube_id, fit.params["boom_length_mm"], ctx.n_rotors),
            CutItem("gear leg", "tube.cf.16x14", round(gear_len, 0), 4),
        ]
