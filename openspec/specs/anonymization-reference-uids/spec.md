# anonymization-reference-uids Specification

## Purpose
TBD - created by archiving change fix-anon-nested-uids. Update Purpose after archive.
## Requirements
### Requirement: Nested U UIDs are remapped at every depth

`DicomAnonymizer` SHALL replace, at every nesting depth, every `UI` value whose
tag is in the anonymizer profile's `U` rule table and that sits inside a sequence
the profile pass does not process, with `generate_anon_uid(original)` applied
through `_replace_uid` (so `""` and `1.2.840.10008.*` pass through unchanged). A
remapped value SHALL equal the anonymized UID of the referenced entity when that
entity is anonymized with the same salt. A multi-valued `U` element SHALL keep
its value count and order, with each value remapped individually.

#### Scenario: Referenced series sequence

- **WHEN** the source carries `ReferencedSeriesSequence[0].SeriesInstanceUID` and
  nested `ReferencedInstanceSequence[i].ReferencedSOPInstanceUID` values
- **THEN** each nested value equals `generate_anon_uid` of its original
- **AND** no source UID string survives anywhere in that subtree

#### Scenario: Per-frame derivation chain

- **WHEN** `PerFrameFunctionalGroupsSequence[f]` carries
  `DerivationImageSequence[0].SourceImageSequence[0].ReferencedSOPInstanceUID`
  for two or more frames with distinct source UIDs
- **THEN** each frame's value equals `generate_anon_uid` of that frame's original
- **AND** a `ReferencedImageSequence` inside the same frame item is remapped the
  same way

#### Scenario: Dataset read from file

- **WHEN** the dataset is saved and read back with `dcmread` (its elements arrive
  as `RawDataElement`)
- **THEN** the nested unhandled UIDs are remapped exactly as for an in-memory
  dataset

#### Scenario: Library-handled sequence nested in an unhandled parent

- **WHEN** a sequence the profile handles at the top level (for example
  `ReferencedPerformedProcedureStepSequence`) occurs only inside a sequence the
  profile never processes (for example `ReferencedSeriesSequence`)
- **THEN** the `U` UIDs in that nested occurrence are remapped like any other
  nested occurrence
- **AND** a top-level occurrence of the same sequence is still hashed exactly once

#### Scenario: Multi-valued U UID inside an unhandled sequence

- **WHEN** `IrradiationEventUID` inside an unhandled sequence item carries three
  source values
- **THEN** anonymization raises no exception and the element keeps three values
  in order
- **AND** each value equals `generate_anon_uid` of its original

### Requirement: Retained X/Z/U* reference sequences keep valid items

Top-level `ReferencedImageSequence` and `SourceImageSequence` SHALL keep their
items, their structural class UIDs and their non-UID reference metadata (code
items, frame numbers), and the `U` UIDs they contain SHALL be remapped. A Type 1
`ReferencedSOPInstanceUID` MUST never be zero-length and an item MUST never be
left hollow.

#### Scenario: Top-level sequences kept with remapped UIDs

- **WHEN** the source carries top-level `ReferencedImageSequence` and
  `SourceImageSequence`, each with items holding `ReferencedSOPClassUID`,
  `ReferencedSOPInstanceUID`, a `PurposeOfReferenceCodeSequence` code item
  (`CodeValue`, `CodingSchemeDesignator`, `CodeMeaning`) and
  `ReferencedFrameNumber`
- **THEN** both sequences are present with the same item count as the source
- **AND** every `ReferencedSOPInstanceUID` equals `generate_anon_uid(original)` —
  never `""`, never `generate_anon_uid(generate_anon_uid(original))`
- **AND** class UIDs, code values and frame numbers are unchanged and non-empty

#### Scenario: Same mapping at top level and nested

- **WHEN** the same original UID appears in a top-level `ReferencedImageSequence`
  and inside a per-frame functional-group item
- **THEN** both occurrences map to the same `generate_anon_uid(original)`

### Requirement: No double remapping

A UID already remapped by the profile pass SHALL remain
`generate_anon_uid(original)`: the post-pass MUST NOT touch top-level `U` leaves
or `U` leaves inside sequences the library processes at the top level.

#### Scenario: Library-replaced sequence

- **WHEN** `ReferencedPerformedProcedureStepSequence[0]` carries a
  `ReferencedSOPInstanceUID` (the library's `replace` action recurses into it)
- **THEN** the value equals `generate_anon_uid(original)` and is not
  `generate_anon_uid(generate_anon_uid(original))`
- **AND** `ReferencedSOPClassUID` is unchanged

#### Scenario: Top-level identity UIDs

- **WHEN** `StudyInstanceUID`, `SeriesInstanceUID`, `SOPInstanceUID` and
  `FrameOfReferenceUID` are anonymized
- **THEN** each equals `generate_anon_uid(original)` and never a double hash
- **AND** `file_meta.MediaStorageSOPInstanceUID` equals the anonymized
  `SOPInstanceUID`

### Requirement: Structural UIDs and top-level-only retention

`UI` values that identify structure rather than instance — `1.2.840.10008.*` and
class UIDs on tags outside the `U` rule table — SHALL be preserved. `anon_retain_tags`
verbatim retention SHALL apply to top-level elements only: a retained top-level
sequence is not descended into, and retention never exempts a nested occurrence
inside a sequence the post-pass handles.

#### Scenario: Class UIDs preserved

- **WHEN** nested items carry `ReferencedSOPClassUID` values, including a
  synthetic non-`1.2.840.10008.*` class UID, and the dataset carries `SOPClassUID`
- **THEN** all class UID values are unchanged
- **AND** a nested `U` leaf whose value is `""` stays `""` and a nested
  `FrameOfReferenceUID` of `1.2.840.10008.1.4.1.1` stays unchanged

#### Scenario: Retained top-level sequence kept verbatim

- **WHEN** `anon_retain_tags = ["ReferencedSeriesSequence"]` and the source
  carries a top-level `ReferencedSeriesSequence`
- **THEN** that subtree is kept verbatim (D30 as it stands)
- **AND** the same `SeriesInstanceUID` value inside an unrelated, non-retained
  unhandled sequence is remapped to `generate_anon_uid(value)`
- **AND** a `ReferencedSeriesSequence` nested inside that unrelated sequence is
  remapped the same way — retention exempts the top-level element only
- **AND** the same holds for a retained top-level `ReferencedImageSequence`: it is
  kept verbatim although the profile now keeps it too, while its nested namesake
  inside a functional-group item is remapped

#### Scenario: Retained top-level leaf does not exempt a nested occurrence

- **WHEN** `anon_retain_tags = ["InstanceCreatorUID"]` and `InstanceCreatorUID`
  occurs both at the top level and inside an unhandled sequence item
- **THEN** the top-level value is kept verbatim
- **AND** the nested occurrence is remapped to `generate_anon_uid(original)`

### Requirement: The post-pass writes only U UIDs

The post-pass itself SHALL delete no element and SHALL write only remapped `UI`
values: private tags (including inside sequences) stay removed, sequences the
profile deletes stay absent, and every non-`UI` leaf inside a handled sequence
keeps its exact value. Nested `DA`/`DT`/`TM` values are out of scope for this
capability (#735 stays open).

#### Scenario: Profile-deleted sequences absent

- **WHEN** the source carries `OriginalAttributesSequence`,
  `OtherPatientIDsSequence` and `ModifiedAttributesSequence`, each with inner
  UIDs
- **THEN** all three are absent at the root after anonymization

#### Scenario: Non-UID leaves untouched

- **WHEN** an unhandled sequence item carries a US leaf, an LO leaf
  (`CodeMeaning`) and a DS leaf
- **THEN** all three keep their exact values — the post-pass writes no sentinel,
  zero or empty value into them

#### Scenario: Deterministic random tree

- **WHEN** a pseudo-randomly generated dataset (fixed seed, stdlib only) builds
  ten to thirty sequence-item nodes of the handled sequence types with tracked
  `U` leaves and structural `1.2.840.10008.*` UIDs, is anonymized, and every
  tracked leaf is compared against its expected hash
- **THEN** no tracked source instance UID survives anywhere outside a deleted
  root `X` sequence
- **AND** every surviving planted `U` leaf equals
  `generate_anon_uid(tracked_original)` (no `H(H(orig))` anywhere)
- **AND** equal original UIDs map to equal outputs across the whole tree, and
  structural UIDs are unchanged

