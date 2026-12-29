## Why

Fifteen nested `CLAUDE.md` files (2,494 lines) still hold the per-directory guides for the backend, the API, configuration, models, repositories, the frontend and every service, the tests and the deploy scripts. Only Claude Code loads them; zcode — the primary harness here — merges the root `AGENTS.md` alone, so the guides are invisible unless the agent already knows the path. PR-A (#858) moved the path-scoped rules into `docs/kb/` and left these files in place with pointers; their content now overlaps both the nine original knowledge base pages and the eighteen moved ones, and every fact that lives in two places has to be changed twice.

## What Changes

**Verbatim moves, then merges**
- Fifteen `git mv` renames into `docs/kb/` at 100 % similarity, one page per subsystem; `clarinet/CLAUDE.md` splits by topic into three pages. `services/image/CLAUDE.md` lands as the image-processing section of `imaging-stack.md`.
- The five PR-A pages that describe the same code as a moved guide are folded into it and removed afterwards: `api-deps` → `api-layer`, `custom-code-loading` → `config-package`, `logging-pii` → `logging`, `record-repo` → `repositories`, `slicer-context` → `slicer-service`. Their `applies_to:` globs move with them.

**Duplicates cleaned, references repointed**
- Each new guide keeps the code-level reference (module map, signatures, settings, usage, conventions, pitfalls) and links to the concept page for behaviour it restated; overview sections on concept pages shrink to orientation plus a link. Nothing unique is dropped; where two pages disagreed, the code decides.
- Every reference to a folded file is repointed — `git grep -n -F 'CLAUDE.md'` is the work list (design.md): code comments, test comments, knowledge base pages, `docs/DICOM_CLIENT.md`, both `pr-diff-reviewer.md` definitions and `AGENTS.md`. The A1 reviewer of both definitions reads the `docs/kb/*.md` pages whose `applies_to:` globs match the changed files instead of nested `CLAUDE.md`.
- The PR-A wording leftovers go: "Related rules:" in the three frontend pages and "path-scoped rules" in `architecture.md`.
- #543 and the nested-file part of #544: the `pipeline_task` file-change paragraph states what the code does since #428 — two full-registry `Files.checksums()` maps, no per-access tracking.

**Entry points and guard**
- `AGENTS.md` routes to the new pages and drops the "nested `CLAUDE.md`" caveat; `docs/kb/index.md` lists every page; `docs/kb/log.md` records the migration.
- `tests/test_kb_integrity.py` gains a fifth check: no tracked file named `CLAUDE.md` or `AGENTS.md` outside the repository root, except the root symlink and `examples/project_template/.claude/CLAUDE.md`.
- `openspec/specs/agent-docs-kb/spec.md` gets the Purpose the archive left as `TBD`, and a delta adds the requirement behind the new check.

Out of scope — PR-C: `clarinet/docs/**` (its pointers to the removed guides go stale until then), `examples/project_template/**`, `clarinet/cli/main.py` and `clarinet/cli/templates.py`, the `paths:` frontmatter of the shipped docs, the guard's `.claude/rules` allowlist, PR #693/#694. Also out of scope: the `docs/kb/pipeline.md` and `docs/kb/recordflow.md` parts of #544, historical records in `openspec/**` and `docs/kb/log.md`, `CHANGELOG.md`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-docs-kb` — adds the requirement that the repository tracks no instruction file outside its root directory except an explicit allowlist; the four existing requirements are unchanged.

## Impact

- Documentation, harness definitions and tests only. No runtime behaviour of the framework changes.
- Moved: 15 files → 16 pages under `docs/kb/` plus a section of `imaging-stack.md`. Deleted after their content is folded: `docs/kb/{api-deps,custom-code-loading,logging-pii,record-repo,slicer-context}.md`.
- Edited: `AGENTS.md`, `docs/kb/index.md`, `docs/kb/log.md`, the nine original `docs/kb/` pages that a new guide duplicates or links to, `docs/DICOM_CLIENT.md`, 11 code files (comments and docstrings only), 7 test files (comments and one path constant), `.claude/agents/pr-diff-reviewer.md` and `.zcode/agents/pr-diff-reviewer.md`.
- Tests: `tests/test_kb_integrity.py` gains one test. Between the move commit and the routing commit the guard's link and index checks are red by design — the new pages carry their old relative links and are not indexed yet; the branch is squash-merged and green at its last commit.
- Downstream: none. PR-C repoints the shipped `clarinet/docs/*.md` at the new pages.
