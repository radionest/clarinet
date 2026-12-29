## Context

Base: `origin/main` at `9672e858` (#878 merged while this change was being prepared; disjoint files). Worktree `.claude/worktrees/fold-nested-claude-md`, branch `docs/fold-nested-claude-md`. Not stacked on #693, #694 or #699 — their rule edits are re-pointed when they rebase.

**The fifteen nested guides** (lines on the base commit): `clarinet/services/dicom/CLAUDE.md` 344, `clarinet/models/CLAUDE.md` 281, `clarinet/services/slicer/CLAUDE.md` 264, `clarinet/CLAUDE.md` 227, `clarinet/services/pipeline/CLAUDE.md` 224, `clarinet/config/CLAUDE.md` 212, `tests/CLAUDE.md` 194, `clarinet/services/recordflow/CLAUDE.md` 165, `clarinet/repositories/CLAUDE.md` 124, `clarinet/api/CLAUDE.md` 103, `clarinet/services/dicomweb/CLAUDE.md` 98, `clarinet/frontend/CLAUDE.md` 105, `clarinet/services/workflow_graph/CLAUDE.md` 53, `clarinet/services/image/CLAUDE.md` 52, `deploy/CLAUDE.md` 48 — 2,494 lines. PR-A (#858) repointed their `.claude/rules` pointers and left the bodies in place.

**The knowledge base after PR-A**: 27 pages plus `index.md` and `log.md`. Nine concept pages predate PR-A and were "gathered from" the nested guides (`log.md`, 2026-07-21), so they overlap them: `architecture`, `domain-model`, `record-types`, `persistence`, `plan-package`, `recordflow`, `pipeline`, `imaging-stack`, `files-and-anonymization`. Five PR-A pages describe the same code as a nested guide and are its natural other half: `api-deps` (↔ `api/`), `custom-code-loading` (↔ `config/`), `logging-pii` (↔ the Logging section of `clarinet/CLAUDE.md`), `record-repo` (↔ `repositories/`), `slicer-context` (↔ `services/slicer/`).

**Work list — `git grep -n -F 'CLAUDE.md'` on the base commit**: 158 lines in 77 files. 97 lines are the migration history under `openspec/**` (archived and active changes) and stay untouched. The other 61 lines, in 40 files:

| Kind | File:line → what it names | Owner |
|---|---|---|
| Inside the folded guides | `clarinet/CLAUDE.md:91,102,103,104,151` → config, models, repositories, api, services guides; `clarinet/api/CLAUDE.md:56` → config guide; `clarinet/frontend/CLAUDE.md:90` → "backend CLAUDE.md"; `clarinet/models/CLAUDE.md:39,77` → `clarinet/CLAUDE.md` "File path resolution", config guide; `clarinet/services/dicom/CLAUDE.md:194,282` → deploy guide, models guide "Primary keys"; `clarinet/services/dicomweb/CLAUDE.md:38,96` → dicom guide "Short retrieves"; `tests/CLAUDE.md:7,101` → root `CLAUDE.md` Essential Commands, repositories guide "M2M Link Lifecycle" | repoint (docs) |
| Code comments and docstrings | `clarinet/api/routers/record.py:687`, `clarinet/api/routers/slicer.py:191`, `clarinet/services/record_type_service.py:273`, `clarinet/services/slicer/service.py:86` → slicer guide "`__execResult` Result-Merging Contract"; `clarinet/files/_anon.py:12` → dicom guide; `clarinet/services/record_data_validation.py:47,161` → `clarinet/CLAUDE.md`; `clarinet/utils/file_link_sync.py:34` → repositories guide "M2M Link Lifecycle" | repoint (code) |
| Tests | `tests/config.py:87`, `tests/test_pacs_probe.py:3` → deploy guide; `tests/migration/test_schema_integrity.py:260` → models guide; `tests/integration/test_record_type_api.py:665`, `tests/integration/test_config_reconciler.py:881` → tests guide; `tests/test_agent_scaffold.py:21` → `docs/kb/slicer-context.md` (the `KB_SLICER_CONTEXT` path constant) | repoint (tests) |
| Knowledge base pages | `docs/kb/architecture.md:186-187` → frontend guide and "path-scoped rules"; `docs/kb/frontend-page-contract.md:10` → frontend guide; `docs/kb/persistence.md:59` → repositories guide; `docs/kb/record-data-validator.md:92` → `clarinet/CLAUDE.md`; `docs/kb/pr-review-checklist.md:25` → models guide; `docs/kb/record-repo.md:111` → models guide (the page is absorbed; the pointer is rewritten where its content lands) | repoint (docs); `architecture.md` and `frontend-page-contract.md` in the frontend dedup |
| Other documentation | `docs/DICOM_CLIENT.md:20` → link to `../clarinet/services/dicom/CLAUDE.md` | repoint (docs) |
| Router | `AGENTS.md:21` → `clarinet/CLAUDE.md`; `:149-150` → "Nested `CLAUDE.md` files keep their own bodies until they are folded in"; `:172` → the per-directory-overviews bullet | routing |
| Harness definitions | `.claude/agents/pr-diff-reviewer.md:63` and `.zcode/agents/pr-diff-reviewer.md:77` → A1 "any nested `CLAUDE.md` whose directory overlaps with `$FILES`"; `.zcode/agents/pr-diff-reviewer.md:66` → "zcode does not auto-load nested `CLAUDE.md` files" | harness |
| Root file — stays | `AGENTS.md:118`, `.claude/agents/pr-diff-reviewer.md:53,62,78,94,95`, `.zcode/agents/pr-diff-reviewer.md:92`, `.claude/hooks/require-worktree.sh:18`, `.claude/hooks/worktree-stop.sh:53`, `.zcode/hooks/require-worktree.py:5,21`, `.gitignore:40` — they name the root `CLAUDE.md` symlink (mode 120000 → `AGENTS.md`) or the project rules generically | — |
| History — stays | `docs/kb/log.md:54` (the 2026-07-21 initialization record) | — |
| PR-C — stays | `clarinet/docs/project-setup.md:21,72`, `examples/project_template/settings.toml:2`, `examples/project_template/.claude/CLAUDE.md`, `clarinet/cli/templates.py:19`, `clarinet/files/facade.py:189`, `tests/test_agent_scaffold.py:23`, `tests/test_files_facade.py:304` | — |

**Second work list — references to the five absorbed pages** (`git grep -n -E 'custom-code-loading|api-deps\.md|logging-pii|record-repo|slicer-context\.md'`): code `clarinet/config/plan_package.py:19`, `clarinet/config/python_loader.py:9` (→ `custom-code-loading`), `clarinet/files/_template.py:206`, `clarinet/services/db_scrub/scrubber.py:172` (→ `logging-pii`); tests `tests/test_auth_logging.py:6`, `tests/test_agent_scaffold.py:21`; pages `docs/kb/plan-package.md:231`, `docs/kb/record-data-validator.md:167`, `docs/kb/schema-hydration.md:14`, `docs/kb/files-and-anonymization.md:514`, `docs/kb/pr-review-checklist.md:17,74,75,77`, `docs/kb/index.md:20,21,26,39,43`, `AGENTS.md:157,158,164,165,166`, and the folded guides named in the first list. `clarinet/docs/project-setup.md:50` names the retired `.claude/rules/custom-code-loading.md` and is PR-C.

**Baseline** (WSL, root `.venv`, worktree cwd): the test command is
`/mnt/c/Users/radio/Projects/clarinet/.venv/bin/python -B -m pytest -o addopts='' -n 0 -p no:cacheprovider tests/test_agent_scaffold.py tests/test_api_409_declarations.py tests/test_auth_logging.py tests/test_kb_integrity.py tests/migration/test_schema_integrity.py`
— PR-A's three files plus the guard plus the one migration test file this change edits — and reports `71 passed, 1 warning` on the base (the warning is the pre-existing `StarletteDeprecationWarning`).

`openspec validate <change> --strict` (CLI 1.6.0) rejects a change without a delta, and a delta carries no Purpose: "Purpose lives only in archived `openspec/specs/` specs".

## Goals / Non-Goals

**Goals:**

- One guide per subsystem under `docs/kb/`, reachable from `AGENTS.md`; no nested instruction file remains.
- Verbatim moves in their own commits; history of each guide follows the file.
- No unique fact lost: what a guide restated moves behind a link to the concept page that owns it; what only the guide knew stays or moves to that page.
- Every reference to a folded file repointed, both `pr-diff-reviewer.md` definitions changed together, and a guard that keeps the layout.

**Non-Goals:**

- `clarinet/docs/**` (two pointers go stale until PR-C), `examples/project_template/**`, `clarinet/cli/main.py`, `clarinet/cli/templates.py`, the `paths:` frontmatter of the shipped docs, the guard's `.claude/rules` allowlist, PR #693/#694.
- The `docs/kb/pipeline.md:75` and `docs/kb/recordflow.md:45` parts of #544, #836 (shipped `pipeline-ops.md`), #509, #471.
- Rewriting for style, `CHANGELOG.md`, historical records in `openspec/**` and `docs/kb/log.md`, runtime behaviour.

## Decisions

Approval record: the decisions below go to the operator at the hard gate before `tasks.md` is written; the outcome is recorded under "Gate outcome" at the end of this file.

### Page map — one page per subsystem

| Source (base lines) | Page in `docs/kb/` | `applies_to:` |
|---|---|---|
| `clarinet/CLAUDE.md` (227), all but the two sections below | `backend-conventions.md` | `clarinet/**` |
| its `## Logging` (l.71–82) + `logging-pii.md` | `logging.md` | the five globs of `logging-pii.md` |
| its `## Session Management` to the end of "Failed-auth throttling" (l.168–218) | `auth-and-sessions.md` | `clarinet/api/auth_config.py`, `clarinet/api/routers/auth.py`, `clarinet/utils/session.py`, `clarinet/services/session_cleanup.py` |
| `clarinet/api/CLAUDE.md` (103) + `api-deps.md` | `api-layer.md` | `clarinet/api/**` |
| `clarinet/config/CLAUDE.md` (212) + `custom-code-loading.md` | `config-package.md` | the eight globs of `custom-code-loading.md`, `clarinet/config/**` |
| `clarinet/models/CLAUDE.md` (281) | `models.md` | `clarinet/models/**` |
| `clarinet/repositories/CLAUDE.md` (124) + `record-repo.md` | `repositories.md` | `clarinet/repositories/**` |
| `clarinet/services/recordflow/CLAUDE.md` (165) | `recordflow-service.md` | `clarinet/services/recordflow/**` |
| `clarinet/services/pipeline/CLAUDE.md` (224) | `pipeline-service.md` | `clarinet/services/pipeline/**` |
| `clarinet/services/dicom/CLAUDE.md` (344) | `dicom-client.md` | `clarinet/services/dicom/**` |
| `clarinet/services/dicomweb/CLAUDE.md` (98) | `dicomweb-proxy.md` | `clarinet/services/dicomweb/**` |
| `clarinet/services/slicer/CLAUDE.md` (264) + `slicer-context.md` | `slicer-service.md` | `clarinet/services/slicer/**`, `tasks/**/slicer_hydrators.py`, `plan/**/slicer_hydrators.py` |
| `clarinet/services/image/CLAUDE.md` (52) | the `## Image processing` section of `imaging-stack.md` | `imaging-stack.md` gains `clarinet/services/image/**` |
| `clarinet/services/workflow_graph/CLAUDE.md` (53) | `workflow-graph.md` | `clarinet/services/workflow_graph/**` |
| `clarinet/frontend/CLAUDE.md` (105) | `frontend.md` | `clarinet/frontend/**` |
| `tests/CLAUDE.md` (194) | `testing.md` | `tests/**` |
| `deploy/CLAUDE.md` (48) | `deployment.md` | `deploy/**` |

The root `clarinet/CLAUDE.md` is not a subsystem but three topics, so it lands as three pages; every other file is one page. New pages carry `applies_to:` frontmatter only, the PR-A shape; the globs also drive the A1 reviewer (below). Result: 27 − 5 + 16 = 38 pages.

`services/image/CLAUDE.md` moves in the verbatim commit as `docs/kb/image-processing.md` so that commit is fifteen pure renames, and is folded into `imaging-stack.md` in the merge stage.

Alternative — keep the five PR-A pages beside the new guides (no merges): leaves two pages per subsystem, the duplication this change exists to remove. Alternative — fold each guide into its concept page (DICOM into `imaging-stack.md`, models into `domain-model.md`): turns 344- and 281-line overviews out of pages meant as orientation.

### One page each for DICOM, models and Slicer

`dicom-client.md` (344 lines), `models.md` (281) and `slicer-service.md` (264 + 95) each stay one page. They are the three largest guides and each covers topics that could be split — retrieve modes against anonymization, schema pitfalls against the status lifecycle, the helper DSL against the `__execResult` contract. A split would make `applies_to:` the only way to find the right half, and the overview pages keep their orientation role by shrinking instead (next decision).

Alternative — split by topic (DICOM client / anonymization; models / migrations; Slicer service / context): more entries to route and index for no reader gain at these sizes.

### Guides and concept pages — the dedup rule

After the moves every subsystem has a concept page (what the system does and why; the nine original pages) and a guide (how to work in its code; the moved files). The rule for the dedup commits:

1. Behaviour, invariants and rationale belong to the concept page. Module maps, signatures, settings tables, usage snippets, conventions, pitfalls and test recipes belong to the guide.
2. A guide passage that restates behaviour a concept page already states becomes a one-line link to that page's section. If the guide's version carries a fact the concept page lacks, the fact moves to the concept page first.
3. An overview section on a concept page that summarizes a subsystem with its own guide shrinks to orientation plus a link: `imaging-stack.md` → `dicom-client.md`, `dicomweb-proxy.md`, `slicer-service.md`; `recordflow.md` → `workflow-graph.md`; `architecture.md` "Frontend" → `frontend.md`.
4. Where a guide and a concept page disagree, the code decides: the writer checks the source and keeps the true statement on the concept page. Known conflict: `models/CLAUDE.md` "Record Level Validation" says the `RecordBase.validate_record_level` model validator enforces the level rule, while `domain-model.md` says that validator never runs (`table=True` models skip validation; `RecordRepository.check_constraints` enforces it). Also `models/CLAUDE.md:174` names `clarinet/frontend/clarinet/api/` for the Gleam types where `persistence.md:96` names `clarinet/frontend/src/api/`.
5. Inside one guide, a fact stated twice after a merge (or already: `pipeline/CLAUDE.md` describes `auto_submit` at l.90–98 and again at l.172–174) is stated once.
6. No rewriting for style; untouched paragraphs stay byte-identical. Pointers and relative links are not fixed here — the repoint stage owns them.

Duplicate inventory per dedup commit (guide section ↔ concept page home):

| Guide | Restates | Home |
|---|---|---|
| `backend-conventions.md` | `asyncio.gather` + shared session, lifespan shutdown, Alembic migrations, `Files` entry point | `architecture.md` (two sections), `persistence.md` "Who owns migrations", `files-and-anonymization.md`; the guide keeps the `Files` API snippet and the config-loader facts |
| `auth-and-sessions.md` | the `/dicom-web` auth cache (also in `api-deps.md` → `api-layer.md`), the session cookie scope (also `architecture.md` "Frontend") | the guide is the home for both; `api-layer.md` keeps the `DicomWebUserDep` line with a link |
| `api-layer.md` | record audit trail, RecordFlow dispatch, `require_mutable_config` | `domain-model.md` "Audit trail", `recordflow.md` "How triggers get dispatched", `config-package.md` "API Guards"; the router auth table, middleware, exception handlers, SPA catch-all, pipeline router and DICOMweb endpoint table stay |
| `config-package.md` | config modes, output-path uniqueness, grid conformance, reconciler algorithm and shared-file check, import contract, bootstrap | `plan-package.md` (the contract), `custom-code-loading.md` (now the same page); the guide keeps settings, primitives, signatures, folder layouts, exporter, anchor machinery and registry; the guide's finer facts (the `{parent_id}` FK-column note, `on_grid_mismatch` on metadata-only `PATCH /data`, the empty-set rejection, `editable`, deprecated `unique_per_user`) move to `plan-package.md` / `record-types.md` |
| `models.md` | schema naming, `empty_to_none`, computed fields, eager loading, timestamps listener, parent-child, `unique_by`, `Patient.auto_id`, file registry, `preparing`/`blocked` lifecycle, PKs `int \| None`, the four pitfalls, additive migrations, type aliases | `persistence.md`, `domain-model.md`, `record-types.md`, `repositories.md` (auto_id); the guide keeps `RecordFindResult`, the `@property` mypy note, the `unique_by` storage form, SQLite FK enforcement |
| `repositories.md` | base API table, NULL comparison, eager-loading rules | `persistence.md`; the guide is the home of the "M2M Link Lifecycle" procedure (`persistence.md:59` and two code comments point at it), the exception categories, `RecordSearchCriteria` and the absorbed `record-repo.md` tables |
| `dicom-client.md` | anonymization contract backend vs UX paths, `*Read` models carry no path logic | `files-and-anonymization.md`; the guide keeps retrieve modes, listener ownership, short retrieves, settings, series filter, batch C-STORE, semaphore, errors, API surface |
| `dicomweb-proxy.md`, `slicer-service.md` | the overview sections of `imaging-stack.md`; the per-client storage path (three copies: `imaging-stack.md`, `slicer/CLAUDE.md`, `api-deps.md`) | the guides; `imaging-stack.md` keeps orientation and gains nothing new — its `dicomweb_backend` paragraph and the `dicom_cmove_timeout` rationale move to `dicomweb-proxy.md`, its storage-path validation details to `slicer-service.md` |
| `pipeline-service.md`, `recordflow-service.md`, `workflow-graph.md` | queues, task contract, chains, retry/DLQ, audit; triggers, actions, context, invalidation, inheritance; the visualisation paragraph | `pipeline.md`, `recordflow.md`; the guides keep module tables, full snippets, broker API, built-in task knobs, action constructor signatures, engine API, loader mechanics |
| `frontend.md` | page module contract, auth contract, anti-patterns; `architecture.md` "Frontend" | `frontend-page-contract.md`, `frontend-reference.md` §12, `frontend.md` (the overview home for the `src/` tree and the new-page checklist) |
| `testing.md` | run commands, URL constants and status codes, module-level singletons, identity-map caching | `test-debugging.md`, `api-urls.md`, `architecture.md`, `persistence.md`; the guide keeps structure, auth fixtures, factories table, fixture hierarchy, parallel execution, DICOM gate, verbosity, report location |

`logging.md` and `deployment.md` restate nothing and get no dedup commit.

Alternative — dedup by deleting only near-verbatim paragraphs and leaving the rest: keeps every "two sources of truth" pair the `AGENTS.md` lead warns about.

### Commit plan — one commit, one writer dispatch, one audit

Order as in PR-A: move → merge the paired page → dedup → repoint → delete → routing → guard. Twenty-five commits; each is one item in `tasks.md`.

| # | Commit | Content |
|---|---|---|
| 0 | `docs(openspec): propose fold-nested-claude-md` | this change's artifacts (controller) |
| 1 | `docs(kb): move nested CLAUDE.md guides into docs/kb` | fifteen `git mv` renames, 100 % each |
| 2.1–2.6 | `docs(kb): fold <page> into <guide>` | the six pair merges below |
| 3.1–3.10 | `docs(kb): deduplicate <guide> against <concept page>` | the ten dedup commits of the inventory |
| 4.1 | `chore: point code comments at the folded guides` | 11 code files, comments and docstrings only |
| 4.2 | `test: point test comments at the folded guides` | 7 test files, comments and `KB_SLICER_CONTEXT` |
| 4.3 | `docs: repoint references to the folded guides` | `docs/DICOM_CLIENT.md`, 6 knowledge base pages that link a folded file, and every pointer or relative link inside the sixteen new pages |
| 4.4 | `chore(harness): read kb pages by applies_to in the diff review` | both `pr-diff-reviewer.md` |
| 5 | `docs(kb): remove the pages folded into the guides` | `git rm` of `api-deps`, `custom-code-loading`, `logging-pii`, `record-repo`, `slicer-context` |
| 6 | `docs(kb): route AGENTS.md to the folded guides and index the new pages` | `AGENTS.md`, `docs/kb/index.md`, `docs/kb/log.md` |
| 7 | `test(kb): forbid nested instruction files` | guard check (e), module docstring, the Purpose |

The six merges: 2.1 `api-layer.md` ← `api-deps.md`; 2.2 `config-package.md` ← `custom-code-loading.md`; 2.3 the split of `backend-conventions.md` into `logging.md` (its `## Logging` + `logging-pii.md`) and `auth-and-sessions.md`; 2.4 `repositories.md` ← `record-repo.md`; 2.5 `slicer-service.md` ← `slicer-context.md`; 2.6 `imaging-stack.md` ← `image-processing.md`, the only merge that removes the absorbed file at once (nothing references the intermediate name).

A merge is mechanical: the absorbed page's `applies_to` items join the guide's frontmatter, its body is appended after the guide's last section with its `#` title line as the block heading and its "Deep reference" line dropped; the absorbed PR-A page itself stays on disk until commit 5 so that every link keeps resolving until its repoint. "Deletion" in the order means those five pages.

Between commit 1 and commit 6 the guard's link check (b) and index check (d) are red by design: the moved pages carry relative links one directory level too deep and are not indexed yet. Items before commit 6 verify with the test command on the five non-guard files and their own greps; the full guard is green from commit 6 on. The branch is squash-merged, as PR-A was.

Alternative — fewer, larger commits (one dedup commit for all guides): one writer would hold ten pages and four concept pages in one brief, and a single audit would have no per-page boundary.

### Guard — a fifth check

`tests/test_kb_integrity.py` gains `test_no_nested_instruction_files`: among `_tracked_files()`, every path whose basename is `CLAUDE.md` or `AGENTS.md` must be in `INSTRUCTION_FILE_ALLOWLIST` (the root pair and `examples/project_template/.claude/CLAUDE.md`, all stored lowercase); anything else fails the test naming the file. Basenames and allowlist paths are compared without regard to case (pre-PR review finding C4): a `core.ignorecase` checkout — Windows, macOS — resolves `claude.md` as `CLAUDE.md`, so a case variant must trip the guard too. The root `CLAUDE.md` is the symlink every harness but zcode reads; the root `AGENTS.md` is the router; the template file is downstream delivery and moves in PR-C. The module docstring gains the fifth check. The module-level `pytestmark` skip covers the installed-wheel case as it does the other four.

Both harness names are checked: Claude Code loads nested `AGENTS.md` files the same way, and a guide committed under that name would be the same regression. Alternative — `CLAUDE.md` only, the literal wording of the brief: one rename away from a false pass.

Proof: plant `clarinet/api/CLAUDE.md` and `clarinet/api/AGENTS.md` as tracked files, run the guard, record the failing summary naming both, unplant, show `git status --short` clean.

### Spec delta and the Purpose

The delta `specs/agent-docs-kb/spec.md` adds one requirement, "No nested instruction files", with four scenarios (a nested `CLAUDE.md`, a nested `AGENTS.md`, the allowlisted three, the installed wheel). The four existing requirements are unchanged.

The Purpose cannot travel in a delta, so commit 7 edits `openspec/specs/agent-docs-kb/spec.md` directly and replaces the `TBD` line with:

> The repository's agent-facing documentation has one home: the knowledge base under `docs/kb/`, routed by `AGENTS.md`. It is harness-independent — no per-directory instruction file and no harness-specific rule directory shadows it — and it stays navigable: every relative link resolves to a tracked file, every page scope glob matches tracked files, and the index lists every page.

Alternative — leave the Purpose for the operator to write after archive: the change that makes the spec true is the one that knows what it says.

### A1 reads pages by `applies_to`; both definitions change together

In both `pr-diff-reviewer.md` the A1 clause "plus any nested `CLAUDE.md` whose directory overlaps with `$FILES`" becomes "plus every `docs/kb/*.md` page whose `applies_to:` globs match a path in `$FILES` (read the frontmatter blocks under `docs/kb/` and match each glob against the changed paths)"; the checklist mapping stays as the second source. The zcode note at `.zcode/agents/pr-diff-reviewer.md:66` loses "nested `CLAUDE.md` files or". `docs/kb/pr-review-checklist.md` "KB pages to re-read" re-points its three rows at `api-layer.md`, `repositories.md`, `slicer-service.md`.

PR-A wording leftovers go in the same change: "Related rules:" → "Related pages:" in `docs/kb/frontend-{page-contract,reference,routing-forms}.md:12`; `docs/kb/architecture.md:186-188` loses "path-scoped rules" and names `frontend.md`; `docs/kb/frontend-page-contract.md:10` points at `frontend.md` instead of "`clarinet/frontend/CLAUDE.md`".

### #543 and the nested part of #544

`clarinet/services/pipeline/CLAUDE.md:100-103` (→ `pipeline-service.md`) still says the wrapper "computes checksums for all files accessed via `ctx.files` (resolve/exists/glob)". Since #428 `_detect_file_changes` (`clarinet/services/pipeline/task.py`) diffs two full-registry `Files.checksums()` maps and never reads `files.accessed`; #542, which would restore per-access coverage, is open. The paragraph is replaced in dedup commit 3.8 by:

> **Automatic file change detection**: after a successful run the wrapper takes a second full-registry `Files.checksums()` map and reports every file definition whose on-disk state changed — added, modified or removed — to `POST /patients/{id}/file-events`, which triggers RecordFlow file flows (e.g. `file(master_model).on_update().invalidate_all_records(...)`). Only files declared on the record type count: `Files.checksums()` iterates `record_type.file_registry` and `files.accessed` is not consulted, so a task that writes an undeclared file emits no event (#542) — declare it, as `intermediate` when the record does not otherwise own it (#544).

The commit message carries `Closes #543`; #544 stays open for its two concept-page lines.

## Risks / Trade-offs

- Guard checks (b) and (d) are red at the intermediate commits 1–5 (accepted above).
- The history of an absorbed PR-A page ends at its deletion commit; `git log --follow` on a guide tracks the nested file only.
- Two pointers in the shipped `clarinet/docs/project-setup.md` (`:72` names `clarinet/config/CLAUDE.md`) go stale until PR-C.
- #693, #694 and #699 still edit `.claude/rules/` and nested `CLAUDE.md` files; they conflict until rebased.
- A dedup that moves a fact to a concept page can drop it; the per-commit audit re-derives "nothing unique lost" from the pre-commit text.
- `make test-all-stages` is not run for a documentation change; the test command, ruff and mypy cover the edited files.

## Migration Plan

None for downstream projects: this change alters nothing shipped. Rollback is a plain revert.

## Open Questions

None.

## Gate outcome

Asked 2026-12-29; the operator approved every recommended option:

- Page map as planned — sixteen pages plus the image section of `imaging-stack.md`, the five PR-A pages folded in; one page each for DICOM, models and Slicer.
- Guard check (e) names both `CLAUDE.md` and `AGENTS.md`, allowlist of three paths; the delta adds the requirement and commit 7 rewrites the Purpose.
- Twenty-five commits, one writer dispatch and one audit each, in the PR-A order.
- The dedup rule with its per-page inventory, conflicts resolved from the code; the #543 / #544 paragraph replaced as drafted.
- `docs/kb/pipeline.md:75` (the concept-page part of #544) stays out of scope and is reported, not fixed.

After the pre-PR diff review (2026-12-29, verdict PASS on `be7b61b0`) the operator chose both offered fixes: the guard compares names without regard to case (review finding C4, low-confidence), and the RecordFlow DSL example names the parent its demo type requires (an inaccuracy carried verbatim from the old guide, review comment of PR #724).
