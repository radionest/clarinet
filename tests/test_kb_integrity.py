"""Integrity guards for the docs/kb knowledge base and the AGENTS.md router.

The agent-facing documentation lives in docs/kb with AGENTS.md as its router;
this module pins that layout: no stale rule references outside the allowlist,
every KB link resolves to a tracked file, every applies_to glob matches
tracked files, and the index lists every page, and no instruction file
(`CLAUDE.md`, `AGENTS.md`) is tracked outside the repository root allowlist.
"""

import re
import subprocess
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

import pytest

import clarinet

REPO_ROOT = Path(clarinet.__file__).resolve().parent.parent
KB_DIR = REPO_ROOT / "docs" / "kb"
KB_INDEX = KB_DIR / "index.md"
AGENTS_MD = REPO_ROOT / "AGENTS.md"

pytestmark = pytest.mark.skipif(
    not KB_INDEX.is_file(), reason="repository checkout absent (installed wheel)"
)

STALE_MARKER = ".claude/rules"

# Where the stale marker is still legitimate: downstream-delivery facts that a
# later PR rewrites, the migration history in openspec/, and this guard itself.
STALE_ALLOWLIST = (
    "clarinet/cli/main.py",
    "clarinet/utils/agent_scaffold.py",
    "clarinet/docs/**",
    "clarinet/quality/ruff.toml",
    "examples/project_template/**",
    "CHANGELOG.md",
    "openspec/**",
    "tests/test_kb_integrity.py",
)

# The root symlink every harness but zcode reads, the root router, the template (PR-C).
# Compared without regard to case: on a core.ignorecase checkout (Windows, macOS) a
# nested `claude.md` is the file a harness opens when it looks for `CLAUDE.md`.
INSTRUCTION_FILES = ("claude.md", "agents.md")
INSTRUCTION_FILE_ALLOWLIST = (
    "claude.md",
    "agents.md",
    "examples/project_template/.claude/claude.md",
)

_MD_LINK_RE = re.compile(r"\[[^\]]*\]\((?:<([^>]*)>|([^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?)\)")
_FENCE_RE = re.compile(r"^\s*(?:`{3,}|~{3,})")
_IGNORED_TARGETS = ("http://", "https://", "mailto:", "#")
_LIST_ITEM_RE = re.compile(r"^\s+-\s+(.+)$")


def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )


def _tracked_files() -> frozenset[str]:
    """Every tracked path, relative to the repository root; a git failure fails the test."""
    proc = _run_git("ls-files", "-z")
    if proc.returncode != 0:
        pytest.fail(f"git ls-files failed ({proc.returncode}): {proc.stderr.strip()}")
    return frozenset(entry for entry in proc.stdout.split("\0") if entry)


def _link_targets(text: str) -> list[str]:
    """Markdown link targets of one document, with fenced code blocks skipped."""
    targets: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            for match in _MD_LINK_RE.finditer(line):
                angle_target, plain_target = match.group(1), match.group(2)
                targets.append(angle_target if angle_target is not None else plain_target)
    return targets


def _relative_targets(path: Path) -> list[Path]:
    """Targets of the relative markdown links in *path*, fragments stripped."""
    targets: list[Path] = []
    for raw in _link_targets(path.read_text(encoding="utf-8")):
        if raw.startswith(_IGNORED_TARGETS):
            continue
        target = raw.split("#", 1)[0]
        if target:
            targets.append(path.parent / target)
    return targets


def test_no_stale_rules_references() -> None:
    proc = _run_git("grep", "-I", "-l", "-F", STALE_MARKER)
    if proc.returncode == 1:
        return  # git exit code 1: no match anywhere
    if proc.returncode != 0:
        pytest.fail(f"git grep failed ({proc.returncode}): {proc.stderr.strip()}")
    stale = [
        path
        for path in proc.stdout.splitlines()
        if not any(fnmatch(path, pattern) for pattern in STALE_ALLOWLIST)
    ]
    assert not stale, f"{STALE_MARKER} referenced outside the allowlist: {stale}"


def test_no_nested_instruction_files() -> None:
    instruction_files = sorted(
        path
        for path in _tracked_files()
        if PurePosixPath(path).name.lower() in INSTRUCTION_FILES
        and path.lower() not in INSTRUCTION_FILE_ALLOWLIST
    )
    assert not instruction_files, (
        "instruction files outside the repository root allowlist "
        f"{INSTRUCTION_FILE_ALLOWLIST}: {instruction_files}"
    )


def test_kb_links_resolve() -> None:
    tracked = _tracked_files()
    broken: list[str] = []
    for md in [*sorted(KB_DIR.glob("*.md")), AGENTS_MD]:
        for target in _relative_targets(md):
            resolved = target.resolve()
            try:
                rel = resolved.relative_to(REPO_ROOT).as_posix()
            except ValueError:
                broken.append(f"{md.relative_to(REPO_ROOT)} -> {target} (outside the repository)")
                continue
            if rel not in tracked:
                broken.append(f"{md.relative_to(REPO_ROOT)} -> {rel}")
    assert not broken, (
        "relative markdown links that do not resolve to tracked files:\n" + "\n".join(broken)
    )


def _applies_to_globs(page: Path) -> list[str]:
    """The applies_to globs of a KB page; empty when the page declares none.

    The frontmatter is the block between the leading ``---`` pair. ``applies_to``
    must be a block list of string globs (quoted or bare); any other shape fails
    the test.
    """
    lines = page.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if closing is None:
        pytest.fail(f"{page}: applies_to is not a list of string globs")
    block = lines[1:closing]
    for index, line in enumerate(block):
        if line.strip().startswith("applies_to:") and line.strip() != "applies_to:":
            pytest.fail(f"{page}: applies_to is not a list of string globs")
        if line.strip() == "applies_to:":
            items: list[str] = []
            for item_line in block[index + 1 :]:
                match = _LIST_ITEM_RE.match(item_line)
                if match is None:
                    break
                items.append(match.group(1).strip().strip("\"'"))
            if not items:
                pytest.fail(f"{page}: applies_to is not a list of string globs")
            return items
    return []


def test_applies_to_globs_match_tracked_files() -> None:
    for page in sorted(KB_DIR.glob("*.md")):
        for pattern in _applies_to_globs(page):
            if "plan" in PurePosixPath(pattern).parts or "tasks" in PurePosixPath(pattern).parts:
                continue  # project-side globs match downstream trees, not this repository
            proc = _run_git("ls-files", "--", f":(glob){pattern}")
            if proc.returncode != 0:
                pytest.fail(
                    f"git ls-files failed for {pattern!r} ({proc.returncode}): {proc.stderr.strip()}"
                )
            assert proc.stdout.strip(), (
                f"{page.relative_to(REPO_ROOT)}: applies_to glob {pattern!r} matches no tracked file"
            )


def test_index_lists_every_page() -> None:
    tracked = _tracked_files()
    pages = {
        PurePosixPath(path).name
        for path in tracked
        if path.startswith("docs/kb/") and path.endswith(".md")
    } - {"index.md", "log.md"}
    linked: set[str] = set()
    for target in _relative_targets(KB_INDEX):
        resolved = target.resolve()
        if resolved.parent == KB_DIR and resolved.suffix == ".md":
            linked.add(resolved.name)
    # The "adding a page" footer of index.md also links log.md (the change log),
    # which is not a listed page.
    unlisted = sorted(pages - linked)
    stray = sorted((linked - {"log.md"}) - pages)
    assert not unlisted and not stray, (
        f"pages missing from index.md: {unlisted}; index.md links that are not pages: {stray}"
    )
