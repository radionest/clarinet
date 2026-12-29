## 1. OpenSpec artifacts

- [ ] 1.1 Create `openspec/changes/script-frame-output-streams/` (`.openspec.yaml` with `schema: spec-driven`, `proposal.md`, `design.md`, `specs/script-frame/spec.md`, this `tasks.md`). The delta carries three `## MODIFIED Requirements` blocks for `script-frame` — "Tally, summary, and exit codes", "Uniform dry-run lines", "Confirmation gate honoring --yes": the frame's run epilogue, `ctx.would()` lines and the `ctx.confirm()` refusal notice go to stderr and the frame writes nothing to stdout. Do not touch `openspec/specs/`. Verify: `openspec validate script-frame-output-streams --strict --no-interactive` exits 0 from the repository root.

## 2. Implementation (TDD)

- [ ] 2.1 RED, tests only — in `tests/test_scripting.py` re-pin `test_would_line`, `test_confirm_non_tty_refuses` and `test_entry_call_runs_app` to stderr and add `test_body_stdout_is_not_polluted_by_summary`, `test_dry_run_leaves_stdout_empty`, `test_report_lines_and_would_line_split_streams`, `test_refusal_notice_shares_stderr_with_summary`, `test_failure_listing_arrives_on_stderr`, `test_commit_run_summary_on_stderr_without_hint`. Verify: `40` collected; `9 failed, 31 passed` on the unchanged `clarinet/scripting.py`, failures on assertion values only.
- [ ] 2.2 GREEN — in `clarinet/scripting.py` add `err=True` to the five frame writes (`ScriptCtx.would`, the `ScriptCtx.confirm` refusal notice, the blank separator, the summary loop, the dry-run hint) and update the module, `would` and `confirm` docstrings with the stream contract. Verify: `tests/test_scripting.py` → `40 passed`.

## 3. Docs and changelog

- [ ] 3.1 Both twins of the scripting page (`clarinet/docs/agent/claude/scripting.md` and `examples/project_template/.claude/rules/scripting.md`): API-table rows and the Conventions section state that the frame never writes to stdout, would-lines and confirm notices go to stderr, and a dry-run plan is captured via `&> plan.txt` or `2>&1 | less`; `CHANGELOG.md` `## Unreleased` → `### Fixed` gains the bullet with the downstream advice and `(#722)`. Verify: the two twins are byte-identical, `tests/test_agent_scaffold.py` passes, and `grep -n "go to stdout"` prints nothing for either twin.

## 4. Final gates

- [ ] 4.1 `make check` passes; `openspec validate script-frame-output-streams --strict --no-interactive` exits 0; `git diff --name-only <merge-base>...HEAD` lists only `clarinet/scripting.py`, `tests/test_scripting.py`, the two scripting-page twins, `CHANGELOG.md` and files under `openspec/changes/script-frame-output-streams/`.
