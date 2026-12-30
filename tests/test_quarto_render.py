"""Unit tests for clarinet.services.quarto_render (status sidecar, env, resolve)."""

import asyncio
import errno
import logging
import os
import signal
import site
import sys
import time
from contextlib import suppress
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from clarinet.client import ClarinetAPIError, ClarinetClient
from clarinet.exceptions.domain import QuartoRenderError
from clarinet.models.quarto_report import QuartoRenderStatus, QuartoReportFormat
from clarinet.services import quarto_render
from clarinet.services.quarto_render import (
    build_render_env,
    read_status,
    resolve_quarto_executable,
    write_status,
)
from clarinet.settings import settings


def test_status_sidecar_roundtrip(tmp_path: Path) -> None:
    write_status(
        tmp_path,
        name="rep",
        render_id="20260101_000000_000000",
        status=QuartoRenderStatus.RUNNING,
        formats=[QuartoReportFormat.DOCX, QuartoReportFormat.PDF],
        ready={"docx": True, "pdf": False},
        created_at="2026-01-01T00:00:00+00:00",
    )
    data = read_status(tmp_path)
    assert data is not None
    assert data["name"] == "rep"
    assert data["status"] == "running"
    assert data["ready"] == {"docx": True, "pdf": False}
    assert data["created_at"] == "2026-01-01T00:00:00+00:00"
    # No partial temp file is left behind (atomic write).
    assert not (tmp_path / "status.json.tmp").exists()


def test_read_status_missing_returns_none(tmp_path: Path) -> None:
    assert read_status(tmp_path / "missing") is None


def test_build_render_env_strips_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Secrets that must never reach the Python chunks executed by quarto.
    monkeypatch.setenv("CLARINET_DATABASE_PASSWORD", "topsecret")
    monkeypatch.setenv("CLARINET_SECRET_KEY", "shh")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@host/db")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.delenv("PYTHONPATH", raising=False)

    env = build_render_env(tmp_path, tmp_path / "tmp")

    assert "CLARINET_DATABASE_PASSWORD" not in env
    assert "CLARINET_SECRET_KEY" not in env
    assert "DATABASE_URL" not in env
    # Only the explicitly-allowed keys are present. PYTHONPATH is always set
    # (to render_dir) so a chunk can import the staged report_schemas module.
    assert set(env) == {
        "PATH",
        "HOME",
        "TMPDIR",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "LANG",
        "LC_ALL",
        "QUARTO_PYTHON",
        "PYTHONUSERBASE",
        "PYTHONPATH",
    }
    assert env["HOME"] == str(tmp_path)
    assert env["TMPDIR"] == str(tmp_path / "tmp")
    assert env["QUARTO_PYTHON"] == sys.executable
    assert env["PATH"] == "/usr/bin:/bin"
    # Compare with the call, not a literal — Windows CI resolves %APPDATA%\Python.
    assert env["PYTHONUSERBASE"] == site.getuserbase()
    # No inherited PYTHONPATH (delenv above) → render_dir alone.
    assert env["PYTHONPATH"] == str(tmp_path)


def test_build_render_env_passes_pythonpath_when_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """PYTHONPATH is a package search path, not a secret — the kernel must
    resolve the same packages as the worker process. render_dir leads (for
    report_schemas import); the inherited PYTHONPATH follows."""
    monkeypatch.setenv("PYTHONPATH", "/opt/extra-packages")

    env = build_render_env(tmp_path, tmp_path / "tmp")

    assert env["PYTHONPATH"] == f"{tmp_path}{os.pathsep}/opt/extra-packages"


_skip_windows = pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX sh scripts"
)


def _write_fake_executable(path: Path, stderr_line: str) -> Path:
    """A stand-in binary that prints ``stderr_line`` to stderr and exits 1."""
    return _write_fake_quarto(path, f"{stderr_line}\n".encode())


def _write_fake_quarto(path: Path, stderr: bytes = b"", body: str = "exit 1\n") -> Path:
    """A stand-in quarto binary: prints ``stderr``, then runs the ``body`` shell lines."""
    stderr_file = path.with_suffix(".stderr")
    stderr_file.write_bytes(stderr)
    path.write_text(f'#!/bin/sh\ncat "{stderr_file}" >&2\n{body}', encoding="utf-8")
    path.chmod(0o755)
    return path


def _log_then(action: str, after: str) -> str:
    """Shell lines for a fake quarto: ``action`` runs with the ``--log`` path as ``$1``."""
    return "\n".join(
        [
            "while [ $# -gt 0 ]; do",
            '  if [ "$1" = "--log" ]; then shift',
            f"  {action}",
            "  fi",
            "  shift",
            "done",
            after,
        ]
    )


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_enriches_kernel_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A kernel-shaped quarto failure gets the import-probe hint appended.

    ``QUARTO_PYTHON`` must point at a fake failing interpreter: in the dev venv
    the real imports succeed, so the "lacks dependencies" branch would never run.
    """
    fake_quarto = _write_fake_executable(
        tmp_path / "quarto", "ModuleNotFoundError: No module named 'yaml'"
    )
    fake_python = _write_fake_executable(
        tmp_path / "python", "ModuleNotFoundError: No module named 'nbclient'"
    )
    monkeypatch.setattr(
        quarto_render,
        "build_render_env",
        lambda render_dir, tmp_dir, import_root=None: {"QUARTO_PYTHON": str(fake_python)},
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    message = str(exc_info.value)
    assert "No module named 'yaml'" in message
    assert "No module named 'nbclient'" in message
    assert "pip install --upgrade clarinet" in message


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_no_enrichment_without_markers(tmp_path: Path) -> None:
    """Non-kernel failures (e.g. LaTeX) must not trigger the import probe."""
    fake_quarto = _write_fake_executable(tmp_path / "quarto", "LaTeX Error: File not found")
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    message = str(exc_info.value)
    assert "LaTeX Error" in message
    assert "Kernel diagnostics" not in message


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_reports_imports_ok_when_probe_passes(tmp_path: Path) -> None:
    """A kernel-shaped failure with a healthy interpreter (the dev venv — real
    ``build_render_env``) points the reader away from the kernel."""
    fake_quarto = _write_fake_executable(tmp_path / "quarto", "Jupyter is not available")
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    message = str(exc_info.value)
    assert "Jupyter is not available" in message
    assert "imports OK" in message
    assert "the failure is elsewhere" in message


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_error_keeps_tail_of_long_output(tmp_path: Path) -> None:
    """A failure after a long progress log reports its end, where quarto prints the cause."""
    chapters = [f"[{i + 1:03d}/300] chapters/fill_{i:03d}.qmd" for i in range(300)]
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto", ("\n".join(chapters) + "\nRuntimeError: boom\n").encode()
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()
    log_path = render_dir / "quarto.docx.log"

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    first_line, tail = str(exc_info.value).split("\n", 1)
    assert first_line == (
        "quarto render failed (exit 1) for docx: "
        f"[... 5632 characters omitted; full log: {log_path} ...]"
    )
    assert tail == "\n".join(chapters[176:]) + "\nRuntimeError: boom"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_error_strips_terminal_codes(tmp_path: Path) -> None:
    """Colour and progress codes quarto emits without a TTY never reach the sidecar."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        b"\x1b[1m\x1b[34m\r[ 1/2] a.qmd\x1b[39m\x1b[22m\n\x1b[31mRuntimeError\x1b[39m: nope\n",
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == (
        "quarto render failed (exit 1) for docx: [ 1/2] a.qmd\nRuntimeError: nope"
    )


def test_clean_output_keeps_cr_progress_and_crlf_on_separate_lines() -> None:
    """A bare CR separates progress-bar redraws; CRLF stays one line break."""
    text = "\x1b[2K\rprogress 10%\rprogress 20%\r\nRuntimeError: boom\n"

    assert quarto_render._clean_output(text) == "\nprogress 10%\nprogress 20%\nRuntimeError: boom\n"


def test_clean_output_strips_private_csi_and_osc_sequences() -> None:
    """Cursor/bracketed-paste CSI codes and OSC title/hyperlink sequences are removed."""
    text = (
        "\x1b[?25l\x1b[?2004hhidden\x1b[?25h\x1b[?2004l"
        "\x1b]0;window title\x07after-title"
        "\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\"
        "\x1b[1 q\x1b[>4;2mend"
    )

    assert quarto_render._clean_output(text) == "hiddenafter-titlelinkend"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_cr_progress_does_not_glue_into_one_tail_line(tmp_path: Path) -> None:
    """CR progress redraws stay on their own lines instead of filling the tail window."""
    updates = [f"rendering {i:03d}/300" for i in range(1, 301)]
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto", ("\r".join(updates) + "\r\nRuntimeError: the real cause\n").encode()
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    message = str(exc_info.value)
    assert "characters omitted; full log:" in message.split("\n", 1)[0]
    tail_lines = message.split("\n")[1:]
    assert tail_lines[0] in updates
    assert all(line in updates for line in tail_lines[:-1])
    assert tail_lines[-1] == "RuntimeError: the real cause"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_keeps_short_error_verbatim(tmp_path: Path) -> None:
    """An error that fits in the window is reported as is, without a truncation marker."""
    fake_quarto = _write_fake_quarto(tmp_path / "quarto", b"LaTeX Error: file not found\n")
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == (
        "quarto render failed (exit 1) for docx: LaTeX Error: file not found"
    )


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_tells_quarto_where_to_log(tmp_path: Path) -> None:
    """quarto itself keeps the complete log beside the status sidecar."""
    args_file = tmp_path / "quarto-args.txt"
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto", body=f'for a in "$@"; do echo "$a" >> "{args_file}"; done\nexit 1\n'
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError):
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert args_file.read_text().splitlines() == [
        "render",
        "rep.qmd",
        "--to",
        "docx",
        "--output",
        "report.docx",
        "--log",
        str(render_dir / "quarto.docx.log"),
        "--log-level",
        "info",
    ]


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_timeout_reports_last_log_lines(tmp_path: Path) -> None:
    """A timed-out render keeps what quarto had written to its log."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        body=_log_then('echo "cell 3/5: still running" > "$1"', "exec sleep 30\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 2.0
        )

    assert str(exc_info.value) == (
        "quarto render timed out after 2s for format docx; last output:\ncell 3/5: still running"
    )


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_timeout_kills_process_tree_behind_wrapper(tmp_path: Path) -> None:
    """Timeout kills the children of quarto's non-exec shell wrapper, not just the wrapper.

    The real ``bin/quarto`` runs ``deno`` without ``exec``; a background job writing
    to quarto's ``--log`` stands in for ``deno`` and its children surviving a kill
    that targets only the wrapper pid.
    """
    ticks = tmp_path / "ticks.txt"
    pid_file = tmp_path / "child.pid"
    body = "\n".join(
        [
            'log=""',
            "while [ $# -gt 0 ]; do",
            '  if [ "$1" = "--log" ]; then shift; log="$1"; fi',
            "  shift",
            "done",
            f'( for _ in $(seq 1 200); do echo "child tick" >> "{ticks}"; '
            'echo "child tick" >> "$log"; sleep 0.05; done ) &',
            f'echo $! > "{pid_file}"',
            'echo "wrapper start" >> "$log"',
            "for _ in $(seq 1 200); do sleep 0.05; done",
        ]
    )
    fake_quarto = _write_fake_quarto(tmp_path / "quarto", body=body + "\n")
    render_dir = tmp_path / "out"
    render_dir.mkdir()
    log_path = render_dir / "quarto.docx.log"

    try:
        with pytest.raises(QuartoRenderError) as exc_info:
            await quarto_render._run_quarto(
                _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 1.0
            )

        assert "quarto render timed out after 1s for format docx" in str(exc_info.value)
        # Give SIGKILL a moment to reach every group member, then verify silence.
        await asyncio.sleep(0.2)
        size_after_kill = log_path.stat().st_size
        await asyncio.sleep(0.6)
        assert log_path.stat().st_size == size_after_kill
    finally:
        if pid_file.exists():
            with suppress(ProcessLookupError):
                os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)


def test_read_log_absent_file_is_empty(tmp_path: Path) -> None:
    """No log on disk reads as no output rather than as an error."""
    assert quarto_render._read_log(tmp_path / "no.log") == ""


def test_read_log_unreadable_path_is_empty(tmp_path: Path) -> None:
    """A path that cannot be read as a file reads as no output rather than as an error."""
    (tmp_path / "dir.log").mkdir()

    assert quarto_render._read_log(tmp_path / "dir.log") == ""


@pytest.mark.parametrize(
    "error",
    [
        PermissionError(errno.EACCES, "Permission denied"),
        OSError(errno.EIO, "I/O error"),
    ],
    ids=["eacces", "eio"],
)
def test_read_log_read_failure_is_logged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    error: OSError,
) -> None:
    """An unreadable existing log is still reported as empty, but never silently."""
    log_path = tmp_path / "quarto.docx.log"
    log_path.write_text("content", encoding="utf-8")

    def fail_read(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        raise error

    monkeypatch.setattr(Path, "read_text", fail_read)

    with caplog.at_level(logging.WARNING):
        assert quarto_render._read_log(log_path) == ""

    assert any(str(log_path) in record.getMessage() for record in caplog.records)


def test_read_log_missing_file_is_not_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A log quarto never got to create is expected on timeout, not a read failure."""
    with caplog.at_level(logging.WARNING):
        assert quarto_render._read_log(tmp_path / "absent.log") == ""

    assert not caplog.records


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_timeout_without_log_keeps_plain_message(tmp_path: Path) -> None:
    """A timed-out render that wrote no log reports the bare timeout."""
    fake_quarto = _write_fake_quarto(tmp_path / "quarto", body="exec sleep 30\n")
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 2.0
        )

    assert str(exc_info.value) == "quarto render timed out after 2s for format docx"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_timeout_counts_all_omitted_output(tmp_path: Path) -> None:
    """The marker on a timeout counts the whole log, not only its end."""
    lines = [f"step {i:04d}: still running" for i in range(900)]
    fake_log = tmp_path / "fake-log.txt"
    fake_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        body=_log_then(f'cp "{fake_log}" "$1"', "exec sleep 30\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()
    log_path = render_dir / "quarto.docx.log"

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 2.0
        )

    assert str(exc_info.value) == (
        "quarto render timed out after 2s for format docx; last output:\n"
        f"[... 18500 characters omitted; full log: {log_path} ...]\n" + "\n".join(lines[740:])
    )


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_error_falls_back_to_log_when_pipes_are_empty(tmp_path: Path) -> None:
    """A render that printed nothing to its pipes still reports its last log lines."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        body=_log_then('echo "cell 7/9: fitting" > "$1"', "exit 1\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == "quarto render failed (exit 1) for docx: cell 7/9: fitting"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_colour_only_stderr_falls_back_to_log(tmp_path: Path) -> None:
    """stderr that holds nothing but colour codes counts as empty once cleaned."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        b"\x1b[31m\x1b[39m\n",
        body=_log_then('echo "cell 2/4: fitting" > "$1"', "exit 1\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == "quarto render failed (exit 1) for docx: cell 2/4: fitting"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_cursor_only_stderr_falls_back_to_log(tmp_path: Path) -> None:
    """Cursor hide/show codes (CSI with ``?``) clean to nothing, so stderr is empty."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        b"\x1b[?25l\x1b[?25h",
        body=_log_then('echo "cell 5/8: fitting" > "$1"', "exit 1\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == "quarto render failed (exit 1) for docx: cell 5/8: fitting"


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_escape_only_stderr_prefers_stdout_over_log(tmp_path: Path) -> None:
    """Cursor and OSC escapes alone on stderr must not mask real stdout output."""
    fake_quarto = _write_fake_quarto(
        tmp_path / "quarto",
        b"\x1b[?25l\x1b]0;title\x07\x1b]8;;https://example.com\x1b\\\x1b]8;;\x1b\\",
        body=_log_then('echo "stale log line" > "$1"', "echo 'StdoutError: real cause'\nexit 1\n"),
    )
    render_dir = tmp_path / "out"
    render_dir.mkdir()

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto(
            _write_min_qmd(render_dir), QuartoReportFormat.DOCX, render_dir, fake_quarto, 30.0
        )

    assert str(exc_info.value) == (
        "quarto render failed (exit 1) for docx: StdoutError: real cause"
    )


def test_failure_tail_starts_on_a_line_boundary(tmp_path: Path) -> None:
    """The kept window begins at a whole line; the marker counts what was dropped."""
    log_path = tmp_path / "quarto.docx.log"
    lines = [f"L{i:04d}" for i in range(2000)]

    tail = quarto_render._failure_tail("\n".join(lines), log_path)

    assert tail == (
        f"[... 8004 characters omitted; full log: {log_path} ...]\n" + "\n".join(lines[1334:])
    )


def test_failure_tail_keeps_a_partial_long_first_line(tmp_path: Path) -> None:
    """A first line too long to drop is kept cut, rather than losing most of the window."""
    log_path = tmp_path / "quarto.docx.log"
    text = "y" * 10 + "x" * 3990 + "\nboom"

    tail = quarto_render._failure_tail(text, log_path)

    expected = f"[... 5 characters omitted; full log: {log_path} ...]\n" + "y" * 5 + "x" * 3990
    assert tail == expected + "\nboom"


@pytest.mark.asyncio
async def test_kernel_diagnostics_swallows_probe_failure(tmp_path: Path) -> None:
    """A probe that cannot even start must not mask the render error."""
    result = await quarto_render._kernel_diagnostics(
        {"QUARTO_PYTHON": str(tmp_path / "no-such-python")}
    )
    assert result == ""


def test_resolve_executable_explicit_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = tmp_path / "quarto"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(settings, "quarto_executable", str(fake))
    assert resolve_quarto_executable() == fake


def test_resolve_executable_missing_explicit_returns_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "quarto_executable", str(tmp_path / "nope"))
    assert resolve_quarto_executable() is None


def test_resolve_executable_install_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "quarto_executable", None)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "quarto").write_text("#!/bin/sh\n")
    (bin_dir / "quarto").chmod(0o755)
    monkeypatch.setattr(type(settings), "quarto_install_path", property(lambda _self: tmp_path))
    assert resolve_quarto_executable() == bin_dir / "quarto"


@pytest.mark.asyncio
async def test_render_report_marks_failed_when_quarto_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A non-existent quarto binary must surface as a failed sidecar, not raise."""
    bad = tmp_path / "no-such-quarto"
    render_dir = tmp_path / "out"
    render_dir.mkdir()
    await quarto_render.render_report(
        name="rep",
        qmd_path=_write_min_qmd(render_dir),
        data_reports=[],
        formats=[QuartoReportFormat.DOCX],
        render_dir=render_dir,
        quarto_executable=bad,
        timeout_seconds=10.0,
        client=AsyncMock(spec=ClarinetClient),
    )
    state = read_status(render_dir)
    assert state is not None
    assert state["status"] == "failed"
    assert state["error"]


@pytest.mark.asyncio
async def test_render_report_marks_failed_when_qmd_not_in_render_dir(tmp_path: Path) -> None:
    """A qmd_path whose file is absent from render_dir fails fast (FAILED sidecar)."""
    await quarto_render.render_report(
        name="rep",
        qmd_path=_write_min_qmd(tmp_path),  # outside render_dir
        data_reports=[],
        formats=[QuartoReportFormat.DOCX],
        render_dir=tmp_path / "out",
        quarto_executable=tmp_path / "quarto",
        timeout_seconds=10.0,
        client=AsyncMock(spec=ClarinetClient),
    )
    state = read_status(tmp_path / "out")
    assert state is not None
    assert state["status"] == "failed"
    assert "not found in render dir" in state["error"]


@pytest.mark.asyncio
async def test_materialize_data_writes_csv_from_api(tmp_path: Path) -> None:
    """Data CSVs come from the reports API via the client — no DB, no *.sql files."""
    client = AsyncMock(spec=ClarinetClient)
    client.download_report.return_value = b"\xef\xbb\xbfa,b\r\n1,2\r\n"

    await quarto_render._materialize_data(["rep1", "rep2"], tmp_path, client)

    assert (tmp_path / "data" / "rep1.csv").read_bytes() == b"\xef\xbb\xbfa,b\r\n1,2\r\n"
    assert (tmp_path / "data" / "rep2.csv").read_bytes() == b"\xef\xbb\xbfa,b\r\n1,2\r\n"
    # Per-request timeout must cover the server-side SQL budget (httpx2 default
    # is seconds; report SQL may legally run for minutes).
    _, kwargs = client.download_report.call_args
    assert kwargs["request_timeout"] == settings.reports_query_timeout_seconds + 30


@pytest.mark.asyncio
async def test_render_report_marks_failed_when_data_fetch_fails(tmp_path: Path) -> None:
    """An API error while materializing data lands in the sidecar, not raised."""
    render_dir = tmp_path / "out"
    render_dir.mkdir()
    client = AsyncMock(spec=ClarinetClient)
    client.download_report.side_effect = ClarinetAPIError("report not found", status_code=404)

    await quarto_render.render_report(
        name="rep",
        qmd_path=_write_min_qmd(render_dir),
        data_reports=["missing"],
        formats=[QuartoReportFormat.DOCX],
        render_dir=render_dir,
        quarto_executable=tmp_path / "quarto",
        timeout_seconds=10.0,
        client=client,
    )
    state = read_status(render_dir)
    assert state is not None
    assert state["status"] == "failed"
    assert "report not found" in state["error"]


@pytest.mark.asyncio
async def test_request_render_copies_qmd_into_render_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The service stages the .qmd inside render_dir so the worker host never
    needs the project's reports folder."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    template = QuartoReportTemplate(name="rep", title="T", description="", data_reports=[])
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    state = await service.request_render("rep", [QuartoReportFormat.DOCX])

    assert state.status is QuartoRenderStatus.PENDING
    _, dispatched_qmd, _, _, render_dir = dispatch.call_args.args
    assert dispatched_qmd == render_dir / qmd.name
    assert dispatched_qmd.is_file()


@pytest.mark.asyncio
async def test_request_render_stages_schema_module_into_render_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A sibling report_schemas.py is staged next to the .qmd so a chunk can
    import it; absence is fine (the copy-qmd test above ships no schema)."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    (tmp_path / "report_schemas.py").write_text("# generated\n", encoding="utf-8")
    template = QuartoReportTemplate(name="rep", title="T", description="", data_reports=[])
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    await service.request_render("rep", [QuartoReportFormat.DOCX])

    _, _, _, _, render_dir = dispatch.call_args.args
    assert (render_dir / "report_schemas.py").read_text() == "# generated\n"


@pytest.mark.asyncio
async def test_request_render_stages_reference_doc_into_render_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A present sibling reference.docx (the docx `reference-doc`) is staged into
    render_dir next to the .qmd. The absent case is covered by
    test_request_render_copies_qmd_into_render_dir."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    reference_bytes = b"PK\x03\x04 fake docx"
    (tmp_path / "reference.docx").write_bytes(reference_bytes)
    template = QuartoReportTemplate(name="rep", title="T", description="", data_reports=[])
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    await service.request_render("rep", [QuartoReportFormat.DOCX])

    _, _, _, _, render_dir = dispatch.call_args.args
    assert (render_dir / "reference.docx").read_bytes() == reference_bytes


@pytest.mark.asyncio
async def test_request_render_stages_declared_files_into_render_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Files declared under ``clarinet.stage`` are staged flat into render_dir —
    including a non-sibling dependency reached via a ``../`` path (mirrors the real
    review/ + ../plan/utils/ layout). Flat basenames let a chunk ``import`` a
    project helper module and its deps via the render_dir PYTHONPATH entry."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    reports_dir = tmp_path / "review"
    reports_dir.mkdir()
    qmd = _write_min_qmd(reports_dir)
    (reports_dir / "report_figures.py").write_text("# figures helper\n", encoding="utf-8")
    dep_dir = tmp_path / "plan" / "utils"  # sibling of review/, reached via ../
    dep_dir.mkdir(parents=True)
    (dep_dir / "seg_utils.py").write_text("# seg helpers\n", encoding="utf-8")
    template = QuartoReportTemplate(
        name="rep",
        title="T",
        description="",
        data_reports=[],
        stage_files=["report_figures.py", "../plan/utils/seg_utils.py"],
    )
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    await service.request_render("rep", [QuartoReportFormat.DOCX])

    _, _, _, _, render_dir = dispatch.call_args.args
    assert (render_dir / "report_figures.py").read_text() == "# figures helper\n"
    assert (render_dir / "seg_utils.py").read_text() == "# seg helpers\n"


@pytest.mark.asyncio
async def test_request_render_skips_missing_stage_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A declared ``clarinet.stage`` file that is absent is skipped (logged, not
    fatal): the render is still dispatched and present entries are staged."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    (tmp_path / "report_figures.py").write_text("# present\n", encoding="utf-8")
    template = QuartoReportTemplate(
        name="rep",
        title="T",
        description="",
        data_reports=[],
        stage_files=["report_figures.py", "missing_helper.py"],
    )
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    await service.request_render("rep", [QuartoReportFormat.DOCX])

    dispatch.assert_awaited_once()
    _, _, _, _, render_dir = dispatch.call_args.args
    assert (render_dir / "report_figures.py").is_file()
    assert not (render_dir / "missing_helper.py").exists()


@pytest.mark.asyncio
async def test_request_render_fails_fast_on_empty_service_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Declared data reports + empty internal service token → immediate FAILED
    sidecar with an actionable message, not a cryptic 401 minutes later."""
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.models.report import ReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    template = QuartoReportTemplate(name="rep", title="T", description="", data_reports=["stats"])
    report_registry = ReportRegistry(
        [(ReportTemplate(name="stats", title="S", description=""), "SELECT 1")]
    )
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), report_registry)
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    monkeypatch.setattr(type(settings), "effective_service_token", property(lambda _self: ""))

    state = await service.request_render("rep", [QuartoReportFormat.DOCX])

    assert state.status is QuartoRenderStatus.FAILED
    assert "service token" in (state.error or "")


@pytest.mark.asyncio
async def test_request_render_unknown_data_report_message_not_double_wrapped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing ``clarinet.data`` report surfaces its own message, not a
    re-wrapped "Quarto report '<sentence>' not found"."""
    from clarinet.exceptions.domain import QuartoReportNotFoundError
    from clarinet.models.quarto_report import QuartoReportTemplate
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    qmd = _write_min_qmd(tmp_path)
    template = QuartoReportTemplate(name="rep", title="T", description="", data_reports=["missing"])
    service = QuartoReportService(QuartoReportRegistry([(template, qmd)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")

    with pytest.raises(QuartoReportNotFoundError) as exc_info:
        await service.request_render("rep", [QuartoReportFormat.DOCX])

    assert str(exc_info.value) == "rep: required SQL report 'missing' not found"


@pytest.mark.asyncio
async def test_render_dir_rejects_path_traversal() -> None:
    """name / render_id that escape the output root must raise, not resolve."""
    from clarinet.exceptions.domain import QuartoRenderNotFoundError
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    service = QuartoReportService(QuartoReportRegistry([]), ReportRegistry([]))
    with pytest.raises(QuartoRenderNotFoundError):
        await service.get_render_state("../../etc", "passwd")
    with pytest.raises(QuartoRenderNotFoundError):
        await service.get_output_file("..", "..", QuartoReportFormat.DOCX)


def _write_sidecar(
    renders_root: Path, status: QuartoRenderStatus, *, age_seconds: float = 0.0
) -> Path:
    """Write a ``rep``/``rid`` sidecar, optionally backdating its mtime."""
    render_dir = renders_root / "rep" / "rid"
    write_status(
        render_dir,
        name="rep",
        render_id="rid",
        status=status,
        formats=[QuartoReportFormat.DOCX],
        created_at="2026-01-01T00:00:00+00:00",
    )
    if age_seconds:
        old = time.time() - age_seconds
        os.utime(render_dir / "status.json", (old, old))
    return render_dir


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [QuartoRenderStatus.PENDING, QuartoRenderStatus.RUNNING])
async def test_get_render_state_reports_stale_render_as_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: QuartoRenderStatus
) -> None:
    """A sidecar silent for longer than render timeout + grace reads back as
    failed (worker crash guard) — but the file itself is not rewritten."""
    from clarinet.services.quarto_report_service import (
        _STALE_GRACE_SECONDS,
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    render_dir = _write_sidecar(
        tmp_path / "renders",
        status,
        age_seconds=settings.quarto_render_timeout_seconds + _STALE_GRACE_SECONDS + 60,
    )
    service = QuartoReportService(QuartoReportRegistry([]), ReportRegistry([]))

    state = await service.get_render_state("rep", "rid")

    assert state.status is QuartoRenderStatus.FAILED
    assert "presumed crashed" in (state.error or "")
    # Read-only override: a live-but-slow worker can still flip the file to done.
    raw = read_status(render_dir)
    assert raw is not None
    assert raw["status"] == status.value


@pytest.mark.asyncio
async def test_get_render_state_keeps_fresh_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from clarinet.services.quarto_report_service import (
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    _write_sidecar(tmp_path / "renders", QuartoRenderStatus.RUNNING)
    service = QuartoReportService(QuartoReportRegistry([]), ReportRegistry([]))

    state = await service.get_render_state("rep", "rid")

    assert state.status is QuartoRenderStatus.RUNNING
    assert state.error is None


@pytest.mark.asyncio
async def test_get_render_state_ignores_staleness_for_terminal_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Old done/failed sidecars are history, not crashes — returned as-is."""
    from clarinet.services.quarto_report_service import (
        _STALE_GRACE_SECONDS,
        QuartoReportRegistry,
        QuartoReportService,
    )
    from clarinet.services.report_service import ReportRegistry

    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    _write_sidecar(
        tmp_path / "renders",
        QuartoRenderStatus.DONE,
        age_seconds=settings.quarto_render_timeout_seconds + _STALE_GRACE_SECONDS + 60,
    )
    service = QuartoReportService(QuartoReportRegistry([]), ReportRegistry([]))

    state = await service.get_render_state("rep", "rid")

    assert state.status is QuartoRenderStatus.DONE
    assert state.error is None


def _write_min_qmd(tmp_path: Path) -> Path:
    qmd = tmp_path / "rep.qmd"
    qmd.write_text("---\ntitle: T\n---\n\nHello.\n")
    return qmd


def _write_fake_book_quarto(path: Path, *, output_subdir: str, artifacts: list[str]) -> Path:
    """A fake quarto that creates ``artifacts`` inside ``<cwd>/<output_subdir>`` and exits 0.

    Mimics a book render: the real binary writes a title-named file into the project's
    output-dir; here we drop caller-named placeholder files there.
    """
    lines = [f"mkdir -p '{output_subdir}'"] + [f": > '{output_subdir}/{a}'" for a in artifacts]
    path.write_text("#!/bin/sh\n" + "\n".join(lines) + "\nexit 0\n")
    path.chmod(0o755)
    return path


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_book_collects_single_artifact(tmp_path: Path) -> None:
    render_dir = tmp_path / "out"
    work_dir = render_dir / "project"
    work_dir.mkdir(parents=True)
    fake = _write_fake_book_quarto(
        tmp_path / "quarto", output_subdir="_book", artifacts=["Some-Long-Title.docx"]
    )

    await quarto_render._run_quarto_book(
        work_dir, QuartoReportFormat.DOCX, "_book", render_dir, fake, 30.0
    )

    assert (render_dir / "report.docx").is_file()


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_book_honors_custom_output_dir(tmp_path: Path) -> None:
    render_dir = tmp_path / "out"
    work_dir = render_dir / "project"
    work_dir.mkdir(parents=True)
    fake = _write_fake_book_quarto(tmp_path / "quarto", output_subdir="_site", artifacts=["b.docx"])

    await quarto_render._run_quarto_book(
        work_dir, QuartoReportFormat.DOCX, "_site", render_dir, fake, 30.0
    )

    assert (render_dir / "report.docx").is_file()


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_book_errors_when_no_artifact(tmp_path: Path) -> None:
    render_dir = tmp_path / "out"
    work_dir = render_dir / "project"
    work_dir.mkdir(parents=True)
    fake = _write_fake_book_quarto(tmp_path / "quarto", output_subdir="_book", artifacts=[])

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto_book(
            work_dir, QuartoReportFormat.DOCX, "_book", render_dir, fake, 30.0
        )
    assert "no docx" in str(exc_info.value)


@_skip_windows
@pytest.mark.asyncio
async def test_run_quarto_book_errors_when_multiple_artifacts(tmp_path: Path) -> None:
    render_dir = tmp_path / "out"
    work_dir = render_dir / "project"
    work_dir.mkdir(parents=True)
    fake = _write_fake_book_quarto(
        tmp_path / "quarto", output_subdir="_book", artifacts=["a.docx", "b.docx"]
    )

    with pytest.raises(QuartoRenderError) as exc_info:
        await quarto_render._run_quarto_book(
            work_dir, QuartoReportFormat.DOCX, "_book", render_dir, fake, 30.0
        )
    assert "expected exactly one" in str(exc_info.value)


_MIN_BOOK_YML = "project:\n  type: book\n  output-dir: _book\nbook:\n  title: B\n"


@_skip_windows
@pytest.mark.asyncio
async def test_render_report_book_end_to_end(tmp_path: Path) -> None:
    """A staged book renders and normalizes its output-dir artifact to report.docx."""
    from clarinet.models.quarto_report import QuartoReportKind

    render_dir = tmp_path / "out"
    work_dir = render_dir / "project"
    work_dir.mkdir(parents=True)
    (work_dir / "_quarto.yml").write_text(_MIN_BOOK_YML)
    (work_dir / "index.qmd").write_text("# i\n")
    fake = _write_fake_book_quarto(tmp_path / "quarto", output_subdir="_book", artifacts=["B.docx"])

    await quarto_render.render_report(
        name="bk",
        qmd_path=work_dir,  # for books, render_report uses project_subdir, not this
        data_reports=[],
        formats=[QuartoReportFormat.DOCX],
        render_dir=render_dir,
        quarto_executable=fake,
        timeout_seconds=30.0,
        client=AsyncMock(spec=ClarinetClient),
        kind=QuartoReportKind.BOOK,
        project_subdir="project",
    )

    assert (render_dir / "report.docx").is_file()
    state = read_status(render_dir)
    assert state is not None
    assert state["status"] == "done"
    assert state["ready"] == {"docx": True}


@pytest.mark.asyncio
async def test_render_report_book_missing_quarto_yml_fails(tmp_path: Path) -> None:
    """A book whose staged project dir lacks _quarto.yml lands FAILED, not raised."""
    from clarinet.models.quarto_report import QuartoReportKind

    render_dir = tmp_path / "out"
    (render_dir / "project").mkdir(parents=True)

    await quarto_render.render_report(
        name="bk",
        qmd_path=render_dir / "project",
        data_reports=[],
        formats=[QuartoReportFormat.DOCX],
        render_dir=render_dir,
        quarto_executable=tmp_path / "quarto",
        timeout_seconds=10.0,
        client=AsyncMock(spec=ClarinetClient),
        kind=QuartoReportKind.BOOK,
        project_subdir="project",
    )

    state = read_status(render_dir)
    assert state is not None
    assert state["status"] == "failed"
    assert "_quarto.yml" in state["error"]


@pytest.mark.asyncio
async def test_render_report_book_rejects_project_subdir_escape(tmp_path: Path) -> None:
    """A project_subdir that escapes render_dir (forged payload) → FAILED, no render."""
    from clarinet.models.quarto_report import QuartoReportKind

    render_dir = tmp_path / "out"
    render_dir.mkdir()

    await quarto_render.render_report(
        name="bk",
        qmd_path=render_dir / "project",
        data_reports=[],
        formats=[QuartoReportFormat.DOCX],
        render_dir=render_dir,
        quarto_executable=tmp_path / "quarto",
        timeout_seconds=10.0,
        client=AsyncMock(spec=ClarinetClient),
        kind=QuartoReportKind.BOOK,
        project_subdir="../evil",
    )

    state = read_status(render_dir)
    assert state is not None
    assert state["status"] == "failed"
    assert "escapes render_dir" in state["error"]


@pytest.mark.asyncio
async def test_request_render_stages_book_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A BOOK template is staged as a whole tree into render_dir/project, minus
    generated/cache dirs; dispatch receives kind=BOOK + project_subdir."""
    from clarinet.models.quarto_report import QuartoReportKind, QuartoReportTemplate
    from clarinet.services.quarto_report_service import QuartoReportRegistry, QuartoReportService
    from clarinet.services.report_service import ReportRegistry

    book = tmp_path / "mybook"
    (book / "chapters").mkdir(parents=True)
    (book / "_quarto.yml").write_text("project:\n  type: book\n")
    (book / "index.qmd").write_text("# i\n")
    (book / "chapters" / "01.qmd").write_text("# c\n")
    (book / "_freeze").mkdir()
    (book / "_freeze" / "stale.json").write_text("x")
    (book / "_book").mkdir()
    (book / "_book" / "old.docx").write_text("x")

    template = QuartoReportTemplate(
        name="mybook", title="T", description="", data_reports=[], kind=QuartoReportKind.BOOK
    )
    service = QuartoReportService(QuartoReportRegistry([(template, book)]), ReportRegistry([]))
    monkeypatch.setattr(settings, "quarto_output_path", str(tmp_path / "renders"))
    monkeypatch.setattr(quarto_render, "resolve_quarto_executable", lambda: tmp_path / "quarto")
    dispatch = AsyncMock()
    monkeypatch.setattr(service, "_dispatch", dispatch)

    await service.request_render("mybook", [QuartoReportFormat.DOCX])

    _name, source, _data, _fmts, render_dir = dispatch.call_args.args
    work_dir = render_dir / "project"
    assert (work_dir / "_quarto.yml").is_file()
    assert (work_dir / "chapters" / "01.qmd").is_file()
    assert not (work_dir / "_freeze").exists()  # excluded on staging
    assert not (work_dir / "_book").exists()  # excluded on staging
    assert source == work_dir
    assert dispatch.call_args.kwargs["kind"] is QuartoReportKind.BOOK
    assert dispatch.call_args.kwargs["project_subdir"] == "project"
