## Why

The anonymizer's leak is the mirror image of its blanking, and both live in the same
gap between the library's rule tables and the dataset tree. `simpledicomanonymizer`
applies its rules top-level only, so a sequence in none of its rule tables is never
visited: the source `SeriesInstanceUID` and `ReferencedSOPInstanceUID` survive
verbatim inside `ReferencedSeriesSequence → ReferencedInstanceSequence` and inside
the per-frame `PerFrameFunctionalGroupsSequence → DerivationImageSequence →
SourceImageSequence`, linking anonymized SEG / Enhanced multi-frame objects back to
the raw PACS instances they were derived from (#631). The two sequences the profile
does name with `X/Z/U*` — top-level `ReferencedImageSequence` and
`SourceImageSequence` — get the opposite treatment: their items are emptied leaf by
leaf, so Type 1 `ReferencedSOPInstanceUID` / `ReferencedSOPClassUID` and
`CodeMeaning` become `""` — hollow items that violate the IOD and break reference
consistency. Both were reproduced on a probe dataset today (design.md, Context).
The default modality filter does not exclude SEG or Enhanced MR/CT, so the leaks
ship to the destination PACS.

## What Changes

**Nested UIDs in unhandled sequences**
- From: after the profile pass (`clarinet/services/dicom/anonymizer.py:283-287`),
  every sequence the library has no rule for keeps its source `UI` values at every
  nesting depth.
- To: one recursive post-pass after the library call remaps every `U`-rule-table UID
  leaf at any depth via `generate_anon_uid`, so a nested reference equals the
  anonymized UID of the referenced object (same salt → same mapping).

**Retained `X/Z/U*` reference sequences**
- From: top-level `ReferencedImageSequence` / `SourceImageSequence` items are
  blanked — `ReferencedSOPInstanceUID == ""`, `CodeMeaning == ""`.
- To: those two sequences are neutralized to `keep` through the library's public
  `base_rules_gen` hook; their items survive and the same post-pass remaps the `U`
  UIDs they contain.

**Dependency floor**
- `pyproject.toml`: `dicom-anonymizer>=1.0.0` → `>=2.1.0` — `base_rules_gen` exists
  only from 1.0.13, and 2.1.0 is the version `uv.lock` already pins.

Out of scope (stays open / unchanged): nested `DA`/`DT`/`TM` values the profile
never reaches (#735); `PatientIdentityRemoved` / `DeidentificationMethod*` /
`LongitudinalTemporalInformationModified` markers; rejecting UID / SQ entries in
`anon_retain_tags` (#737 — a retained top-level sequence is still kept verbatim,
D30 as it stands); non-`U` instance UIDs such as `SOPInstanceUIDOfConcatenationSource`
(0020,0242); SR `ContentSequence` handling (library-owned); the `initialize_actions`
rule version (stays 2023).

## Capabilities

### New Capabilities

- `anonymization-reference-uids`: reference UID integrity of the anonymized dataset
  — which `UI` values inside sequences are remapped, which reference sequences are
  kept with valid items, and what is guaranteed never to leak or double-hash.

### Modified Capabilities

None — `anonymization-retention` is untouched: verbatim top-level retention and the
reserved-tag rejection (#737) stay as they are.

## Impact

- Backend: `clarinet/services/dicom/anonymizer.py` (`U` / `X/Z/U*` key sets built in
  `__init__`, the `base_rules_gen` argument on the library call, one recursive
  post-pass before the date pass).
- Dependency: `pyproject.toml` (`dicom-anonymizer>=2.1.0`), `uv.lock` (locked at
  2.1.0).
- Tests: `tests/test_anonymizer.py` — three new classes after `TestDateReplacement`
  (66 passing tests at the base, 90 after this change; every remap assertion is
  an exact `generate_anon_uid` equality).
- Docs: `clarinet/services/dicom/CLAUDE.md`,
  `clarinet/docs/agent/claude/anonymization.md`,
  `examples/project_template/.claude/rules/anonymization.md` (its template twin),
  `docs/kb/files-and-anonymization.md` (`→ D38` pointer), `docs/kb/log.md`,
  `CHANGELOG.md`.
- No DB migration, no HTTP schema change, no change to the skip-guard: deploying
  does not re-anonymize studies already marked done; already-exported leaked series
  need a destination-PACS purge plus a forced re-run (design.md, Migration Plan).
