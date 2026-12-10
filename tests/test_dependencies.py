"""Guards on the dependency metadata that installs resolve outside uv.lock."""

from importlib.metadata import requires


def test_runtime_requirements_request_sqlalchemy_asyncio() -> None:
    """Without the asyncio extra only lock-based installs work.

    SQLAlchemy 2.1+ ships greenlet only under that extra, and sqlmodel requests
    plain SQLAlchemy: a fresh resolution (the ``pip download`` bundle for the
    offline VM install, a downstream app's venv) has no greenlet, and the CLI
    crashes at its first ``sqlalchemy.ext.asyncio`` import. uv.lock hides the
    breakage — its SQLAlchemy 2.0.x requires greenlet outside any extra — so
    CI stays green while every fresh deploy breaks (#734).
    """
    runtime = [req.lower() for req in requires("clarinet") or [] if "extra ==" not in req]
    assert any(req.startswith("sqlalchemy[asyncio]") for req in runtime), runtime
