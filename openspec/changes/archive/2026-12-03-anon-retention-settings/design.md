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

→ `openspec/decisions.md` register (D30–D32).

## Risks / Trade-offs

- [Risk] A retained descriptor carries technologist-typed PHI verbatim → Mitigation: the agent doc states that the retaining project owns auditing its cohort's values.
- [Risk] Changing the policy after studies exist does not re-anonymize them — the skip-guard still sees `study.anon_uid` → Mitigation: documented; a re-run needs the existing post-error or send-upgrade path.
- [Trade-off] Retention is verbatim and top-level only (D30) — accepted for the listed use.

## Migration Plan

- Default-off: deploying is inert. Rollback: unset both settings.
- Downstream enablement: `anon_retain_tags = ["PatientSex", "PatientAge", "PatientBirthDate"]`, optionally `anon_date_replacement = "20250101"`.

## Open Questions

None.
