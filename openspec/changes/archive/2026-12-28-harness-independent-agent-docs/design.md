## Context

`git grep -l -F '.claude/rules'` on the base commit `43577861` lists the files this change touches. `.claude/rules/` holds 23 rule files plus `README.md`: 17 unique rules, `pr-review.md`, and 5 byte-identical twins of `clarinet/docs/<name>.md`. `docs/kb/` and `.claude/rules/` sit at the same depth, so a `git mv` keeps every `../../…` relative link valid.

Eight globs across four pages match no tracked file in this repository: `plan/workflows/**` (`record-data-api`), `plan/validators*.py`, `plan/validators/**`, `examples/**/plan/validators*.py` (`record-data-validator`), `tasks/**/schema_hydrators.py`, `plan/**/schema_hydrators.py` (`schema-hydration`), `tasks/**/slicer_hydrators.py`, `plan/**/slicer_hydrators.py` (`slicer-context`). They describe where a downstream project keeps custom code, not this repo.

`openspec validate <change> --strict` (CLI 1.6.0) rejects a change with no delta: "Change must have at least one delta".

## Goals / Non-Goals

**Goals:**

- One harness-independent canon for agent documentation under `docs/kb/`, reachable from `AGENTS.md`.
- Verbatim moves in their own commits; history of each page follows the file.
- No repo-internal reference to `.claude/rules` left outside an explicit allowlist, and a test that keeps it so.
- No change to framework runtime behaviour.

**Non-Goals:**

- Folding the nested `CLAUDE.md` into the KB (PR-B).
- The downstream `clarinet agent init` destination, `paths:` in the shipped `clarinet/docs/*.md`, shipping `record-data-*` (PR-C).
- Hook exemptions (`docs/kb` stays behind the worktree gate), moving skills/commands/agents, `CHANGELOG.md`.
- Deduplicating or rewriting page content beyond paths and the Claude Code load-model wording.

## Decisions

Approval record: the decisions below were put to the operator at the hard gate on 2026-12-28; the outcome is recorded under "Gate outcome" at the end of this file.

### Flat `docs/kb/`, same filenames

The 17 rules move to `docs/kb/<same name>.md`; `pr-review.md` moves to `docs/kb/pr-review-checklist.md` because both `pr-diff-reviewer.md` definitions read it by path. A flat directory keeps the guard's `docs/kb/*.md` surface exact and the move a pure rename.

Alternative — subdirectories by area: breaks the relative links the move is meant to preserve and forces link rewrites inside the move commits.

### `applies_to:` frontmatter plus a manual routing table

`paths:` becomes `applies_to:` with the same glob list; `description:` stays. Nothing loads the frontmatter: it tells a reader which files the page describes, and the guard keeps each glob matching a tracked file. `AGENTS.md` carries the consumption path — a "working in → read" table over every `docs/kb/` page, replacing Documentation Structure.

Alternative — generate the table from the frontmatter: no harness needs it and the nine original pages have no `applies_to`; YAGNI.

`pr-review-checklist.md` carries no `applies_to:`. Its old `paths: [".claude/rules/pr-review.md"]` was a self-scoping trick that keeps the file out of automatic loading; after the move the same glob both contains the retired literal and matches nothing. The checklist is read on demand before a PR and gets an activity row in the routing table. Alternative rejected: `applies_to: ["docs/kb/pr-review-checklist.md"]`, a self-reference that keeps the old trick but routes nothing.

### Twins deleted, pointers go to the shipped canon

`.claude/rules/{recordflow-dsl,slicer-helper-api,pipeline-ops,file-registry,project-setup}.md` are byte-identical to `clarinet/docs/<name>.md` (`test_deep_docs_identical_to_rules_seeds` enforced it until now). The shipped file is the canon, so every reference to a twin is repointed to `clarinet/docs/<name>.md` — including `clarinet/docs/migration-orientation-0.10.17.md:132`, whose link becomes the adjacent shipped sibling. `test_deep_docs_identical_to_rules_seeds` and `RULES_DIR` are removed; `test_translated_agent_docs_have_no_cyrillic` takes its `slicer-context.md` entry from `docs/kb/` and its skip condition from that file.

`.claude/rules/README.md` is deleted: its topic table is superseded by the routing table, and its "when adding a rule" guidance becomes a "when adding a page" paragraph in the `docs/kb/index.md` intro.

Alternative — keep the twins and add redirects: leaves two copies to keep in sync.

### `record-data-*` move now, shipping is decided in PR-C

`record-data-api.md` and `record-data-validator.md` move with the rest. Their globs target downstream project paths, so guard check (c) exempts those globs. Whether the two pages also ship in `clarinet/docs/` is decided in PR-C together with #694.

### Guard with four checks — `tests/test_kb_integrity.py`

The test resolves the repository root from `clarinet.__file__` (`parent.parent`) and skips when the checkout is absent (installed wheel), the way `tests/test_agent_scaffold.py:156` does. Tracked files come from `git ls-files -z`; a missing `git` in a checkout fails the test instead of skipping it.

- (a) `git grep -I -l -F '.claude/rules'` must return nothing outside the allowlist: `clarinet/cli/main.py`, `clarinet/utils/agent_scaffold.py`, `clarinet/docs/**`, `clarinet/quality/ruff.toml`, `examples/project_template/**`, `CHANGELOG.md`, `openspec/**`, and the guard file itself. These state where `clarinet agent init` installs docs today — downstream-delivery facts that PR-C rewrites.
- (b) Relative markdown links in `docs/kb/*.md` and `AGENTS.md` resolve to tracked files — a link to a file that exists only on an untracked disk breaks for every other clone. Fenced code blocks are skipped; `http(s)://`, `mailto:` and fragment-only targets are ignored; a `#fragment` is stripped before resolving.
- (c) Every `applies_to:` glob matches at least one tracked file. A glob is matched with `git ls-files -- ':(glob)<glob>'`, which gives gitignore `**` semantics on every supported Python (the floor is 3.12; `PurePath.full_match` is 3.13+).
- (d) The set of `docs/kb/` pages linked from `docs/kb/index.md` equals the set of `docs/kb/*.md` files minus `index.md` and `log.md`; the index's own links to `log.md` and to `AGENTS.md` are not pages.

The exemption in check (c) is by glob: a glob that names a downstream project directory (a `plan/` or `tasks/` path segment) is not checked; every other glob must match. This covers all eight non-matching globs and keeps the repository-rooted globs of the four affected pages checked. Alternative rejected: exempt by page — `record-data-api`, `record-data-validator`, `schema-hydration`, `slicer-context` — simpler, but a renamed `clarinet/services/slicer/service.py` would no longer be caught.

Two mentions of the `agent init` destination sit in files outside the allowlist — `AGENTS.md:92` and `docs/kb/plan-package.md:29-31`. Both are reworded to describe the destination without the literal path and to point at `clarinet agent init --help`; the allowlist stays exactly as listed. PR-C rewrites both lines when the destination changes.

### "Auto-loaded" wording removed in its own commit

The move commits are pure renames. A later commit removes the Claude Code load-model claims: in the moved pages (for example `frontend-page-contract.md:10` "Auto-loaded when editing Gleam files", and the checklist's "self-scoped `paths:`" and "Path-scoped rules to re-read") and in the nested `CLAUDE.md` (12 parentheticals across 9 files on the base commit). `schema-hydration.md:14` "loaded automatically via `load_custom_hydrators`" describes code and stays.

Alternative — fold the wording edits into the move commits: destroys rename purity, which is the point of separate commits.

### References repointed by target kind

| Old target | New target |
|---|---|
| `.claude/rules/<name>.md`, name kept | `docs/kb/<name>.md` |
| `.claude/rules/pr-review.md` | `docs/kb/pr-review-checklist.md` |
| a twin | `clarinet/docs/<name>.md` |
| `.claude/rules/README.md` | the routing table in `AGENTS.md`, `docs/kb/index.md` |

Markdown links use the relative form; prose and inline code use the repository-relative path. Nested `CLAUDE.md` files get pointers only. In code, tests and the shell script only comments, docstrings and one user-facing message change. Both `pr-diff-reviewer.md` definitions change together: the checklist lookup path and the documentation-surface list.

The change carries a minimal delta for the new capability `agent-docs-kb`: four requirements, one per guard check, each with scenarios. The framework's behaviour does not change; the delta records the repository contract the guard enforces and gives it a home in `openspec/specs/` at archive. Alternatives rejected: no delta (`openspec validate --strict` fails by CLI design) and no OpenSpec change (the decisions would have no tracked home).

Decisions are recorded as named headings here, as in `patient-record-role-level-study-series-filters`; no global `D<n>` is coined.

### Base

`origin/main` at `43577861`, not stacked on #693, #694 or #699; their rule edits are re-pointed at the new locations when they rebase.

## Risks / Trade-offs

- #693, #694 and #699 still edit `.claude/rules/` and conflict with this change until they rebase.
- Open issues #519, #543, #836 and part of #544 touch files this change moves or deletes; they are sequenced after it.
- Between the move commits and the test cleanup one intermediate commit has a failing Cyrillic check in `tests/test_agent_scaffold.py`; the branch is squash-merged and the item is verified green at its last commit.
- No hook reads `.claude/rules` (verified: `.claude/settings.json`, `.claude/hooks/`, `.zcode/config.json` have no match), so no hook changes.

## Migration Plan

None for downstream projects: this change alters nothing shipped. Rollback is a plain revert.

## Open Questions

None.

## Gate outcome

Asked 2026-12-28; the operator answered «да» — every recommended option and all listed defaults stand:

- Flat `docs/kb/`, same filenames; `applies_to:` plus a manual routing table in `AGENTS.md`; twins and `README.md` deleted with twin pointers going to `clarinet/docs/<name>.md`; `record-data-*` move now, shipping decided in PR-C; "auto-loaded" wording in its own commit; change named `harness-independent-agent-docs` with named decision headings.
- `AGENTS.md:92` and `docs/kb/plan-package.md:29-31` are reworded without the literal; the allowlist is not extended.
- Guard check (c) exempts by glob (`plan/` or `tasks/` path segment).
- The change carries a minimal delta for `agent-docs-kb`.
- `pr-review-checklist.md` carries no `applies_to:`.
