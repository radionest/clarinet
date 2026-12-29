# Update Log

## 2026-12-29

* **Migration**: the fifteen nested `CLAUDE.md` guides were folded into the knowledge base as [backend-conventions](./backend-conventions.md), [logging](./logging.md), [auth-and-sessions](./auth-and-sessions.md), [api-layer](./api-layer.md), [config-package](./config-package.md), [models](./models.md), [repositories](./repositories.md), [recordflow-service](./recordflow-service.md), [pipeline-service](./pipeline-service.md), [dicom-client](./dicom-client.md), [dicomweb-proxy](./dicomweb-proxy.md), [slicer-service](./slicer-service.md), [workflow-graph](./workflow-graph.md), [frontend](./frontend.md), [testing](./testing.md) and [deployment](./deployment.md); the image guide became the image-processing section of [Imaging stack](./imaging-stack.md); the five pages they absorbed (api-deps, custom-code-loading, logging-pii, record-repo, slicer-context) were removed; `AGENTS.md` routes every harness to the guides and the knowledge base guard gained a check that no instruction file remains outside the repository root.
* **Update**: [Pipeline task queue](./pipeline.md) and [RecordFlow workflow engine](./recordflow.md) — file events fire only for files declared on the record type: the `@pipeline_task` wrapper compares two full-registry `Files.checksums()` maps and never consults `files.accessed`, so a task that writes an undeclared file succeeds without firing `file(...).on_update()` flows. The concept page now states this contract (it used to claim every file touched through `ctx.files` was checksummed) and explains when to declare such a file as `intermediate` (#544).
* **Update**: [Persistence conventions](./persistence.md) — restored why `text("1")` breaks PostgreSQL (a bare integer literal, and PG has no implicit int→bool cast) and the literal `TypeError` / `ValueError` raised by the computed-field override and the JSON-column pitfalls.

## 2026-12-28

* **Migration**: the eighteen operational rule pages moved from the harness-specific rules directory into the knowledge base, content verbatim — api-deps, [api-urls](./api-urls.md), [ci-debugging](./ci-debugging.md), custom-code-loading, [e2e-tests](./e2e-tests.md), [frontend-page-contract](./frontend-page-contract.md), [frontend-reference](./frontend-reference.md), [frontend-routing-forms](./frontend-routing-forms.md), logging-pii, [pr-review-checklist](./pr-review-checklist.md), [record-data-api](./record-data-api.md), [record-data-validator](./record-data-validator.md), record-repo, [release](./release.md), [schema-hydration](./schema-hydration.md), [schemathesis](./schemathesis.md), slicer-context, [test-debugging](./test-debugging.md); `AGENTS.md` now routes every harness to these pages, and the new guard `tests/test_kb_integrity.py` checks that the index lists every page and that every relative link in the knowledge base and `AGENTS.md` resolves to a tracked file.
* **Update**: [Files and anonymization](./files-and-anonymization.md) — the anonymizer now remaps reference `U` UIDs nested in sequences the DICOM anonymizer library never visits (`ReferencedSeriesSequence`, per-frame functional groups) with the same salted hash, so a nested reference equals the anonymized UID of the series or instance it points to, and keeps the `X/Z/U*` reference sequences with their items and remapped UIDs instead of blanking them (→ D38).

## 2026-12-03

* **Update**: [Files and anonymization](./files-and-anonymization.md) — the anonymizer's retention policy is operator-configurable through two default-off settings: `anon_retain_tags` keeps listed tags verbatim (top-level only; identity and private tags rejected) and `anon_date_replacement` overwrites the profile's date sentinels recursively (→ D30–D32).

## 2026-09-29

* **Update**: [Architecture](./architecture.md) — per-app browser state on a shared host: the session cookie is scoped to `root_url` (legacy `Path=/` expired at login/logout), localStorage keys to `clarinet{base_path}:`; a co-hosted root deploy needs its own `cookie_name`.
* **Update**: [Imaging stack](./imaging-stack.md) — the client storage path is kept in localStorage under a per-app key (`storage.prefix_for`).
* **Update**: [Persistence conventions](./persistence.md) — added the "Who owns migrations" contract (framework ships none; it owns portable models, the `run_env()` shim and the autogenerate tests), corrected the SQLite NOT NULL `ADD COLUMN` rule, and documented `run_env()` — its batch mode (constraint changes stay hand-written, no SQLite rebuild offline), keyword overrides, and the `raise` it puts in a lossy `Uuid` downgrade.

## 2026-09-27

* **Update**: [Domain model](./domain-model.md) — the DICOMweb proxy gate is now `current_dicomweb_user`: the same admin-or-role check as `current_role_holder`, with a passed session cookie reused for `session_cache_ttl_seconds`.
* **Update**: [Persistence conventions](./persistence.md) — added the Core-`update()` pitfall for rows another request may delete (#665), and the detached authenticated-`User` contract.

## 2026-09-04

* **Update**: [Files and anonymization](./files-and-anonymization.md) — `report_record_files` joins `validate_record_files` as a `Files.for_reader` caller: it backs the read-only `validate-files` report, which now also classifies every declared OUTPUT grid pair present on disk without repairing or deleting anything.

## 2026-09-03

* **Update**: [Project configuration and the clarinet_plan package](./plan-package.md) — the fail-fast contract now lists the cross-type shared-file check: two record types declaring the same file with different row-level fields abort reconcile before any DB write, because the `FileDefinition` row is shared by every type binding it.

## 2026-08-20

* **Update**: [Domain model](./domain-model.md) — corrected the status-diagram edge into `blocked`: a record is blocked at creation or at the `preparing` exit, never demoted from `pending` (check-files only withholds an existing block's auto-unblock).

## 2026-07-27

* **Update**: [Project configuration and the clarinet_plan package](./plan-package.md) — added the vendored-code convention: third-party/generated code goes in `plan/lib/`, both configurations installed by `clarinet quality init` exclude it from checking, and fixes go upstream and are re-vendored rather than patched locally.
* **Update**: [Domain model](./domain-model.md) — the `blocked` status table now names a declared INPUT grid mismatch as a second prerequisite failure, alongside missing required input files.
* **Update**: [Project configuration and the clarinet_plan package](./plan-package.md) — added a "Grid-conformance declarations must be resolvable" section covering `grid_conform_to`/`on_grid_mismatch` in Python config and what `validate_grid_conformance` rejects at config-load time.

## 2026-07-24

* **Update**: [Imaging stack](./imaging-stack.md) — the image-processing section now also points at [`docs/grid-workflows.md`](../grid-workflows.md), the behavioural reference for the voxel-grid model, grid-relation classification (SAME/REARRANGED/FOREIGN) and conform-on-export introduced by the canonical-segmentation-grids work.
* **Update**: [Imaging stack](./imaging-stack.md) — the image-processing section now states the conform-on-export write-boundary guarantee itself instead of only linking to it: any labelmap-layer representation (shared, separate or mixed) survives the re-grid with its voxels and custom label values, and both halves of the guard fail closed — an unrepairable grid or any single segment's voxel loss deletes the artifact. Mechanics stay in [`docs/grid-workflows.md`](../grid-workflows.md) (fixes #500).

## 2026-07-22

* **Creation**: [RecordType flags and uniqueness](./record-types.md) — split out of the domain model page, which had crossed the size guideline; the flags and uniqueness semantics are what config authors need on their own.
* **Update**: [Domain model](./domain-model.md) — RecordType flags moved to their own page; the parent-link `ON DELETE CASCADE` detail folded into the hierarchy section.
* **Update**: [Backend architecture](./architecture.md) — dropped the rotting subclass count from the exception flow and added the missing `init-migrations` CLI entry.

## 2026-07-21

* **Initialization**: [Backend architecture](./architecture.md) — layered design, exception flow, the shared-`AsyncSession` concurrency rule and the ordered application lifespan, gathered from the root and `clarinet/` CLAUDE.md files so the startup ordering constraints live in one place.
* **Initialization**: [Domain model](./domain-model.md) — the entity hierarchy, RecordType flags, the `preparing`/`blocked`/`pause` lifecycle and the data-vs-`context_info` split, which were previously spread across `models/`, `api/` and two rule files.
* **Initialization**: [Persistence conventions](./persistence.md) — model and repository conventions plus the additive-migration `server_default` rule; captured because the failure mode is invisible on SQLite and only appears against PostgreSQL.
* **Initialization**: [Project configuration and the clarinet_plan package](./plan-package.md) — config modes, the single-import-root design and the fail-fast contract; recorded with the reasoning behind the no-`sys.path` rule.
* **Initialization**: [RecordFlow workflow engine](./recordflow.md) — triggers, actions, tree-filtered evaluation context and invalidation semantics, including why every action reachable from `on_status('pending')` must be idempotent.
* **Initialization**: [Pipeline task queue](./pipeline.md) — queue namespacing, the `pipeline_task` contract, DB-backed chain advancement and the never-retry-4xx policy.
* **Initialization**: [Files and the anonymized-path contract](./files-and-anonymization.md) — the `Files` facade and the safe-by-default anonymized-UID rule; split into its own page because the backend/UX distinction is referenced from the DICOM, DICOMweb, pipeline, Slicer and model layers alike.
* **Initialization**: [Imaging stack](./imaging-stack.md) — DICOM client, the DICOMweb four-tier cache and the 3D Slicer integration including the `__execResult` merge contract.
