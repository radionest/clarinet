## ADDED Requirements

### Requirement: Viewer launch URIs follow the caller's record masking

`GET /records/{id}/viewers` and `GET /records/{id}/viewers/{name}` SHALL build every viewer URI from the patient id, study UID and series UID that `GET /records/{id}` returns to the calling user — the record as masked by `mask_record_patient_data`. The endpoints MUST NOT read an identifier from the unmasked record.

#### Scenario: Anonymized patient, masked caller

- **WHEN** a non-superuser who holds the record type's role requests either endpoint for a record of an anonymized patient whose study and series both carry an anonymized UID
- **THEN** every URI carries the masked patient id, the anonymized study UID and the anonymized series UID
- **AND** the response body contains neither the real patient id nor the real study or series UID

#### Scenario: Superuser

- **WHEN** a superuser requests either endpoint for the same record
- **THEN** every URI carries the real patient id, the real study UID and the real series UID

#### Scenario: Record type opted out of masking

- **WHEN** a non-superuser with the type's role requests either endpoint for a record whose record type sets `mask_patient_data=False`
- **THEN** every URI carries the real patient id, the real study UID and the real series UID
- **AND** exactly one `deanon_access` audit line is logged per request

#### Scenario: Series removed by anonymization

- **WHEN** a caller who sees masked identifiers requests either endpoint for a record whose study is anonymized but whose series has no anonymized UID
- **THEN** every URI carries the masked patient id and the anonymized study UID
- **AND** no URI carries a series identifier

#### Scenario: All-series viewer mode

- **WHEN** any caller requests either endpoint for a record whose type has `viewer_mode="all_series"`
- **THEN** no URI carries a series identifier

#### Scenario: Patient not anonymized

- **WHEN** a non-superuser with the type's role requests either endpoint for a record whose patient has no `anon_name`
- **THEN** every URI carries the real patient id, the real study UID and the real series UID

### Requirement: Study-less records and unknown viewers keep their responses

`GET /records/{id}/viewers` and `GET /records/{id}/viewers/{name}` SHALL keep their response shapes for a record without a study and for an unknown viewer name, and SHALL resolve the viewer name before the record's study.

#### Scenario: Record without a study

- **WHEN** any caller requests either endpoint for a record without a study
- **THEN** `GET /records/{id}/viewers` returns an empty object
- **AND** `GET /records/{id}/viewers/{name}` returns the viewer name with an empty URI

#### Scenario: Unknown viewer

- **WHEN** any caller requests `GET /records/{id}/viewers/{name}` with a name the registry does not hold
- **THEN** the response is 404
- **AND** it is 404 for a record without a study as well, before the empty-URI response is reached
