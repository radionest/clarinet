"""Project-standard JSON serialization.

Single source of jiter options for the HTTP client, logger, and pipeline
DLQ. Change here if encoder options need tuning.
"""

import math
from decimal import Decimal
from typing import Any

import jiter

from clarinet.utils.validators import MAX_NON_FINITE_PATHS, find_non_finite_paths


def _replace_non_finite(value: Any) -> Any:
    """Return *value* with non-finite floats/Decimals replaced by ``None``.

    Used only after ``jiter.dumps(..., allow_inf_nan=False)`` rejects the input,
    so containers are rebuilt once per offending payload, not per log line.
    Non-finite object keys become the string ``"null"`` (JSON keys are strings).
    """
    if isinstance(value, (float, Decimal)):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            new_key = key
            if isinstance(key, (float, Decimal)) and not math.isfinite(key):
                new_key = "null"
            out[new_key] = _replace_non_finite(item)
        return out
    if isinstance(value, (list, tuple)):
        return [_replace_non_finite(item) for item in value]
    return value


def json_dumps_bytes(obj: object, *, null_non_finite: bool = False) -> bytes:
    """Serialize *obj* to compact JSON bytes via jiter.

    UUID/datetime/date/Enum are handled natively by jiter; ``fallback=str``
    is a safety net for Path, timedelta and unknown user types. An aware UTC
    datetime is written with a ``Z`` suffix (``2026-12-28T10:00:00Z``), other
    offsets as-is.

    Non-finite floats default to jiter's ``NaN`` / ``Infinity`` tokens so the
    HTTP client transmits what the caller built and lets API validation reject
    it. With ``null_non_finite=True`` (logger, DLQ) they become ``null`` and a
    warning names their JSON Pointer paths, keeping the output RFC 8259-valid.
    """
    if not null_non_finite:
        return jiter.dumps(obj, fallback=str)
    try:
        return jiter.dumps(obj, fallback=str, allow_inf_nan=False)
    except ValueError:
        paths = find_non_finite_paths(obj)
        if not paths:
            raise
        # Lazy import: clarinet.utils.logger imports json_dumps_bytes itself.
        from clarinet.utils.logger import logger

        shown = ", ".join(path or "<root>" for path in paths)
        if len(paths) >= MAX_NON_FINITE_PATHS:
            shown += ", …"
        logger.warning(f"Non-finite float values serialized as null at: {shown}")
        return jiter.dumps(_replace_non_finite(obj), fallback=str)
