"""DICOM dataset anonymizer with deterministic UID generation.

Uses dicomanonymizer for standard tag handling and provides deterministic
hash-based UIDs for consistent anonymization (no history tracking needed).
"""

import hashlib
from collections.abc import Iterable, Sequence

from dicomanonymizer import simpledicomanonymizer  # type: ignore[import-untyped]
from pydicom import Dataset
from pydicom.datadict import dictionary_VR
from pydicom.multival import MultiValue
from pydicom.sequence import Sequence as DicomSequence
from pydicom.valuerep import VALIDATORS

from clarinet.utils.logger import logger
from clarinet.utils.validators import resolve_anon_retain_tags, validate_dicom_date

# Text VRs only: binary VRs are multi-valued without "\\" separators.
_AUDIT_STRING_VRS = frozenset(
    {"AE", "AS", "CS", "DA", "DS", "DT", "IS", "LO", "LT", "PN", "SH", "ST", "TM", "UI", "UR"}
)
# Cap reported values: an over-length LT/ST/UR violation can exceed 10 KiB, and
# full free-text values do not belong in the worker log.
_MAX_SHOWN_VALUE_LEN = 64
# What simpledicomanonymizer writes for every DA / DT it touches
# (replace_element_date / replace_element_date_time).
_DA_SENTINEL = "00010101"
_DT_SENTINEL = "00010101010101.000000+0000"


def find_invalid_vr_values(datasets: Iterable[Dataset]) -> dict[tuple[str, str, str], int]:
    """Count string-VR values violating DICOM VR constraints (length/charset).

    Returns ``{(tag "GGGG,EEEE", vr, value): n_instances}`` — each dataset is
    counted once per distinct violation, recursing into sequence items (Philips
    enhanced multiframe keeps per-frame tags in functional-group sequences).
    Catches scanner output (e.g. Philips float-formatted IS counters) that
    strict DICOM JSON consumers later reject. Reported values are truncated to
    ``_MAX_SHOWN_VALUE_LEN`` characters.
    """
    findings: dict[tuple[str, str, str], int] = {}
    for ds in datasets:
        violations: set[tuple[str, str, str]] = set()
        _collect_invalid_vr_values(ds, violations)
        for key in violations:
            findings[key] = findings.get(key, 0) + 1
    return findings


def _collect_invalid_vr_values(ds: Dataset, violations: set[tuple[str, str, str]]) -> None:
    for elem in ds.elements():  # yields elements as-is, without forcing conversion
        tag = int(elem.tag)
        vr = getattr(elem, "VR", None)
        if vr in (None, "UN"):
            try:
                vr = dictionary_VR(tag)
            except KeyError:
                continue
        vr = str(vr)
        value = getattr(elem, "value", None)
        if vr == "SQ":
            # Recurse into converted sequence items; raw undecoded SQ bytes are
            # skipped to preserve the no-forced-conversion design.
            if isinstance(value, DicomSequence):
                for item in value:
                    _collect_invalid_vr_values(item, violations)
            continue
        if vr not in _AUDIT_STRING_VRS:
            continue
        validator = VALIDATORS.get(vr)
        if validator is None:
            continue
        value = getattr(value, "original_string", value)
        parts: Sequence[str | bytes]
        if isinstance(value, str | bytes):
            raw = value.rstrip(b"\x00 ") if isinstance(value, bytes) else value
            parts = raw.split(b"\\") if isinstance(raw, bytes) else raw.split("\\")
        elif isinstance(value, MultiValue):
            # Converted multi-value element — the norm at the anonymization call
            # site, where every raw element has been converted by the anonymizer
            # walk. Each item retains its own original_string (IS/DS/PN).
            parts = [
                part
                for part in (getattr(item, "original_string", item) for item in value)
                if isinstance(part, str | bytes)
            ]
        else:
            continue
        for part in parts:
            valid, _msg = validator(vr, part)
            if valid:
                continue
            shown = part.decode(errors="replace") if isinstance(part, bytes) else part
            if len(shown) > _MAX_SHOWN_VALUE_LEN:
                shown = shown[:_MAX_SHOWN_VALUE_LEN] + "..."
            violations.add((f"{tag >> 16:04X},{tag & 0xFFFF:04X}", vr, shown))


def compute_per_study_patient_id(
    salt: str,
    study_uid: str,
    length: int = 8,
    prefix: str | None = None,
) -> str:
    """Per-study deterministic PatientID/PatientName for DICOM anonymization.

    sha256(f"{salt}:{study_uid}") -> first ``length`` hex characters, optionally
    prefixed with ``f"{prefix}_"``. Same study_uid + salt + length + prefix ->
    same result (idempotent re-runs). Used when
    ``settings.anon_per_study_patient_id`` is enabled to prevent PACS-side
    correlation across studies of the same patient. The ``prefix`` (typically
    ``settings.anon_id_prefix``) makes anonymized studies identifiable as
    belonging to the project on a shared PACS.

    Truncation rationale: short hex keeps the visible PatientID readable while
    staying well within DICOM LO (64) and PN (64 per component) limits. By the
    birthday bound, the default 8 hex chars (32 bits) gives collision
    probability ~0.012% at 1k studies, ~1.15% at 10k, and ~50% near 77k. Tune
    via ``settings.anon_per_study_patient_id_hex_length`` for larger projects
    (16 hex = 64 bits drops collision probability to negligible levels at any
    realistic scale).

    Warning: ``prefix`` is part of the deterministic key alongside ``salt``
    and ``length``. Changing ``anon_id_prefix`` after deployment produces
    different PatientIDs for the same source ``study_uid`` — previously
    anonymized studies on the PACS will no longer correlate with new runs.
    Treat the prefix as immutable for the lifetime of an anonymization
    project.

    DICOM LO (64-char) constraint: ``len(prefix) + 1 + length <= 64`` raises
    ``ValueError`` to fail fast on misconfiguration (survives ``python -O``,
    unlike ``assert``). The Settings-level validator already caps
    ``settings.anon_id_prefix`` at 55 chars; this re-check defends callers
    that pass a custom ``length``.

    Args:
        salt: Salt for deterministic hashing.
        study_uid: Study Instance UID.
        length: Hex slice length (default 8).
        prefix: Optional project prefix; if None or empty, only the hash is
            returned (backward-compatible default).

    Returns:
        ``f"{prefix}_{hash}"`` if prefix is set, else just the hash.

    Raises:
        ValueError: when ``len(prefix) + 1 + length`` exceeds the DICOM LO
            64-char limit.
    """
    digest = hashlib.sha256(f"{salt}:{study_uid}".encode()).hexdigest()[:length]
    if prefix:
        total = len(prefix) + 1 + length
        if total > 64:
            raise ValueError(
                f"prefix '{prefix}' ({len(prefix)} chars) + 1 + {length}-hex "
                f"hash = {total} chars exceeds DICOM LO 64-char limit"
            )
        return f"{prefix}_{digest}"
    return digest


def _replace_date_sentinels(ds: Dataset, replacement: str) -> None:
    """Overwrite the profile's DA/DT sentinels with ``replacement`` (DT at midnight).

    Recursive: the sentinel also lands inside sequences the profile processes,
    which no ``extra_anonymization_rules`` entry can reach.
    """
    for elem in ds.elements():
        if elem.VR == "SQ":
            if isinstance(elem.value, DicomSequence):
                for item in elem.value:
                    _replace_date_sentinels(item, replacement)
        elif elem.VR == "DA" and elem.value == _DA_SENTINEL:
            ds[elem.tag].value = replacement
        elif elem.VR == "DT" and elem.value == _DT_SENTINEL:
            ds[elem.tag].value = f"{replacement}000000.000000+0000"


def _remap_unhandled_uids(
    ds: Dataset,
    anonymizer: "DicomAnonymizer",
    *,
    is_root: bool,
    library_root_sq_keys: frozenset[tuple[int, int]],
    u_tag_keys: frozenset[tuple[int, int]],
) -> None:
    """Remap U-UIDs in sequences the profile pass never processes (#631, D38).

    The library applies its rule tables to top-level tags only, so ``U`` UIDs
    nested in sequences absent from those tables (ReferencedSeriesSequence,
    per-frame functional groups, ...) survive verbatim and link back to the raw
    PACS instances. The pass visits each element of the tree at most once. Root
    ``U`` leaves are skipped because the library already hashed them (a second
    hash would give ``H(H(uid))``), and library-handled sequences are skipped at
    the root only — nested ``SourceImageSequence`` inside per-frame groups must
    still be reached or they leak. ``retain_tags`` exempts top-level sequences
    only (D30: verbatim retention is top-level only).
    """
    for elem in list(ds.elements()):
        key = (int(elem.tag.group), int(elem.tag.element))
        # D30 verbatim retention is TOP-LEVEL ONLY: at root, keep any top-level SQ
        # listed in retain_tags verbatim (skip descent); nested leaves are NEVER
        # exempted by retain_tags.
        if is_root and key in anonymizer.retain_tags and elem.VR == "SQ":
            continue
        if elem.VR == "SQ":
            if isinstance(elem.value, DicomSequence):
                if is_root and key in library_root_sq_keys:
                    continue
                for item in elem.value:
                    _remap_unhandled_uids(
                        item,
                        anonymizer,
                        is_root=False,
                        library_root_sq_keys=library_root_sq_keys,
                        u_tag_keys=u_tag_keys,
                    )
        elif not is_root and key in u_tag_keys:
            value = elem.value
            if value is None or value == "":
                continue
            # Write through .value: ds[tag] = <raw value> is refused by pydicom 3,
            # and the converted element keeps its VR UI.
            if isinstance(value, (MultiValue, list)):
                ds[elem.tag].value = [anonymizer._replace_uid(str(v)) if v else v for v in value]
            elif isinstance(value, str):
                ds[elem.tag].value = anonymizer._replace_uid(value)


class DicomAnonymizer:
    """Stateless DICOM anonymizer with deterministic UID generation.

    Works entirely in-memory on pydicom Dataset objects. UIDs are generated
    deterministically from a salt + original UID, so re-processing the same
    data always produces identical output.

    Args:
        salt: Salt for deterministic UID hashing
        anon_patient_id: Anonymized patient ID to set
        anon_patient_name: Anonymized patient name to set
        retain_tags: DICOM keywords / ``GGGG,EEEE`` to keep verbatim. Identity
            tags the anonymizer replaces itself and private tags are rejected.
        date_replacement: ``YYYYMMDD`` replacing the profile's date sentinels;
            ``None`` keeps them.

    Raises:
        ValueError: If ``retain_tags`` names an unknown, reserved or private
            tag, or ``date_replacement`` is not a ``YYYYMMDD`` date.
    """

    def __init__(
        self,
        salt: str,
        anon_patient_id: str,
        anon_patient_name: str,
        *,
        retain_tags: Sequence[str] = (),
        date_replacement: str | None = None,
    ):
        self.salt = salt
        self.anon_patient_id = anon_patient_id
        self.anon_patient_name = anon_patient_name
        self.retain_tags = resolve_anon_retain_tags(retain_tags)
        if date_replacement is not None:
            try:
                validate_dicom_date(date_replacement)
            except ValueError as exc:
                raise ValueError(f"date_replacement {exc}") from None
        self.date_replacement = date_replacement
        # Key tables derived from the library's rule tables so a library upgrade is
        # picked up without a code change (D38): _u_tag_keys drives the nested-UID
        # post-pass (_remap_unhandled_uids) and _xzu_sq_keys also neutralizes the
        # X/Z/U* reference sequences in _base_rules. No version argument: the
        # rule-table version must stay the library default.
        base = simpledicomanonymizer.initialize_actions()
        self._u_tag_keys: frozenset[tuple[int, int]] = frozenset(
            t for t, fn in base.items() if len(t) == 2 and fn is simpledicomanonymizer.replace_UID
        )
        self._xzu_sq_keys: frozenset[tuple[int, int]] = frozenset(
            t
            for t, fn in base.items()
            if len(t) == 2 and fn is simpledicomanonymizer.delete_or_empty_or_replace_UID
        )
        self._library_root_sq_keys: frozenset[tuple[int, int]] = (
            frozenset(t for t in base if len(t) == 2) - self._xzu_sq_keys
        )

    def _base_rules(self) -> dict[tuple[int, ...], object]:
        """Base rules with the X/Z/U* reference sequences neutralized to ``keep``.

        ``keep`` is the library's no-op even on SQ, so the post-pass remaps the
        ``U`` UIDs these sequences contain instead of the profile blanking their
        Type 1 leaves to ``""``. ``extra_anonymization_rules`` still win because
        the library updates this dict with them.
        """
        actions: dict[tuple[int, ...], object] = simpledicomanonymizer.initialize_actions()
        for key in self._xzu_sq_keys:
            actions[key] = simpledicomanonymizer.keep
        return actions

    def generate_anon_uid(self, original_uid: str) -> str:
        """Generate a deterministic DICOM UID from original UID.

        Uses SHA-256 of ``{salt}:{original_uid}`` and formats the first
        16 bytes as ``2.25.{integer}``, producing a valid DICOM UID (~44 chars).

        Args:
            original_uid: Original DICOM UID

        Returns:
            Deterministic anonymized UID
        """
        digest = hashlib.sha256(f"{self.salt}:{original_uid}".encode()).digest()
        uid_int = int.from_bytes(digest[:16], byteorder="big")
        return f"2.25.{uid_int}"

    def anonymize_dataset(self, dataset: Dataset) -> None:
        """Anonymize a DICOM dataset in-place.

        Applies dicomanonymizer defaults for most tags (dates, strings,
        private tags), sets the anonymized patient ID/name, and replaces every
        UID dicomanonymizer touches with ``generate_anon_uid`` (see ``_replace_uid``).
        Tags in ``retain_tags`` are kept verbatim; when ``date_replacement`` is
        set, the profile's date sentinels are overwritten afterwards. The
        ``X/Z/U*`` reference sequences are kept with their ``U`` UIDs remapped.
        A final recursive pass remaps the ``U`` UIDs nested in sequences the
        profile never reaches, so they stay consistent with the anonymized
        targets; verbatim retention still applies to top-level sequences only.

        Args:
            dataset: pydicom Dataset to anonymize (modified in-place)
        """
        anon_patient_id = self.anon_patient_id
        anon_patient_name = self.anon_patient_name

        def _set_patient_id(dataset: Dataset, tag: tuple[int, int]) -> None:
            dataset[tag].value = anon_patient_id

        def _set_patient_name(dataset: Dataset, tag: tuple[int, int]) -> None:
            dataset[tag].value = anon_patient_name

        def _preserve_value(dataset: Dataset, tag: tuple[int, int]) -> None:
            pass

        extra_rules: dict[tuple[int, int], object] = {
            (0x0010, 0x0020): _set_patient_id,  # PatientID
            (0x0010, 0x0010): _set_patient_name,  # PatientName
            (0x0008, 0x103E): _preserve_value,  # SeriesDescription — not PHI
        }
        for tag in self.retain_tags:
            extra_rules[tag] = _preserve_value

        # Remove private tags before walk() to avoid BytesLengthException
        # on malformed vendor-specific tags (e.g. Philips implicit VR)
        dataset.remove_private_tags()

        # Every UID dicomanonymizer replaces (Study/Series/SOP, FrameOfReferenceUID
        # and the other U-tags, UIDs nested in replaced sequences) goes through its
        # module-level get_UID, which memoises *random* UIDs. Route it through the
        # salted hash so they stay consistent across instances, runs and processes (#505).
        # ponytail: module-global swap, assumes calls are not interleaved across
        # threads (true today: the service anonymizes on the event loop).
        original_get_uid = simpledicomanonymizer.get_UID
        simpledicomanonymizer.get_UID = self._replace_uid
        try:
            simpledicomanonymizer.anonymize_dataset(
                dataset,
                extra_anonymization_rules=extra_rules,
                delete_private_tags=False,
                # keep (no-op) on X/Z/U* reference sequences: the post-pass remaps
                # their U-UIDs instead of the profile blanking the items away.
                base_rules_gen=self._base_rules,
            )
        finally:
            simpledicomanonymizer.get_UID = original_get_uid

        # The library never descends into sequences absent from its rule tables,
        # and keeps the X/Z/U* reference sequences untouched (_base_rules), so
        # U-UIDs nested inside them survive verbatim; remap them once, after
        # the get_UID swap is undone. Root leaves are skipped inside the pass,
        # so the ones the library already hashed are not hashed twice (#631).
        _remap_unhandled_uids(
            dataset,
            self,
            is_root=True,
            library_root_sq_keys=self._library_root_sq_keys,
            u_tag_keys=self._u_tag_keys,
        )

        if self.date_replacement is not None:
            _replace_date_sentinels(dataset, self.date_replacement)

        logger.debug(
            f"Anonymized dataset: PatientID={anon_patient_id}, "
            f"SOPInstanceUID={str(getattr(dataset, 'SOPInstanceUID', ''))[:20]}..."
        )

    def _replace_uid(self, uid: str) -> str:
        # Empty stays empty; DICOM-standard UIDs (SOP classes, well-known frames of
        # reference) identify nobody and must keep their meaning.
        if not uid or uid.startswith("1.2.840.10008."):
            return uid
        return self.generate_anon_uid(uid)
