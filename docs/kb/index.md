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
* [Record repository specialized methods](./record-repo.md) - Beyond `BaseRepository` — RecordRepository and RecordTypeRepository read/fetch helpers, invalidation and auto_id.
* [Logging PII and headers](./logging-pii.md) - What `scrub_sensitive` redacts and what it does not — sanitize Referer/Origin before logging, the loguru `extra=` quirk and the `diagnose=True` frame-locals leak.

# Project configuration

* [Project configuration and the clarinet_plan package](./plan-package.md) - How a downstream project declares record types and custom Python code, how those files are imported through the single clarinet_plan anchor, and why loading fails fast.
* [Custom code loading from `plan/`](./custom-code-loading.md) - How `plan/` Python reaches the server through the single `clarinet_plan` anchor — the CustomCodeRegistry and where each kind of project code is loaded.
* [Schema hydration — dynamic field options](./schema-hydration.md) - How `x-options` markers resolve to `oneOf` arrays at runtime via built-in and `plan/schema_hydrators.py` hydrator callbacks.
* [Record data validators](./record-data-validator.md) - Python validators for cross-field and cross-element RecordData invariants that JSON Schema cannot express.

# Automation

* [RecordFlow workflow engine](./recordflow.md) - The event-driven DSL that creates, updates and invalidates records when statuses change, data is submitted or files move — triggers, actions, evaluation context and invalidation semantics.
* [Pipeline task queue](./pipeline.md) - The TaskIQ + RabbitMQ distributed task system — per-queue brokers, the pipeline_task decorator and its TaskContext, DB-backed chain advancement, retry/DLQ policy and run auditing.

# Imaging and storage

* [Files and the anonymized-path contract](./files-and-anonymization.md) - Why Files is the entry point for turning a record into a path on disk, why resolvers raise AnonPathError instead of falling back to raw DICOM UIDs, the path-safety guards that keep a rendered filename inside the record's working directory, and the operator-configurable retention policy (retain-list and date-sentinel replacement).
* [Imaging stack](./imaging-stack.md) - How Clarinet talks to imaging systems — the async DICOM client against PACS, the DICOMweb proxy and its four-tier cache behind OHIF, and the HTTP integration with 3D Slicer.
* [Slicer — context builder and hydration](./slicer-context.md) - How the Slicer context dict is assembled layer by layer and extended from project `slicer_hydrators`.

# API

* [API — DI aliases and reference](./api-deps.md) - The dependency-injection aliases in `clarinet/api/dependencies.py` — RBAC role and capability checks, factory patterns, DICOMweb endpoints; reuse them instead of new `Depends()` wrappers.
* [API URL reference for tests](./api-urls.md) - Endpoint URL constants and status-code conventions for tests — `tests/utils/urls.py`, 201/204/409 declarations, the pagination cap.
* [Record data API methods](./record-data-api.md) - The submit/update/prefill flow — preconditions, status transitions, triggered flows and the `context_info` markdown sidecar.

# Frontend

* [Frontend MVU — page contract](./frontend-page-contract.md) - The page module contract — exact signatures, Shared/OutMsg, effects, LoadStatus, cache and error handling.
* [Frontend — API, routing, forms](./frontend-routing-forms.md) - The frontend API layer, routing under sub-path deploys, the list-page filter/sort pattern, formosh forms and server-sanitized HTML.
* [Frontend — reference](./frontend-reference.md) - Decoder gotchas, the logging convention, common pitfalls and Gleam toolchain notes — where to look when stuck.

# Testing

* [Debugging test failures](./test-debugging.md) - Capture output on the first run — jq recipes for digging through test reports and app logs.
* [Schema tests (Schemathesis)](./schemathesis.md) - Property-based API testing from the OpenAPI schema — running it and boundary-value handling.
* [E2E tests](./e2e-tests.md) - The Playwright suite — the Gleam/Lustre frontend stack, the VM sub-path deployment and where HTML selectors come from.

# CI, release and review

* [CI/workflow debugging](./ci-debugging.md) - Diagnose GitHub Actions failures through the `gh` CLI — external state first, code second.
* [Releasing Clarinet](./release.md) - Releases are cut by pushing a `v*` tag — CI builds the wheel and publishes the GitHub Release; hotfix flow.
* [Clarinet PR review checklist](./pr-review-checklist.md) - Project-specific `P<n>` checks read by the `pr-diff-reviewer` subagent before a pull request, in addition to the universal checklist.

**Adding a page** — one topic per page, with an `applies_to:` frontmatter whose globs match tracked files. List the page in the category it belongs to above, and log behaviour changes in [log.md](./log.md).
