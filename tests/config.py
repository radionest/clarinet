"""Single source of truth for test service addresses.

All hosts default to ``localhost`` so tests work out of the box against a
local Docker stack (``docker-compose.test.yml``). Override via env vars
(``CLARINET_TEST_*``) when running against a remote VM such as klara::

    export CLARINET_TEST_RABBITMQ_HOST=192.168.122.151
    export CLARINET_TEST_PACS_HOST=192.168.122.151
    export CLARINET_TEST_PG_HOST=192.168.122.151

A ``.env.test`` file at the repo root is loaded automatically if present
(see ``.env.test.example``). Env vars take precedence over the file.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote


def _strip_inline_comment(value: str) -> str:
    """Cut a trailing `` # comment`` from an env value, quote-aware.

    Only whitespace followed by ``#`` outside quotes starts a comment, so a
    ``#`` inside quotes (``"a # b"``) or without preceding whitespace
    (``ab#cd``) is kept.
    """
    quote = ""
    for i, ch in enumerate(value):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and i > 0 and value[i - 1].isspace():
            return value[:i]
    return value


def _load_env_test(env_file: Path | None = None) -> None:
    """Load .env.test into os.environ without overriding existing values.

    Inline comments (whitespace followed by ``#``) are stripped from values;
    a ``#`` inside quotes or without preceding whitespace is kept.
    """
    if env_file is None:
        env_file = Path(__file__).resolve().parent.parent / ".env.test"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), _strip_inline_comment(value).strip().strip("'\""))


_load_env_test()

# ─── RabbitMQ ────────────────────────────────────────────────────────────────

RABBITMQ_HOST = os.environ.get("CLARINET_TEST_RABBITMQ_HOST", "localhost")
RABBITMQ_PORT = int(os.environ.get("CLARINET_TEST_RABBITMQ_PORT", "5672"))
RABBITMQ_MANAGEMENT_PORT = int(os.environ.get("CLARINET_TEST_RABBITMQ_MANAGEMENT_PORT", "15672"))
RABBITMQ_USER = os.environ.get("CLARINET_TEST_RABBITMQ_USER", "clarinet_test")
RABBITMQ_PASS = os.environ.get("CLARINET_TEST_RABBITMQ_PASS", "clarinet_test")
RABBITMQ_MANAGEMENT_AUTH: tuple[str, str] = (
    os.environ.get("CLARINET_TEST_RABBITMQ_MANAGEMENT_USER", RABBITMQ_USER),
    os.environ.get("CLARINET_TEST_RABBITMQ_MANAGEMENT_PASS", RABBITMQ_PASS),
)
RABBITMQ_URL = (
    f"amqp://{quote(RABBITMQ_USER, safe='')}:{quote(RABBITMQ_PASS, safe='')}"
    f"@{RABBITMQ_HOST}:{RABBITMQ_PORT}/"
)
RABBITMQ_MANAGEMENT_URL = f"http://{RABBITMQ_HOST}:{RABBITMQ_MANAGEMENT_PORT}"

# ─── Orthanc PACS ────────────────────────────────────────────────────────────

# `or`, not a .get() default: a set-but-empty variable (a failed `vm.sh ip`
# substitution) would otherwise yield "http://user:pass@:8042", and requests
# prints that URL — credentials included — in its InvalidURL message.
PACS_HOST = os.environ.get("CLARINET_TEST_PACS_HOST") or "localhost"
PACS_PORT = int(os.environ.get("CLARINET_TEST_PACS_PORT", "4242"))
PACS_REST_PORT = int(os.environ.get("CLARINET_TEST_PACS_REST_PORT", "8042"))
# The deploy VM's Orthanc has REST auth on with the stock orthanc:orthanc user
# (see docs/kb/deployment.md); an Orthanc with auth off ignores the header. The
# credentials ride in the URL so every `requests` call site authenticates
# without passing `auth=` — never print PACS_REST_URL, print PACS_HOST instead.
PACS_REST_USER = os.environ.get("CLARINET_TEST_PACS_REST_USER", "orthanc")
PACS_REST_PASS = os.environ.get("CLARINET_TEST_PACS_REST_PASS", "orthanc")
PACS_REST_URL = (
    f"http://{quote(PACS_REST_USER, safe='')}:{quote(PACS_REST_PASS, safe='')}"
    f"@{PACS_HOST}:{PACS_REST_PORT}"
)
PACS_AET = os.environ.get("CLARINET_TEST_PACS_AET", "ORTHANC")
CALLING_AET = os.environ.get("CLARINET_TEST_CALLING_AET", "CLARINET_TEST")

# ─── 3D Slicer ───────────────────────────────────────────────────────────────

SLICER_HOST = os.environ.get("CLARINET_TEST_SLICER_HOST", "localhost")
SLICER_PORT = int(os.environ.get("CLARINET_TEST_SLICER_PORT", "2016"))

# PostgreSQL (CLARINET_TEST_PG_*) is consumed by the Makefile (test-migration-pg,
# test-all-stages stage 2b), which reads the same env vars / .env.test and passes
# a ready CLARINET_TEST_DATABASE_URL to the migration tests — no constants here.
