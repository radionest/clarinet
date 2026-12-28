"""Project-standard JSON serialization.

Single source of jiter options for the HTTP client, logger, and pipeline
DLQ. Change here if encoder options need tuning.
"""

import jiter


def json_dumps_bytes(obj: object) -> bytes:
    """Serialize *obj* to compact JSON bytes via jiter.

    UUID/datetime/date/Enum are handled natively by jiter; ``fallback=str``
    is a safety net for Path, timedelta and unknown user types. An aware UTC
    datetime is written with a ``Z`` suffix (``2026-12-28T10:00:00Z``), other
    offsets as-is, and a non-finite float as the non-standard ``NaN`` /
    ``Infinity`` token.
    """
    return jiter.dumps(obj, fallback=str)
