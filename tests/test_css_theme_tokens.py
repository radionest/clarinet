"""Theme-token guards for the hand-written stylesheet.

`clarinet/frontend/public/css` has no linter and no build step: `main.css`
`@import`s every module as-is, so an undefined custom property or a raw colour
ships silently. Issue #769 shipped both — `fill: var(--text-muted, …)` never
resolved to a token and the Slicer / workflow surfaces hard-coded `white`.
"""

import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_CSS = _REPO / "clarinet" / "frontend" / "public" / "css"
_VARIABLES = _CSS / "base" / "variables.css"
_WORKFLOW = _CSS / "pages" / "workflow.css"
_GRAPH_GLEAM = _REPO / "clarinet" / "frontend" / "src" / "components" / "workflow_graph.gleam"
_PAGE_STYLESHEETS = ["pages/slicer.css", "pages/workflow.css"]

_VAR_USE = re.compile(r"var\(\s*(--[A-Za-z0-9-]+)")
_TOKEN_DEF = re.compile(r"^\s*(--[A-Za-z0-9-]+)\s*:", re.MULTILINE)
# Hex and colour functions anywhere; `white` / `black` only as a declaration value
# (`white-space: nowrap` must not trip the guard).
_RAW_COLOUR = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|:[^;{}]*\b(?:white|black)\b"
)
_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _blank_comments(css: str) -> str:
    """Drop comments but keep line numbers (issue refs like `#765` live in them)."""
    return _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), css)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def test_every_var_reference_resolves_to_a_defined_token() -> None:
    defined = set(_TOKEN_DEF.findall(_read(_VARIABLES)))
    unresolved = [
        f"{path.relative_to(_REPO).as_posix()}:{_line(css, m.start())} {m.group(1)}"
        for path in sorted(_CSS.rglob("*.css"))
        for css in (_read(path),)
        for m in _VAR_USE.finditer(css)
        if m.group(1) not in defined
    ]
    assert not unresolved, f"var() references undefined design tokens: {unresolved}"


@pytest.mark.parametrize("stylesheet", _PAGE_STYLESHEETS)
def test_page_stylesheet_uses_only_tokens_for_colours(stylesheet: str) -> None:
    css = _blank_comments(_read(_CSS / stylesheet))
    raw = [f"line {_line(css, m.start())}: {m.group(0).strip()}" for m in _RAW_COLOUR.finditer(css)]
    assert not raw, f"{stylesheet} hard-codes colours instead of design tokens: {raw}"


def test_each_node_kind_keeps_a_style_rule() -> None:
    """Regression control (green before and after the fix): a colour edit must not drop a rule."""
    kinds = set(re.findall(r'workflow-node--([a-z-]+)"', _read(_GRAPH_GLEAM)))
    assert kinds, "no workflow-node--* class literal found in workflow_graph.gleam"
    selectors = _blank_comments(_read(_WORKFLOW))
    missing = sorted(kind for kind in kinds if f".workflow-node--{kind}" not in selectors)
    assert not missing, f"node kinds rendered without a rule in pages/workflow.css: {missing}"


def test_root_declares_the_light_color_scheme() -> None:
    variables = _read(_VARIABLES)
    root = variables[variables.index(":root {") : variables.index("\n}")]
    assert re.search(r"^\s*color-scheme:\s*light\s*;$", root, re.MULTILINE), (
        "base/variables.css :root does not declare `color-scheme: light` — a dark OS "
        "theme paints native controls and scrollbars dark inside the light-only UI"
    )
