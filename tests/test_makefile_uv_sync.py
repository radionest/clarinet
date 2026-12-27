"""Makefile `test-all-stages` must not let concurrent `uv run` jobs race on `.venv` (#826).

Two `uv run` processes syncing an out-of-date `.venv` concurrently tear package
installs apart (e.g. lint failing to stat `.venv/bin/tqdm` while typecheck is
installing packages). The pipeline therefore syncs once up front (including the
`e2e` group used by stage 7) and exports `UV_NO_SYNC=1` to all its recipes.
"""

import re
from pathlib import Path

MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"
PIPELINE_TARGET = "_test-all-stages-impl"


def _recipe_lines(target: str) -> list[str]:
    """Collect tab-indented recipe lines across all rule blocks for ``target``."""
    recipes: list[str] = []
    in_target = False
    for line in MAKEFILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("\t"):
            if in_target:
                recipes.append(line[1:])
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        in_target = False
        if ":" in line:
            lhs = line.split(":", 1)[0].strip()
            if "=" not in lhs and target in {name.strip() for name in lhs.split()}:
                in_target = True
    return recipes


def test_pipeline_pre_syncs_before_any_uv_or_parallel_step() -> None:
    recipes = _recipe_lines(PIPELINE_TARGET)
    # Guard against a parser miss turning the assertions below into a vacuous pass.
    assert len(recipes) > 20, f"unexpectedly short recipe for {PIPELINE_TARGET}: {recipes}"

    sync_indices = [i for i, r in enumerate(recipes) if "uv sync" in r]
    assert len(sync_indices) == 1, f"expected exactly one pre-sync line, got {sync_indices}"
    sync_idx = sync_indices[0]
    sync_cmd = recipes[sync_idx].lstrip("@").strip()
    assert "--frozen" in sync_cmd, sync_cmd
    assert "--group e2e" in sync_cmd, sync_cmd
    assert "&" not in sync_cmd, f"pre-sync must run synchronously, got: {sync_cmd}"

    for recipe in recipes[:sync_idx]:
        for trigger in ("uv run", "run_tests.sh", "$(MAKE)"):
            assert trigger not in recipe, f"{trigger} appears before pre-sync: {recipe}"

    # Later uv users exist and rely on the target-scoped UV_NO_SYNC export.
    later = "\n".join(recipes[sync_idx + 1 :])
    assert "$(MAKE) lint &" in later
    assert "uv run" in later
    assert "run_tests.sh" in later


def test_pipeline_exports_uv_no_sync_to_recipes_and_subprocesses() -> None:
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    target_export = re.compile(
        rf"^{re.escape(PIPELINE_TARGET)}\s*:\s*(?:override\s+)?export\s+"
        rf"UV_NO_SYNC\s*[:?+]?=\s*1\s*(?:#.*)?$"
    )
    assert any(target_export.match(line) for line in lines), (
        f"{PIPELINE_TARGET} must export UV_NO_SYNC=1 so sub-makes (lint, typecheck, "
        "test-slicer) and wrappers (run_tests.sh, vm-run-tests.sh) inherit it"
    )

    recipes = _recipe_lines(PIPELINE_TARGET)
    for recipe in recipes:
        assert not re.search(r"UV_NO_SYNC\s*=\s*['\"]?[0fF]", recipe), (
            f"recipe must not re-enable uv auto-sync: {recipe}"
        )


def test_uv_no_sync_is_not_exported_globally() -> None:
    """Standalone `make lint` / `make test` must keep auto-syncing on fresh checkouts."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    global_export = re.compile(r"^\s*(?:export\s+UV_NO_SYNC\s*[:?+]?=|unexport\s+UV_NO_SYNC)")
    offenders = [line for line in lines if global_export.match(line)]
    assert not offenders, f"UV_NO_SYNC must stay scoped to {PIPELINE_TARGET}: {offenders}"
