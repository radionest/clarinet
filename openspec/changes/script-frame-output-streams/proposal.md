## Why

A framed script's stdout is the only channel a pipe or redirect can consume, yet `clarinet/scripting.py` writes to it on every run (blank separator, tally summary, `DRY-RUN` hint) and on the script's behalf (`ctx.would()` lines, the `ctx.confirm()` refusal notice). Downstream, `build_rtk_roster.py - | release_segment_lesions_for_rtk.py --rtk-list -` had to filter the producer frame's footer back out (radionest/rtk_lung_segmentation#263, `load_roster`'s UID-shape filter). Issue #722 asks for the tally summary and DRY-RUN footer on stderr; the maintainer chose to fix the class: one rule without exceptions — the frame never writes to stdout — is easier to hold than a list of cases.

## What Changes

- Five `typer.echo` calls in `clarinet/scripting.py` gain `err=True`: `ScriptCtx.would`, the `ScriptCtx.confirm` refusal notice, and the run epilogue (blank separator, summary loop, dry-run hint). Message texts, order and exit codes are unchanged; the interactive `input()` prompt is untouched.
- Spec requirement MODIFIED for `script-frame`: "Tally, summary, and exit codes", "Uniform dry-run lines", "Confirmation gate honoring --yes".
- Both twins of the shipped scripting page and the module docstrings state the stream contract and the new operator habits (`&> plan.txt`, `2>&1 | less`).
- CHANGELOG note with the downstream advice.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `script-frame`: three requirements — the run epilogue, `ctx.would()` lines and the `ctx.confirm()` refusal notice go to stderr and the frame no longer writes to stdout.

## Impact

- Code: `clarinet/scripting.py`; tests: `tests/test_scripting.py`.
- Docs: `clarinet/docs/agent/claude/scripting.md`, `examples/project_template/.claude/rules/scripting.md`, `CHANGELOG.md`.
- OpenSpec: this change folder `openspec/changes/script-frame-output-streams/` (incl. `.openspec.yaml`).
- No DB schema, HTTP API schema, dependency or lockfile change.
- Downstream effects: a dry-run plan is now captured via stderr (`script.py &> plan.txt`, `script.py 2>&1 | less`); tests that assert would-lines or the summary on `capsys.readouterr().out` must read `.err`, and negative assertions (`not in out`) should check both streams. The terminal view is unchanged.

## Non-Goals

- The interactive `input()` prompt keeps writing to stdout (TTY stdin with piped stdout is a rare case; moving it would change the gate's semantics or its tests).
- No opt-out flag for the dry-run hint on read-only scripts.
- No change to message texts, exit codes, the `--yes` semantics or downstream `load_roster`.
- No edits to `openspec/specs/`; no coordinated downstream PRs — a documentation reminder instead.
