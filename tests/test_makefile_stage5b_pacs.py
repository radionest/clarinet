"""Stage 5b of `make test-all-stages` must honour a PACS named in `.env.test` (#616).

The stage takes the PACS for the Slicer↔PACS tests from `CLARINET_TEST_PACS_HOST`
and falls back to the pipeline's own VM when none is configured. Its guard once
consulted the shell environment only, so a host set in `.env.test` alone was
discarded: make exported the VM address, and `tests/config.py`'s `setdefault`
let that exported value win over the file.

The recipe cannot be dry-run in place — under `make -n` its `$(MAKE)`-bearing
lines still execute, and the neighbouring stages reimage the VM and launch
Slicer — so the variable block and the stage 5b block are copied verbatim into
a sandbox with a stub `deploy/vm/vm.sh` that only logs its arguments.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None,
    reason="stage 5b is a POSIX make recipe",
)

# Answers `vm.sh ip` with a documentation-range address; every other call is a no-op.
STUB_VM_SH = """#!/usr/bin/env bash
echo "$*" >> "$(dirname "$0")/vm-calls.log"
[ "$1" = ip ] && echo 192.0.2.1
exit 0
"""


def _variable_block(lines: list[str]) -> list[str]:
    """`env_test_or` and the variables defined through it, up to the next blank line."""
    start = next(i for i, line in enumerate(lines) if line.startswith("env_test_or = "))
    stop = next(i for i in range(start, len(lines)) if not lines[i].strip())
    return lines[start:stop]


def _stage5b_block(lines: list[str]) -> list[str]:
    """The stage 5b recipe: from its hook comment to the guard's closing `fi`."""
    start = next(i for i, line in enumerate(lines) if "# SLICER_PACS_SETUP:" in line)
    sub_makes = [i for i in range(start, len(lines)) if "$(MAKE) test-slicer;" in lines[i]]
    assert len(sub_makes) == 2, f"expected the VM and the else branch, got {sub_makes}"
    end = next(i for i in range(sub_makes[1], len(lines)) if lines[i] == "\tfi")
    return lines[start : end + 1]


def _sandbox_makefile() -> str:
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    head = [
        ".PHONY: test-slicer _stage5b",
        "test-slicer:",
        "\t@:",
        "",
        "VM_SH := deploy/vm/vm.sh",
        "",
    ]
    return "\n".join(
        [
            *head,
            *_variable_block(lines),
            "",
            ".PHONY: _stage5b",
            "_stage5b:",
            *_stage5b_block(lines),
            "",
        ]
    )


def _vm_calls(tmp_path: Path, env_test: str | None, exported: dict[str, str]) -> list[str]:
    """`make -n` the sandboxed stage 5b and return the arguments of every stub `vm.sh` call."""
    vm_sh = tmp_path / "deploy" / "vm" / "vm.sh"
    vm_sh.parent.mkdir(parents=True)
    vm_sh.write_text(STUB_VM_SH, encoding="utf-8")
    if env_test is not None:
        (tmp_path / ".env.test").write_text(env_test, encoding="utf-8")
    (tmp_path / "Makefile").write_text(_sandbox_makefile(), encoding="utf-8")
    # Drop anything a surrounding `make` or the developer's shell may export.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CLARINET_TEST_")
        and key not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "SKIP_VM", "SLICER_PACS_SETUP"}
    }
    env.update(exported)
    subprocess.run(
        ["make", "--no-print-directory", "-n", "-f", "Makefile", "_stage5b"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    log = vm_sh.parent / "vm-calls.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.parametrize(
    ("env_test", "exported", "uses_vm"),
    [
        ("CLARINET_TEST_PACS_HOST=192.0.2.99   # from .env.test\n", {}, False),
        (None, {}, True),
        ("CLARINET_TEST_PACS_HOST=192.0.2.99\n", {"SKIP_VM": "1"}, False),
        (None, {"CLARINET_TEST_PACS_HOST": "env.example"}, False),
        ("CLARINET_TEST_PACS_HOST=192.0.2.99\n", {"CLARINET_TEST_PACS_HOST": ""}, True),
    ],
    ids=["env-test-only", "nothing", "skip-vm", "environment", "environment-empty"],
)
def test_stage5b_uses_the_vm_only_when_no_pacs_is_configured(
    tmp_path: Path, env_test: str | None, exported: dict[str, str], uses_vm: bool
) -> None:
    calls = _vm_calls(tmp_path, env_test, exported)

    assert ("ip" in calls) is uses_vm, calls
