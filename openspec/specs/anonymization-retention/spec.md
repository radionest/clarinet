# anonymization-retention Specification

## Purpose

The operator-configurable retention policy of the DICOM anonymizer: which
tags stay verbatim on the anonymized copy (`anon_retain_tags`, D30), which
tags may never be retained — the identity tags and private tags (D31) — and
what replaces the date sentinels (`anon_date_replacement`, D32). Both
settings are default-off: unset, the anonymized output is what it was before
the policy existed.

## Requirements

### Requirement: Retained tags are kept verbatim

`DicomAnonymizer` SHALL keep the value of every tag named by
`settings.anon_retain_tags` unchanged on the anonymized dataset. The rule SHALL
apply to top-level elements only, and SHALL be additive to the hardcoded
`SeriesDescription` preservation: the list can never switch that rule off.

#### Scenario: Listed tags survive anonymization

- **WHEN** `anon_retain_tags = ["PatientSex", "PatientAge", "PatientBirthDate",
  "StudyDescription"]` and the source carries `PatientSex = "F"`,
  `PatientAge = "060Y"`, `PatientBirthDate = "19650312"` and a study description
- **THEN** all four values are identical on the anonymized dataset
- **AND** unlisted PHI is still anonymized (`PatientID` replaced, `StudyDate`
  set to `00010101`)

#### Scenario: Retained tag absent in the source

- **WHEN** the source has no `PatientAge` and `PatientAge` is retained
- **THEN** the anonymized dataset has no `PatientAge`

#### Scenario: Empty list

- **WHEN** `anon_retain_tags` is empty (the default)
- **THEN** `PatientSex` is emptied, `PatientAge` removed and `PatientBirthDate`
  set to `00010101`, exactly as before this change

#### Scenario: SeriesDescription stays preserved

- **WHEN** `anon_retain_tags` names other tags and not `SeriesDescription`
- **THEN** `SeriesDescription` is still preserved

#### Scenario: Nested occurrence

- **WHEN** a retained tag occurs only inside a sequence the profile processes
  (for example `PerformedProcedureStepStartDate` in
  `ReferencedPerformedProcedureStepSequence`)
- **THEN** the profile's action for that sequence applies to it

### Requirement: Tag specs resolve or fail loudly

Each `anon_retain_tags` entry SHALL be a DICOM keyword (`PatientSex`) or a
`GGGG,EEEE` hexadecimal pair with case-insensitive digits. An entry that is
neither MUST fail settings load and MUST raise `ValueError` from the
`DicomAnonymizer` constructor, naming the entry.

#### Scenario: Keyword and hex pair

- **WHEN** the list is `["PatientSex", "0010,1010"]`
- **THEN** both entries resolve to `(0010,0040)` and `(0010,1010)`

#### Scenario: Unknown entry

- **WHEN** the list contains `"PatietSex"`
- **THEN** settings load fails with an error naming `anon_retain_tags` and the
  entry
- **AND** `DicomAnonymizer(..., retain_tags=["PatietSex"])` raises `ValueError`

### Requirement: Identity tags cannot be retained

`PatientID`, `PatientName`, `StudyInstanceUID`, `SeriesInstanceUID`,
`SOPInstanceUID` and `FrameOfReferenceUID` are reserved: the anonymizer
replaces them itself, so naming one in `anon_retain_tags` MUST be rejected at
settings load and MUST raise `ValueError` from the `DicomAnonymizer`
constructor.

#### Scenario: Reserved tag in the list

- **WHEN** the list contains `"PatientID"` or `"0008,0018"`
- **THEN** settings load fails with an error naming the entry
- **AND** the constructor raises `ValueError` for the same list

### Requirement: Private tags cannot be retained

`DicomAnonymizer` removes private tags before the profile pass, so a private
tag in `anon_retain_tags` could never take effect. Such an entry (odd group
number) MUST be rejected at settings load and MUST raise `ValueError` from the
`DicomAnonymizer` constructor, naming the entry.

#### Scenario: Private tag in the list

- **WHEN** the list contains `"0019,1001"`
- **THEN** settings load fails with an error naming the entry
- **AND** `DicomAnonymizer(..., retain_tags=["0019,1001"])` raises `ValueError`

### Requirement: Date sentinel replacement

When `settings.anon_date_replacement` is a `YYYYMMDD` date, `DicomAnonymizer`
SHALL, after the profile pass, replace every `DA` equal to `00010101` with that
date and every `DT` equal to `00010101010101.000000+0000` with
`<date>000000.000000+0000`, at every nesting depth of the surviving dataset.
When the setting is `None` (the default) the pass MUST NOT run. `TM` values
MUST NOT be modified. A value that is not a real `YYYYMMDD` calendar date MUST
fail settings load and MUST raise `ValueError` from the `DicomAnonymizer`
constructor.

#### Scenario: Default leaves sentinels

- **WHEN** `anon_date_replacement` is `None`
- **THEN** `StudyDate` is `00010101` and `AcquisitionDateTime` is
  `00010101010101.000000+0000`

#### Scenario: Top-level dates replaced

- **WHEN** `anon_date_replacement = "20250101"`
- **THEN** `StudyDate`, `SeriesDate` and `PatientBirthDate` are `20250101`
- **AND** `AcquisitionDateTime` is `20250101000000.000000+0000`
- **AND** `StudyTime` stays `000000.00`

#### Scenario: Sentinel inside a processed sequence

- **WHEN** `anon_date_replacement = "20250101"` and
  `ReferencedPerformedProcedureStepSequence[0].PerformedProcedureStepStartDate`
  was set to `00010101` by the profile
- **THEN** it reads `20250101`

#### Scenario: Retained date is not a sentinel

- **WHEN** `StudyDate` is retained and `anon_date_replacement = "20250101"`
- **THEN** `StudyDate` keeps its source value

#### Scenario: Invalid replacement date

- **WHEN** `anon_date_replacement` is `2025-01-01`, `20251301` or `202501`
- **THEN** settings load fails with an error naming `anon_date_replacement`
- **AND** `DicomAnonymizer(..., date_replacement="2025-01-01")` raises
  `ValueError`

### Requirement: The service passes the policy to the anonymizer

`AnonymizationService.anonymize_study` SHALL construct `DicomAnonymizer` with
`retain_tags=settings.anon_retain_tags` and
`date_replacement=settings.anon_date_replacement`. The skip-guard MUST remain
unchanged: a policy change applies to new runs only.

#### Scenario: Policy reaches the anonymized dataset

- **WHEN** a study is anonymized through `POST /api/dicom/studies/{uid}/anonymize`
  with `anon_retain_tags = ["PatientSex", "PatientBirthDate"]` and
  `anon_date_replacement = "20250101"`
- **THEN** the stored dataset keeps `PatientSex` and `PatientBirthDate`
- **AND** its `StudyDate` is `20250101`
