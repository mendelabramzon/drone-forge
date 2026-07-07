# DRONEFORGE — Architecture Specification

**A drone design compiler: mission in, buildable project out.**

| | |
|---|---|
| Working name | DRONEFORGE (rename freely) |
| Status | Rev A — for review |
| Companions | GEOMAG-H6 Design Plan · Software Stack · Powertrain Doc · Airframe Doc |
| Audience | The team building the framework |
| One-line pitch | Buy components, describe the mission, receive a validated kit: BOM, printed/CNC geometry, harness sheets, IKEA-style assembly guide, autopilot config, and test cards — with a closed build-test-fix-test loop |

---

## 1. Purpose and scope

DRONEFORGE is a Python framework that automates the workflow documented in the GEOMAG-H6 volumes: translate a mission into requirements, select COTS components against them, synthesize the airframe geometry and the electrical harness, verify the design with deterministic physics, and emit every artifact needed to build, test and iterate the vehicle. It exists to compress "mission spec → flying validated prototype" from months to days, and to let one mechanical/construction engineer and one electrical/hardware engineer do the work of a larger team.

### 1.1 Scope of v1 (deliberately narrow)

| In scope | Out of scope (v1) |
|---|---|
| Multirotors 0.5–25 kg MTOW | Fixed-wing, VTOL hybrids, helicopters |
| COTS electronics: motors, ESCs, batteries, FCs, sensors, radios | Custom silicon, custom flight controllers |
| Airframe family: printed joints + carbon tubes; fully printed under ~2 kg | Moulded composites, free-form topology optimization |
| Config generation for ArduPilot/PX4 | Writing or forking flight-control code |
| FDM/SLS printing, waterjet/CNC flat parts | Injection moulding, layup tooling |
| Bench + SITL validation loop | Certification paperwork automation |

The narrow scope is a feature: templates over free-form generation is what makes outputs *buildable* rather than merely plausible.

## 2. Design principles

1. **AI proposes, physics disposes.** Every number that reaches an artifact comes from a deterministic, unit-checked physics kernel. LLMs interview, extract, search, summarize and draft — they never do arithmetic in the design path.
2. **Own the orchestration and the data model; reuse the solvers.** CAD kernel (OCCT via build123d/CadQuery), FEA (CalculiX), SITL (ArduPilot), SPICE (ngspice), MDO (OpenMDAO) are dependencies, not projects.
3. **Everything is an artifact.** Designs are declarative inputs plus a generator version; any output regenerates byte-identically from a `design.lock` hash. No hand-edited outputs, ever.
4. **Units or it doesn't compile.** All physical quantities carry units (`pint`) through every API. A bare float for a physical quantity is a type error.
5. **Provenance on every number.** Each component parameter is tagged P0 (datasheet claim) → P1 (vendor bench data) → P2 (our bench measurement) → P3 (fleet-correlated). Verification gates declare the minimum provenance they accept.
6. **Templates, not blank canvases.** Geometry and electrical synthesis instantiate curated, physically-tested template families with an embedded assembly graph — the reason IKEA-grade instructions are generatable at all.
7. **The loop is the product.** Thrust-stand CSVs and flight logs flow back into the component database and surrogate training sets. The correlated data + templates are the moat; the Python glue is not.

## 3. System overview

```mermaid
flowchart LR
    MS["mission.yaml<br/>(mission spec)"] --> RC["Requirements<br/>compiler"]
    RC --> SR["Search and sizing<br/>engine"]
    DB[("Component DB<br/>with provenance")] --> SR
    TPL[("Template<br/>library")] --> GS
    SR --> GS["Geometry<br/>synthesis"]
    SR --> ES["Electrical<br/>synthesis"]
    GS --> VG{"Verification<br/>gates"}
    ES --> VG
    VG -- "fail: constraint deltas" --> SR
    VG -- pass --> AG["Artifact<br/>generation"]
    AG --> OUT["BOM · STL/STEP · harness sheets<br/>assembly guide · autopilot params<br/>test cards · design report"]
    OUT --> BT["Build, bench,<br/>fly"]
    BT -- "measurements + logs" --> ING["Test-loop<br/>ingestion"]
    ING --> DB
```

Stage-by-stage contract:

| Stage | Input | Output | Layer |
|---|---|---|---|
| Requirements compiler | `mission.yaml` | Typed requirement set with derived values and margins | L2 |
| Search & sizing | Requirements + component DB | Pareto set of sized configurations | L3 |
| Geometry synthesis | Chosen configuration + template | Parametric CAD, assembly graph, print/CNC files | L4 |
| Electrical synthesis | Configuration + connectivity rules | Netlist, harness definition, loop-area ledger | L5 |
| Verification gates | Full candidate design | Gate report (pass / fail with deltas) | L6 |
| Artifact generation | Verified design | The complete build package | L7 |
| Test-loop ingestion | Bench CSVs, flight logs | Provenance upgrades, correlation deltas, surrogate data | L8 |

## 4. Layered architecture

```mermaid
flowchart TB
    subgraph AI["AI sidecar (advisory, never authoritative)"]
        A1["Datasheet extractor"]
        A2["Mission interviewer"]
        A3["Surrogate models"]
        A4["Doc and report drafter"]
        A5["Log triage copilot"]
    end
    subgraph Delivery["Delivery"]
        L7["L7 Artifact generation"]
        L8["L8 Test-loop ingestion"]
    end
    subgraph Assurance["Assurance"]
        L6["L6 Verification gates + SITL"]
    end
    subgraph Synthesis["Synthesis"]
        L4["L4 Geometry (templates, build123d)"]
        L5["L5 Electrical (netlist, WireViz)"]
    end
    subgraph Engine["Engine"]
        L1["L1 Physics kernels"]
        L2["L2 Requirements compiler"]
        L3["L3 Search and sizing (OpenMDAO)"]
    end
    subgraph Foundation["Foundation"]
        L0["L0 Component DB · schemas · units · provenance"]
    end
    L0 --> Engine --> Synthesis --> Assurance --> Delivery
    A1 -. "candidates for review" .-> L0
    A2 -. "draft spec" .-> L2
    A3 -. "fast approximations" .-> L3
    A4 -. "drafts from gate data" .-> L7
    A5 -. "anomaly hypotheses" .-> L8
```

### 4.1 L0 — Component database and ontology

The foundation everything stands on, and the hardest 80% of the project. One typed record per purchasable part, with parameters that carry units, provenance, and source references.

```mermaid
erDiagram
    COMPONENT ||--o{ PARAM : has
    COMPONENT ||--o{ MEASUREMENT : "bench-corrected by"
    COMPONENT }o--|| VENDOR : from
    PARAM }o--|| SOURCE : "traced to"
    TEMPLATE ||--o{ SLOT : declares
    SLOT }o--o{ COMPONENT : accepts
    PROJECT ||--o{ DESIGN : iterates
    DESIGN ||--o{ DESIGN_ITEM : "bill of"
    DESIGN_ITEM }o--|| COMPONENT : selects
    DESIGN ||--o{ GATE_RESULT : "verified by"
    DESIGN ||--o{ ARTIFACT : emits
    DESIGN ||--o{ TEST_RUN : "validated by"
    TEST_RUN ||--o{ MEASUREMENT : produces

    COMPONENT {
        string id PK
        string kind "motor|esc|battery|prop|fc|sensor|radio|hardware"
        string mpn
        string status "active|risky|obsolete"
    }
    PARAM {
        string name "kv, mass, r_phase, capacity..."
        float value
        string unit
        string provenance "P0|P1|P2|P3"
    }
    TEST_RUN {
        string rig "thrust_stand|cycler|flight|shaker"
        string design_hash
        string data_uri
    }
```

Core decisions: **SQLite first** (single file, versionable, trivially portable; Postgres when multi-user), **pydantic models** as the single schema definition (DB, API, and LLM-extraction target all generated from them), and an **ingestion pipeline** where LLM-extracted datasheet candidates are schema-validated, human-approved, and only then inserted at P0 — bench data later upgrades individual parameters to P2 (see §5).

```python
class Motor(Component):
    kind: Literal["motor"] = "motor"
    kv: Annotated[Quantity, Unit("rpm/V"), Provenance]
    r_phase: Annotated[Quantity, Unit("ohm"), Provenance]
    mass: Annotated[Quantity, Unit("g"), Provenance]
    max_thrust: list[PropPoint]   # (prop, voltage, thrust, power, provenance)
    ext_field_dipole: Quantity | None = None  # A*m^2, for magnetic ledger
```

### 4.2 L1 — Physics kernels

Pure, unit-aware, individually-tested functions implementing exactly the models from the Powertrain and Airframe volumes. No I/O, no state, no AI. Each kernel ships with golden tests: textbook cases plus the two known vehicles (the 5-inch prototype and GEOMAG-H6) as regression anchors.

| Kernel module | Implements | Anchor |
|---|---|---|
| `rotor` | Momentum theory, C_T/C_P prop maps, density scaling | Thrust-stand tables |
| `powertrain` | Motor Kt/Kv/losses, ESC efficiency, chain solver | String bench |
| `battery` | ECM (OCV, R0, RC), sag, energy accounting | Cycler pulses |
| `structure` | Tube beam bending/deflection, cantilever modes, buckling | 3-pt bend, hammer test |
| `frequency` | 1P/2P bands vs structural modes, exclusion checks | Vibration survey |
| `thermal` | Lumped R-C networks per component | IR camera / thermocouples |
| `magnetics` | Dipole + loop fields (thin magpylib wrapper), ledger math | Signature rig |
| `massprops` | CG, inertia tensor from placed masses | Weigh-and-balance |
| `endurance` | Mission profile energy simulation | Endurance flights |

```python
def hover_power(mtow: Q["kg"], n_rotors: int, disc_d: Q["m"],
                rho: Q["kg/m^3"], fom: float) -> Q["W"]:
    """Momentum-theory hover power, ideal / figure-of-merit."""
```

### 4.3 L2 — Requirements compiler

Converts a small human-writable `mission.yaml` into the full typed requirement set (the Table-2.1 pattern from the design plan), applying the derivation rules and default margins so nothing is implicit.

```yaml
# mission.yaml (input — everything else is derived)
mission: powerline_inspection
payload: { mass: 800 g, power: 15 W, keepouts: [camera_fov_down] }
endurance: 35 min
environment: { wind: 10 m/s, temp: [-10, 40] C, altitude_max: 2500 m }
transport: single_case_23kg
constraints: { noise_sensitive: false, magnetic_clean: false }
```

Output: requirement objects with IDs, values, margins, and a provenance trail of every derivation — the search engine consumes these, and the final report prints requirement-vs-achieved for each.

### 4.4 L3 — Search and sizing

The design space is small enough to be honest about: after hard-constraint filtering, component combinations number in the thousands — **enumerate them** through the L1 chain solver (milliseconds per candidate), score, and keep the Pareto set. Continuous variables (boom length, plate size, prop choice within family) are then tuned per candidate with OpenMDAO. Surrogates (§5) accelerate, never replace, kernel evaluation.

```mermaid
flowchart TD
    F["Filter catalog by hard constraints<br/>(voltage class, mass caps, availability)"] --> E["Enumerate combos<br/>motor x prop x ESC x battery"]
    E --> K["Evaluate physics kernels<br/>(chain solver, ms per candidate)"]
    K --> S["Score: endurance, mass margin,<br/>cost, thrust margin, mission objective"]
    S --> P["Pareto set (5-20 candidates)"]
    P --> H{"Engineer picks<br/>(or auto-select policy)"}
    H --> T["Continuous tuning per candidate:<br/>boom L, plate size, frequency placement<br/>(OpenMDAO)"]
    T --> D["Sized configuration -> L4/L5"]
    SUR["Surrogate models"] -. "prune search space" .-> E
```

Rejected alternative: end-to-end black-box optimization over everything at once — harder to debug, no better results at this problem size, and it hides the margins engineers need to see.

### 4.5 L4 — Geometry synthesis

Templates are the load-bearing idea. A template is a parametric airframe family written in build123d/CadQuery, plus everything generation needs:

- **Parameter schema** (n_rotors, boom length, plate envelope, gear height…) with valid ranges;
- **Slot definitions**: mounting interfaces for each component kind (footprint, bolt pattern, keep-outs, wire exits);
- **DFM ruleset per process**: FDM (min wall, overhang angle, seam keep-outs, orientation per part), SLS, waterjet flat parts, carbon tube stock sizes;
- **Embedded assembly graph**: parts, joints, fastener callouts, tools, and ordering constraints — the data structure the IKEA-style guide is *generated* from (§4.8);
- **Physics hooks**: which L1 checks bind to which parameters (boom mode ↔ tube choice, plate stiffness ↔ battery mass).

Output per design: STEP (reference), per-part STL/3MF with print orientation and material, DXF for flat parts, cut list for tubes, fastener BOM. v1 ships two templates: `printed-quad-mini` (≤2 kg, fully printed) and `tube-hexa-heavy` (5–25 kg, printed/CNC joints + carbon tubes — the GEOMAG-H6 pattern).

### 4.6 L5 — Electrical synthesis

Connectivity is rule-driven from the configuration: each component's pydantic model declares ports (power in/out, phase, CAN, UART, PWM); templates declare routing channels with lengths. The synthesizer emits a netlist, assigns gauges and connectors from the powertrain-doc rules (I²R temperature rise, voltage drop, mating cycles), generates **WireViz YAML** for build-grade harness sheets, and computes the **loop-area ledger** (and, when `magnetic_clean: true`, feeds the magnetics kernel). Output: harness drawings, cut/crimp lists, connector map, ESC/FC pin assignment consistent with the generated autopilot config.

### 4.7 L6 — Verification gates

The compiler's type checker. Every gate is deterministic, cites the kernel and provenance level it used, and either passes with margins or fails with actionable deltas routed back to L3.

```mermaid
flowchart TD
    D["Candidate design"] --> G1["G1 Mass and CG<br/>ledger closes, CG in envelope"]
    G1 --> G2["G2 Power and endurance<br/>hover throttle, mission energy + reserve"]
    G2 --> G3["G3 Thermal<br/>ESC/motor/battery at hot-day points"]
    G3 --> G4["G4 Frequency placement<br/>modes clear 1P dwell and 2P bands"]
    G4 --> G5["G5 Electrical margins<br/>currents, sag floor, gauge temps"]
    G5 --> G6["G6 Harness and magnetics<br/>loop ledger, keep-outs (if required)"]
    G6 --> G7["G7 DFM and printability<br/>walls, overhangs, tube stock, tolerances"]
    G7 --> G8["G8 SITL virtual flight<br/>generated params, scripted mission,<br/>wind and failsafe injections"]
    G8 --> PASS(["PASS -> artifact generation"])
    G1 & G2 & G3 & G4 & G5 & G6 & G7 & G8 -. "fail: named deltas" .-> BACK["Constraint deltas -> search (L3)"]
```

G8 is the signature move: the *actual flight firmware* (ArduPilot SITL) flies the generated vehicle model with the generated parameter file before anything is printed. A design that cannot fly a scripted mission in simulation does not reach the printer.

### 4.8 L7 — Artifact generation

One verified design → one reproducible build package:

| Artifact | Form | Notes |
|---|---|---|
| BOM | CSV/HTML with suppliers, prices, alternates | Availability-checked against DB status |
| Print package | STL/3MF + orientation/material sheet; DXF; tube cut list | Per-process, per-part |
| Harness package | WireViz sheets, cut/crimp list, connector map | Build-grade, reviewed like code |
| Assembly guide | Step-by-step HTML/PDF with exploded views per step | Rendered from the template's assembly graph + design geometry; fastener/tool callouts; torque table |
| Autopilot config | ArduPilot/PX4 param file + hwdef notes | Motor map, notch filter plan from G4, failsafe thresholds from G2/battery model |
| Test cards | Bench + flight cards with **pre-filled predictions** | The build-test-fix contract: predicted thrust, current, endurance, mode frequencies with tolerance bands |
| Design report | Requirement-vs-achieved, gate results, margins | The engineering record; LLM-drafted prose, engine-owned numbers |

### 4.9 L8 — Test-loop ingestion

Closes the loop and feeds the moat. Parsers for thrust-stand CSV, battery cycler exports, and ArduPilot dataflash logs; each test run binds to a `design_hash` and a test card; results auto-compare against the card's predictions.

```mermaid
stateDiagram-v2
    [*] --> Designed : gates passed
    Designed --> Built : kit printed and assembled
    Built --> BenchTested : bench cards run
    BenchTested --> Fixing : outside tolerance band
    Fixing --> Built : reprint / rewire / re-select
    BenchTested --> FlightTested : bench cards pass
    FlightTested --> Correlated : logs ingested, deltas computed
    Correlated --> Designed : delta exceeds band -> redesign
    Correlated --> Released : within band
    Released --> [*]
    note right of Correlated
        Side effects: component params upgraded to P2,
        template priors updated, surrogate training row added
    end note
```

## 5. AI integration — where it accelerates and where it is forbidden

The AI sidecar makes engineers faster at every lossy human interface: reading datasheets, eliciting requirements, drafting documents, triaging logs, searching precedent. It is architecturally *incapable* of injecting a number into an artifact: all AI outputs land either in human-review queues or in advisory channels, and artifacts are generated exclusively from the engine.

| Use case | Mechanism | Guardrail |
|---|---|---|
| Datasheet → DB ingestion | LLM extraction into the pydantic schema, unit/range validation, review UI | Insert only after human approval, tagged P0; bench later upgrades to P2 |
| Mission interview | Chat that fills `mission.yaml`, asking the follow-ups an experienced engineer would | Output is the YAML — reviewed, versioned, compiled deterministically |
| Design-space acceleration | Surrogates (GP/NN) trained on kernel runs and bench data, used for pruning/Bayesian search | Every surviving candidate re-evaluated by real kernels; surrogates never touch gates |
| Assembly guide and report prose | LLM drafts text around engine-generated numbers, images and tables | Numbers interpolated from the design object, never generated; template-locked structure |
| Log triage copilot | RAG over past projects + tool-calling into kernels and log parsers | Hypotheses only, each citing the log evidence; engineer disposes |
| Precedent search | Embeddings over designs, test runs, failure notes | Read-only advisory |

```mermaid
sequenceDiagram
    participant E as Engineer
    participant X as LLM extractor
    participant V as Schema validator (pydantic + pint)
    participant R as Review UI
    participant DB as Component DB

    E->>X: motor datasheet PDF
    X->>V: candidate JSON (typed, unit-annotated)
    V-->>X: unit/range violations (retry loop)
    V->>R: valid candidate + per-field confidence
    E->>R: approve / correct fields
    R->>DB: insert (provenance P0, source = datasheet)
    Note over DB: later: thrust-stand run binds to component,<br/>upgrades kv, r_phase, thrust table to P2
```

The copilot pattern, stated once and enforced everywhere: **the LLM is a user of the engine with the same permissions as a junior engineer — it can read everything, run any kernel, and submit candidates for review; it can sign nothing.**

## 6. Technology stack

| Concern | Choice | Rationale |
|---|---|---|
| Language / packaging | Python 3.12+, uv, monorepo | Team standard; scientific ecosystem |
| Data model | pydantic v2 + pint | One schema for DB, API, LLM extraction |
| Component DB | SQLite → Postgres later | File-simple now, multi-user later |
| Kernels | NumPy/SciPy; magpylib | Per software-stack volume |
| MDO / optimization | OpenMDAO; optuna/BoTorch for surrogate search | Don't rebuild NASA's homework |
| CAD | build123d / CadQuery (OCCT); trimesh | Code-native parametrics, STEP/STL/3MF |
| FEA (deep checks) | CalculiX via ccx, PrePoMax decks | Beam kernels cover the fast loop |
| Electrical | Port/netlist model in-core; WireViz (CLI) for sheets | Harness-as-code |
| Virtual flight | ArduPilot SITL + pymavlink | Gate G8 |
| AI | Provider-agnostic LLM client; function-calling tool registry; pgvector/FAISS | Sidecar only |
| Artifacts | Jinja2 → HTML/PDF; the reportlab pipeline from this project | Proven in the five volumes |
| CI | GitLab/Gitea CI: kernel tests, golden designs, SITL smoke, artifact regen diff | The regression net |

## 7. Repository layout

```
droneforge/
├── core/          # pydantic schemas, units, provenance, design hash
├── db/            # component DB, migrations, ingestion pipeline, review UI
├── kernels/       # rotor, powertrain, battery, structure, frequency,
│                  # thermal, magnetics, massprops, endurance
├── compiler/      # L2 requirements compiler
├── search/        # L3 enumeration, scoring, OpenMDAO wrappers, surrogates
├── geometry/      # L4 template runtime, DFM rules, exporters
├── electrical/    # L5 netlist, gauges, WireViz emit, loop ledger
├── verify/        # L6 gates, SITL harness
├── artifacts/     # L7 BOM, prints, harness, assembly guide, params,
│                  # test cards, report
├── ingest/        # L8 parsers (thrust stand, cycler, dataflash), correlation
├── ai/            # extractor, interviewer, copilot, surrogate training
├── templates/     # printed-quad-mini/, tube-hexa-heavy/  (each: geometry,
│                  # slots, DFM, assembly graph, physics hooks, priors)
├── cli/           # `df new`, `df compile`, `df gate`, `df artifacts`, `df ingest`
└── projects/      # one directory per vehicle: mission.yaml, design.lock, runs/
```

## 8. Interfaces, reproducibility, licensing

**Determinism.** `design.lock` records: mission hash, DB snapshot id, template version, kernel package versions, random seeds. `df artifacts --verify` regenerates and diffs byte-for-byte; CI does this for the reference projects on every commit.

**Formats.** Inputs: `mission.yaml`, component records (JSON). Outputs: STEP/STL/3MF/DXF, WireViz YAML, ArduPilot `.param`, CSV/HTML/PDF. Everything text-diffable lives in git; binaries in LFS keyed by design hash.

**Licensing boundaries.** Engine: Apache-2.0 (or proprietary — clean either way). CadQuery/build123d (Apache/LGPL): fine. WireViz (GPLv3): invoked as an external CLI on generated YAML — no linking, outputs are ours. ArduPilot (GPLv3): untouched upstream binary for SITL; generated `.param` files are data. CalculiX (GPL): external solver process. No GPL code is linked into the engine.

**Safety posture.** DRONEFORGE outputs are engineering aids. Two human sign-offs are structural: component-DB approvals (§5) and the release decision after correlated flight test (§4.9). The tool never signs.

## 9. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Component data quality (garbage in, confident garbage out) | Wrong designs that look precise | Provenance gates; P0 marked visibly in every report; bench upgrade path is first-class |
| Assembly-guide depth underestimated | "IKEA" promise breaks; kits don't assemble | Assembly graph is a template requirement from day one; dogfood builds by someone who didn't design the template |
| Template overfit | Framework only builds the two vehicles we already know | Milestone M5 requires a third template by an engineer who didn't write the runtime |
| AI numbers leaking into artifacts | Silent physics errors | Architectural: artifact generators read only the design object; CI test greps provenance of every emitted number |
| Solver-dependency churn (CadQuery/OCCT, SITL APIs) | Breakage | Thin adapter layers; pinned versions in design.lock; golden regen tests |
| Scope creep toward fixed-wing / generative geometry | v1 never ships | Scope table in §1.1 is a gate document; changes require a spec revision |
| Moat misidentified (shipping glue, not data) | Competitors replicate | KPIs track DB size at P2+, templates count, correlation deltas — not lines of code |

## 10. Roadmap — milestones (no calendar)

```mermaid
flowchart LR
    M0["M0<br/>Foundation"] --> M1["M1<br/>The Sizer"]
    M1 --> M2["M2<br/>First geometry"]
    M2 --> M3["M3<br/>Electrical + gates"]
    M3 --> M4["M4<br/>Dogfood vehicle"]
    M4 --> M5["M5<br/>AI acceleration"]
    M5 --> M6["M6<br/>Product"]
```

| Milestone | Delivers | Exit criteria (all must hold) |
|---|---|---|
| **M0 Foundation** | Repo, schemas, units, provenance, design hash; kernels `rotor/powertrain/battery/massprops` | Golden tests reproduce GEOMAG-H6 power budget and the 5-inch prototype within stated tolerance; CI green |
| **M1 The Sizer** | Component DB (~100 curated parts), L2 compiler, L3 enumeration + Pareto, margins report | An engineer goes from `mission.yaml` to a defensible BOM + budget report without opening a spreadsheet; two historical designs re-derived |
| **M2 First geometry** | `printed-quad-mini` template, DFM rules, print package, assembly guide generator | A kit printed from generated files assembles per the generated guide by someone who didn't design it |
| **M3 Electrical + gates** | L5 harness synthesis, gates G1–G8 incl. SITL virtual flight, test cards with predictions | A design that fails any gate cannot emit artifacts; SITL flies every passing design; harness sheets build-grade |
| **M4 Dogfood vehicle** | L8 ingestion; one new vehicle designed, built, bench-tested and flown entirely through the tool | Bench and flight results within test-card bands or the loop catches and explains the miss; component params upgraded to P2 by the pipeline, not by hand |
| **M5 AI acceleration** | Datasheet ingestion at scale, mission interviewer, log copilot, surrogate-assisted search; `tube-hexa-heavy` template + one third-party template | DB grows 10× with review throughput to match; a third template built against the documented template SDK by someone outside the core team |
| **M6 Product** | Versioned releases, project workspace UX, pilot external users, 0.5–25 kg class covered | An external team ships a custom drone through the full loop; mission-to-validated-prototype measured in days; DB/moat KPIs trending |

## Appendix A — Gate definitions (v1 targets)

| Gate | Checks | Default pass criteria |
|---|---|---|
| G1 Mass & CG | Ledger closure, CG envelope, inertia sanity | Ledger Σ = MTOW ± 2%; CG in template envelope |
| G2 Power & endurance | Hover throttle, mission energy, reserve | Hover ≤ 55% throttle; reserve ≥ 20% |
| G3 Thermal | ESC/motor/battery at hot-day operating points | Steady-state below derated limits at +40 °C |
| G4 Frequency | Structural modes vs 1P dwell ±15% and 2P bands | No mode inside exclusion bands; notch plan emitted |
| G5 Electrical | Currents vs ratings ×1.3, sag floor, wire ΔT | No violation at any Table-2.1-style operating point |
| G6 Harness/magnetics | Loop-area ledger; nT budget when `magnetic_clean` | Ledger complete; budget met with ×1.5 pre-correlation margin |
| G7 DFM | Wall/overhang/orientation rules, tube stock, tolerance stack | Zero rule violations; alignment stack within budget |
| G8 Virtual flight | SITL scripted mission, wind, failsafe injections | Mission completes; all failsafes reach safe state; tracking within band |

## Appendix B — Glossary

| Term | Meaning |
|---|---|
| Design hash | Content hash of everything needed to regenerate a design's artifacts |
| Provenance P0–P3 | Datasheet claim → vendor bench → our bench → fleet-correlated |
| Template | Parametric airframe family + slots + DFM rules + assembly graph + physics hooks |
| Gate | Deterministic check that can block artifact emission |
| Test card | Generated test procedure with pre-filled predicted values and tolerance bands |
| Surrogate | Fast learned approximation of kernels, advisory only |
| Chain solver | L1 composition battery→ESC→motor→prop solving an operating point |

