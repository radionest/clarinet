#!/usr/bin/env python3
"""PreToolUse(Edit|Write): block edits on main/master; harness infra exempt.

Exemptions mirror .claude/hooks/require-worktree.sh so both clients enforce
the same rule: .zcode/, .claude/, openspec/, root AGENTS.md/CLAUDE.md,
.gitignore, .github/.
"""

import os

import _hooklib

MAIN_BRANCHES = ("main", "master")
BLOCK_MESSAGE = (
    "BLOCKED: Editing files on the main branch is not allowed.\n"
    "Work on a feature branch in a git worktree before making changes "
    "(see the using-git-worktrees workflow)."
)
# Repo-root files editable on main. normcase so the comparison survives the
# case-folding in norm() on Windows (identity on POSIX).
ROOT_FILES = tuple(os.path.normcase(name) for name in ("AGENTS.md", "CLAUDE.md", ".gitignore"))


def main() -> None:
    if not _hooklib.in_worktree():
        _hooklib.allow()

    raw_path = _hooklib.payload().get("tool_input", {}).get("file_path", "")
    if raw_path:
        root = _hooklib.git("rev-parse", "--show-toplevel")
        if root:
            # Same form on both sides (see norm); normpath folds `..` too, so
            # "<root>/.zcode/../x" can't ride an infra exemption.
            file_path = _hooklib.norm(raw_path)
            root = _hooklib.norm(root)
            if not file_path.startswith(f"{root}/"):
                _hooklib.allow()  # file outside repo — skip
            rel = file_path[len(root) + 1 :]
            if rel.split("/", 1)[0] in (".zcode", ".claude", "openspec", ".github"):
                _hooklib.allow()  # infra dirs + OpenSpec scratch — editable on main
            if rel in ROOT_FILES:
                _hooklib.allow()  # harness canon — editable on main

    if _hooklib.current_branch() in MAIN_BRANCHES:
        _hooklib.block(BLOCK_MESSAGE)

    _hooklib.allow()


if __name__ == "__main__":
    main()
