## Why

The anonymized copy is unusable where it has to be read by people and models: every date becomes `00010101`, `StudyDescription` is deleted, `PatientSex` is emptied and `PatientAge` removed, and a downstream project has no knob to change any of it — `DicomAnonymizer` is built inline in `AnonymizationService.anonymize_study` (`clarinet/services/anonymization_service.py:208-212`) and the only downstream seam (wrapping `store_instances_batch`) races the disk writer over the same `datasets` list (`anonymization_service.py:391`). Two deployments already need it: a clinical trial whose operators cannot find the studies they pushed to a PACS (#506), and a research project whose models need sex and age kept.

## What Changes

**Retention list — `anon_retain_tags: list[str]` (default `[]`)**
- From: the profile's action is final for every tag except `SeriesDescription`, which clarinet pins with `_preserve_value` (`clarinet/services/dicom/anonymizer.py:212-219`).
- To: each listed tag — a DICOM keyword (`PatientSex`) or a `GGGG,EEEE` pair — is kept verbatim on the anonymized dataset, on top of the hardcoded `SeriesDescription` rule.
- Impact: additive, default-off. Non-breaking: with an empty list the output is byte-for-byte what it is today.

**Reserved and private tags**
- A retain list naming `PatientID`, `PatientName`, `StudyInstanceUID`, `SeriesInstanceUID`, `SOPInstanceUID` or `FrameOfReferenceUID` is rejected at settings load and at `DicomAnonymizer` construction. Those are the tags whose anonymization clarinet itself writes; a retain rule on them would carry the source identity through a "successful" run. A private tag (odd group) is rejected the same way: private tags are removed before the profile pass, so retaining one could never take effect.

**Date sentinel replacement — `anon_date_replacement: str | None` (default `None`)**
- From: every `DA` the profile touches reads `00010101`, every `DT` `00010101010101.000000+0000`, including inside sequences the profile processes (`ReferencedPerformedProcedureStepSequence`).
- To: when set to a `YYYYMMDD` date, a recursive pass after the profile replaces both sentinels with that date (DT at midnight). `None` keeps today's behaviour. Times (`000000.00`) are not touched.
- Impact: additive, default-off.

**Validation at load**
- `anon_date_replacement` must be a real `YYYYMMDD` calendar date; `anon_retain_tags` entries must resolve. A typo fails the process at settings load instead of a failed Record per run.

## Capabilities

### New Capabilities

- `anonymization-retention`: the operator-configurable retention policy of the DICOM anonymizer — which tags stay verbatim, which tags may never be retained, and what replaces the date sentinels.

### Modified Capabilities

None — `openspec/specs/` holds no capability covering the anonymizer today.

## Impact

- Backend: `clarinet/utils/validators.py` (tag-spec resolver + reserved set; it is the one leaf module both `settings.py` and the anonymizer can import), `clarinet/settings.py` (two settings + validators), `clarinet/services/dicom/anonymizer.py` (`retain_tags` / `date_replacement` constructor params, the recursive date pass), `clarinet/services/anonymization_service.py:208-212` (pass both settings through).
- Tests: `tests/test_anonymizer.py`, `tests/test_settings.py`, `tests/integration/test_anonymization.py` (fixture defaults + one wiring test).
- Docs: `clarinet/docs/agent/claude/anonymization.md` (settings table, retention policy), `clarinet/services/dicom/CLAUDE.md` (settings table), `clarinet/cli/main.py` (config template comments), `docs/kb/files-and-anonymization.md`, `CHANGELOG.md`.
- No DB migration, no new dependency, no API change, no change to the skip-guard: a policy change applies to new runs only.

Out of scope: dates the profile never reaches — `FrameAcquisitionDateTime` inside functional groups keeps its source value today (sibling of #631, which covers nested UIDs); a per-patient date shift (DICOM Modified Dates) as an alternative to a fixed date; "clean" semantics — the library's `clean()` raises `NotImplementedError` (`dicomanonymizer/simpledicomanonymizer.py:217-223`), so retention is verbatim.
