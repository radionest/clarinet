# Segmentation Grid Workflows

Lifecycle, decision guide, and design rationale for voxel-grid handling in
`clarinet/services/image/` and `clarinet/services/slicer/`. This is the narrative
layer: [`docs/image-service.md`](./image-service.md) stays the per-method behavioral
reference (read/write tables, set-operation semantics, HU correction, ...) and
[`clarinet/docs/migration-orientation-0.10.17.md`](../clarinet/docs/migration-orientation-0.10.17.md)
stays the operational remediation guide — this document explains the grid model
itself, when a mismatch can silently happen, which primitive to reach for, and
*why* the framework is built the way it is, so the reasoning survives independently
of the change that produced it.

## Purpose and audience

For framework developers extending image/Slicer code, and for downstream project
authors writing repair or migration scripts against segmentation files. The
recurring failure this document exists to prevent: two images or segmentations
that look aligned in a viewer are compared **by voxel index** (a set operation, an
overlay, a Slicer export) while sitting on physically-equivalent but
index-reversed or index-transposed grids — every voxel test then silently reads
zero overlap, with no exception raised, because the code never checked.

---

## The grid model

**Internal convention is always LPS** (DICOM-native: Left, Posterior, Superior).
NIfTI is RAS on disk — converted at the read/write boundary
(`LPS_TO_RAS`/`LAS_TO_LPS`, `clarinet/services/image/grid.py`). NRRD honors
its own `space` header field: LPS passes through as-is, RAS/LAS are converted, and
anything else — including a missing `space` next to `space directions` or `space
origin` — raises `ImageReadError` (`nrrd_space_transform` and `nrrd_space_to_lps`,
`clarinet/services/image/nrrd_space.py`); a legacy space-less file is stamped once
with `declare_nrrd_space` (`clarinet/services/image/nrrd_repair.py`).
Slicer itself always writes LPS (Probe P6 below), so this only affects third-party
NRRD files.

The rule covers the axes, not just the origin. A header carrying `spacings` instead
of `space directions` is implicitly axis-aligned **in its declared space**, so
identity axes in RAS are `diag(-1, -1, 1)` in LPS — converting only the `space
origin` would place the volume correctly and leave it X/Y-mirrored. Both readers get
spacing, direction and origin from one resolver, `nrrd_grid_from_header`
(`nrrd_space.py`, exported from `clarinet.services.image`), which is what stops
`Image.read_nrrd` and `LayeredSegmentation._apply_grid_from_header` from
drifting apart as they previously had. The single carve-out: a header with no
`space` **and** no `space origin` has nothing to place, so its `spacings` are
taken verbatim and no `space` is demanded.

**The voxel-to-physical affine** (`affine_4x4`) is a 4×4 matrix: the 3×3 linear
part is `direction` scaled per-column by `spacing` (each `direction` column is a
unit vector for that array axis), and the translation column is `origin`.
`Image.affine_4x4` (`clarinet/services/image/image.py:283`) and
`Grid.from_components` (`clarinet/services/image/grid.py:142`) build this matrix by
the identical formula — the two are meant to be interchangeable representations of
the same grid.

**Determinant / handedness.** The sign of the 3×3 linear part's determinant is the
grid's handedness: `det > 0` is right-handed, `det < 0` is left-handed. A
left-handed grid is not invalid — it is a legal voxel-to-physical mapping — but it
is the condition ITK viewers (including Slicer) silently "fix" at load time by
flipping the slice axis (Probe P1). This determinant is the central quantity in
the [design rationale](#design-rationale) below.

**`Grid`** (`clarinet/services/image/grid.py:96`) is the shared value object: a
frozen dataclass `(shape: tuple[int, int, int], affine: np.ndarray)`. Equality is
deliberately left at default object identity (`eq=False`) — a dataclass-generated
`__eq__` would compare `affine` with `==`, and numpy raises on the resulting
array's ambiguous truth value. **Never compare two `Grid`s with `==`; always go
through `grid_relation`.** Derived read-only properties `.origin` / `.spacing` /
`.direction` (`grid.py:167`, `:173`, `:179`) and a diagnostic `.summary()`
(`grid.py:186`) round out the type.

**`RelationKind`** (`clarinet/services/image/grid.py:52`) is the three-way
taxonomy enum: `SAME | REARRANGED | FOREIGN`. **`GridRelation`**
(`clarinet/services/image/grid.py:61`) is the verdict returned by
`grid_relation(a, b, *, atol=1e-4) -> GridRelation` (`grid.py:201`): always a
`.kind`, plus — only when `.kind is RelationKind.REARRANGED` — `.perm` and
`.flips`, the per-axis correspondence between the two grids' index spaces. These
two names are easy to conflate; the enum is `RelationKind`, the verdict object is
`GridRelation`.

**Bundling constraint.** `grid.py` is numpy + stdlib only — **zero framework
imports** (module docstring, `grid.py:1-19`). This is what lets it ship as source
text inside the Slicer correspondence bundle and run standalone in Slicer's
embedded Python, which has neither the framework package nor `pynrrd`/`nibabel` on
its path (Probe P3). See [Design rationale](#design-rationale) for why this
mattered enough to shape the module boundary.

**A tolerance subtlety worth internalizing early:** `grid_relation`'s `SAME`
verdict tolerates translation error up to **half a voxel** (in index-space units,
via `_OFFSET_TOL_VOXELS = 0.5`, `grid.py:39`) — wide enough to absorb on-disk float
rounding, narrow enough that a real one-voxel-or-more misalignment (a mirror, a
transpose) can never be mistaken for identity. `Image.same_grid` /
`Image.assert_same_grid` (`clarinet/services/image/image.py:306`, `:332`) are a
**different, tighter** check: a near-exact `atol`-only (default `1e-4` mm)
comparison of the full affine with **no** permutation tolerance at all, used as
the in-memory pre-overlay guard for two already-loaded objects. The two
deliberately do not share an implementation — see the
[dev-API decision table](#choosing-the-right-primitive) for when each applies.

---

## Grid lifecycle

### DICOM → `volume.nii.gz`

`read_dicom_series` (`clarinet/services/image/dicom_volume.py:21`) wraps
`SimpleITK.ImageSeriesReader` + GDCM. Two facts drive everything downstream:

1. **`ImageOrientationPatient` (IOP) fixes only the in-plane basis** — the row and
   column direction cosines. It does not, by itself, define a right-handed frame
   or fix the through-plane (slice) direction at all. The reader now emits the
   in-plane basis in DICOM's own IOP order end-to-end — array, spacing, and
   direction move together, with no internal row/column swap
   (`dicom_volume.py:68-86`), verified by a save+`read_grid` round-trip test
   (`tests/test_image.py:1686`,
   `test_read_dicom_series_roundtrips_through_save_and_read_grid`).
2. **The slice axis comes from `ImagePositionPatient` (IPP) progression, not
   IOP.** SimpleITK/GDCM can derive an internally-inconsistent slice-axis sign on
   some real series; `ground_truth_slice_geometry`
   (`clarinet/services/image/orientation.py:44`) recomputes the slice-axis
   direction and origin directly from the first/last file's IPP (via `pydicom`,
   independent of SimpleITK) — issues #247/#453. `_canonicalize_slice_axis`
   (`dicom_volume.py:102`) then flips the slice axis, when needed, to the
   canonical sense: the side of the IOP normal
   `n = cross(direction[:, 0], direction[:, 1])` (`dicom_volume.py:164`). Since
   `det([row, col, slice]) = n · slice_dir`, this makes the emitted determinant
   **positive for every series with a non-degenerate IOP** — a degenerate/near-
   orthogonal normal (`|n| ≈ 0` or `|dot(slice_dir, n)| ≈ 0`, floor
   `_DEGENERATE_NORMAL_EPS = 1e-6`, `dicom_volume.py:14`) falls back to the old
   +dominant-axis rule and logs a warning (`dicom_volume.py:170-176`).

The flip is always **geometry-preserving**: array, origin, and direction reverse
*together*, so every voxel keeps its physical position — a direction-only flip
(mirroring the data through the origin plane) is a different, forbidden operation
(the #247/#453 bug class; see the [design rationale](#design-rationale) and
[traps](#traps) below). `Image.read_dicom_series`
(`clarinet/services/image/image.py:515`) stores the result verbatim;
`Image.save_as` → `_save_nifti` (`image.py:647`, `:677`, LPS→RAS at the write
boundary) writes `volume.nii.gz`. The framework's only production entry point is
the conversion pipeline task
(`clarinet/services/pipeline/tasks/convert_series.py:107,115`), a plain
read-then-save with no positional array/spacing access in between.

### Segmentation ↔ volume grid binding, and the Slicer round-trip

Inside 3D Slicer, a segmentation node's reference geometry is bound to a source
volume **node** at creation/load time
(`SetReferenceImageGeometryParameterFromVolumeNode`) — a property of the *scene*,
not of any on-disk file. This is where the mirror bug this document exists to
explain actually happens:

- `slicer.util.loadVolume` canonicalizes **any** left-handed (`det < 0`) volume at
  load, by flipping the slice axis only — geometry-preserving, physical placement
  exact (Probe P1). A right-handed (`det > 0`) volume loads byte-faithful.
- A segmentation created or painted against a `det < 0`-loaded node inherits the
  **already-flipped** in-scene reference geometry before any painting happens — so
  it exports mirrored relative to the on-disk volume file, even though it looked
  correctly aligned to the user on screen the whole time.
- `export_segmentation(name, output_path, *, conform_to=None)`
  (`clarinet/services/slicer/helper.py`) is the write-boundary guard.
  `conform_to=<reference file path>` reads the reference's **on-disk** grid
  (`_read_grid_on_disk`, `helper.py` — via `sitk.ImageFileReader`, never a
  loaded node, never `loadVolume` — Probe P2), classifies the segmentation node's
  *current* grid against it: `SAME` exports directly; `REARRANGED` re-grids
  **exactly** onto the reference **per layer** on a temporary node
  (`_reindex_segmentation_to_grid`, `helper.py`): segments are grouped by
  their shared binary-labelmap layer, each layer's multi-label image is
  resampled onto the reference grid in one shot (nearest-neighbor, no
  interpolation blur — exact for a signed-permutation relation) and
  re-imported, which bakes each segment's label value into its own voxels;
  segment names/colors are then restored by matching the baked value back to
  its source segment. This preserves every segment's voxels **and** custom
  label values for every layer representation — shared, separate, or mixed —
  never mutating the caller's node; `FOREIGN` raises `SlicerHelperError` and
  writes nothing. The written file is then re-read and re-classified against
  the reference — any mismatch (or read failure) deletes it and raises, so a
  bad artifact never survives on disk. A second post-write check compares the
  source's and the written file's per-segment voxel rosters (matched by name)
  and deletes the file and raises if any segment is missing or under-counted
  in the written file — a strict per-segment fail-closed guard.

```mermaid
flowchart LR
    DCM["DICOM series"] --> CONV["converter: IOP in-plane order +<br/>canonical IOP-normal slice sense"]
    CONV --> VOL["volume.nii.gz<br/>right-handed, LPS"]
    VOL --> LOAD["Slicer loadVolume"]
    LOAD -->|"right-handed: byte-faithful"| SCENE["scene node grid"]
    LOAD -->|"left-handed: slice axis flipped"| SCENE
    SCENE --> PAINT["paint segmentation"]
    PAINT --> EXPORT["export_segmentation(conform_to=volume)"]
    EXPORT -->|"SAME vs on-disk volume"| WRITE["write as-is"]
    EXPORT -->|"REARRANGED vs on-disk volume"| REGRID["exact re-grid onto<br/>on-disk volume grid"]
    REGRID --> WRITE
    WRITE --> ASSERT["re-read written file,<br/>assert SAME (fail-closed)"]
```

### Why the in-scene guard alone is blind

The load-time check `assert_segmentation_matches_volume`
(`helper.py`; public — downstream validators call it directly) compares the segmentation's in-memory
reference geometry against the in-memory volume node. On a `det < 0` volume both
were flipped **identically** at load, so they agree by construction — the guard
cannot see the mirror at all. It is also fail-open by construction: an unresolved
reference volume skips the check, and a segmentation loaded from disk carries no
recorded reference geometry, so the guard returns early either way. **Only a
disk-level read can catch the mirror** — `assert_same_grid_on_disk`
(`clarinet/services/image/grid_io.py:112`) server-side, `_read_grid_on_disk`
(`helper.py`) inside Slicer. `assert_segmentation_matches_volume` remains,
narrowed, as a best-effort load-time diagnostic (`load_segmentation`), as the
correspondence-engine set-ops' own pre-regrid check
(`_export_segments_labelmap`), and behind `export_segmentation`'s deprecated
`reference_volume=` shim (removed next release) — `conform_to` is the export
guard that can see the mirror (see [design rationale](#design-rationale)).

---

## Runtime grid-conformance enforcement

Everything above this line is a primitive some script or guard calls by hand.
This section is different: a `FileDefinition` can declare, once, that its
on-disk grid must always match another file's — and, for INPUT and OUTPUT
bindings, the framework enforces that declaration automatically at the
seams that validate files today, with no script author ever writing a
`grid_relation` call. Not every seam that could let the pair drift is
covered yet — see [What is not guarded](#what-is-not-guarded) below.

### Declaring a pair

Two nullable fields on `FileDefinition` (`clarinet/models/file_schema.py:91-92`)
— a property of the *file*, not of a `RecordTypeFileLink` binding, so every
RecordType binding that file inherits the declaration, and the reference must
be bound to that same RecordType:

- **`grid_conform_to: str | None`** — the name of another `FileDefinition`
  bound to the same RecordType whose on-disk grid this file must match.
  `None` (the default) disables the check entirely. Python config's `FileDef`
  (`clarinet/config/primitives.py:75`) accepts either the referenced `FileDef`
  object — preferred: a typo becomes a `NameError` at import time, and the
  reference survives a variable rename — or its plain name string; the object
  form is reduced to a name at config-resolution time
  (`fileref_to_file_definition`, `clarinet/config/primitives.py:285`), since a
  `FileDef`'s own name isn't assigned until after its module imports. TOML
  supplies the name string directly. The DB column always stores the resolved
  name.
- **`on_grid_mismatch: str | None`** — `"conform"` / `"delete"` / `"reject"`,
  the PEP 695 alias `GridMismatchAction` (`clarinet/models/file_schema.py:39`).
  `None` (the default) means `"reject"` — declaring a reference must never
  fail open.

### Config-load fail-fast

`validate_grid_conformance` (`clarinet/config/grid_conformance.py:38`) runs
inside the same `RecordTypeCreate` model validator as
`validate_output_path_uniqueness` — so Python config load, TOML load, and
RecordType `POST`/`PATCH` reject a broken declaration at the point of the
mutation, for every declaration that reaches the validator. Not all of them
do: `RecordTypeCreate.file_registry` defaults to `None`, and some call sites
attach file links separately, so a dangling `grid_conform_to` can still
arrive at runtime, where both enforcement paths fail closed instead —
`enforce_output_grids` with a 409 (the unbound-reference branch of
`_resolve_pair`, `grid_policy.py:159-168`), `FileValidator` with a
`grid_mismatch` error (`file_validation.py:148-158`). So can a finer level
or a collection (shapes 3 and 4 below): the OUTPUT guard folds both into the
same 409 (the unresolvable-declaration branch of `_resolve_pair`,
`grid_policy.py:171-187`) instead of the bare `KeyError` / `ValueError`
they used to escape as — a 500, and a 422 quoting an internal message.
Naming the RecordType and the declaring file, it rejects:

1. a reference name not bound to *this* RecordType — an unknown name and a
   name bound to some other RecordType raise the identical error, since
   lookup is scoped to this RecordType's own registry and cannot tell the two
   apart;
2. a self-reference;
3. either side's *effective* level (its own `level`, or the RecordType's
   when unset) finer than the RecordType's own level, or the reference's
   finer than the declaring file's — resolved per RecordType because a file
   that leaves `level` unset inherits the RecordType's own level, so its
   *effective* level differs between types;
4. `multiple=True` on either side — grid conformance is defined for singular
   files only;
5. either pattern extension `read_grid` cannot classify — anything other than
   `.nii`, `.nii.gz`, `.nrrd`, in any letter case (`.seg.nrrd` is covered by the `.nrrd` check);
6. a reference that itself declares `grid_conform_to` — chained declarations
   (and therefore cycles) are unsupported: enforcement order is undefined, and
   a repaired reference would silently invalidate its dependents; point both
   files at the same reference instead;
7. `on_grid_mismatch` set on a file with no `grid_conform_to` — the action
   could never run.

One shape passes with a `WARNING` instead of a rejection: an INPUT file
referencing an OUTPUT of the same RecordType. It is legal — a pipeline may
write the OUTPUT before check-files runs — but the record stays `blocked`
until that OUTPUT exists.

### The two enforcement seams

An INPUT file and an OUTPUT file are owned differently, so `grid_conform_to`
is read at two structurally different points. A record does not own its
inputs — they may be shared with sibling records — so an input mismatch can
only ever be reported, never repaired or deleted. An OUTPUT is the record's own
artifact, so `on_grid_mismatch` gets to decide its fate. **INTERMEDIATE is
neither**: config-load validation applies no role filter, so a
`multiple=False`, grid-readable INTERMEDIATE file can declare
`grid_conform_to` and pass — but no runtime path enforces it
(`enforce_output_grids` filters to `FileRole.OUTPUT`, `validate_record_files`
filters to `FileRole.INPUT`). It is a silent no-op, not a rejected
declaration.

**INPUT.** `FileValidator.validate`
(`clarinet/services/file_validation.py:191`) classifies every declared pair
with `classify_pair` (`file_validation.py:172`) and, on anything but `SAME`,
emits a `FileValidationError(error_type="grid_mismatch")` — the same error
shape as a plain missing file. `on_grid_mismatch` is never consulted here.
Because `validate_record_files` is the single entry point, every existing
seam inherits the check automatically:

- Record creation (`RecordService.create_record`) — an invalid pair sends the
  new record straight to `blocked`, unless the record is created already
  `preparing` — that case is caught only at its `preparing → pending` exit
  instead (below).
- `POST /records/{id}/check-files` (`RecordService.check_files`) — a blocked
  record stays `blocked`; it only auto-unblocks to `pending` once the pair is
  repaired.
- `POST /records/{id}/validate-files` — the mismatch is reported in the
  response; nothing is mutated. The same endpoint previews the OUTPUT
  pairs too — see the OUTPUT seam below.
- The `preparing → pending` status transition
  (`RecordService._resolve_preparing_exit`) — redirected to `blocked` instead
  of `pending`.
- `POST /records/{id}/data` and `POST /records/{id}/submit`
  (`_process_submission`, `clarinet/api/routers/record.py:603-608`) re-validate
  with `raise_on_invalid=True` immediately before the submission is persisted —
  the check that catches a reference drifting *after* the record already
  passed creation or check-files while sitting `pending`. Unlike every seam
  above, this one raises instead of recording a verdict: a mismatch here
  raises `InputGridMismatchError` (a `ValidationError`), mapped to **422**
  with `code: GRID_MISMATCH`, not the 409 the OUTPUT guard produces — a
  plain missing-input 422 stays a bare `ValidationError` with no code.
  Skipped, like the OUTPUT guard, whenever `skip_validation` is true
  (`clarinet/api/routers/record.py:548`) — i.e. for `POST /data?status=failed`.
  `PATCH /data` and `PATCH /submit` never reach this branch at all
  (`is_update=True` skips it) — they never re-check INPUT files here.

Like the OUTPUT existence rule below, the grid check itself runs only when
the *subject* file matched on disk (`file_validation.py:257-261`) — a
missing subject falls through to the ordinary missing-file handling
instead, never a grid check. It is **not** conditional on the reference's
existence: a subject present while its reference is missing is itself a
`grid_mismatch` error, not a skip (`file_validation.py:161-169`) — the same
asymmetry as OUTPUT, just landing on `blocked`/422 instead of a 409.

**OUTPUT.** `enforce_output_grids` (`clarinet/services/grid_policy.py:308`)
runs pre-commit inside `_process_submission`, after any
`slicer_result_validator` has written its output and before the record data
is written — the last point in the submit flow that can still reject (the
post-commit output-checksum sync never raises, so it cannot serve as a
guard). For every declared OUTPUT pair it classifies the relation, probes
whether the subject `is_conform_repairable`, and hands both to `decide()`
(`grid_policy.py:55`) — the pure function this table transcribes; `_apply`
then carries the verdict out on disk:

| `on_grid_mismatch` | `REARRANGED` | `FOREIGN` |
|---|---|---|
| `reject` (also the default when unset) | 409, file untouched | 409, file untouched |
| `conform`, subject `is_conform_repairable` (8-bit or 4-D layered) | repaired exactly via `conform_seg_to_grid`\* | 409, file untouched |
| `conform`, wider dtype | 409, file untouched — the 409 names the dtype rule | 409, file untouched |
| `delete` | file deleted, then 409 | file deleted, then 409 |

\* `conform_seg_to_grid`'s non-layered repair path reads the subject through
`Segmentation`, which forces a uint8 cast — silently quantizing a wider
format (an int16/float32 intensity volume, say) if the file isn't already an
8-bit mask. `is_conform_repairable` (`segmentation.py:793`) is that rule as a
header-only probe, and both sides call it: the writer's own guard refuses the
repair with `ImageError`, and the submit policy asks it *before* deciding, so
a wider file gets a REJECT verdict whose 409 states the dtype reason instead
of a failed repair attempt. The 4-D layered path is unaffected — it always
preserves the source dtype (see "Why guarded repair" in the
[design rationale](#design-rationale) below).

Enforcement is conditional on the *declaring* OUTPUT file's own existence: if
it isn't on disk yet, its declaration is skipped and the submission proceeds
on its other merits. Nothing enforces that declaring file's *existence* in
the first place, though: `required=True` on an OUTPUT binding is decorative
today, so deleting the file outright is a clean way past this entire guard —
deliberately out of scope here. It is **not** conditional on the reference's
existence — an OUTPUT present while its reference is missing is itself a
409 ("cannot verify the output's grid"). A `conform` repair is written to a
hidden sibling temp file (`.repair.<token>.<name>`, unique per repair so two
concurrent repairs of one record never share it) and re-verified by re-reading
that temp file and the reference from disk and re-classifying from scratch,
never trusting `conform_seg_to_grid`'s return value; only a `SAME` verdict
atomically replaces the original, so a failed repair or a failed re-check
409s with the original bytes untouched. The temp file is removed on every
exit, not only on an `ImageError` — a writer failure outside it (an unwrapped
reader error, a `MemoryError`) is still a 500, but an orphaned dotfile would
be matched by `Path.glob` in any overlapping collection pattern for good. A
`delete` unlinks (tolerating a concurrent delete that already won the race)
before raising.

**Scope: four submission endpoints, not two.** `enforce_output_grids` lives in
`_process_submission`, which backs `POST`/`PATCH /records/{id}/submit`
**and** `POST`/`PATCH /records/{id}/data`. This is deliberate: `POST /data`
defaults to `status=finished` and is functionally a submission, so leaving it
unguarded would be a fail-open hole. The guard is skipped only when
`skip_validation` is true, reachable exclusively via
`POST /data?status=failed` (marking a record failed, where output files may
legitimately not exist yet).

**A successful `conform` repair is followed through on all four.** Each
endpoint re-runs the post-commit output sync afterwards — `POST /data` and
`POST /submit` through `submit_data`'s own sync, `PATCH /data` and
`PATCH /submit` through an explicit `sync_output_files` call the router makes
only when a repair actually happened — so `RecordFileLink.checksum` describes
the repaired bytes rather than the pre-repair ones, and file-change triggers
fire for the mutation. Every 409 raised on a *classified* mismatch carries
both grids' `summary()` output; the branches that never got a grid to
classify (a dangling reference, a declaration that cannot be resolved for
the record — a finer level or a collection — a reference missing from disk,
an unreadable file) name the file and the reason instead. All of them are an
`OutputGridMismatchError` (a `BusinessRuleViolationError`) whose body carries
`code: GRID_MISMATCH` — the same code as the INPUT seam's 422, so a client
branches on the code and lets the status say which side.

One consequence of that scope is worth stating plainly rather than
discovering by accident: **`PATCH /records/{id}/data` is a metadata-only edit
endpoint, and it still runs this guard.** A finished record whose declared
OUTPUT has drifted to `REARRANGED`, on a file definition with
`on_grid_mismatch="delete"`, has its output file deleted by a `PATCH` that
changes nothing but JSON data. This is an accepted, deliberate hazard, not a
bug to "fix" by exempting `PATCH /data` — doing so would reopen the exact
fail-open hole the four-endpoint scope exists to close. See
[Adoption order](#adoption-order) below before reaching for `delete`.

**Preview without side effects.** `POST /records/{id}/validate-files`
(`report_record_files`, `clarinet/services/file_validation.py`) dry-runs the
guard through `preview_output_grids` (`grid_policy.py:385`): the same pairs are
resolved and classified and the same `decide()` table is consulted, but
nothing is carried out. A pair the guard would repair (`conform` on an
exactly-repairable `REARRANGED` subject) passes here as it does there; a
pair it would reject or delete is reported as a `grid_mismatch` error naming
the action and, for a reject, the reason — so a client learns about a coming
409 before it submits. It is also the only non-submission seam that looks at
OUTPUT grids at all.
`check-files` stays INPUT-only by design: its verdict is the prerequisite
one that drives the `blocked` auto-unblock, and an OUTPUT verdict inside the
shared `validate_record_files` would 422 a submission before `conform` got
to repair.

### What is not guarded

The four submission endpoints above are the only pre-commit enforcement
points for OUTPUT grids — a record can still reach `finished` carrying a
mismatched OUTPUT through a status-only route that never passes through
`_process_submission`. `PATCH /records/{id}/status` and
`PATCH /admin/records/{id}/status` call `RecordService.update_status`
directly; RecordFlow's `update_record(status='finished')` reaches the same
endpoint over HTTP; `PATCH /records/bulk/status` calls
`RecordService.bulk_update_status`, which reuses `update_status` only for
records still `preparing` and otherwise updates status through the
repository directly. None of these call `enforce_output_grids`.

`enforce_output_grids` itself takes no acting user, so this is not a
human-vs-machine split. A pipeline task's auto-submit
(`clarinet/services/pipeline/task.py:102`) calls
`ClarinetClient.submit_record_data`, which issues `POST /records/{id}/data`
(`client.py:874`); the DICOM anonymization orchestrator's re-submission of
an already-finished record (`clarinet/services/dicom/orchestrator.py:239-243`)
calls `update_record_data`, which issues `PATCH /records/{id}/data`
(`client.py:743`). Both run through the same `_process_submission` →
`enforce_output_grids` path a human submission would. What escapes the
guard is any route — whoever or whatever triggers it — that reaches
`update_status`/`bulk_update_status` directly instead of going through
submission: the routes named above.

The optional pre-open guard proposed in #499 was not built either: opening a
record in Slicer never re-checks its declared INPUT pairs. An INPUT that
drifts while the record sits `pending` — after creation and check-files have
already passed it — therefore surfaces only at submit time, as a 422 raised
once the painting effort is already spent.

### Adoption order

`delete` is irreversible. Adopt in stages, not all at once:

1. **Backfill out-of-band first.** Before declaring anything, bring existing
   artifacts into conformance with `conform_seg_to_grid`
   (`clarinet/services/image/segmentation.py:673`) run as a one-time repair
   script. Declaring a reference does not retroactively fix files already on
   disk — the first submit or check-files call after declaring is
   enforcement, not migration.
2. **Declare with `on_grid_mismatch="reject"` and watch.** This is also the
   default when the field is left unset, so it is the safe starting point:
   nothing is ever silently repaired or removed, and every mismatch surfaces
   as a 409 or 422 (submit) or a `blocked` record (creation / preparing
   exit) for a human to investigate.
3. **Escalate to `conform` only once `reject` has run clean for a while**,
   and only if runtime self-healing is actually wanted. `conform` still
   409s a `FOREIGN` pair untouched — it narrows the reject surface, it
   doesn't remove it.
4. **Reach for `delete` last, and rarely.** It removes the file outright on
   *any* mismatch, including a `REARRANGED` pair that `conform` would have
   repaired losslessly. Use it only when a mismatched output is genuinely
   disposable (cheap to regenerate, e.g. by re-running the task), and only
   after internalizing that it is armed on the metadata-only `PATCH /data`
   endpoint above too.

---

## Choosing the right primitive

| API | Where | Use when | Notes |
|---|---|---|---|
| `Grid` / `Grid.from_components` | `grid.py:96`, `:142` | You have raw shape/spacing/origin/direction (not a file) and need a value object to classify or summarize | `eq=False` — never `==` two grids |
| `grid_relation(a, b, *, atol=1e-4)` | `grid.py:201` | You want a verdict *and* detail (`perm`/`flips`) to act on; works on any two `Grid`s regardless of source | Never raises — `FOREIGN` is a normal return, not an exception |
| `read_grid(path)` | `clarinet/services/image/grid_io.py:21` | Read a file's grid off disk without loading voxel data; 4-D-safe (a 4-D `.seg.nrrd` dispatches through `LayeredSegmentation`) | Clarinet-side only (imports `Image`/`LayeredSegmentation`) |
| `nrrd_grid_from_header(header, source=None, *, spatial=slice(0, 3))` | `clarinet/services/image/nrrd_space.py:149` | You already parsed a NRRD header with pynrrd and need its spacing/direction/origin placed in LPS — the one place the `space` rule is applied, so a third-party RAS/LAS file lands in the same frame as a clarinet one | Pure function of the header (no pynrrd, no disk); raises `ImageReadError` when geometry is present without a supported `space`. *spatial* is not validated — a 4-D `.seg.nrrd` header **must** pass `spatial=slice(1, 4)` or the `none` list-axis row is resolved into a silent NaN grid |
| `classify_pair(subject, reference, *, atol=1e-4)` | `grid_io.py:91` | You need a verdict on two *files* plus both grids for the message — the one place that fixes read order, reference-first argument order and `atol` | Returns a `PairVerdict` (`.kind`, `.subject`, `.reference`, `.describe(subject_name, reference_name)`); raises only what `read_grid` raises |
| `assert_same_grid_on_disk(path_a, path_b, *, atol=1e-4)` | `grid_io.py:112` | Fail-fast guard at a file load/save boundary — raises `GeometryMismatchError` | Inherits `grid_relation`'s half-voxel offset tolerance on `SAME` |
| `Image.same_grid` / `Image.assert_same_grid` | `image.py:306`, `:332` | In-memory pre-overlay guard on two already-loaded `Image`/`Segmentation` objects | Tight `atol`-only, **no** permutation tolerance — not the same contract as `grid_relation`'s `SAME` |
| `Image.reindex_to(target, *, order=0\|1)` / `Segmentation.reindex_to` (overrides, forces `order=0`) | `image.py:348`, `segmentation.py:352` | Resample one loaded image onto another's grid | `order=0` (nearest) is *exact* for a `REARRANGED` pair — no interpolation blur. `Segmentation.reindex_to` forces `order=0` regardless of the argument (prevents label-value corruption from interpolation) and carries segment metadata onto the new grid; `order=1` on a plain `Image` is for genuine sub-voxel interpolation of continuous data |
| `conform_seg_to_grid(seg_path, grid_path, *, out_path=None, atol=1e-4, allow_resample=False)` | `clarinet/services/image/segmentation.py:673` | File-level repair script primitive (batch remediation, one-time migrations) | `SAME` no-op; `REARRANGED` exact index rearrangement (3-D **and** 4-D layered, label/layer-preserving); `FOREIGN` raises `GeometryMismatchError` unless `allow_resample=True` |
| Set-op `resample=` (`Segmentation.union`/`intersection`/`difference`/`symmetric_difference`/`subtract`/`append`) | `segmentation.py:383` (`_align_other`) | Two in-memory segmentations must be compared index-wise and might legitimately be on different grids | Default `resample=False` raises `GeometryMismatchError`; `True` resamples `other` onto the caller's grid (nearest-neighbour) |
| `export_segmentation(name, output_path, *, conform_to=None, reference_volume=<deprecated>)` | `clarinet/services/slicer/helper.py` | The write boundary for a segmentation authored/loaded in Slicer | `conform_to=<reference file path>` is the export guard (see [design rationale](#design-rationale)); requires the correspondence bundle (`include_correspondence=True`). `reference_volume=` is a deprecated in-scene shim, ignored when `conform_to` is set |
| `FileDefinition.grid_conform_to` / `on_grid_mismatch` | `clarinet/models/file_schema.py:39,91-92` | You want the framework to enforce a pair automatically on every submission/input-check, instead of a script calling any row above by hand | Declaration only, not a callable; INPUT blocks or 422s on mismatch, OUTPUT follows `on_grid_mismatch` — see [Runtime grid-conformance enforcement](#runtime-grid-conformance-enforcement) |

For the full per-parameter behavior of any row above (return types, exact
docstring contracts, related methods), see
[`docs/image-service.md`](./image-service.md) and
[`clarinet/docs/slicer-helper-api.md`](../clarinet/docs/slicer-helper-api.md) —
this table is a map, not a replacement for either.

---

## Relations catalogue

```mermaid
flowchart TD
    START["M = inverse(grid_a.affine) x grid_b.affine"] --> Q1{"linear part of M is a<br/>signed permutation matrix?"}
    Q1 -->|no| FOREIGN["FOREIGN"]
    Q1 -->|yes| Q2{"per-axis shape match and<br/>offset within half a voxel?"}
    Q2 -->|no| FOREIGN
    Q2 -->|yes| Q3{"identity permutation,<br/>no axis flipped?"}
    Q3 -->|yes| SAME["SAME"]
    Q3 -->|no| REARRANGED["REARRANGED (perm, flips)"]
```

This mirrors `grid_relation`'s actual implementation
(`grid.py:241-280`) exactly: compose `M = inv(a.affine) @ b.affine`, then check
whether `M`'s linear part is a signed permutation (each row/column exactly one
entry ≈ ±1, rest ≈ 0, within `atol`) with every per-axis translation within half a
voxel of its exact target. `REARRANGED` carries `(perm, flips)` — the source axis
feeding each output axis, and whether that mapping is negated — from which
"mirror" and "in-plane transpose" are named special cases, not distinct kinds.

| Relation | Arises | Detect | Repair |
|---|---|---|---|
| **SAME** | Grids are equal within tolerance (`atol` on the linear part, half a voxel on translation) — a freshly-converted volume and a segmentation exported through `conform_to`, or any file re-read against itself | `grid_relation(...).kind is RelationKind.SAME`; `Image.same_grid` for the tighter in-memory check | None — no-op by definition |
| **REARRANGED — mirror** (`perm` = identity, one axis flipped — e.g. `flips=(False, False, True)`) | ITK/Slicer's load-time canonicalization of a `det < 0` volume (Probe P1); a legacy pre-#453 conversion vs. a re-converted one whose slice-sense anchor now disagrees (a negative-dominant-IOP-normal series under the canonical-sense rule) | `grid_relation` returns `REARRANGED` with `perm == (0, 1, 2)` and exactly one `True` in `flips`; `is_volume_misoriented(volume_nifti, dicom_dir)` (`orientation.py:151`) for the DICOM-ground-truth-specific case | `Image.reindex_to(order=0)` / `conform_seg_to_grid` (exact, idempotent) server-side; `export_segmentation(conform_to=)` at the Slicer write boundary |
| **REARRANGED — in-plane transpose** (`perm` swaps two in-plane axes, e.g. `(1, 0, 2)`, no flips) | The DICOM→NIfTI conversion epoch itself (dropping the internal row/column swap) — every legacy segmentation compared against a re-converted volume of the same series | Same predicate: `grid_relation` returns `REARRANGED` with a non-identity `perm` | Identical repair primitives — still an exact signed-permutation, so `reindex_to(order=0)` loses nothing |
| **FOREIGN** | A genuinely different study/series, a real rotation, a sub-voxel shift, or a shape mismatch — anything that is not an exact per-axis index correspondence | `grid_relation(...).kind is RelationKind.FOREIGN` | **Not automatic.** `conform_seg_to_grid(..., allow_resample=True)` opts into a true (approximate) nearest-neighbour resample only once a human has confirmed the pairing is intentional; every other primitive in this document raises by default |

---

## Design rationale

### Why a value object, an enum, and a signed-permutation predicate — not three strings

The affine-composition formula used to exist independently in roughly five places
(`affine_4x4`, `_save_nifti`, `_save_nrrd`, the grid-summary formatter, and the
then-planned 4-D branch), and grid comparison was either an anonymous
`(shape, affine)` tuple or a boolean `same_grid`. An earlier design used a
three-string vocabulary (`"same"`/`"mirrored"`/`"other"`), which could not express
the in-plane transpose — and the DICOM→NIfTI conversion epoch (below) **itself
mass-produces** that exact relation for every legacy segmentation against its
re-converted volume, so "other must fail" directly contradicted the plan's own
migration step ("conform legacy pairs"). A bespoke axis-aligned mirror predicate
(matching only a `z₀ + (n−1)·spacing`-style flip) was also unsafe for an oblique
acquisition. The signed-permutation form (`grid_relation`, `grid.py:201`) handles
oblique grids automatically — it operates purely on the index-space transform
`M = inv(a.affine) @ b.affine`, never on world-axis labels — and gives the
half-voxel tolerance a principled meaning: the widest window that cannot straddle
two neighbouring voxel centers, so `REARRANGED` really does mean "every voxel
center of one grid lands exactly on a voxel center of the other."

### Why the grid core ships as pure numpy/stdlib into both runtimes

`helper.py` cannot `import clarinet` — it ships to Slicer as flattened source
text. Before this change, an equivalent relation predicate would have needed a
second, hand-rolled implementation inside Slicer, which is exactly how verdicts
drift between the two runtimes (the same failure class an earlier change had to
eliminate for the correspondence engine's set operations). Probes P2-P4
(below) confirmed a pure-numpy module is not just possible but *sufficient*:
SimpleITK is a faithful on-disk grid reader inside Slicer, and Slicer's Python has
neither `pynrrd` nor `nibabel`, so `grid.py` — numpy + stdlib only, zero framework
imports (`grid.py:1-19`) — is appended to `correspondence_bundle.py`'s
`_MODULES` tuple (`clarinet/services/slicer/correspondence_bundle.py:19`) and
rides into Slicer alongside the correspondence engine through the same
`include_correspondence=True` opt-in, injected between the helper source and the
script runner (`clarinet/services/slicer/service.py:234-235`). Inside Slicer,
`_read_grid_on_disk` (`helper.py`) is the adapter: `sitk.ImageFileReader` +
`ReadImageInformation()` (metadata-only — no voxel data touched) built into a
bundled `Grid`.

### Why `conform_to` is the export guard

The deprecated `reference_volume=` parameter's fail-open was **structural to its own
shape**, not a fixable bug in its implementation: callers passed
`reference_volume=find_loaded_volume(path)`, and `None` meant both "don't guard"
and "resolution failed" — no implementation can fail closed on a channel that
conflates those two meanings without breaking the volume-resolution helper's own
query contract. `conform_to=<reference file path>` heals this by moving grid
resolution *inside* the enforcement point itself — it reads the reference file
directly, so there is no separate "resolve, then maybe guard" step to fail open
on. The old parameter survives one release as a deprecated shim so downstream
validators don't break on upgrade: passing it at all (even `None`) emits a
`DeprecationWarning` plus a `[SlicerHelper] WARNING` console line, and runs the
old in-scene check before exporting — unless `conform_to` is also passed, in
which case `conform_to` alone decides (the in-scene check could reject a
REARRANGED node that `conform_to` re-grids). Enforcement now lives at the **write**
boundary — the load-time check (`assert_segmentation_matches_volume`,
`helper.py`) stays a best-effort diagnostic by design, not a guarantee.

### Why guarded repair — `conform_seg_to_grid` refuses to guess

An unconditional resampler is unsafe for exactly the artifact class it is most
often run against: a multi-layer `.seg.nrrd` with several overlapping segments,
where a silent resample of a *foreign* mask (wrong study, wrong series) produces a
plausible-looking but physically meaningless result with no error at all. Safe
defaults win over backward compatibility as an established project stance, so
`conform_seg_to_grid` (`segmentation.py:673`) classifies before touching
anything: `SAME` is a no-op, `REARRANGED` repairs by an *exact* index
rearrangement (nearest-neighbour resampling lands precisely on voxel centers for
a signed-permutation transform — no interpolation blur), and `FOREIGN` raises
`GeometryMismatchError` unless the caller explicitly opts in with
`allow_resample=True`. The 4-D layered path
(`_conform_layered_seg`, `segmentation.py:830`) preserves the original NRRD header
verbatim — every `Segment{i}_Name`/`LabelValue`/`Layer`/`Color` and the layer
count — deliberately *not* by round-tripping through
`LayeredSegmentation.from_layers` (`layered_segmentation.py:92`), which forces one
segment per layer at `LabelValue=1` (`layered_segmentation.py:131`) and would
silently drop any other label value or multi-segment-per-layer structure.

The same refuse-to-guess stance covers dtype, not just grid relation: the
non-layered branch reads the subject through `Segmentation`, whose `img`
setter forces a uint8 cast (`segmentation.py:101`) — harmless for an actual
mask, silently lossy for anything else (a resampled CT, a float volume). A
guard reads the on-disk dtype header-only (`Image.on_disk_dtype`) before that
cast can happen and raises `ImageError` if it isn't already uint8, rather
than quantizing first and letting the caller find out from corrupted voxel
values. The same check is exposed as `is_conform_repairable`
(`segmentation.py:793`), so the submit-time policy can rule a repair out
without attempting it. The 4-D layered path needs no such guard — it never
routes through `Segmentation` and preserves whatever dtype it read (proven by
`test_conform_4d_layered_preserves_wide_dtype`, `tests/test_image.py:3113`).

### Why the canonical slice sense is the IOP-normal side, not a fixed dominant axis

An earlier design kept the slice-sense anchor fixed to the "+dominant anatomical
axis" and planned to catch the residual left-handed population purely at the
Slicer-export conform step. That model turned out to be wrong on two counts:
existing canonicalization already flipped any series whose slice order opposed
its own physical normal, so the scenario the old design meant to leave uncaught
could never actually occur; and the class that *would* stay left-handed under the
+dominant rule (a series whose IOP normal itself is negative-dominant) is
left-handed only because of an arbitrary choice of anchor, not because of
anything physical about the acquisition. Re-anchoring the canonical sense to the
**side of the IOP normal** — `n = cross(direction[:, 0], direction[:, 1])`,
flipping when `dot(slice_dir, n) < 0` (`dicom_volume.py:160-178`) — is not a new
kind of mirror: `det([row, col, slice]) = n · slice_dir`, so this re-anchoring
makes the emitted determinant **universally positive** for every non-degenerate
series, using exactly the same geometry-preserving index-rearrangement mechanism
the flip already used. The hard invariant this change never violates: **every
emitted-grid transform must be a geometry-preserving index rearrangement** (array,
origin, and direction move together; physical positions are invariant) — forcing
`det > 0` via a *direction-only* flip remains forbidden (that is precisely the
mirror bug from issues #247/#453); forcing it via a geometry-preserving flip is a
grid *representation* choice, consistent with the earlier #412 fix, whose real
invariant was always version-stability plus geometry-preservation of the slice
axis, never the +dominant anchor itself. `is_volume_misoriented`
(`orientation.py:151`) was updated in lockstep: its expected origin is now the IPP
endpoint with the smaller projection onto the raw (unforced) IOP normal, rather
than a head-forced one — identical to the pre-existing rule for the common
head-ward case, opposite only for a negative-dominant-normal series. Confirmed
empirically end-to-end: a right-handed volume round-trips Slicer with zero grid
drift (Probe P6) — no ITK runtime ever canonicalizes it at load, so a *fresh*
segmentation needs no `conform_to` step at all; `conform_to` demotes from "the
only thing standing between a fresh segmentation and a silent mirror" to
defense-in-depth for legacy and third-party files.

### Why enforcement lives at the write boundary, not just at load time

Across every decision above, the same shape recurs: a load-time or in-memory
check can only compare things that were already transformed the same way, so it
agrees by construction on exactly the input that matters (see
["why the in-scene guard alone is blind"](#why-the-in-scene-guard-alone-is-blind)
above). A disk-level read is unaffected by any in-memory canonicalization, so it
is the only check that can see a real mismatch. This is why
`assert_same_grid_on_disk` reads both files fresh from disk rather than accepting
already-loaded objects, why `export_segmentation`'s `conform_to` reads the
reference via `_read_grid_on_disk` and never via a loaded node, and why the
post-write step re-reads the file **Slicer itself just wrote** rather than
trusting the export call succeeded — a freshly-written file is exactly as capable
of silently landing on the wrong grid as any other file on disk.

---

## Probe evidence (live Slicer 5.10.0, 2026-07-22)

Every load-bearing Slicer-side assumption above was probed against a live Slicer
web server rather than assumed from documentation, using synthetic volumes built
directly with SimpleITK (bypassing the framework's own converter, so the probes
are independent of it) and sent through Slicer's `/slicer/exec` HTTP protocol.

**Methodology, by technique:**

- **Synthetic `det < 0` / `det > 0` volumes with marker voxels.** Small (e.g. 6³)
  volumes written directly via `sitk.WriteImage` with an explicit `SetDirection`
  — an in-plane-swap left-handed matrix, a pure slice-flip left-handed matrix
  (`diag(1, 1, -1)`), and a right-handed control — each with a distinct nonzero
  block so orientation is verifiable by voxel position, not just by header
  inspection.
- **Node-vs-file matrices.** After `slicer.util.loadVolume`, the scene node's
  `IJKToRAS` matrix was compared against the same file's on-disk affine (read
  independently via sitk) to determine exactly what, if anything, the loader
  changed.
- **sitk full reads vs. metadata-only reads.** Both `sitk.ReadImage` (loads
  voxels) and `sitk.ImageFileReader.ReadImageInformation()` (header only, the
  technique `_read_grid_on_disk` actually uses) were run against the same
  left-handed files to confirm the metadata-only path is not a lesser-fidelity
  shortcut.
- **`det < 0` reference-geometry export rehearsal.** A hidden reference volume
  built via `slicer.util.addVolumeFromArray(..., ijkToRAS=<det<0 matrix>)`, bound
  to a segmentation via `SetReferenceImageGeometryParameterFromVolumeNode`, then
  written with the native `exportNode` — checking whether the left-handed matrix
  survives the round-trip verbatim or gets silently corrected somewhere in the
  chain.
- **Two-layer (overlapping-segment) preservation.** A two-segment segmentation
  with deliberate voxel overlap, exported through the same rehearsal, checking
  that both segments still occupy separate, correctly-labeled layers on disk
  afterward rather than collapsing into one.
- **Voxel-coincidence check.** For a given pair of exports (e.g. plain vs.
  conformed), each foreground voxel's index was converted to a physical world
  point (`TransformIndexToPhysicalPoint`) and the two point sets compared for
  exact set-equality — proving two index-different files describe the identical
  physical foreground, not merely "the same shape."

| # | Finding (probed, not inferred) |
|---|---|
| P1 | `slicer.util.loadVolume` canonicalizes **any** `det < 0` volume by flipping the **slice axis only** (geometry-preserving: array reversed + origin recomputed), regardless of which axes caused the left-handedness. `det > 0` volumes load byte-faithful — the node's `IJKToRAS` equals the file's on-disk affine exactly. |
| P2 | SimpleITK inside Slicer is a **faithful on-disk grid reader**: both `sitk.ReadImage` and metadata-only `sitk.ImageFileReader.ReadImageInformation()` preserve `det < 0`, origin, and direction (LPS-native) — the technique behind `_read_grid_on_disk`. |
| P3 | Slicer 5.10's embedded Python has **no `pynrrd` and no `nibabel`** (numpy 2.0.2, SciPy, SimpleITK present). Any Slicer-side grid code must be numpy + sitk only — the constraint `grid.py`'s module boundary exists to satisfy. |
| P4 | sitk metadata-reads a 4-D multi-layer `.seg.nrrd` as a 3-D **vector image** (`dim=3`, `components=n_layers`), reporting the spatial grid directly — no 4-D special-casing needed in `_read_grid_on_disk`. |
| P5 | A `det < 0` reference geometry works end-to-end for export: `addVolumeFromArray(ijkToRAS=<det<0>)` keeps the matrix verbatim; `SetReferenceImageGeometryParameterFromVolumeNode` serializes it faithfully; the native `exportNode` writes the `det < 0` grid into `.seg.nrrd` **preserving overlapping layers** (2 layers stayed 2 layers, segment names and label values intact). |
| P6 | Round-trip: a fresh segmentation on a loaded `det < 0` volume exports slice-mirrored relative to the on-disk file (relation `REARRANGED`, `flips` on the slice axis only); a fresh segmentation on a `det > 0` volume exports grid-**identical** with no conform step at all. Slicer writes `.seg.nrrd` with `space: left-posterior-superior`. |

P1 and P6 together are what make the [design rationale](#design-rationale)'s
canonical-sense argument actionable rather than theoretical: P1 explains *why*
the mirror happens (Slicer's own loader), P6 confirms that removing the trigger
(emitting `det > 0` universally) removes the effect end-to-end, with zero grid
drift. P2-P4 are the structural facts that made `_read_grid_on_disk` viable as a
pure sitk adapter in the first place, rather than something requiring a
hand-rolled NRRD/NIfTI header parser inside Slicer.

**Re-checkability.** These are not one-off, throwaway probes — the load-bearing
subset is re-verified by the committed live-Slicer integration suite on every run
against a real Slicer instance, so a future Slicer upgrade that changes any of
this behavior fails loudly instead of silently:

- `tests/integration/test_slicer_helper.py:935`
  (`test_export_segmentation_conform_to_roundtrip`) re-exercises P1, P5, and the
  `REARRANGED` half of P6 — synthetic `det < 0` volume, load, paint an
  overlapping two-segment segmentation, export plain (`REARRANGED`) vs.
  `conform_to` (`SAME`, layers/names/labels preserved, voxels physically
  coincident with the plain export), plus a `FOREIGN` reference that must raise
  and write nothing.
- `tests/integration/test_slicer_helper.py:1170`
  (`test_export_segmentation_conform_shared_layer_matrix`, issue #500) covers
  the representation matrix the round-trip test above doesn't: a shared-layer
  source with custom label values, a mixed shared+separate (overlapping)
  source, an empty segment alongside non-empty ones, a fresh non-overlapping
  two-segment paint (probed live: two separate layers, each carrying the
  natural per-layer value 1), and a source whose every segment is voxel-less.
  Each voxeled row asserts per-segment physical voxel coincidence between the
  conformed file and the plain export, plus name→label-value equality and an
  equal segment count — pinning the conformance invariant as "equal to the
  plain export, modulo grid," not "equal to the in-scene source." The
  voxel-less row instead pins that the export still lands on the reference
  grid: with no layer to import, the temp node carries no labelmap geometry
  and Slicer's writer emits a degenerate 1×1×1 file, so the re-grid
  materializes the reference extent as an all-zero labelmap.
- `tests/integration/test_slicer_helper.py:1493`
  (`test_fresh_seg_on_canonical_volume_exports_same_without_conform`) re-exercises
  the `SAME` half of P6 end-to-end through the real converter: a synthetic DICOM
  series → `Image.read_dicom_series` (the canonical converter, emitting
  `det > 0`) → `save_as` → live Slicer load → fresh paint → plain export (no
  `conform_to`) → must classify `SAME` against the on-disk volume.

P2-P4 are structural implementation assumptions baked into `_read_grid_on_disk`
rather than independently re-probed every run; a Slicer version that broke them
(e.g. by adding 4-D special-casing to `sitk`, or by making `ReadImageInformation`
non-faithful) would surface as a failure in either live test above, since both
route through `_read_grid_on_disk` for every grid read.

---

## Traps

- **IOP defines no `det = +1` frame.** `ImageOrientationPatient` fixes only the
  in-plane row/column directions; the slice axis is never a direct DICOM fact —
  it comes from `ImagePositionPatient` progression (`ground_truth_slice_geometry`,
  `orientation.py:44`) plus the canonical-sense rule. Do not assume a positive
  determinant, or any particular slice-axis sign, from IOP alone.
- **A pre-epoch file carries the in-plane-swap artifact.** Detect it with
  `grid_relation` (classify against a freshly-converted reference) —
  never "fix" it by editing the direction matrix alone. A direction-only edit
  *is* the mirror bug this document is about (see the hard invariant in
  ["why the canonical slice sense..."](#why-the-canonical-slice-sense-is-the-iop-normal-side-not-a-fixed-dominant-axis)
  above) — every repair primitive in this document moves array, origin, and
  direction together.
- **`resample=True` near-threshold verdicts may differ between runtimes.** The
  Slicer-side set-op guards (`subtract_segmentations` and friends,
  [`clarinet/docs/slicer-helper-api.md`](../clarinet/docs/slicer-helper-api.md))
  re-grid via a native labelmap re-export, while the server-side path uses
  `reindex_to` — both exact for a `REARRANGED` pair, but a resample opt-in
  (`allow_resample=True` / `resample=True`) that lands genuinely near a
  matching threshold can classify a hair differently between the two.
- **`volume.nii.gz` is regenerable; a segmentation is not.** A volume can be
  reconverted at any time (repair, anonymization path migration, a manual
  re-run); a hand-painted segmentation cannot be reproduced the same way. Any
  segmentation painted before or after a conversion-epoch boundary sits on a
  `REARRANGED` grid relative to a freshly-regenerated volume **until
  conformed** — this is why `conform_seg_to_grid`/`conform_to` are ongoing
  primitives, not one-time migration tools.
- **A degenerate-IOP series falls back to the +dominant sense.** When the
  in-plane columns can't yield a reliable normal (`dicom_volume.py:170-176`), or
  the series isn't dominantly axial for `is_volume_misoriented`'s purposes
  (`_AXIAL_DOMINANCE_THRESHOLD = 0.8`, `orientation.py:26`, raising
  `OrientationUnverifiable` rather than guessing), the volume is not guaranteed
  `det > 0` — it remains covered by `conform_to`/`conform_seg_to_grid` like any
  other legacy file.
- **GDCM already sorts ascending along the IOP normal for the overwhelming
  majority of real conversions — so the canonical-sense flip is usually a
  no-op.** Probed directly (not merely inferred): for every fixture tried,
  including a deliberately negative-dominant-normal series, GDCM's own file sort
  already puts `dot(slice_dir, n) > 0` **before any canonicalization runs at
  all** — see `test_negative_dominant_normal_series_already_canonical`
  (`tests/test_image.py:1315`). This means the epoch's *visible* on-disk change
  for most real series is almost always just the in-plane transpose (dropping
  the row/column swap), not a slice-order reversal; the slice-sense flip
  condition mostly fires for the degenerate-fallback and hand-constructed/
  synthetic cases exercised directly against `_canonicalize_slice_axis`
  (`tests/test_image.py:1504`,
  `test_canonicalize_negative_dominant_normal_flips_when_old_rule_would_not`).
  This is an empirical characteristic of GDCM's current sort implementation, not
  a documented DICOM or ITK contract — treat it as a debugging heuristic
  ("why doesn't this series ever flip anymore?"), not a guarantee that survives
  a future GDCM/SimpleITK version.
- **A 4-D NIfTI as `conform_to` reference behaves differently per runtime.**
  Server-side `read_grid` truncates it to the spatial 3-D grid; Slicer-side
  `_read_grid_on_disk` refuses it (SimpleITK reports `dim=4` — only the 4-D
  layered NRRD collapses to a 3-D vector image, probe P4). Use the 3-D series
  volume as the reference.
- **A legacy clarinet NRRD (`space directions` or `space origin`, no `space`)
  has a verdict in one runtime only.** Server-side `read_grid`/`Image` raise
  `ImageReadError` (repair once with `declare_nrrd_space(path, "LPS")` — see
  the migration guide); SimpleITK inside Slicer still reads such a file under
  its own default, so `conform_to` classifies there. Both behaviors are safe
  (loud vs. physically-correct LPS), but a script comparing verdicts across
  runtimes must stamp the header first.
- **`on_grid_mismatch="delete"` destroys a `REARRANGED` file that `conform`
  would have repaired losslessly — and it is armed on the metadata-only
  `PATCH /records/{id}/data` endpoint, not only on a real re-submission.**
  Treat `delete` as a last resort, never a first declaration; see
  [Runtime grid-conformance enforcement § Adoption order](#adoption-order)
  before using it.

---

## Related documentation

- [`docs/image-service.md`](./image-service.md) — per-method behavioral reference
  for `Image`, `Segmentation`, `LayeredSegmentation`, the COCO converter, and the
  DICOM volume reader.
- [`clarinet/docs/migration-orientation-0.10.17.md`](../clarinet/docs/migration-orientation-0.10.17.md)
  — operational guide for detecting and remediating misoriented volumes and
  stale NRRD files in a deployed project, including the conversion-orientation
  epoch whose design rationale this document covers.
- [`clarinet/docs/slicer-helper-api.md`](../clarinet/docs/slicer-helper-api.md) —
  full `SlicerHelper` API surface and VTK/Slicer pitfalls, including the
  `export_segmentation`/`conform_to` mechanics and pitfall 7 (`loadVolume`
  canonicalization).
- [`clarinet/docs/file-registry.md`](../clarinet/docs/file-registry.md) — the
  `FileDefinition` field table and the config-load rejection rules for
  `grid_conform_to`/`on_grid_mismatch`, terser than this document's own
  [Runtime grid-conformance enforcement](#runtime-grid-conformance-enforcement)
  section.
