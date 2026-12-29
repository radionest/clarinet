## Why

`GET /records/{id}/viewers` and `GET /records/{id}/viewers/{name}` build their Weasis, template and OHIF launch URIs from the raw `Record`. The real `patient_id` goes into Weasis `patientID=` and the template `{patient_id}`, and the real SeriesInstanceUID into Weasis `seriesUID=`, the template `{series_uid}` and OHIF `SeriesInstanceUIDs=`. A non-superuser who holds the record type's role can therefore read an anonymized patient's real PatientID and SeriesInstanceUID straight from the URI — the one record sub-resource that bypasses `mask_record_patient_data`. The OHIF URI also pairs the anonymized StudyInstanceUID with the original SeriesInstanceUID, the mismatch `masking.py` guards against and the DICOMweb cache rejects, so that link cannot be opened for an anonymized record (#644).

## What Changes

- Both endpoints take their three identifiers from the caller's masked `RecordRead` — `mask_record_patient_data(RecordRead.model_validate(record), user)` — instead of the raw `Record`. A URI carries exactly the identifiers `GET /records/{id}` returns to the same client.
- Callers who already see real identifiers (superusers, record types with `mask_patient_data=False`) get a consistent real study/series pair; before, they got the anonymized StudyInstanceUID next to the original SeriesInstanceUID.
- The adapter contract and the registry are unchanged.

## Capabilities

### New Capabilities

- `viewer-launch-uris`: viewer launch URIs for a record follow the caller's record masking.

### Modified Capabilities

None — `openspec/specs/` has no viewer capability today.

## Impact

- Backend: `clarinet/api/routers/viewer.py` only. `clarinet/api/masking.py`, the adapters (`clarinet/services/viewer/`) and `/dicom-web` are untouched.
- Tests: `tests/test_viewer_plugins.py`.
- Docs: `CHANGELOG.md`, `docs/kb/domain-model.md` and this OpenSpec change.
- No DB migration, dependency, endpoint-shape or RBAC change.
