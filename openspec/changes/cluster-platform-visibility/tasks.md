# Tasks

## 1. Platform detection and transport

- [ ] 1.1 Agent: `platform` {arch, soc, accelerator} in `telemetry()` with fail-soft defaults; unit-testable pure function.
- [ ] 1.2 Bot: store platform per node from health; compute the coordinator's own platform; expose in cluster status payload; Rust tests.

## 2. UI visibility

- [ ] 2.1 Cluster panel: platform badge per node (arch · accelerator, soc detail); Manage nodes: per-node engine chips.
- [ ] 2.2 Docs: "why models differ between nodes" (probe-based availability rules) in docs/architecture.md, linked from the panel.

## 3. Engine ignore list

- [ ] 3.1 Settings key `engine_ignorelist`; GET/PUT /api/studio/engines/config with validation; `engines_for_ui()` filter used by voices/casting/cast-editor endpoints; Rust tests (filter, validation, persistence).
- [ ] 3.2 Admin UI: Engines card in the Casting tab (checkbox per engine, save, ignored count badge); casting catalog and dropdowns respect it.

## 4. Gender badges

- [ ] 4.1 Voice dropdowns and catalog rows: blue/pink/gray gender dot (male/female/unknown) in narrator pin, cast editor, casting catalog.

## 5. Verify, deploy, archive

- [ ] 5.1 Full check battery; deploy bot (Jetson) + agents/worker (CI image → CM5 and 148); verify badges on all three nodes and ignore-list behavior end-to-end.
- [ ] 5.2 Docs finalized; archive this change.
