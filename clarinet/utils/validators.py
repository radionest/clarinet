"""Shared validation utilities for the Clarinet framework.

Provides reusable validators used by both config-level primitives
and database-level models to enforce consistent naming conventions.
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

from pydicom.datadict import tag_for_keyword

SLUG_RE = re.compile(r"^[a-z][-a-z0-9]{0,29}$")

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1

_SLUG_ERROR_MSG = (
    "RecordType name must be a lowercase slug (letters, digits, hyphens; no underscores): got '{}'"
)

# Tags whose anonymization DicomAnonymizer owns: the patient identity it writes
# itself and the UIDs the anonymized copy is addressed by. A retain rule on one
# of them would carry the source identity through a successful run.
ANON_RESERVED_TAGS: frozenset[tuple[int, int]] = frozenset(
    {
        (0x0010, 0x0020),  # PatientID
        (0x0010, 0x0010),  # PatientName
        (0x0008, 0x0018),  # SOPInstanceUID
        (0x0020, 0x000D),  # StudyInstanceUID
        (0x0020, 0x000E),  # SeriesInstanceUID
        (0x0020, 0x0052),  # FrameOfReferenceUID
    }
)

_TAG_PAIR_RE = re.compile(r"^(?P<group>[0-9A-Fa-f]{4}),(?P<element>[0-9A-Fa-f]{4})$")


def validate_slug(value: str) -> str:
    """Validate that *value* is a lowercase kebab-case slug.

    Args:
        value: The string to validate.

    Returns:
        The validated string (unchanged).

    Raises:
        ValueError: If the string doesn't match the slug pattern.
    """
    if not SLUG_RE.match(value):
        raise ValueError(_SLUG_ERROR_MSG.format(value))
    return value


def validate_json_safe(value: Any) -> Any:
    """Reject integers outside i64 range in nested JSON structures.

    The bound started as orjson's serializer limit and outlived it: kept on
    purpose after the move to jiter (``clarinet.utils.serialization``) so a
    codec swap does not silently widen what RecordType schemas accept.
    """
    nested: Iterable[Any] = ()
    match value:
        case int() if not isinstance(value, bool):
            if value < INT64_MIN or value > INT64_MAX:
                raise ValueError(f"Integer {value} exceeds 64-bit range")
        case dict():
            nested = value.values()
        case list():
            nested = value
    for item in nested:
        validate_json_safe(item)
    return value


def validate_dicom_date(value: str) -> str:
    """Require a real ``YYYYMMDD`` calendar date.

    ``date.fromisoformat`` alone would also accept ``2025-01-01``.

    Raises:
        ValueError: If ``value`` is not an eight-digit string or not a calendar date.
    """
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError(f"must be a DICOM date YYYYMMDD, got {value!r}")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"must be a real calendar date YYYYMMDD, got {value!r}") from None
    return value


def parse_tag_spec(spec: str) -> tuple[int, int]:
    """Resolve a DICOM tag spec to its ``(group, element)`` key.

    Accepts a DICOM keyword (``"PatientSex"``) or a ``"GGGG,EEEE"`` hexadecimal
    pair in either letter case (``"0010,0040"``). pydicom's ``Tag()`` rejects
    the comma form, hence this parser.

    Raises:
        ValueError: If ``spec`` is neither a known keyword nor a well-formed pair.
    """
    if isinstance(spec, str):
        tag = tag_for_keyword(spec)
        if tag is not None:
            return tag >> 16, tag & 0xFFFF
        match = _TAG_PAIR_RE.fullmatch(spec)
        if match is not None:
            return int(match["group"], 16), int(match["element"], 16)
    raise ValueError(
        f"unknown DICOM tag {spec!r}: expected a keyword such as 'PatientSex' "
        "or a 'GGGG,EEEE' hexadecimal pair such as '0010,0040'"
    )


def resolve_anon_retain_tags(specs: Sequence[str]) -> frozenset[tuple[int, int]]:
    """Resolve ``anon_retain_tags`` entries to the tags the anonymizer must keep.

    Raises:
        ValueError: Naming the entry, when it does not resolve, names a reserved
            identity tag, or names a private tag: private tags are removed
            before the profile pass, so they can never be retained.
    """
    tags: set[tuple[int, int]] = set()
    for spec in specs:
        tag = parse_tag_spec(spec)
        if tag in ANON_RESERVED_TAGS:
            raise ValueError(
                f"anon_retain_tags must not name {spec!r}: the anonymizer replaces "
                "it itself, and retaining it would keep the source identity"
            )
        if tag[0] & 1:
            raise ValueError(
                f"anon_retain_tags must not name private tag {spec!r}: private tags "
                "are removed before the profile pass, so they cannot be retained"
            )
        tags.add(tag)
    return frozenset(tags)
