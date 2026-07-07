# Template SDK — adding an airframe family

A template is a parametric airframe family: sizing rules, part slots, DFM
rules, an assembly graph, and physics hooks. The two shipped templates are
the reference implementations:

- `droneforge/templates/printed_quad_mini.py` — FDM quad, ≤2 kg, 3–7″ props
- `droneforge/templates/tube_hexa_heavy.py` — CNC + carbon-tube hexa/octa,
  5–25 kg, 14–32″ props

The 2–5 kg mid class has no template yet — that gap is the natural first
third-party template (spec M5 exit criterion).

## The contract (`droneforge/geometry/api.py`)

Subclass `AirframeTemplate` and register it in
`droneforge/templates/__init__.py::REGISTRY`. Class attributes declare the
envelope the search engine filters on:

```python
class MyTemplate(AirframeTemplate):
    name = "plate-quad-mid"       # stable id; lands in design.json + lock
    version = "0.1.0"             # bump when emitted geometry changes
    process = "cnc-plate + fdm"
    mtow_min_kg, mtow_max_kg = 2.0, 5.0
    n_rotors_allowed = (4,)
    prop_min_in, prop_max_in = 9.0, 15.0
```

Five hooks, called in this order:

### 1. `frame_mass_prior_kg(mtow_kg, n_rotors, prop_d_m) -> float`
Fast closed-form frame-mass estimate. The search runs an MTOW fixed point
with this prior for every candidate **before** committing to a full
sizing — keep it a formula, no DB access. (Both shipped templates use a
fraction-of-MTOW plus a per-arm term.)

### 2. `size(ctx, reqs, db) -> TemplateFit`
The real work. `ctx: SizingContext` carries the selected components, MTOW,
hover 1P frequency, max thrust per rotor, and payload facts
(`ctx.tip_mass_kg()` is the boom-tip mass). Instantiate your parameters
(wheelbase, plate spans, arm sections), select stock through the kernels,
and run your DFM rules. Return a `TemplateFit`:

- `params: dict` — every derived parameter, JSON-able; this lands in
  `design.json.template_params` verbatim and is the only channel to your
  later hooks and to the artifact generators
- `frame_mass_kg` — refined frame mass (the search re-runs the MTOW fixed
  point with it)
- `boom: BoomSpec | None` — filled when arms are structural members; gate
  G4 reads `f1_hz`, the prints package reads `tube_id`/`length_m`
- `dfm: list[DfmViolation]` — any violation fails gate G7 with your text
- `notes` — surfaced in the G7 margins

Use the kernels — do not re-derive physics. `kernels.structure` has tube
area moments, cantilever first mode, landing/stress checks;
`geometry.api.motor_circle_radius_m()` gives the prop-clearance circle.
The tube-hexa template's boom selection (sweep DB tube stock against the
one-arm-lift load case and the G4 exclusion bands, pick the lightest
survivor) is the pattern to copy. Templates read the DB through
`db.all("tube")` etc. — results are cached per search, so call freely.

### 3. `layout(fit, ctx, extra_items) -> list[MassItem]`
Every placed mass: name, grams, x/y/z mm (origin hub top-plate center,
+x forward, +z down), category. `extra_items` are engine-placed items
(battery, avionics kit, payload) you position. Gate G1 closes the ledger
against MTOW (±2 %) and checks CG; the SVG assembly views and preview STL
draw what you return — misplace a motor and it is visibly wrong.

### 4. `frame_parts(fit, ctx) -> list[FramePart]`
Manufacturable parts with process/material/mass. Drives the prints
package (`out/prints/parts.csv`) and the BOM's frame section. Print-grade
per-part CAD (build123d) slots behind this same hook at milestone M2.

### 5. `assembly_graph(fit, ctx) -> list[AssemblyStep]`
Ordered build steps: parts, fasteners, tools, torque, and `highlights`
(layout item names) — the guide generator renders one SVG per step with
those items highlighted, plus your torque callouts in the global table.

Optional: `cutlist(fit, ctx) -> list[CutItem]` when the design consumes
cut stock (tube arms → `out/prints/cutlist.csv`).

## Ground rules

- **Pure functions of (ctx, reqs, db).** No file I/O, no randomness, no
  wall clock — `df artifacts --verify` byte-compares regenerated output,
  and your hooks run inside it.
- **Deterministic parameter derivation.** Same inputs → same `params`.
  Ties in stock selection break by id, not dict order.
- **Fail through DFM, not exceptions.** A geometry that cannot close is a
  `DfmViolation` (G7 FAIL with your message), not a crash. Raise only on
  contract violations (impossible ctx).
- **Version honestly.** `version` is pinned in every design.lock built
  from your template; bump it whenever emitted numbers or geometry change.

## Checklist for a new template

1. Copy the closest shipped template; rename, set the envelope.
2. Implement the five hooks; add the class to `templates/__init__.py`.
3. `uv run pytest` — the determinism suite already exercises every
   registered template that a demo mission selects.
4. Write one mission that selects your template
   (`preferences.template: plate-quad-mid`), then:
   `df compile && df gate && df artifacts && df artifacts --verify`.
5. Add a golden test: mission → expected winner key + a couple of sized
   parameters (see `tests/test_search_gates_artifacts.py`).
