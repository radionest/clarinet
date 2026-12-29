# Clarinet — Code Style Guide

Clarinet is an imaging-centric framework for structured research workflows, built on FastAPI, SQLModel, and async architecture.

## Architecture

Layers, DI, exception flow, the app lifespan order and the shared-`AsyncSession`
rule: [docs/kb/architecture.md](docs/kb/architecture.md). Non-negotiables:

- Follow KISS, SOLID, DRY, YAGNI principles; composition over inheritance
- **Repository pattern**: all DB access through `clarinet/repositories/` — never query the DB in a router
- **Dependency injection**: reuse the `Annotated[X, Depends()]` aliases in `clarinet/api/dependencies.py`
- **Logger**: always `from clarinet.utils.logger import logger` — never import loguru directly
- **Settings**: `from clarinet.settings import settings` — env vars with `CLARINET_` prefix

## Code Style

- All Python tools run through **uv**: `uv run <command>`
- Docstrings: required on public functions with non-obvious behavior. Skip on trivial CRUD where name + types suffice. Focus on "why", gotchas, raises
- Custom exceptions from `clarinet.exceptions.http` (NOT_FOUND, CONFLICT, etc.)
- Async/await for all I/O; `asyncio.gather()` for parallel independent tasks (except on shared `AsyncSession` — see [docs/kb/architecture.md](docs/kb/architecture.md))

## Essential Commands

**Split**: Makefile = developer workflow (test, lint, build), CLI = operator/production tasks
(init, run, db, admin, worker, session, rabbitmq, ohif, deploy). `make help` lists all targets.

### Development (Makefile)

```bash
# Run servers
make run-dev                    # Full stack (API + frontend)
make run-api                    # API only (--headless)

# Code quality
make format                     # ruff format
make lint                       # ruff check --fix
make typecheck                  # mypy
make check                      # format + lint + typecheck in one pass
make pre-commit                 # All pre-commit hooks

# Running make/uv commands — never pipe (| tail, | tee) — truncates or buffers output
# For long-running commands, redirect to file:
# Use unique filenames when multiple worktrees may run in parallel:
#   timeout 120 make test-unit > /tmp/test-{worktree}.txt 2>&1
make test-fast                  # All tests in parallel, excludes schema + packaging (default)
make test-unit                  # DB-only tests in parallel (no external services)
make test                       # All tests sequential
make test-cov                   # With coverage
make test-integration           # Integration tests only
make test-all-stages            # Full pipeline (40min timeout): lint → unit → schema‖VM → fast → PG → E2E
                                # SKIP_VM=1 / SKIP_SCHEMA=1 to skip heavy stages, KEEP_VM=1 to keep VM

# Database (Alembic wrappers — local scratch alembic/ only; framework ships no migrations)
make db-upgrade                 # Apply migrations
make db-downgrade               # Rollback last migration
make db-migration               # Create new migration

# Frontend (gleam wrappers — faster than CLI)
make frontend-build             # Production build
make frontend-check             # Type-check (gleam check)
make frontend-format            # Format frontend src/test (gleam format)
make frontend-format-check      # Check Gleam formatting (CI gate)
make frontend-deps              # Install dependencies

# Build & cleanup
make build                      # Full package build
make clean                      # Clean artifacts
make dev-setup                  # Set up dev environment
```

### Operations (CLI)

```bash
uv run clarinet init [path]              # Scaffold a new project
uv run clarinet run [--headless]         # Start the server
uv run clarinet db init                  # Initialize DB with admin user
uv run clarinet admin create             # Create admin user
uv run clarinet admin reset-password     # Reset user password (any user, by email)
uv run clarinet worker [--queues ...]    # Run pipeline worker
uv run clarinet session stats            # Session statistics
uv run clarinet session cleanup          # Clean expired sessions (+ --days retention)
uv run clarinet session cleanup-once     # One-shot cleanup via SessionCleanupService
uv run clarinet session list-user UID    # List a user's sessions
uv run clarinet session revoke-user UID  # Revoke all sessions for a user
uv run clarinet session cleanup-all      # Delete ALL sessions (asks for confirmation)
uv run clarinet rabbitmq clean           # Delete orphaned test queues/exchanges
uv run clarinet rabbitmq status          # Show queue statistics
uv run clarinet ohif install             # Download/install OHIF Viewer (served at /ohif)
uv run clarinet deploy systemd           # Generate systemd unit files
uv run clarinet anon migrate-paths       # Relocate dcm_anon dirs after disk_path_template change
uv run clarinet anon scrub-db --patients # Anonymize a restored DB copy into a test-stand fixture (PHI scrub + audit)
uv run clarinet quarto new NAME          # Scaffold a Quarto report (.qmd + reference.docx)
uv run clarinet agent init [path]        # Install framework agent docs into a project (destination: `clarinet agent init --help`)
uv run clarinet agent update [path]      # Refresh those docs + re-resolve package links
uv run clarinet quality init [path]      # Install mypy/ruff/Makefile config into a project
uv run clarinet quality update [path]    # Refresh that managed config
```

## Anti-patterns

Avoid: direct loguru import (use `from clarinet.utils.logger import logger`), sync blocking ops in async functions.

### Token efficiency

- If a task requires code changes — `EnterWorktree` first, then explore. Don't read files on main only to re-read them in worktree
- Don't re-run a test without an `Edit` between runs. Flaky test — tell the user, don't retry silently
- `make check` instead of separate format/lint/typecheck calls
- Read related files in parallel (up to 5 Read calls in one message), not sequentially
- Don't use TaskCreate/TaskUpdate to break work into phases — only when the user explicitly asks for progress tracking
- **Edit existing files, Write only new ones.** `Write` on a path that already exists fails with `File has not been read yet` and forces an extra `Read` round-trip. For ≥3 sequential edits on one file, prefer a single `Read` + several `Edit`s over multiple `Write` rewrites
- After a structural change (function signature, behaviour of a shared helper), `./scripts/run_tests.sh -k "<pattern>" -q` BEFORE `make check` (make test targets don't forward pytest args) — type/lint pass doesn't catch behavioural regressions in tests that mocked the old contract

## Worktree Workflow

- Feature development: always enter a worktree via `EnterWorktree` before making changes
- **`Plan` / `python-developer` / `feature-dev:*` agents are blocked on main by `require-worktree-agent.sh`** (read-only `feature-dev:code-explorer` and `feature-dev:code-reviewer` are exempt). Enter the worktree before launching them — applies to research stages too (e.g. `feature-dev` phase 4 architecture spawns), not only when editing
- Quick fixes, typos, config changes — work directly in main, no worktree needed. **But** `require-worktree.sh` blocks `Edit`/`Write` on repo files when on main; `.claude/`, `openspec/` and harness infra (`AGENTS.md`, `CLAUDE.md`, `.gitignore`, `.github/`) are exempted (shared infra — edit in main), everything else under `clarinet/`, `tests/`, `alembic/`, `examples/` requires a worktree
- zcode sessions: same discipline, no `EnterWorktree` tool — create a worktree manually (`git worktree add`) before edits. The zcode hooks in `.zcode/config.json` (`require-worktree.py`, `block-branch-switch.py`) enforce main-is-read-only with the same exemptions as `require-worktree.sh`; they need a one-time trust approval in the zcode client
- To resume work in an existing worktree — use `EnterWorktree` with the same name. Never `cd` into worktree path directly
- **"Goto worktree of branch X"** — first run `git worktree list`, find the worktree that has branch X, then `EnterWorktree(name=<worktree-name>)`. Do NOT pass a branch name to `EnterWorktree` — it creates a *new* worktree with prefix `worktree-{name}`, causing double-prefix bugs
- Worktrees contain only git-tracked files. **Checked-in** under `.claude/` (whitelisted in `.gitignore`, visible in every worktree, edit normally + commit): `agents/`, `commands/`, `hooks/`, `skills/`, `settings.json`. `openspec/` is tracked as well — worktrees see specs, changes and the decisions register. Hooks always execute from `$CLAUDE_PROJECT_DIR/.claude/` (the main checkout) — worktree edits to `hooks/`/`settings.json` take effect only after merge to main. **Local-only** (NOT in git, edit via the main project path): `settings.local.json`, runtime dirs (`plans/`, `projects/`, `worktrees/`). Build artifacts (formosh) are not copied
- **First `make`/`pytest`/`uv` command in a fresh worktree creates a new venv** — wrap with `timeout 300` (or omit `timeout` for the very first invocation). Subsequent runs share the venv and need only the usual `timeout 120`
- `ExitWorktree(remove)` requires `discard_changes=true` if there are commits not in main (even if already pushed)
- **`gh pr merge --delete-branch` from inside a worktree leaves it on a deleted branch** — `git status` later shows "no branch / detached". Run `gh pr merge` from main and then `ExitWorktree(remove, discard_changes=true)`, or skip `--delete-branch` and let `ExitWorktree(remove)` clean up locally
- **For PRs in review prefer `ExitWorktree(keep)` until merge** — review cycles need the same branch back; `EnterWorktree` only creates new branches, so resuming after `remove` means manual `git worktree add` (awkward, easy to violate "no branch switch in root")
- **`gh pr create` gated by pre-PR review hook — run the review BEFORE the FIRST `gh pr create`, not before merge.** Issues found pre-create cost one review cycle; the same issues found mid-review cost N cycles (real incident: PR #257 followups U2/B1). Per harness: **Claude Code** — `Agent(subagent_type=pr-diff-reviewer)`; the subagent orchestrates the ensemble itself (definition `.claude/agents/pr-diff-reviewer.md`, gate `.claude/hooks/pre-pr-review.py`). **zcode** — `/pr-diff-review` from the reviewed worktree: the main session orchestrates the ensemble, because a zcode subagent has no `Agent` tool and cannot spawn reviewers; `Agent(subagent_type=pr-diff-reviewer)` alone is the serial single-agent fallback there (definition `.zcode/agents/pr-diff-reviewer.md`, skill `.zcode/skills/pr-diff-review/`, gate `~/.zcode/hooks/pre-pr-review.py`). Each harness reads its own directory only — zcode never loads `.claude/`, Claude Code never loads `.zcode/` — so the two definitions carry the same procedure and checklist and must be changed together. Gates and agents resolve the branch from their cwd. `SKIP_PR_REVIEW=1` is **forbidden** unless the user explicitly asks for it. Re-running before merge is only needed for substantive changes after review feedback — for ≤20 lines of edits to already-reviewed files the hook auto-updates the marker
- The Stop hook blocks session end in a worktree — ask the user to choose:
  1. **Push + PR**: commit all → `git push -u origin <branch>` → `Agent(pr-diff-reviewer)` → `gh pr create` → `ExitWorktree(keep)` (remove only after PR merges)
  2. **Keep**: `ExitWorktree(keep)` — worktree stays for later
  3. **Discard**: `ExitWorktree(remove, discard_changes=true)`

## Pre-commit Checklist

- `make check` passes (format + lint + typecheck); CI runs the same legs remotely (ruff, ruff-format, mypy, working-folder guard)
- **After `make check` — `Read` files again before any further `Edit`**: `ruff format` may have rewritten the source (line wrap, trailing commas, import order), and stale `Edit` strings will fail with "old_string not found"
- New untyped Python dependency → add it to a `[[tool.mypy.overrides]]` block with `ignore_missing_imports = true` in `pyproject.toml`. Otherwise `make typecheck` fails with `Library stubs not installed for "<pkg>"` after the first import
- Tests written and passing
- pr-diff-reviewer run before the **first** `gh pr create` (see Worktree Workflow); do not use `SKIP_PR_REVIEW=1` without explicit user request
- Docstrings on non-trivial public functions
- No secrets in code
- Conventional commit messages
- Schema change → CHANGELOG "Downstream migration" note (the framework ships no migrations — `docs/kb/persistence.md`)

## Documentation Structure

The knowledge base in `docs/kb/` holds durable, cross-cutting explanation; `AGENTS.md` is the one file every
harness loads — read the page for the area you are working in before changing it, and update that page in the
same pull request when the behaviour it describes changes. Most areas have a concept page (what the system
does and why) and a guide (how to work in its code): behaviour lives on the concept page, code-level
reference in the guide.

| Working in | Read |
|---|---|
| Backend architecture | [Architecture](docs/kb/architecture.md) — layers, DI, exception flow, lifespan order, async-session rule; [Backend conventions](docs/kb/backend-conventions.md) — async rules, typing (PEP 695), error handling, the `Files` facade, service overview, admin CLI |
| Domain model | [Domain model](docs/kb/domain-model.md) — patient/study/series/record, record types, status lifecycle, audit, RBAC; [Models guide](docs/kb/models.md) — schema variants, computed fields, `unique_by` storage, search models, SQLite foreign-key enforcement |
| Declaring record types | [RecordType flags and uniqueness](docs/kb/record-types.md) — unique_by partitions, shared_editing, edit locking, record caps |
| Persistence and repositories | [Persistence](docs/kb/persistence.md) — SQLModel + repository conventions, eager loading, migrations, SQLite/PostgreSQL pitfalls; [Repositories guide](docs/kb/repositories.md) — BaseRepository, exception categories, M2M link lifecycle, Record/RecordType repository methods, auto_id |
| Project configuration (`plan/`) | [clarinet_plan package](docs/kb/plan-package.md) — project config modes, custom-code loading, fail-fast contract; [Config package guide](docs/kb/config-package.md) — settings, primitives, validators, reconciler, loader, exporter, anchor machinery, registries |
| Record data | [record-data-api.md](docs/kb/record-data-api.md) — submit/update/prefill flow, `context_info` markdown sidecar; [record-data-validator.md](docs/kb/record-data-validator.md) — Python validators for cross-field and cross-element invariants |
| RecordFlow workflows | [RecordFlow](docs/kb/recordflow.md) — workflow DSL, triggers, evaluation context, invalidation semantics; [RecordFlow service guide](docs/kb/recordflow-service.md) — action models, engine API, loader, settings; [Workflow graph](docs/kb/workflow-graph.md) — read-only graph builder, layered layout, audit providers |
| Pipeline tasks | [Pipeline](docs/kb/pipeline.md) — TaskIQ queues, task contract, chains, retry/DLQ, run audit; [Pipeline service guide](docs/kb/pipeline-service.md) — module map, `pipeline_task` usage, queue routing, built-in tasks, TaskContext, file-change detection |
| Files and anonymization | [Files & anonymization](docs/kb/files-and-anonymization.md) — `Files` facade, anonymized-path contract, path-safety guards, anonymization entry points, retention policy |
| Imaging stack | [Imaging stack](docs/kb/imaging-stack.md) — orientation over the three integrations and the image-processing section; [DICOM client guide](docs/kb/dicom-client.md) — retrieve modes, listener ownership, short retrieves, settings, anonymization API; [DICOMweb proxy guide](docs/kb/dicomweb-proxy.md) — four-tier cache, pipeline warm-up, settings, cleanup; [Slicer service guide](docs/kb/slicer-service.md) — helper DSL, PacsHelper, per-client storage path, endpoints, context builder and hydration, `__execResult` contract |
| API routers and endpoints | [API layer guide](docs/kb/api-layer.md) — DI aliases, RBAC dependencies, router auth levels, middleware, pipeline router, DICOMweb endpoints; [api-urls.md](docs/kb/api-urls.md) — full endpoint URL table with status codes and auth |
| Schema hydration | [schema-hydration.md](docs/kb/schema-hydration.md) — dynamic field options resolver |
| Logging and auth sessions | [logging.md](docs/kb/logging.md) — levels, PII redaction, Referer/Origin sanitization, loguru `extra=` quirk, `diagnose=True` frame-locals leak; [auth-and-sessions.md](docs/kb/auth-and-sessions.md) — session cookie scope, the `/dicom-web` auth cache, failed-auth throttling |
| Frontend (Gleam/Lustre) | [frontend-page-contract.md](docs/kb/frontend-page-contract.md) — MVU page contract, Shared/OutMsg, effects, LoadStatus, cache, errors; [frontend-routing-forms.md](docs/kb/frontend-routing-forms.md) — API layer, routing under sub-path, list pattern, forms, server HTML; [frontend-reference.md](docs/kb/frontend-reference.md) — decoder gotchas, logging, common pitfalls, toolchain; [frontend.md](docs/kb/frontend.md) — stack, source tree, adding a page, build commands, auth contract |
| Tests | [testing.md](docs/kb/testing.md) — test structure, auth fixtures, model factories, parallel execution, DICOM gate; [test-debugging.md](docs/kb/test-debugging.md) — jq recipes for test/log analysis; [schemathesis.md](docs/kb/schemathesis.md) — property-based schema testing, boundary values; [e2e-tests.md](docs/kb/e2e-tests.md) — frontend stack, VM sub-path, Playwright selectors |
| CI, release and deployment | [ci-debugging.md](docs/kb/ci-debugging.md) — gh CLI / GitHub Actions debugging workflow; [release.md](docs/kb/release.md) — tag `v*` → CI builds the wheel and publishes the GitHub Release, hotfix flow; [deployment.md](docs/kb/deployment.md) — KVM/libvirt deploy scripts, `vm.conf`, sub-path and downstream-project deploys |
| Before opening a pull request | [PR review checklist](docs/kb/pr-review-checklist.md) — project-specific `P<n>` checks, applied in addition to the universal checklist |

## OpenSpec

This project **tracks `openspec/` in git** — specs, active changes and the
decisions register (`openspec/decisions.md`) are the design source of truth,
so they survive worktrees, reach the remote and are reviewable in PRs.

zcode: this **overrides** the global `openspec-artifacts` digest in
`~/.zcode/AGENTS.md` — here `openspec/` is committed; never symlink a local
spec store over this tracked directory.

Workflow: `propose → design → tasks` on the change branch → the PR diff carries
code **and** `openspec/changes/<name>/` → after merge, `openspec archive` on
`main` folds delta specs into `openspec/specs/`.

Spec style: `### Requirement:` blocks with SHALL/MUST normative language, each
followed by `#### Scenario:` blocks in WHEN/THEN/AND form — a requirement
without a scenario is incomplete. `tasks.md` uses `- [ ] N. ...` checkbox items
grouped under numbered sub-sections; every task is self-contained (files it
touches, command that verifies it) so it can be delegated to a weaker model or
subagent as a single unit with acceptance criteria.

Write a decision into `openspec/decisions.md` when you coin its `D<n>`/`F<n>`
number, never at archive.

Skills: `.claude/skills/openspec-*` (tracked): propose, new-change, ff-change,
continue-change, apply-change, verify-change, update-change, archive-change,
bulk-archive-change, explore, sync-specs, onboard.
