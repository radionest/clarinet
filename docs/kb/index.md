---
okf_version: "0.1"
---

# Clarinet knowledge base

Durable, cross-cutting knowledge about the framework — the architecture and the
domain model, subsystem behaviour, and the operational pages (commands,
checklists, debugging recipes) for working in each area. [`AGENTS.md`](../../AGENTS.md)
is the router: read the page for the area you are working in before changing it,
and update that page in the same pull request when the behaviour it describes
changes.

# Core

* [Backend architecture](./architecture.md) - How a request flows through routers, services and repositories, what the application lifespan builds, and the async rules that constrain every layer.
* [Domain model](./domain-model.md) - The Patient/Study/Series/Record hierarchy, what a RecordType declares, the record status lifecycle, and how record data, files and audit events hang off a record.
* [RecordType flags and uniqueness](./record-types.md) - The behavioural flags a RecordType declares — unique_by partitions, shared_editing, edit locking and record caps — and how their semantics compose.
* [Persistence conventions](./persistence.md) - How to write SQLModel models, repositories and migrations here — schema naming, eager loading, the server_default rule for additive migrations, who owns migrations, and dialect pitfalls on PostgreSQL and SQLite.
* [Repositories guide](./repositories.md) - BaseRepository, exception categories, the M2M link lifecycle, Record/RecordType repository methods, invalidation and auto_id.
* [Logging](./logging.md) - Levels, PII redaction, Referer/Origin sanitization, the loguru `extra=` quirk and the `diagnose=True` frame-locals leak.
* [Backend conventions](./backend-conventions.md) - Async rules, typing (PEP 695), error handling, the `Files` facade, service overview and admin CLI.
* [Models guide](./models.md) - Schema variants, computed fields, the `unique_by` storage form, search models, SQLite foreign-key enforcement.
* [Authentication and sessions](./auth-and-sessions.md) - Session cookie scope, the `/dicom-web` auth cache and failed-auth throttling.

# Project configuration

* [Project configuration and the clarinet_plan package](./plan-package.md) - How a downstream project declares record types and custom Python code, how those files are imported through the single clarinet_plan anchor, and why loading fails fast.
* [Config package guide](./config-package.md) - Settings, primitives, validators, reconciler, loader and exporter, plus how `plan/` code loads through the single `clarinet_plan` anchor and CustomCodeRegistry.
* [Schema hydration — dynamic field options](./schema-hydration.md) - How `x-options` markers resolve to `oneOf` arrays at runtime via built-in and `plan/schema_hydrators.py` hydrator callbacks.
* [Record data validators](./record-data-validator.md) - Python validators for cross-field and cross-element RecordData invariants that JSON Schema cannot express.

# Automation

* [RecordFlow workflow engine](./recordflow.md) - The event-driven DSL that creates, updates and invalidates records when statuses change, data is submitted or files move — triggers, actions, evaluation context and invalidation semantics.
* [Pipeline task queue](./pipeline.md) - The TaskIQ + RabbitMQ distributed task system — per-queue brokers, the pipeline_task decorator and its TaskContext, DB-backed chain advancement, retry/DLQ policy and run auditing.
* [RecordFlow service guide](./recordflow-service.md) - Action models, engine API, loader and settings.
* [Pipeline service guide](./pipeline-service.md) - Module map, `pipeline_task` usage, queue routing, built-in tasks, TaskContext and file-change detection.
* [Workflow graph](./workflow-graph.md) - The read-only graph builder, layered layout and audit providers behind the admin workflow view.

# Imaging and storage

* [Files and the anonymized-path contract](./files-and-anonymization.md) - Why Files is the entry point for turning a record into a path on disk, why resolvers raise AnonPathError instead of falling back to raw DICOM UIDs, the path-safety guards that keep a rendered filename inside the record's working directory, and the operator-configurable retention policy (retain-list and date-sentinel replacement).
* [Imaging stack](./imaging-stack.md) - How Clarinet talks to imaging systems — the async DICOM client against PACS, the DICOMweb proxy and its four-tier cache behind OHIF, and the HTTP integration with 3D Slicer.
* [Slicer service guide](./slicer-service.md) - Helper DSL, PacsHelper, per-client storage path, router endpoints, the context builder and hydration, the `__execResult` merge contract.
* [DICOM client guide](./dicom-client.md) - Retrieve modes, listener ownership, short retrieves, settings, series filter and the anonymization API surface.
* [DICOMweb proxy guide](./dicomweb-proxy.md) - The four-tier cache, disk warm-up from the pipeline, settings and cleanup service.

# API

* [API layer guide](./api-layer.md) - DI aliases, RBAC dependencies, router auth levels, middleware, the pipeline router and the DICOMweb endpoint table.
* [API URL reference for tests](./api-urls.md) - Endpoint URL constants and status-code conventions for tests — `tests/utils/urls.py`, 201/204/409 declarations, the pagination cap.
* [Record data API methods](./record-data-api.md) - The submit/update/prefill flow — preconditions, status transitions, triggered flows and the `context_info` markdown sidecar.

# Frontend

* [Frontend MVU — page contract](./frontend-page-contract.md) - The page module contract — exact signatures, Shared/OutMsg, effects, LoadStatus, cache and error handling.
* [Frontend — API, routing, forms](./frontend-routing-forms.md) - The frontend API layer, routing under sub-path deploys, the list-page filter/sort pattern, formosh forms and server-sanitized HTML.
* [Frontend — reference](./frontend-reference.md) - Decoder gotchas, the logging convention, common pitfalls and Gleam toolchain notes — where to look when stuck.
* [Frontend guide](./frontend.md) - Stack, source tree, adding a page, build commands and the auth contract.

# Testing

* [Debugging test failures](./test-debugging.md) - Capture output on the first run — jq recipes for digging through test reports and app logs.
* [Schema tests (Schemathesis)](./schemathesis.md) - Property-based API testing from the OpenAPI schema — running it and boundary-value handling.
* [E2E tests](./e2e-tests.md) - The Playwright suite — the Gleam/Lustre frontend stack, the VM sub-path deployment and where HTML selectors come from.
* [Testing conventions](./testing.md) - Test structure, auth fixtures, model factories, parallel execution and the DICOM test gate.

# CI, release and review

* [CI/workflow debugging](./ci-debugging.md) - Diagnose GitHub Actions failures through the `gh` CLI — external state first, code second.
* [Releasing Clarinet](./release.md) - Releases are cut by pushing a `v*` tag — CI builds the wheel and publishes the GitHub Release; hotfix flow.
* [Clarinet PR review checklist](./pr-review-checklist.md) - Project-specific `P<n>` checks read by the `pr-diff-reviewer` subagent before a pull request, in addition to the universal checklist.
* [Deployment](./deployment.md) - The KVM/libvirt deploy scripts, `vm.conf`, sub-path and downstream-project deploys.

**Adding a page** — one topic per page, with an `applies_to:` frontmatter whose globs match tracked files. List the page in the category it belongs to above, and log behaviour changes in [log.md](./log.md).
