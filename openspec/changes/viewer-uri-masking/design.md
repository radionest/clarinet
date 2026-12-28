## Context

`clarinet/api/routers/viewer.py` resolves the record through `AuthorizedRecordDep` and hands the adapters `patient_id=record.patient_id`, `study_uid=record.study.anon_uid or record.study.study_uid` and `series_uid=_resolve_series_uid(record)`. Two of the three identifiers come from the raw ORM `Record`, so everything `GET /records/{id}` masks out for a non-superuser — the real PatientID and the real SeriesInstanceUID — is written into the launch URI. The study UID alone is swapped to `anon_uid`, which yields the (anonymized study, original series) pair that `mask_record_patient_data` deliberately never returns and that `DicomWebCache._validate_series_in_study` (`clarinet/services/dicomweb/cache.py:101-129`) rejects.

`GET /records/{id}/events` and `/runs` (`clarinet/api/routers/record.py:1163-1165`, `:1203-1205`) already solve the same problem for a record sub-resource: they mask one `RecordRead` in the router with the synchronous `mask_record_patient_data` and read the identifiers off the result. That call issues no query; `mask_record` / `mask_records` exist only to resolve the anon UIDs of the viewer lists, which these endpoints do not return.

The SPA never calls these endpoints — `clarinet/frontend/src/utils/viewer.gleam` builds its URLs from the masked `RecordRead` — so they are an external-API surface.

## Goals / Non-Goals

**Goals:**

- A launch URI carries no identifier that `GET /records/{id}` withholds from the same caller.
- The study/series pair in a URI is always the pair the caller's record response shows.
- The adapter contract, the registry and both endpoint shapes stay as they are.

**Non-Goals:**

- Changes to `clarinet/api/masking.py`, to the adapters (`clarinet/services/viewer/`) or to the registry.
- The frontend URL builder.
- The `/dicom-web` proxy.
- A generic "raw identifiers never appear in a record sub-resource" oracle, and an opaque launch ticket.

## Decisions

The operator approved D1–D6 when commissioning this change; they are recorded here as decided, not as open gates. No global `D<n>` is coined in `openspec/decisions.md`.

### D1: Identifiers come from the masked `RecordRead`, built in the router

**Choice.** Each endpoint calls `mask_record_patient_data(RecordRead.model_validate(record), user)` and reads the identifiers off the result, exactly as `GET /records/{id}/events` and `/runs` do. The call is synchronous and issues no query. `mask_record` / `mask_records` are not used.

**Rationale.** It is the established sub-resource pattern, and the only dependency it adds is `CurrentUserDep`, which `authorize_record_access` already resolves for the same request.

**Alternatives.** `mask_record(record, user, repo)` — one async viewer-list UID lookup per request for data these endpoints never return. Masking inside the adapters or the registry — they do not know the caller, and the frontend builds its URLs without them.

### D2: All three identifiers come from the masked record

**Choice.** `patient_id = masked.patient_id`, `study_uid = masked.study.study_uid`, `series_uid = _resolve_series_uid(masked)`. Invariant: the URI carries exactly the identifiers `GET /api/records/{id}` returns to the same client.

**Rationale.** Reading some identifiers from the masked record and others from the raw one is what produced both the leak and the inconsistent pair. One source leaves no such combination.

**Consequence — a deliberate behaviour change.** Callers who already see real identifiers (superusers, record types with `mask_patient_data=False`) used to receive the anonymized StudyInstanceUID next to the real SeriesInstanceUID — a pair `DicomWebCache._validate_series_in_study` rejects, so the link could not be opened for an anonymized record. They now receive the consistent real pair, the one the SPA already opens for them. Noted in `CHANGELOG.md`.

**Alternatives.** Keep `study.anon_uid or study.study_uid` and mask only patient and series — keeps the broken pair and breaks the invariant for exactly the callers who see real data.

### D3: No series means a study-level URI

**Choice.** The URI carries a series only when the record the caller sees does. `viewer_mode == "all_series"` drops the series for every caller; a series filtered out by anonymization (`series.anon_uid is None` under an anonymized study) is dropped for a caller who sees masked identifiers. A caller who sees real identifiers — a superuser, or a record type with `mask_patient_data=False` — keeps the real series UID of such a record, exactly as `GET /records/{id}` shows it. Whenever the series is dropped, `series_uid` is `None` and the adapters omit the series parameter.

**Rationale.** `_resolve_series_uid` and `mask_record_patient_data` already decide whether the record the caller sees carries a series, and the SPA behaves the same way. For a masked caller the alternative — the original SeriesInstanceUID under an anonymized StudyInstanceUID — is the mismatch the DICOMweb cache guard exists for.

### D4: The adapter contract and the registry do not change

**Choice.** `ViewerAdapter.build_uri(patient_id=, study_uid=, series_uid=)` and `ViewerRegistry.build_all_uris` keep their signatures; only the values a router passes change.

**Rationale.** The adapters never decided what a caller may see; that belongs to the caller-facing layer. Keeping the contract leaves `clarinet/frontend/src/utils/viewer.gleam` and every project-defined template untouched.

### D5: Tests live in `tests/test_viewer_plugins.py` and register all four adapters

**Choice.** The registry fixture registers Radiant, Weasis, OHIF and a Template adapter whose template uses `{patient_id}` / `{study_uid}` / `{series_uid}`. Weasis and OHIF URIs are parsed with `urllib.parse`; the template URI is compared as a whole string. Tests run in the default per-patient mode, where an anonymized patient with `auto_id=42` is shown as `CLARINET_42`.

**Rationale.** Only Radiant is registered today, and its URI carries a single study UID, so the current tests cannot observe the leak.

### D6: Known remainder — a study that is not anonymized yet

**Choice.** Recorded, not fixed. Until the study is anonymized, `mask_record_patient_data` leaves the real study and series UIDs in place, so the viewer endpoints are exactly as open as `GET /records/{id}` for that record.

**Rationale.** Both surfaces return the same identifiers, which is the invariant this change promises. Withholding them is a masking-policy change (`clarinet/api/masking.py`), outside this change.

## Risks / Trade-offs

- **Behaviour change (D2).** On an anonymized record, a superuser's or an opted-out role's URI switches from the anonymized StudyInstanceUID to the real one. A consumer that relied on the old mixed pair had a link the DICOMweb cache already refused.
- **Audit trail.** An opted-out caller's viewer request now passes through `mask_record_patient_data`, so it writes one `deanon_access` line per request, as `/events` and `/runs` already do.
- **Remainder (D6).** A non-superuser on a not-yet-anonymized study still receives real UIDs in the URI — identical to `GET /records/{id}`.

## Open Questions

None.
