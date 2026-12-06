# Development roadmap

This roadmap describes planned work, not a release schedule. Completed capabilities are documented in the user and operations guides rather than kept as historical checklist items.

## Current capabilities

- [x] Interactive CLI and direct commands.
- [x] Registry and reviewed repository download/install workflows.
- [x] First-party integrations for Holehe, Maigret, Helix, and Sherlock.
- [x] SQLite and MySQL storage implementations.
- [x] Run history, saved results, filtering, and JSON export.
- [x] Authenticated local browser UI with bounded background runs.
- [x] Standalone role-based loopback HTTP API.
- [x] Durable background-run state, outcome spool, recovery, and idempotent submission.
- [x] Automated tests and CI across declared Python versions.
- [x] Opt-in versioned result contract and adapters for the four runnable integrations.

## Product direction

Evolve toward a browser-first workspace for authorized public-source research, with evidence review, source attribution, notes, relationship visualization and reports. Keep the CLI available for automation. Distinguish observations from identity claims; avoid indiscriminate aggregation of private information.

Use a modular monolith, native-first shared capabilities and adapter-compatible specialized collectors. Preserve existing execution and storage infrastructure. These are planned capabilities, not current features.

## Foundation milestones

- [x] Define a versioned result contract and normalization adapters (#167).
- [ ] Add reusable terminal, browser, Markdown and JSON formatting (#168).
- [ ] Extend declarative tool options beyond Helix after verifying supported APIs.
- [ ] Consolidate browser and HTTP service boundaries incrementally.
- [ ] Design evidence workspaces, provenance, retention and access controls before adding research workflows.
- [ ] Evaluate native replacements individually for licensing, reliability and maintenance costs.

## Priorities

### 1. Reliability and maintainability

- [ ] Strengthen integration tests around worker termination, recovery, and database outages.
- [ ] Improve diagnostics without exposing sensitive inputs or results.
- [ ] Reduce duplicated HTTP/API behavior and clarify supported interface boundaries.
- [ ] Establish an explicit schema-version and migration strategy before expanding schema changes.

### 2. Browser experience

- [ ] Improve run filtering, detail inspection, and export workflows.
- [ ] Improve accessibility, responsive layout, and client-side error handling.
- [ ] Add operational visibility for queue capacity and stale/indeterminate runs.
- [ ] Keep authentication, authorization, and loopback restrictions mandatory.

### 3. OSINT workflow capabilities

- [ ] Integrate normalized observations into presentation and storage workflows without treating matches as verified identities.
- [ ] Add integrations only when input handling, process isolation, timeouts, and output persistence are adequately tested.
- [ ] Evaluate Sublist3r and Amass integrations; neither currently has a first-party run action.
- [ ] Add configurable workflow composition without exposing arbitrary command execution or SQL.

### 4. Documentation and release process

- [ ] Keep user, operator, and developer guides aligned with implementation and CI.
- [ ] Establish tagged releases and a documented upgrade policy.
- [ ] Add supported-environment testing against actual MySQL server versions.
- [ ] Document a supported packaging and distribution process.

## Current non-goals

- Internet-facing deployment of the current local HTTP servers.
- Multi-host or distributed background-run coordination.
- Claiming exactly-once execution for external tools.
- Treating registry presence or a completed scan as proof of a verified identity match.
