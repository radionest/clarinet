"""Unit tests for clarinet.cli.deploy (systemd unit generation)."""

from pathlib import Path

import pytest

from tests.utils.write_spy import spy_write_text

# The module imports the Unix-only ``grp`` at import time and cannot load on
# Windows at all -- which is also why its CRLF path was only theoretical (#831).
deploy = pytest.importorskip("clarinet.cli.deploy", reason="imports grp, Unix-only")


def test_write_unit_writes_utf8_lf_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit files are written as UTF-8 with LF on every host (#831, symmetric half)."""
    calls = spy_write_text(monkeypatch)
    deploy._write_unit("clarinet-api.service", "[Unit]\nDescription=x\n", tmp_path)
    assert calls == [("clarinet-api.service", "utf-8", "\n")]


def test_written_unit_file_has_no_carriage_returns(tmp_path: Path) -> None:
    """Byte-level half; regression control on POSIX, red on Windows Python."""
    deploy._write_unit("clarinet-api.service", "[Unit]\nDescription=x\n", tmp_path)
    assert (tmp_path / "clarinet-api.service").read_bytes() == b"[Unit]\nDescription=x\n"
