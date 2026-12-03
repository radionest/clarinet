## Context

`DicomAnonymizer.anonymize_dataset` (`clarinet/services/dicom/anonymizer.py:193-245`) removes private tags, swaps the library's `get_UID` for the salted hash, then calls `simpledicomanonymizer.anonymize_dataset` with three extra rules — `PatientID`, `PatientName` setters and `_preserve_value` for `SeriesDescription` (`:206-219`). The library applies the DICOM basic profile from tables in `dicomfields.py`; measured through the real anonymizer (dicom-anonymizer 1.0.12):

| Tag | Source | Today | Library rule |
|---|---|---|---|
| PatientSex (0010,0040) | `F` | `''` | Z (`dicomfields.py:123`) |
| PatientAge (0010,1010) | `060Y` | deleted | X (`dicomfields.py:352`) |
| PatientBirthDate (0010,0030) | `19650312` | `00010101` | Z, DA → sentinel |
| every other `DA` | `20250416` | `00010101` | `empty_element` → `replace_element_date` (`simpledicomanonymizer.py:72-76,162-165`) |
| every `DT` | … | `00010101010101.000000+0000` | `:79-83` |
| every `TM` | `120000` | `000000.00` | `:85-89` |
| StudyDescription (0008,1030) | text | deleted | X (`dicomfields.py:493`) |
| `ReferencedPerformedProcedureStepSequence[0].PerformedProcedureStepStartDate` | `20250416` | `00010101` | the D-rule on the sequence recurses (`:119-130`) |
| `PerFrame/SharedFunctionalGroupsSequence[*].FrameAcquisitionDateTime` | source | **source, untouched** | rules reach top-level tags only (`:426-448`) |

Facts the design leans on:

- `extra_anonymization_rules` override the profile for the same tag — `current_anonymization_actions.update(extra)` (`simpledicomanonymizer.py:421-422`) — and are keyed by `(group, element)` tuples; a `Tag` key raises `TypeError` at `len(tag)` (`:435`).
- `clean()` raises `NotImplementedError` (`:217-223`): the library has no scrub-while-retaining action.
- `clarinet/settings.py` cannot import the anonymizer or any `services/dicom` module: `clarinet/utils/logger.py:22` imports settings, the anonymizer imports the logger (`anonymizer.py:17`), and `PacsNodeSettings` documents the same cycle for `services/dicom` (`settings.py:80-86`). `clarinet/utils/dicom.py` imports the logger too (`:6`). `clarinet/utils/validators.py` is the stdlib-only leaf (`:7-9`).
- Anonymized files are named `{SOPInstanceUID}.dcm` (`clarinet/services/anonymization_service.py:492`).
- `Settings()` ignores constructor kwargs; tests set values through env (`tests/test_settings.py:12-25`), lists as JSON strings.
- `mock_anon_settings` patches `anonymization_service.settings` with a `MagicMock` and lists every attribute explicitly (`tests/integration/test_anonymization.py:17-43`).

## Goals / Non-Goals

**Goals:**

- A project keeps chosen top-level tags verbatim on the anonymized dataset — in particular `PatientSex`, `PatientAge`, `PatientBirthDate`, `StudyDescription`.
- A project replaces the `00010101` date sentinel with one usable date.
- A typo or a dangerous entry fails at settings load, and again at `DicomAnonymizer` construction for programmatic callers.
- Defaults change nothing: empty list and `None` reproduce today's output.

**Non-Goals:**

- No scrubbing of retained values (no "Clean Descriptors" semantics).
- No per-patient date shift; no per-run payload knob — the retention policy is a project setting, not a run parameter.
- No recursive reach into sequences for the retain list.
- No fix for dates the profile never touches (functional groups) — separate from #631, which covers nested UIDs.

## Decisions

Registered in `openspec/decisions.md` as D30–D32 (coined 2026-12-03).

### D30: Retention is an operator-owned verbatim keep-list of top-level tags

- **Choice**: `anon_retain_tags` entries — DICOM keyword or `GGGG,EEEE` — resolve to `(group, element)` and join `extra_rules` as `_preserve_value`. Values are kept verbatim, top-level elements only.
- **Rationale**: the smallest surface that answers both deployments. DICOM PS3.15 Table E.1-1 expresses its Retain Patient Characteristics option the same way (`Patient's Sex` Z→K, `Patient's Age` X→K), so `["PatientSex", "PatientAge"]` reproduces it.
- **Alternative**: named presets for the DICOM options — rejected: every preset but "retain" needs scrubbing the library does not implement.
- **Caveat**: a retained tag nested inside a sequence the profile processes is still scrubbed. None of the tags named in the Goals occurs there.

### D31: Identity tags and private tags are reserved

- **Choice**: `PatientID`, `PatientName`, `StudyInstanceUID`, `SeriesInstanceUID`, `SOPInstanceUID`, `FrameOfReferenceUID` and every private tag (odd group) in the retain list raise `ValueError` naming the entry — at settings load and at `DicomAnonymizer` construction.
- **Rationale**: the six tags are the anonymized copy's identity. The anonymizer writes ID and name itself (`anonymizer.py:215-217`); hashed UIDs are what paths, viewers and cross-references address, and the on-disk file name is the SOP UID (`anonymization_service.py:492`). A retain rule silently wins over the setters because the extra rule is applied last (`simpledicomanonymizer.py:421-422`). A private tag, in turn, is gone before the profile pass (`anonymizer.py:223`), so a retain rule on one would silently do nothing.
- **Alternative**: let the pinned setters win and log a warning — rejected: a warning is no control for a setting that re-identifies patients.

### D32: Date replacement is a recursive post-pass on the library's sentinels

- **Choice**: after the profile pass, walk the dataset and every sequence item; `DA == "00010101"` becomes the configured date, `DT == "00010101010101.000000+0000"` becomes `<date>000000.000000+0000`. No-op when the setting is `None`.
- **Rationale**: extra rules reach top-level tags only (`simpledicomanonymizer.py:448`) while the sentinel also lands inside processed sequences (measured, Context table); patching `replace_element_date` is module-global. The sentinels are constants, so the match is exact.
- **Alternative**: a per-patient date shift (DICOM Modified Dates) — keeps age at study and study order, but needs the pre-walk originals and its own setting; a follow-up candidate, not part of this change.
- **Caveat**: one fixed date flattens longitudinal order, and a PACS that derives age from `PatientBirthDate` and `StudyDate` shows 0 years unless `PatientBirthDate` is retained. Times stay `000000.00`.

## Risks / Trade-offs

- [Risk] A retained descriptor carries technologist-typed PHI verbatim → Mitigation: the agent doc states that the retaining project owns auditing its cohort's values.
- [Risk] Changing the policy after studies exist does not re-anonymize them — the skip-guard still sees `study.anon_uid` → Mitigation: documented; a re-run needs the existing post-error or send-upgrade path.
- [Trade-off] Retention is verbatim and top-level only (D30) — accepted for the listed use.

## Migration Plan

- Default-off: deploying is inert. Rollback: unset both settings.
- Downstream enablement: `anon_retain_tags = ["PatientSex", "PatientAge", "PatientBirthDate"]`, optionally `anon_date_replacement = "20250101"`.

## Open Questions

None.
