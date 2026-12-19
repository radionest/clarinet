---
name: pr-diff-review
description: Pre-PR diff review as a multi-agent ensemble (6 parallel reviewers + parallel confidence scoring) for the current branch. Use before the first gh pr create, or when the user asks to review a PR diff / run pr-diff-reviewer. Runs the procedure in .zcode/agents/pr-diff-reviewer.md in the main session (Mode A), because a zcode subagent cannot spawn agents.
---

# PR Diff Review — ensemble

Read `.zcode/agents/pr-diff-reviewer.md` (repo root, relative to the reviewed worktree) and execute it in **Mode A**: you are the orchestrator and the caller.

1. Confirm the cwd is the reviewed worktree and the branch is not `main`/`master` (Phase 1). If the session is rooted elsewhere, re-run from the worktree — do not review `main`.
2. Collect `$AC` from the user's request if it states the task intent or acceptance criteria; otherwise Phase 0 infers it and marks it `(unstated)`.
3. Run Phases 1–7 exactly as written: six `general-purpose` reviewers in ONE message, wait for the notifications, then one `general-purpose` scorer per finding in ONE message, wait again.
4. Print the report, then run "Caller action" yourself (`AskUserQuestion`, multi-select, only when there is something actionable).
5. On verdict ≠ BLOCK, write the marker (Phase 8) with Bash — as the LAST step, after any fix the user selected has been committed; if HEAD moves afterwards, the review is stale.

The reasons this lives in the main session: zcode gives child agents no `Agent` tool and no `AskUserQuestion` ownership, and `Agent` takes no `model`/`effort` — reviewers run on whatever the `general-purpose` definition pins.
