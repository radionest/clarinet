"""Record how code under test calls ``Path.write_text``."""

from pathlib import Path

import pytest


def spy_write_text(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None, str | None]]:
    """Record every ``Path.write_text`` call as ``(filename, encoding, newline)``.

    The real write still happens. On POSIX, written bytes cannot distinguish a
    ``newline="\\n"`` write from the platform default (``os.linesep`` is ``"\\n"``
    there and CPython binds the translation target at compile time), so the
    keyword arguments are the only observable difference on those hosts.
    """
    calls: list[tuple[str, str | None, str | None]] = []
    real_write_text = Path.write_text

    def spy(self: Path, data: str, *args: object, **kwargs: object) -> int:
        calls.append((self.name, kwargs.get("encoding"), kwargs.get("newline")))
        return real_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy)
    return calls
