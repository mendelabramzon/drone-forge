# DRONEFORGE Improvement Plan

## Goal

Build DRONEFORGE into a serious UAV e/ngineering product for professional teams. The product should not try to clone general CAD. Its defensible position is a mission-to-validated-UAV engineering loop:

```text
requirements -> sizing -> configuration -> geometry -> harness -> gates -> artifacts
             -> bench data -> flight data -> correlated design knowledge
```

The core product promise:

```text
Given a mission and a constrained vehicle class, DRONEFORGE produces a
traceable, buildable, testable UAV design package with explicit margins and a
closed validation loop.
```



## Current Baseline

The repository is already aimed in the right direction. It has:

- A Python package with CLI entry point `df`.
- Typed mission, requirements, component, design, and provenance models.
- Deterministic physics kernels for rotor, powertrain, battery, endurance,
thermal, structure, frequency, magnetics, and mass properties.
- A component database with seed propulsion, structure, and avionics data.
- Search and sizing code.
- Geometry template APIs and two templates:
`printed-quad-mini` and `tube-hexa-heavy`.
- Electrical rules and netlist generation.
- Verification gates G1-G8.
- Artifact generators for BOM, print package, harness package, assembly guide,
autopilot params, test cards, and report.
- Ingestion for thrust stand, battery, flight logs, and manual test records.
- Golden tests and sample projects.

That means the next step is not "invent the product." The next step is to
harden the existing compiler into an engineering system that external UAV teams
can trust.

## Strategic Position



### Do Not Build

- A blank-canvas browser CAD clone.
- A new CAD kernel.
- A new mesher, CFD solver, FEA solver, or flight-control stack.
- A generic hobby drone configurator.
- An AI-first tool where generated numbers enter artifacts without deterministic
verification.



### Build

- A UAV design compiler with a professional engineering record.
- Parametric airframe families that are physically validated.
- A curated component and test-data database.
- A reproducible build and verification package.
- Integrations with existing CAD, CAE, autopilot, and simulation tools.
- A collaboration layer around requirements, reviews, gates, releases, and test
evidence.



### Use Python For

- Domain model and APIs.
- Mission and requirements compilation.
- Sizing, search, optimization, and trade studies.
- Data ingestion, provenance, and reporting.
- Orchestration of CAD, simulation, SITL, and artifact generation.
- The service backend.



### Do Not Use Pure Python For

- CAD kernel internals.
- Robust B-rep operations from scratch.
- Production CFD or FEA solvers.
- Browser rendering.
- Real-time flight simulation internals.



## Target Users

Prioritize serious UAV engineers before hobbyists.

Primary users:

- UAV startups designing mission-specific vehicles.
- Defense and public-safety drone teams.
- Inspection, mapping, agriculture, delivery, and industrial UAV integrators.
- Engineering consultancies building custom aircraft.
- University and aerospace labs, mainly as early validation partners.

Avoid letting the first product be shaped by users who only want cheap part
selection or visual mockups. The product should be trusted by teams that care
about margins, test evidence, and repeatable engineering decisions.

## Product Definition



### Product Category

DRONEFORGE should become a UAV digital engineering platform, not a CAD tool.

The closest user-facing description:

```text
A mission-driven UAV design, verification, and build package system.
```



### Key Differentiators

- Mission requirements compile into measurable design constraints.
- Every physical number has units, provenance, and a source.
- Every generated design must pass deterministic gates before artifacts emit.
- Every artifact is reproducible from `design.lock`.
- Test cards are generated before testing, with predicted values and tolerance
bands.
- Bench and flight data upgrade the component database and improve future
designs.
- Templates encode real manufacturable airframe families, not vague geometry.



## Product Pillars



### 1. Requirements Engine

Professional teams need to know what was required, what was assumed, and what
changed.

Improvements:

- Add requirement IDs with stable references across reports, gates, and test
cards.
- Add explicit requirement categories:
mission, payload, environment, regulatory, manufacturing, transport,
maintainability, safety, cost, and schedule.
- Add requirement status:
`draft`, `approved`, `superseded`, `waived`.
- Add rationale and source fields to each requirement.
- Add derived requirement traceability, for example:
endurance requirement -> energy budget -> battery capacity -> reserve margin.
- Add diff reports between requirement revisions.
- Add a `df requirements report` command.

Exit criteria:

- A user can answer "why is this battery this large?" from the design report
without reading code.
- A changed requirement produces a clear impact report.



### 2. Component Database

The component database is the foundation and likely the long-term moat.

Improvements:

- Expand from seed parts to a curated database with coverage targets by class:
5 inch, 7 inch, 10 inch, 13 inch, 15 inch, 18 inch, 22 inch, 28 inch,
and heavy-lift systems.
- Add lifecycle metadata:
active, preferred, risky, obsolete, substitute available.
- Add supplier metadata:
vendor, region, lead time, MOQ, export restrictions, price timestamp.
- Add uncertainty fields for important parameters.
- Add source attachment support for datasheets, thrust tables, and bench files.
- Add review workflow for AI-extracted datasheet candidates.
- Add duplicate/alias handling for components sold under multiple brands.
- Add compatibility rules:
prop shaft, voltage class, motor mount pattern, ESC protocol, connector,
battery form factor, flight controller IO, payload bus.
- Add `df db audit` to find P0-heavy designs and missing bench priorities.

Exit criteria:

- Each sample design can show its weakest assumptions and recommended first
bench tests.
- External engineers can add components without breaking schema quality.



### 3. Sizing And Trade Studies

Serious users need defensible trade studies, not only one answer.

Improvements:

- Keep exhaustive enumeration for discrete component choices.
- Add Pareto visualizations for mass, endurance, cost, thrust margin, thermal
margin, and availability.
- Add named selection policies:
`max_endurance`, `lowest_mass`, `lowest_cost`, `highest_margin`,
`availability_first`, `magnetic_clean`.
- Add sensitivity analysis:
battery internal resistance, air density, payload mass, wind, motor
efficiency, propeller coefficient uncertainty.
- Add margin waterfall charts in the report.
- Add "why rejected" summaries for failed candidates.
- Add scenario runs:
nominal, hot-high, cold battery, degraded prop, payload max, one vendor out.
- Add OpenMDAO only where continuous tuning adds value:
boom length, tube size, battery placement, arm frequency, plate dimensions.

Exit criteria:

- An engineer can compare 5-20 feasible candidates and justify the selected
design with explicit tradeoffs.
- Failed missions produce actionable deltas, not generic infeasible messages.



### 4. Geometry And Manufacturing

Do not compete with CAD on free-form modeling. Compete on UAV-specific
parametric geometry that emits buildable artifacts.

Improvements:

- Upgrade from layout-fidelity geometry to print-grade and machine-grade
outputs.
- Use build123d/CadQuery/OpenCascade for STEP generation.
- Emit per-part:
STEP, STL/3MF, DXF where applicable, material, process, orientation, and
tolerance notes.
- Add assembly coordinate frames and named datums.
- Add fastener and insert callouts.
- Add keepout volumes for props, payload FOV, GPS, antennas, magnetometers,
batteries, harness routes, and cooling.
- Add tolerance stack checks for critical interfaces.
- Add process profiles:
FDM, SLS/MJF, CNC plate, waterjet plate, carbon tube, composite plate.
- Add template validation tests:
generated parts are non-empty, manifold where expected, units correct,
mating features align, no keepout collisions.
- Add visual QA images to artifacts.

Exit criteria:

- A third-party machine shop or print service can manufacture parts from the
generated package without asking for hidden context.
- A person who did not author the template can assemble the frame from the
generated guide.



### 5. Electrical And Harness Engineering

Harness generation must be treated as engineering, not documentation.

Improvements:

- Expand component port schemas:
voltage, current, signal type, connector, pinout, protocol, shielding,
twisted pair requirement, strain relief, and service loop requirement.
- Add harness topology selection:
star, trunk, distributed power module, redundant power, isolated payload.
- Add voltage drop, current, heat, fuse, and connector derating checks.
- Add electromagnetic and magnetometer cleanliness rules.
- Add serviceability rules:
connector accessibility, modular subassemblies, replacement time.
- Add generated test points and continuity-test cards.
- Add WireViz output as an external renderer, with generated YAML committed as
the canonical artifact.
- Add compatibility checks for FC IO, telemetry, payload bus, and power rails.

Exit criteria:

- The harness package is build-grade.
- A gate failure tells the engineer exactly which wire, connector, loop, rail,
or rating is responsible.



### 6. Verification Gates

The gates are the core trust mechanism. They should become stricter and more
explainable over time.

Improvements:

- Make each gate result include:
requirement IDs, input values, equations/model version, provenance floor,
margin, uncertainty, and blocking deltas.
- Add gate severity:
`blocker`, `warning`, `open_item`, `waived`.
- Add waiver workflow with reviewer, rationale, expiry, and affected
artifacts.
- Add confidence bands where input uncertainty is meaningful.
- Add independent recompute tests for gate inputs from `design.lock`.
- Add gate snapshots to design history.
- Add gate coverage reports:
which requirements are verified by analysis, inspection, test, simulation,
or open item.

Gate additions:

- G9 Maintainability:
battery swap, prop replacement, payload access, inspection access.
- G10 Environmental:
rain, dust, temperature, altitude, corrosion assumptions.
- G11 Operations:
transport case, field setup, launch/recovery, spare kit.
- G12 Compliance Evidence:
Remote ID, fail-safe assumptions, operational risk mitigations, design
evidence package.

Exit criteria:

- A passing design report can be used as an internal engineering review packet.
- A failed design can be routed back to sizing or template parameters with
named corrective options.



### 7. Simulation And Autopilot Integration

Simulation should validate generated configurations, not replace physical test.

Improvements:

- Harden ArduPilot SITL as a gate dependency where available.
- Add PX4 export and SITL support as a product track.
- Generate airframe/autopilot params from the same design object used by
artifacts.
- Add scripted missions:
takeoff, hover, forward flight if relevant, RTL, battery failsafe, GPS loss,
motor/ESC degradation where supported, wind injection.
- Add generated MAVLink log checks.
- Add simulator result artifacts and plots.
- Keep SITL optional for local open-source use but mandatory in hosted
professional workflows.

Exit criteria:

- A generated vehicle can run a standard simulation script before build release.
- A simulation failure blocks release with a useful explanation.



### 8. Test Loop And Correlation

This is the product moat. Without the test loop, DRONEFORGE is only a good
calculator.

Improvements:

- Make every generated test card bind to:
design hash, requirement IDs, expected values, tolerance bands, equipment,
calibration state, operator, environment, and raw data URI.
- Add first-class test rigs:
thrust stand, battery cycler, current/voltage logger, vibration logger,
magnetometer rig, thermal camera/thermocouple, flight log.
- Add calibration metadata.
- Add correlation reports:
predicted vs measured thrust, current, power, endurance, temperature,
vibration modes, magnetics, CG.
- Add automatic provenance upgrade rules with guardrails.
- Add regression tracking:
whether new data improves or worsens future prediction accuracy.
- Add fleet-level aggregation for P3 data.

Exit criteria:

- A built drone can move through `designed -> built -> bench-tested -> flight-tested -> correlated -> released`.
- The system can explain which component parameters changed because of test
data and how that affected future designs.



### 9. Collaboration And Product UX

The CLI is good for the engine. Serious teams will need a workspace UI.

Improvements:

- Keep CLI as the reproducible automation interface.
- Add a web workspace for:
projects, missions, requirements, candidates, gate results, artifacts,
component review, tests, waivers, and releases.
- Add roles:
owner, engineer, reviewer, technician, viewer.
- Add review actions:
approve requirement, approve component, approve waiver, release design.
- Add version history:
mission revision, DB snapshot, template version, design hash, artifact hash.
- Add comments anchored to requirements, gates, parts, and test runs.
- Add artifact browser with immutable release packages.
- Add export bundles for customers who need offline records.

UX principle:

Do not make a marketing dashboard. Make a dense engineering workspace where
the default screen shows current design state, blocking gates, open tests,
P0/P1 assumptions, and next actions.

Exit criteria:

- A team can run a design review from the product without assembling a manual
slide deck.
- The CLI and UI produce the same design hashes and artifacts.



### 10. AI Sidecar

AI should accelerate engineering work but never become the authority of record.

Allowed AI roles:

- Datasheet extraction into review queues.
- Mission interview to draft `mission.yaml`.
- Requirements gap detection.
- Report and assembly-guide prose drafting around engine-owned numbers.
- Log triage suggestions.
- Similar-design search.
- Candidate explanation and "why failed" summaries.

Forbidden AI roles:

- Writing directly to the approved component database.
- Inventing or silently changing physical parameters.
- Passing gates.
- Signing waivers or releases.
- Generating artifact numbers that are not present in the design object.

Improvements:

- Add permission boundaries in code, not only policy.
- Add provenance tests that fail if artifact numbers lack engine-owned sources.
- Add review UI for AI-extracted component candidates.
- Add eval sets for extraction accuracy.
- Add prompt/version tracking for AI-assisted operations.

Exit criteria:

- AI makes data entry and analysis faster without reducing traceability.



## Architecture Plan



### Backend

Keep Python as the main backend and engine language.

Recommended structure:

```text
FastAPI service
PostgreSQL for hosted multi-user data
SQLite remains supported for local projects
Object storage for artifacts, raw logs, CAD files, and reports
Queue/workflow runner for long jobs
Python engine package remains deterministic and testable
```

Use a workflow engine or job queue for:

- Compile.
- Search.
- CAD generation.
- Gate evaluation.
- SITL runs.
- Artifact generation.
- Test ingestion.
- AI extraction jobs.

Candidates:

- Celery or RQ for simpler job queues.
- Temporal if long-running stateful workflows become central.



### Geometry Services

Keep geometry behind a service boundary.

Use:

- build123d/CadQuery/OpenCascade for parametric solid generation.
- OpenVSP for fixed-wing and VTOL conceptual aircraft integration when that
product track begins.
- Three.js or another WebGL layer for browser visualization.

Do not expose raw CAD-kernel complexity to the rest of the engine. Templates
should remain the contract.

### Simulation Services

Use external tools as invoked dependencies:

- ArduPilot SITL.
- PX4 SITL.
- Gazebo where needed.
- OpenMDAO for MDO.
- AeroSandbox/OpenAeroStruct for aircraft-level optimization tracks.
- CalculiX/SU2/OpenFOAM only after the low-fidelity loop is useful.

The product should always record:

- Tool version.
- Inputs.
- Outputs.
- Logs.
- Pass/fail parser version.
- Design hash.



### Data Model

Add stable IDs and histories for:

- Requirement.
- Component.
- Parameter.
- Template.
- Design.
- Candidate.
- Gate result.
- Artifact.
- Test run.
- Measurement.
- Waiver.
- Release.

Every generated or approved object should be attributable to:

- Source data.
- User or system actor.
- Timestamp.
- Version.
- Hash where applicable.



## Roadmap



### Phase 0: Product Boundary

Purpose:

Make the scope explicit so the project does not drift into generic CAD.

Work:

- Write a product requirements document for professional UAV engineering.
- Define first paid target segment.
- Define supported vehicle classes for v1.
- Define unsupported classes clearly.
- Define what "release-ready design package" means.
- Define safety and liability language.

Exit criteria:

- A new contributor can explain what DRONEFORGE is and what it is not.
- Roadmap items can be rejected for being outside the product boundary.



### Phase 1: Trust Hardening

Purpose:

Make current CLI outputs credible as engineering records.

Work:

- Add requirement IDs and traceability to gates and reports.
- Add gate result schema with model version, units, provenance floor, and
input values.
- Add waiver and open-item schema.
- Add `df audit` for P0 assumptions, missing tests, and weakest margins.
- Add design diff:
mission diff, component diff, gate diff, artifact diff.
- Expand golden tests around existing projects.
- Add artifact-regeneration verification in CI.

Exit criteria:

- The report can support an internal design review.
- A design can be regenerated and compared deterministically.



### Phase 2: Component Data And Bench Loop

Purpose:

Turn the database into a defensible asset.

Work:

- Expand component DB coverage by vehicle class.
- Add source attachments and review workflow.
- Add AI extraction only into a review queue.
- Add thrust stand, battery, and flight-log ingestion polish.
- Add calibration metadata.
- Add correlation report.
- Add provenance upgrade policies with tests.

Exit criteria:

- At least 100 high-value components with useful metadata.
- At least 30 important parameters upgraded to P2 by real test data.
- Sample designs identify bench priorities automatically.



### Phase 3: Build-Grade Geometry And Harness

Purpose:

Make generated artifacts usable by real builders and suppliers.

Work:

- Implement print-grade CAD generation for existing templates.
- Emit STEP/STL/3MF/DXF with stable names and metadata.
- Add visual QA renders.
- Add tolerance, keepout, and collision checks.
- Harden assembly graph output.
- Expand harness schema and WireViz output.
- Add continuity and power-up test cards.

Exit criteria:

- A frame can be manufactured and assembled from generated artifacts.
- Harness package is build-grade enough for technician handoff.



### Phase 4: Simulation Gate

Purpose:

Make generated autopilot configuration testable before manufacturing.

Work:

- Harden G8 ArduPilot SITL.
- Add PX4 export support if target customers need it.
- Add standard mission scripts.
- Add failsafe scripts.
- Parse MAVLink/log outputs into gate results.
- Store simulation outputs as artifacts.

Exit criteria:

- SITL can block artifact release in hosted professional mode.
- Failures are reported as corrective design/configuration actions.



### Phase 5: Web Workspace

Purpose:

Make the product usable by teams, not only CLI users.

Work:

- Add hosted backend with auth, projects, and roles.
- Add project dashboard:
requirements, current candidate, gate state, artifacts, open tests.
- Add component review UI.
- Add candidate comparison UI.
- Add gate and waiver review UI.
- Add artifact browser.
- Add test-run upload and correlation UI.

Exit criteria:

- A small UAV team can run a design review and test campaign in the UI.
- CLI remains the deterministic engine interface.



### Phase 6: External Pilot

Purpose:

Validate that the product works outside the founding context.

Work:

- Select 2-3 external engineering teams.
- Restrict each pilot to supported vehicle classes.
- Provide onboarding and template constraints.
- Track time from mission input to build package.
- Track design misses caught by gates.
- Track bench/flight prediction error.
- Track support burden.

Exit criteria:

- At least one external team builds and tests a drone through the full loop.
- Prediction error and gate usefulness are quantified.
- Product gaps are ranked by actual pilot friction.



### Phase 7: Serious Product Release

Purpose:

Move from engineering prototype to commercial product.

Work:

- Hosted SaaS release.
- Offline/local project mode retained.
- Versioned release packages.
- Team collaboration and audit trail.
- Security review.
- Documentation for template SDK and component DB contributions.
- Paid support package.
- Export package for regulated or defense customers.

Exit criteria:

- External teams can use DRONEFORGE without direct developer involvement.
- The product has a clear paid use case and evidence of engineering value.



## Key Metrics

Product metrics:

- Mission-to-build-package time.
- Build-package-to-first-hover time.
- Number of manual spreadsheets eliminated.
- Number of gate-caught design issues.
- Number of external teams reaching released state.

Engineering metrics:

- Candidate compile time.
- Artifact regeneration determinism.
- Gate coverage by requirement.
- P0/P1/P2/P3 distribution by design.
- Prediction error by kernel:
thrust, current, endurance, temperature, vibration, magnetics.
- Number of validated templates.
- Number of components with P2/P3 parameters.

Business metrics:

- Pilot conversion rate.
- Expansion from one team to multiple projects.
- Support hours per released design.
- Willingness to pay for hosted collaboration, component database, and
validation workflows.



## Risks



### Risk: The Product Becomes Generic CAD

Impact:

DRONEFORGE competes with mature CAD platforms and loses.

Mitigation:

Keep templates, gates, requirements, and test correlation as the center of the
product. Integrate CAD instead of trying to replace it.

### Risk: Component Data Is Wrong

Impact:

The system emits confident but invalid designs.

Mitigation:

Make provenance visible everywhere. Block or warn on weak data. Treat bench
upgrades as first-class product functionality.

### Risk: Geometry Looks Good But Cannot Be Built

Impact:

The product loses trust immediately.

Mitigation:

Require assembly graph, DFM rules, tolerance checks, and dogfood builds for
each template.

### Risk: AI Leaks Into Authoritative Outputs

Impact:

Undetectable engineering errors.

Mitigation:

Constrain AI to review queues and advisory channels. Artifact generators should
read only deterministic engine objects.

### Risk: Scope Expands To Fixed-Wing And VTOL Too Early

Impact:

The multirotor loop never becomes excellent.

Mitigation:

Finish the build-test-correlation loop for multirotors first. Add fixed-wing or
VTOL only after the product mechanics are proven.

### Risk: Serious Teams Already Have CAD And Analysis Tools

Impact:

They reject a replacement tool.

Mitigation:

Position DRONEFORGE as an orchestration, traceability, and UAV-specific
engineering layer that exports to and imports from existing tools.

## Product Packaging

Recommended packages:

- Open-source/local engine:
CLI, schemas, kernels, gates, sample templates, local SQLite projects.
- Professional SaaS:
collaboration, hosted jobs, artifact storage, review workflows, component
database, test correlation, release packages.
- Enterprise/private deployment:
VPC/on-prem, private component DB, export controls, SSO, audit logs, custom
templates, support.

Do not monetize only CAD export. Monetize the validated engineering workflow,
component data, collaboration, and test correlation.

## First 90 Days

Assuming a small team, focus on trust and the validation loop.

Month 1:

- Add requirement IDs and traceability.
- Add gate result schema improvements.
- Add `df audit`.
- Add design diff reports.
- Add artifact verification in CI.

Month 2:

- Expand component DB with targeted parts.
- Add source attachments and review workflow.
- Improve thrust/battery/flight ingestion UX.
- Add correlation report.
- Add P0/P2 burn-down report.

Month 3:

- Upgrade one template to build-grade CAD output.
- Harden harness output and continuity cards.
- Run one dogfood build using only generated artifacts.
- Record all misses and feed them back into gates/templates.

The first 90 days should end with one credible internal design review package
and one physical build/test loop, not a broad but shallow web UI.

## References

- Existing architecture: `docs/DRONEFORGE_Architecture_Spec.md`
- Existing user guide: `docs/USER_GUIDE.md`
- Onshape developer architecture:
[https://onshape-public.github.io/docs/api-intro/architecture/](https://onshape-public.github.io/docs/api-intro/architecture/)
- CadQuery documentation:
[https://cadquery.readthedocs.io/](https://cadquery.readthedocs.io/)
- OpenCascade documentation:
[https://dev.opencascade.org/doc/overview/html/index.html](https://dev.opencascade.org/doc/overview/html/index.html)
- OpenVSP:
[https://github.com/OpenVSP/OpenVSP](https://github.com/OpenVSP/OpenVSP)
- OpenMDAO:
[https://openmdao.org/](https://openmdao.org/)
- AeroSandbox:
[https://aerosandbox.readthedocs.io/](https://aerosandbox.readthedocs.io/)
- ArduPilot SITL:
[https://ardupilot.org/dev/docs/sitl-simulator-software-in-the-loop.html](https://ardupilot.org/dev/docs/sitl-simulator-software-in-the-loop.html)
- PX4 simulation:
[https://docs.px4.io/main/en/simulation/](https://docs.px4.io/main/en/simulation/)
- FAA UAS certification:
[https://www.faa.gov/uas/advanced_operations/certification](https://www.faa.gov/uas/advanced_operations/certification)
- FAA Remote ID:
[https://www.faa.gov/uas/getting_started/remote_id](https://www.faa.gov/uas/getting_started/remote_id)

