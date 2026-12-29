## Why

About 5,300 lines of agent-facing documentation are reachable only through Claude Code. 18 operational reference pages live in `.claude/rules/` and are loaded by one harness through a `paths:` glob; `AGENTS.md` — the only file every harness merges — points at them (`AGENTS.md:147`) instead of carrying the knowledge. In zcode, the primary harness on this project, those pages are invisible unless the agent already knows the path. Five more files there are byte-identical twins of the shipped `clarinet/docs/<name>.md`, kept in sync by hand and by a parity test.

## What Changes

**One canon in `docs/kb/` (flat)**
- 17 path-scoped rules move verbatim with `git mv` under their own names; `.claude/rules/pr-review.md` moves as `docs/kb/pr-review-checklist.md`.
- Frontmatter `paths:` becomes `applies_to:` with the same globs: a routing hint for readers, not a harness load instruction.
- The Documentation Structure section of `AGENTS.md` becomes a "working in → read" routing table over every `docs/kb/` page; `docs/kb/index.md` gains categories and entries for the new pages and loses its `.claude/rules` framing.

**Twins retired**
- `.claude/rules/{recordflow-dsl,slicer-helper-api,pipeline-ops,file-registry,project-setup}.md` and `.claude/rules/README.md` are deleted; `clarinet/docs/<name>.md` is the canon. References to a twin are repointed there. `test_deep_docs_identical_to_rules_seeds` and `RULES_DIR` leave `tests/test_agent_scaffold.py` with them.

**References repointed, false wording dropped**
- Every repo-internal reference to `.claude/rules` is repointed: 10 nested `CLAUDE.md` (pointers only), 6 code files, 4 tests, `scripts/check-no-direct-working-folder.sh`, 8 `docs/` pages, `clarinet/docs/migration-orientation-0.10.17.md`, both `pr-diff-reviewer.md` definitions, `.claude/skills/openspec-bulk-archive-change/SKILL.md`, `AGENTS.md`, `.gitignore`.
- Claude Code "auto-loaded" claims are removed in a separate commit after the verbatim moves.

**Guard**
- New `tests/test_kb_integrity.py` with four checks: (a) no tracked text file outside an allowlist of downstream-delivery facts contains `.claude/rules`; (b) relative markdown links in `docs/kb/*.md` and `AGENTS.md` resolve; (c) every `applies_to:` glob matches a tracked file, except globs that name downstream project directories; (d) `docs/kb/index.md` lists every KB page and vice versa. The test skips in an installed wheel.

Out of scope — PR-B: folding the nested `CLAUDE.md` into the KB. PR-C (with #694): the downstream `clarinet agent init` destination, `paths:` in the shipped `clarinet/docs/*.md`, shipping `record-data-*`, and the guard's allowlist. Also out of scope: hook exemptions, moving skills/commands/agents, `CHANGELOG.md`, content deduplication and rewriting beyond paths and the "auto-loaded" wording.

## Capabilities

### New Capabilities

- `agent-docs-kb` — the repository's agent documentation lives under `docs/kb/` with no reference to the retired rules directory outside a downstream-delivery allowlist; its relative links resolve; every `applies_to:` glob matches a tracked file; the index lists every page. The four requirements are the four checks of `tests/test_kb_integrity.py`.

### Modified Capabilities

None — `openspec/specs/` holds no capability covering agent documentation.

## Impact

- Docs and tests only. No runtime behaviour of the framework changes.
- Moved: 18 files `.claude/rules/*.md` → `docs/kb/`. Deleted: 5 twins + `.claude/rules/README.md`.
- Edited: `AGENTS.md`, `.gitignore`, `docs/kb/index.md`, `docs/kb/log.md`, 6 existing `docs/kb/` pages, `docs/grid-workflows.md`, `docs/sse-presence-plan.md`, `clarinet/docs/migration-orientation-0.10.17.md`, 10 nested `CLAUDE.md`, `clarinet/config/{plan_package,python_loader}.py`, `clarinet/files/_template.py`, `clarinet/frontend/src/pages/records/new.gleam`, `clarinet/services/db_scrub/scrubber.py`, `clarinet/services/record_data_validation.py`, `tests/test_agent_scaffold.py`, `tests/test_api_409_declarations.py`, `tests/test_auth_logging.py`, `deploy/test/e2e/test_quarto_reports.py`, `scripts/check-no-direct-working-folder.sh`, `.claude/agents/pr-diff-reviewer.md`, `.zcode/agents/pr-diff-reviewer.md`, `.claude/skills/openspec-bulk-archive-change/SKILL.md`.
- Tests: `tests/test_agent_scaffold.py` loses `test_deep_docs_identical_to_rules_seeds`; new `tests/test_kb_integrity.py`.
- Downstream: none in this change. Open PRs that still edit `.claude/rules/` (#693, #694, #699) re-point their edits at the new locations on rebase.
