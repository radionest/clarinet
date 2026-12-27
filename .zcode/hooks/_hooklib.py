#!/usr/bin/env python3
"""Shared primitives for the worktree-enforcement hooks.

Each hook does `import _hooklib`; Python puts the hook's own directory on
sys.path[0], so the sibling import resolves without packaging.

.zcode/config.json must not name a hook as a bare script path: on Windows
ZCode runs command hooks via `cmd.exe /d /s /c`, which cannot execute one —
it opens the file in whatever is registered for .py and the hook never runs.
The config starts a `python3 -B -c` dispatcher that runs the hook through
sys.executable with stdin inherited.
"""

import json
import os
import subprocess
import sys
from typing import NoReturn


def payload() -> dict:
    """Parse the hook JSON payload from stdin; {} if empty or invalid.

    Decodes UTF-8 explicitly instead of the locale encoding (which garbles or
    raises on non-ASCII under a Windows code page), and never raises: a hook
    that crashes fails every Edit/Write/Bash instead of deciding.
    """
    try:
        parsed = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def git(*args: str) -> str:
    """Run a git command; return stripped stdout, or '' on any failure."""
    try:
        result = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
        return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def norm(path: str) -> str:
    """Comparison form of a path: case-folded and `/`-separated on Windows.

    git prints the repo root with forward slashes while tool_input carries
    backslash paths there, so a raw startswith() across the two never matches.
    """
    return os.path.normcase(os.path.normpath(path)).replace(os.sep, "/")


def in_worktree() -> bool:
    """True if the CWD is inside any git working tree."""
    return git("rev-parse", "--is-inside-work-tree") == "true"


def in_linked_worktree() -> bool:
    """True if inside a linked worktree (git-dir differs from common-dir)."""
    git_dir = git("rev-parse", "--git-dir")
    common = git("rev-parse", "--git-common-dir")
    return os.path.realpath(git_dir) != os.path.realpath(common)


def current_branch() -> str:
    """Current branch name, or '' if detached/unavailable."""
    return git("branch", "--show-current")


def allow() -> NoReturn:
    """Allow the tool call (exit 0)."""
    sys.exit(0)


def block(message: str) -> NoReturn:
    """Block the tool call: message to stderr, exit 2 (what Claude reads)."""
    print(message, file=sys.stderr)
    sys.exit(2)
