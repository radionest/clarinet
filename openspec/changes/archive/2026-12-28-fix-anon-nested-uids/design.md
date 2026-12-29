## Context

At the branch base, `DicomAnonymizer.anonymize_dataset`
(`clarinet/services/dicom/anonymizer.py:238-297`; line numbers in this section refer
to that base)
removes private tags (`:272`), swaps the library's `get_UID` for the salted hash in a
`try/finally` (`:280-289`), calls `simpledicomanonymizer.anonymize_dataset` without
`base_rules_gen` (`:283-287`), then replaces date sentinels (`:291-292`). UIDs go
through `generate_anon_uid` (`:222-236` — `"2.25."` + the first 16 bytes of
`sha256(f"{salt}:{uid}")` as a big-endian integer; stateless, deterministic) via
`_replace_uid` (`:299-304`, which passes through `""`
and `1.2.840.10008.*`). The walker style to follow is `_replace_date_sentinels`
(`:164-178`).

Facts verified 2026-12-28 against the locked versions (`dicom-anonymizer` 2.1.0,
`pydicom` 3.0.2):

| Fact | Value |
|---|---|
| Library entry | `anonymize_dataset(dataset, extra_anonymization_rules=None, delete_private_tags=True, base_rules_gen=initialize_actions)`; it runs the base generator and updates the result with the extras — extra rules win |
| Rule application | top-level tags only (group `0002` goes to `dataset.file_meta`), except three 4-tuple group masks (`50xx`/`60xx`) applied via `dataset.walk` |
| `initialize_actions()` | the `dicomfields_2023` tables: 609 rules (606 two-tuples, 3 masks); the `U` table maps 54 tags to `replace_UID`; `X/Z/U*` holds exactly `ReferencedImageSequence` (0008,1140) and `SourceImageSequence` (0008,2112) |
| `delete_or_empty_or_replace_UID` on an SQ | calls `empty_element`, which blanks every item leaf by VR (`UI` → `""`) |
| Tags in no rule table (2023) | `ReferencedSeriesSequence` (0008,1115), `ReferencedInstanceSequence` (0008,114A), `PerFrameFunctionalGroupsSequence` (5200,9230), `SharedFunctionalGroupsSequence` (5200,9229), `DerivationImageSequence` (0008,9124), `SourceInstanceSequence` (0042,0013), `ReferencedSOPClassUID` (0008,1150), `PurposeOfReferenceCodeSequence` (0040,A170), `SOPInstanceUIDOfConcatenationSource` (0020,0242) |
| Library-handled examples | `ReferencedPerformedProcedureStepSequence` (0008,1111) is `X/Z/D*`, whose action (`delete_or_empty_or_replace`) resolves to `replace`, which recurses and hashes nested `UI` values through `get_UID`; `ContentSequence` (0040,A730) is `D`; `OriginalAttributesSequence` (0400,0561), `OtherPatientIDsSequence` (0010,1002), `ModifiedAttributesSequence` (0400,0550) are `X` (deleted) |
| Multi-valued `U` tag | only `IrradiationEventUID` (0008,3010) in the 2023 table; `InstanceCreatorUID` (0008,0014) is a `U` tag |
| pydicom raw elements | `remove_private_tags()` walks recursively and converts every `RawDataElement` at every depth, so the post-pass sees `str` / `DicomSequence` values even for a dataset read with `dcmread` |

Leak reproduced on a probe dataset: after today's pass,
`ReferencedSeriesSequence[0].SeriesInstanceUID`,
`ReferencedSeriesSequence[0].ReferencedInstanceSequence[0].ReferencedSOPInstanceUID`
and `PerFrameFunctionalGroupsSequence[0]...SourceImageSequence[0].
ReferencedSOPInstanceUID` still hold the source UIDs; a top-level
`ReferencedImageSequence` keeps its items with `ReferencedSOPInstanceUID == ""`.
Default `series_filter_excluded_modalities` excludes SR/KO/PR/DOC/RT*/REG/FID/RWV,
so SEG and Enhanced MR/CT objects do go through anonymization — the leaks ship to
the destination PACS. Baseline: `tests/test_anonymizer.py`, 66 passing tests.

## Goals / Non-Goals

**Goals:**

- No source instance UID survives anywhere in sequences the profile pass does not
  process — anonymized SEG / Enhanced multi-frame objects stop linking back to raw
  PACS instances (#631).
- `X/Z/U*` reference sequences keep their items, structural class UIDs and non-UID
  reference metadata, with their `U` UIDs remapped — no hollow items.
- No double remapping: every UID in the output equals `generate_anon_uid(original)`
  exactly once.
- Top-level behaviour unchanged: same extra rules, same 2023 rule tables, same
  library version, same `_replace_uid` pass-throughs.

**Non-Goals:**

- No date handling inside unhandled sequences: #735 (nested DA/DT/TM keep their
  values) stays open. The walker writes no sentinels; `_replace_date_sentinels`
  and D32 are unchanged.
- No `PatientIdentityRemoved` / `DeidentificationMethod*` /
  `LongitudinalTemporalInformationModified` markers; the `sda.get_UID` swap stays;
  `series_filter_excluded_modalities` unchanged; SR `ContentSequence` handling
  stays library-owned (`D` → blind `replace`); the `initialize_actions` DB version
  stays 2023.
- Issue #737 (reject UID / SQ tags in `anon_retain_tags`) is NOT fixed here and
  stays open: `retain_tags=["ReferencedSeriesSequence"]` still keeps that top-level
  SQ verbatim (pre-#737, D30 contract as it stands today). The PR closing keyword
  is `Closes #631` ONLY — never close #735 or #737.
- Non-`U` instance UIDs such as `SOPInstanceUIDOfConcatenationSource` (0020,0242)
  remain un-remapped in this change (known deferred gap).

## Decisions

→ `openspec/decisions.md` register (D38): one root-bounded recursive post-pass
after the library call remaps `U` UIDs at any depth the profile does not reach,
and `base_rules_gen` neutralizes the two `X/Z/U*` reference sequences to `keep`.

Algorithm:

1. Compute once in `__init__` (cheap, immutable `frozenset` instance attributes —
   `self._u_tag_keys`, `self._xzu_sq_keys`, `self._library_root_sq_keys`):

   ```python
   base = sda.initialize_actions()  # NO version argument — top-level behaviour must not change
   u_tag_keys = frozenset(
       t for t, fn in base.items() if len(t) == 2 and fn is sda.replace_UID
   )
   xzu_sq_keys = frozenset(
       t for t, fn in base.items()
       if len(t) == 2 and fn is sda.delete_or_empty_or_replace_UID
   )

   def base_rules_gen():
       actions = sda.initialize_actions()
       for k in xzu_sq_keys:
           actions[k] = sda.keep
       return actions

   library_root_sq_keys = frozenset(t for t in base if len(t) == 2) - xzu_sq_keys
   ```
   (derived from `base` directly — the same key set `base_rules_gen()` yields; the
   closure only lands with the `base_rules_gen` argument in T2)

   `library_root_sq_keys` is only ever compared against `elem.VR == "SQ"` at the
   root, so leaf keys in this set never matter.

2. Keep `remove_private_tags()`, the `extra_rules` and the `try/finally`
   `sda.get_UID` swap; call the library with `delete_private_tags=False,
   base_rules_gen=self._base_rules` (the closure above, implemented as a bound
   method reading `self._xzu_sq_keys`; `extra_rules` still win because the
   library updates the base output with them).

3. Immediately after that `try/finally` (so `sda.get_UID` is restored) and BEFORE
   `if self.date_replacement is not None: _replace_date_sentinels(...)`, run ONE
   recursive post-pass over `dataset`:

   ```python
   def _remap_unhandled_uids(ds, anonymizer, *, is_root, library_root_sq_keys, u_tag_keys) -> None:
       for elem in list(ds.elements()):
           key = (int(elem.tag.group), int(elem.tag.element))
           # D30 verbatim retention is TOP-LEVEL ONLY: at root, keep any top-level SQ listed
           # in retain_tags verbatim (skip descent); nested leaves are NEVER exempted by retain_tags.
           if is_root and key in anonymizer.retain_tags and elem.VR == "SQ":
               continue
           if elem.VR == "SQ":
               if isinstance(elem.value, DicomSequence):
                   if is_root and key in library_root_sq_keys:
                       continue
                   for item in elem.value:
                       _remap_unhandled_uids(item, anonymizer, is_root=False,
                                             library_root_sq_keys=library_root_sq_keys, u_tag_keys=u_tag_keys)
           elif not is_root and key in u_tag_keys:
               value = elem.value
               if value is None or value == "":
                   continue
               if isinstance(value, (MultiValue, list)):
                   ds[elem.tag].value = [anonymizer._replace_uid(str(v)) if v else v for v in value]
               elif isinstance(value, str):
                   ds[elem.tag].value = anonymizer._replace_uid(value)
   ```

Invariants (each is covered by tests):

- `elif not is_root ...` — root `U` leaves were already hashed by the library;
  touching them would double-hash to `H(H(uid))`.
- The `is_root and key in library_root_sq_keys` skip applies ONLY at the root —
  inside unhandled subtrees, nested SQs that also appear in library tables (like
  `SourceImageSequence` inside per-frame `DerivationImageSequence`) MUST still be
  descended into, or they leak.
- `retain_tags` skip applies only to top-level SQs (D30: retention is top-level
  verbatim only). `retain_tags=["InstanceCreatorUID"]` must never exempt a nested
  `InstanceCreatorUID` inside an unhandled sequence.
- Call `anonymizer._replace_uid` directly (handles `""` and `1.2.840.10008.*`);
  handle `MultiValue`/`list` element-wise; write through `ds[elem.tag].value = ...`
  — the style `_replace_date_sentinels` uses. `ds[tag] = <plain value>` is refused by
  pydicom 3 (`TypeError: Dataset items must be 'DataElement' instances`, seen on the
  first GREEN run); `ds[tag]` converts any `RawDataElement` to a `DataElement` that
  keeps VR `UI`. Guard SQ descent
  with `isinstance(elem.value, DicomSequence)` so undecoded raw SQ bytes are never
  force-converted (same style as `_replace_date_sentinels`).
- Every element in a visited subtree is visited at most once (no separate pre/post
  loops → no double-hashing of `X/Z/U*` items).
- Each `U` value inside remapped sequences equals `generate_anon_uid(original)` —
  exactly the anonymized `SeriesInstanceUID` / `SOPInstanceUID` of the referenced
  object when it is anonymized with the same salt.

TDD order keeps every commit coherent: T1 lands the key sets and the walker without
`base_rules_gen`; T2 adds the `base_rules_gen` argument and the retained-sequence
tests; T3 pins the boundaries; T4 docs and gates (tasks.md).

## Risks / Trade-offs

- [Operational] Changing the code does NOT re-anonymize studies already marked done
  — the `study.anon_uid` skip-guard in `AnonymizationOrchestrator` still skips them.
  Top-level UIDs and disk paths stay the same on a re-run because the hash and salt
  are unchanged; `dcm_anon/<SOPInstanceUID>.dcm` files are overwritten on disk.
- [Operational] On a destination PACS, previously uploaded instances that leaked
  nested UIDs keep the same `SOPInstanceUID`, so a re-C-STORE may be rejected as a
  duplicate → Mitigation: operators purge the leaked anonymized series from the
  destination PACS and force a re-run (notably SEG / multi-frame objects sent to
  `anon_extra_pacs_nodes`).
- [Trade-off] The key sets derive from `initialize_actions()` at runtime instead of
  hardcoding the sequences of #631: about 300 unhandled SQ tags carry `U` UIDs, so
  hardcoding would fix only the reported leaks. A library upgrade that changes the
  tables changes the walker's reach without a code change → Mitigation: the floor
  pins `>=2.1.0` and the tests pin the current tables' behaviour (deleted `X`
  sequences absent, replaced sequences hashed once).
- [Risk] `SOPInstanceUIDOfConcatenationSource` and other non-`U` instance UIDs stay
  verbatim inside unhandled sequences → accepted: they are not in the `U` table and
  widening beyond it would remap structural identifiers. Deferred.

## Migration Plan

- Floor bump: `pyproject.toml` `dicom-anonymizer>=1.0.0` → `>=2.1.0`
  (`base_rules_gen` exists only from 1.0.13; 2.1.0 is the locked version); `uv.lock`
  already pins 2.1.0.
- Deploying does not re-anonymize: the `study.anon_uid` skip-guard keeps studies
  already marked done; top-level UIDs and disk paths are stable on a re-run.
- Already-exported leaked series: purge the anonymized SEG / multi-frame series
  from the destination PACS and force a re-run; otherwise the re-C-STORE of the
  same `SOPInstanceUID` may be rejected as a duplicate.
- Rollback: revert the commit — the walker, the `base_rules_gen` argument and the
  key sets are the only behavioural deltas.

## Open Questions

None.
