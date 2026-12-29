## Context

`openspec/specs/script-frame/spec.md` mandates stdout for the run epilogue ("the frame SHALL echo a summary of counters and failures to stdout") and for `ctx.would()` lines, and names no stream for the `ctx.confirm()` refusal notice — a recorded decision of the archived `add-scripting-frame` change ("user decision (explore Q2)"). Issue #722 revisits it: the downstream roster pipe receives the frame's footer.

## Goals / Non-Goals

- Goals: the frame never writes to stdout; one literal-pinned test per message kind; spec, both documentation twins and the module docstrings say the same thing.
- Non-Goals: the interactive prompt stream, an opt-out flag, downstream PRs.

## Decisions

- D1 — fix the class: the run epilogue, `ctx.would()` lines and the `ctx.confirm()` refusal notice all go to stderr (user's decision, 2026-12-29).
- D2 — the blank separator moves with the epilogue; the terminal view is unchanged because every `click.echo` write is flushed (a merged `> all.log 2>&1` capture is byte-identical before and after).
- D3 — three `## MODIFIED Requirements` blocks in this change; `openspec/specs/` is folded by `openspec archive` after merge.
- D4 — the PR carries `Closes #722`.
- D5 — the interactive `input()` prompt is untouched.
- D6 — the shipped page and its project-template twin are edited identically.

## Risks / Mitigations

- Operators piping or paging a dry-run plan get an empty stream: the twins and the docstrings give `script.py &> plan.txt` and `script.py 2>&1 | less`; the CHANGELOG carries the same advice.
- Downstream tests pin would-lines on `capsys.readouterr().out` (≥7 sites in rtk_lung_segmentation, ≥16 in clarinet_nir_ablation; ≥7 negative assertions become vacuous): the CHANGELOG downstream note tells them to read `.err` and to check both streams for negative assertions. 47 framed scripts call `ctx.would` (rtk_lung_segmentation 31, clarinet_nir_ablation 15, clarinet_sarcopenia 1).
- A `2>` capture starts with one empty line (the separator): accepted.

## Migration

None in the framework. Downstream: redirect stderr to keep a dry-run plan; re-pin tests that read would-lines or the summary from stdout.
