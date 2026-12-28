## 0. Dependency floor (non-TDD setup)

- [x] 0.1 `pyproject.toml`: `dicom-anonymizer>=1.0.0` → `>=2.1.0` —
  `base_rules_gen` exists only from 1.0.13 and 2.1.0 is the version `uv.lock`
  already pins. Re-lock (`uv lock`), check that `uv.lock` changes only the
  `requires-dist` specifier line (no `revision` change, no other package moved),
  re-sync the environment. Commit
  `chore(deps): floor dicom-anonymizer at 2.1.0 for base_rules_gen`

## 1. Nested U UIDs inside unhandled sequences are remapped (#631 core)

All new tests live in `tests/test_anonymizer.py` (66 passing tests at the base),
class `TestNestedReferenceUids`, appended after `TestDateReplacement` and before
`TestFindInvalidVrValues`. Reuse the module's `anonymizer` fixture; add small
module-level dataset helpers next to `_patient_dataset` (a SEG-like builder with
`ReferencedSeriesSequence` / `ReferencedInstanceSequence`, a per-frame builder
with `PerFrameFunctionalGroupsSequence` → `DerivationImageSequence` →
`SourceImageSequence` chains). Every helper dataset MUST set `PatientID` and
`PatientName`, otherwise Clarinet's setters raise `KeyError` and mask the real
failure. Every UID assertion is exact equality with
`anonymizer.generate_anon_uid(orig)` — never merely `!= orig`.

- [x] 1.1 Write the failing tests: `test_referenced_series_sequence_uids_remapped`
  (`ReferencedSeriesSequence[0].SeriesInstanceUID == H(src_series_uid)`, each
  `ReferencedInstanceSequence[i].ReferencedSOPInstanceUID == H(src_sop_i)`,
  `ReferencedSOPClassUID` unchanged, and no source UID string survives anywhere in
  that subtree); `test_per_frame_source_image_uids_remapped_at_depth`
  (`PerFrameFunctionalGroupsSequence[f].DerivationImageSequence[0].
  SourceImageSequence[0].ReferencedSOPInstanceUID == H(orig_f)` for 2+ frames with
  distinct UIDs, a `ReferencedImageSequence[0]` inside the same frame item remapped
  too, `ReferencedSOPClassUID`s unchanged); `test_source_instance_sequence_uid_remapped`
  (`SourceInstanceSequence` (0042,0013) `ReferencedSOPInstanceUID == H(orig)`);
  `test_nested_reference_matches_anonymized_target` (a separate CT dataset with
  `SeriesInstanceUID = src_series_uid`, `SOPInstanceUID = src_sop` anonymized by the
  same anonymizer gets exactly the UIDs the nested references point to; a second
  `DicomAnonymizer` with the same salt agrees; a different salt maps the reference
  elsewhere); `test_nested_frame_of_reference_matches_top_level` (`FrameOfReferenceUID`
  planted inside an unhandled functional-group item remaps to `H(orig_for)`, equal
  to the top-level `FrameOfReferenceUID` of the same dataset and across two slices);
  `test_multivalue_uid_inside_unhandled_sequence_remapped` (`IrradiationEventUID =
  ["1.2.3.300.1", "1.2.3.300.2", "1.2.3.300.3"]` inside an unhandled SQ item → no
  exception, length and order preserved, each item `== H(orig_i)`);
  `test_non_u_tag_class_uids_preserved` (`ReferencedSOPClassUID` values unchanged,
  including a synthetic non-`1.2.840.10008.*` class UID `"9.9.9.9.9"` set on that
  tag — it is not a `U` tag, proving the walker keys on `u_tag_keys`, not on VR;
  `SOPClassUID` unchanged); `test_nested_uids_read_from_file_remapped` (the dataset
  is saved and read back with `dcmread`, elements arrive as `RawDataElement`, and
  the nested unhandled UIDs are remapped the same way). Verify RED:
  `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-t1-red.txt 2>&1`
  — 74 collected; 7 of the new tests FAIL with assertion errors showing the SOURCE
  UIDs still present (`assert '1.2.3.4.5.7' == '2.25.…'` style), the 66 existing
  pass; `test_non_u_tag_class_uids_preserved` is a guard that already holds at the
  base and passes there; no collection errors and no `KeyError` on
  `PatientID`/`PatientName`
- [x] 1.2 Implement in `clarinet/services/dicom/anonymizer.py` — steps 1 and 3 of
  the design algorithm only: in `__init__` compute `base = sda.initialize_actions()`
  (NO version argument), `self._u_tag_keys` (two-tuples mapping to
  `sda.replace_UID`), `self._xzu_sq_keys` (two-tuples mapping to
  `sda.delete_or_empty_or_replace_UID`) and `self._library_root_sq_keys`
  (two-tuples of `base` minus `self._xzu_sq_keys` — the same key set the closure's
  output yields), all `frozenset`; add the
  module-level function `_remap_unhandled_uids(ds, anonymizer, *, is_root, library_root_sq_keys,
  u_tag_keys)` exactly as in design.md (retain_tags skip for top-level SQs only,
  `isinstance(elem.value, DicomSequence)` descent guard, `library_root_sq_keys`
  skip at the root only, `elif not is_root and key in u_tag_keys` remap through
  `anonymizer._replace_uid` with `MultiValue`/`list` handled element-wise and
  written through `ds[elem.tag].value = ...` — pydicom 3 refuses a plain
  `ds[tag] = <value>`); call it from `anonymize_dataset` right
  after the `try/finally` that restores `sda.get_UID` and BEFORE the
  `date_replacement` pass. Deliberately do NOT pass `base_rules_gen` to the
  library yet — that is task 2
- [x] 1.3 Verify GREEN: `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-t1-green.txt 2>&1`
  — 74 passed (66 + 8); `test_standard_uids_in_replaced_sequence_kept` stays green
- [x] 1.4 Commit `fix(anon): remap UIDs inside unhandled nested sequences`

## 2. Retained X/Z/U* reference sequences keep valid non-empty UIDs and intact codes

Class `TestRetainedReferenceSequences`, appended after `TestNestedReferenceUids`.
Fixture items carry `ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"`,
`ReferencedSOPInstanceUID = <source>`, a `PurposeOfReferenceCodeSequence[0]`
(`CodeValue="12145"`, `CodingSchemeDesignator="DCM"`, `CodeMeaning="Image"`) and
`ReferencedFrameNumber = 1`; helpers set `PatientID` and `PatientName`.

- [x] 2.1 Write the failing tests: `test_referenced_image_sequence_kept_with_remapped_uids`
  and `test_source_image_sequence_kept_with_remapped_uids` (top-level SQ with 2
  items each → SQ present with the same item count; each `ReferencedSOPInstanceUID
  == H(orig)`, never `""`, never `H(H(orig))`; class UID, code values and frame
  number unchanged and non-empty); `test_top_level_reference_matches_nested_mapping`
  (the same original in a top-level `ReferencedImageSequence` and inside a per-frame
  functional-group item maps to the same `H(orig)` — consistency across depths, no
  double hash); `test_retained_reference_sequence_read_from_file` (the `dcmread`
  variant of the first test); `test_profile_deleted_sequences_still_absent`
  (`OriginalAttributesSequence` (0400,0561), `OtherPatientIDsSequence` (0010,1002)
  and `ModifiedAttributesSequence` (0400,0550), each with inner UIDs, still absent
  at the root after anonymization — non-regression). Verify RED at the T1 state:
  `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-t2-red.txt 2>&1`
  — the 4 kept-sequence tests FAIL because `ReferencedSOPInstanceUID` reads `""`
  (blanked item) instead of `H(orig)`; `test_profile_deleted_sequences_still_absent`
  passes (79 collected, 75 pass)
- [x] 2.2 Implement: pass `base_rules_gen` to the library call in
  `anonymize_dataset` — the closure mapping every key in `self._xzu_sq_keys` to
  `sda.keep` over a fresh `sda.initialize_actions()` (design.md algorithm step 2),
  so the `X/Z/U*` sequences are no longer blanked and the T1 walker remaps their
  contained `U` UIDs; `extra_rules` still win because the library updates the base
  output with them. The floor bump that makes the argument available landed as
  task 0.1
- [x] 2.3 Verify GREEN: `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-t2-green.txt 2>&1`
  — 79 passed (74 + 5); `timeout 120 uv run pytest tests/test_anonymization_task.py -q > /tmp/test-anon-nested-uids-t2-task.txt 2>&1`
  — all pass (the library call signature changed)
- [x] 2.4 Commit `fix(anon): remap X/Z/U* reference sequences instead of blanking items`

## 3. Boundaries, anti-double-hash, retention and non-goal guards

Class `TestNestedUidBoundaries`, appended after `TestRetainedReferenceSequences`.
Pin-only: no new behaviour is expected, so every test passes once written — a
failure here means the T1/T2 implementation deviates from a design invariant
(name the invariant in the follow-up, do not adjust the test to the code). Helpers
set `PatientID` and `PatientName`.

- [x] 3.1 Write the pinning tests: `test_library_replaced_sequence_not_double_hashed`
  (`ReferencedPerformedProcedureStepSequence[0].ReferencedSOPInstanceUID == H(orig)`
  and `!= H(H(orig))`; `ReferencedSOPClassUID` unchanged — existing
  `test_standard_uids_in_replaced_sequence_kept` stays green);
  `test_library_handled_sequence_nested_in_unhandled_parent_is_remapped`
  (`ReferencedSeriesSequence[0].ReferencedPerformedProcedureStepSequence[0].ReferencedSOPInstanceUID == H(orig)`
  — the library applies its rules top-level only, so the post-pass must still
  descend into a library-handled sequence nested in an unhandled parent);
  `test_top_level_uids_hashed_once` parametrized over `StudyInstanceUID`,
  `SeriesInstanceUID`, `SOPInstanceUID`, `FrameOfReferenceUID` → each `== H(orig)`
  and `!= H(H(orig))`; `file_meta.MediaStorageSOPInstanceUID == ds.SOPInstanceUID`;
  `test_retained_top_level_sequence_kept_verbatim` (`retain_tags=
  ["ReferencedSeriesSequence"]` keeps that top-level SQ subtree verbatim — pre-#737
  D30 contract — while the same `SeriesInstanceUID` value inside an unrelated,
  non-retained unhandled SQ is remapped to `H(value)`, and so is a nested
  `ReferencedSeriesSequence` inside that unhandled SQ: retention exempts the
  top-level sequence only);
  `test_retained_top_level_leaf_does_not_exempt_nested_occurrence`
  (`retain_tags=["InstanceCreatorUID"]` keeps the top-level `InstanceCreatorUID`
  verbatim, while an `InstanceCreatorUID` nested inside an unhandled SQ item is
  remapped to `H(orig)`); `test_retained_reference_sequence_kept_verbatim`
  (`retain_tags=["ReferencedImageSequence"]`: the retain rule wins over the
  neutralized `keep`, so the top-level sequence stays verbatim — D30 as it stands —
  while a nested `ReferencedImageSequence` inside a functional-group item is
  remapped to `H(orig)`; added after the final code review);
  `test_nested_empty_and_standard_uids_unchanged` (a nested
  `U` leaf that is `""` stays `""`; a nested `FrameOfReferenceUID =
  "1.2.840.10008.1.4.1.1"` stays unchanged); `test_non_uid_leaves_inside_unhandled_sequence_untouched`
  (a US leaf `SegmentNumber`, an LO leaf `CodeMeaning` and a DS leaf planted inside
  an unhandled SQ item keep their exact values — verify the DS keyword's VR with
  `pydicom.datadict.dictionary_VR` and assert the walker writes no `"ANONYMIZED"`
  / `0` / `""` into any of them); `test_random_tree_no_leak_and_consistent_mapping`
  (deterministic property-style test with `random.Random(631)`, stdlib only, no
  Hypothesis: build 10–30 nested SQ nodes mixing `ReferencedSeriesSequence`,
  `PerFrameFunctionalGroupsSequence`, `DerivationImageSequence`,
  `SourceImageSequence`, `ReferencedImageSequence`,
  `ReferencedPerformedProcedureStepSequence` and an `X` sequence
  (`OtherPatientIDsSequence`); plant tracked `U` leaves (`ReferencedSOPInstanceUID`,
  `SeriesInstanceUID`, `SOPInstanceUID`, `FrameOfReferenceUID`,
  `InstanceCreatorUID`) plus structural `1.2.840.10008.*` UIDs; after
  `anonymize_dataset` assert (a) no tracked source instance UID string survives
  anywhere outside a deleted root `X` sequence, (b) every surviving planted `U`
  leaf equals `H(tracked_original)` — double hashing would yield `H(H(orig))`,
  which is not in the expected set, (c) equal original UIDs map to equal output
  UIDs across the whole output tree, (d) structural UIDs unchanged; the test also
  asserts its own non-vacuity for the seed — at least 10 surviving planted `U`
  leaves, one under a root `ReferencedPerformedProcedureStepSequence`, one with
  that sequence and one with `SourceImageSequence` / `ReferencedImageSequence` at
  a non-root position of its path, and a repeated original). Verify:
  `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-t3.txt 2>&1`
  — all 9 new test functions pass immediately (12 collected items —
  `test_top_level_uids_hashed_once` contributes 4), 91 passed total (79 + 12).
  Evidence that the pins bite, kept outside the repository: run against the base
  commit `43577861`, 5 of the 12 fail (`test_library_handled_sequence_nested_in_unhandled_parent_is_remapped`,
  `test_random_tree_no_leak_and_consistent_mapping`, the three retention tests);
  against single-line mutants of the post-pass (drop `not is_root`; skip
  library-handled sequences at every depth; apply `retain_tags` at every depth,
  leaf and SQ flavours; drop the top-level `retain_tags` sequence skip) each
  mutant is caught by at least one of these tests
- [x] 3.2 Verify the whole suite stays green:
  `timeout 300 uv run pytest tests/test_anonymizer.py tests/test_settings.py -q > /tmp/test-anon-nested-uids-t3-suite.txt 2>&1`
  — all pass, `tests/test_anonymizer.py` contributing 91
- [x] 3.3 Commit `test(anon): pin anti-double-hash, retention and deletion invariants`

## 4. Documentation, CHANGELOG and whole-branch verification (non-TDD)

- [x] 4.1 `CHANGELOG.md`: one bold-lead entry under `## Unreleased` → `### Fixed`
  (line 569) for #631 — nested reference UIDs in unhandled sequences are remapped
  and `ReferencedImageSequence` / `SourceImageSequence` keep valid items — with the
  operational note: deploying does not re-anonymize studies already marked done
  (skip-guard), and already-exported leaked series must be purged from the
  destination PACS before a forced re-run (a re-C-STORE of the same
  `SOPInstanceUID` may otherwise be rejected as a duplicate)
- [x] 4.2 `clarinet/services/dicom/CLAUDE.md`: the anonymizer module-map line
  (line 19) and the `anon_retain_tags` settings row (line 185) gain the nested
  remap — reference `U` UIDs are remapped at any depth in sequences the post-pass
  handles, while verbatim retention stays top-level only
- [x] 4.3 `clarinet/docs/agent/claude/anonymization.md`: extend the
  `## Retention policy` bullets (around line 204) — retention is top-level only
  (bullet exists) and a new bullet stating that reference `U` UIDs are remapped at
  any depth in sequences the post-pass handles, so nested references stay
  consistent with the anonymized targets
- [x] 4.4 `examples/project_template/.claude/rules/anonymization.md`: apply the
  same edits to the template twin of the packaged doc (the twins intentionally
  differ in three unrelated formatting lines — leave those alone;
  `tests/test_agent_scaffold.py` asserts the twin's presence, not parity)
- [x] 4.5 `docs/kb/files-and-anonymization.md`: the anonymization paragraph ending
  with the `→ D30–D32` pointer (around line 131) — add the nested reference UID
  remap and extend the pointer to `→ D30–D32, D38`; `docs/kb/log.md` gains the
  dated `Update` entry
- [x] 4.6 Verify docs: `timeout 120 uv run pytest tests/test_agent_scaffold.py -q > /tmp/test-anon-nested-uids-t4-docs.txt 2>&1`
  — 17 passed (the template twin is still shipped)
- [x] 4.7 Gates: `timeout 600 make check > /tmp/check-anon-nested-uids.txt 2>&1`
  (its legs — `ruff format`, `ruff check`, `mypy clarinet/` — may be run from the
  project venv directly); re-`Read` every edited file before any further edit (ruff
  format may have rewritten them). Final:
  `timeout 300 uv run pytest tests/test_anonymizer.py -q > /tmp/test-anon-nested-uids-final.txt 2>&1`
  — 91 passed
- [x] 4.8 `(cd "C:/Users/radio/Projects/clarinet/.claude/worktrees/anon-nested-uids-631" && openspec validate fix-anon-nested-uids --strict --no-interactive)`
  exits 0; also `(cd "C:/Users/radio/Projects/clarinet/.claude/worktrees/anon-nested-uids-631" && openspec validate --specs --strict --no-interactive)`
  exits 0; tick the boxes in this tasks.md
- [x] 4.9 Commit `docs(anon): document nested reference UID remapping and D38`,
  then the openspec task-status commit
- [ ] 4.10 Push + PR with why-bullets and `Closes #631` ONLY — never close #735
  or #737; run the pre-PR review (`/pr-diff-review` in zcode, or
  `Agent(pr-diff-reviewer)`) BEFORE the first `gh pr create`
