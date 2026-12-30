# Changelog

## Unreleased

### Added

- **Patient records can be filtered by role, level, and study/series.** The
  patient detail Records card adds server-side Role, Level, and Study / Series
  dropdowns beside the status filter. Selections compose, stay within the
  patient and caller's RBAC scope, and reset pagination; Clear filters removes
  them while preserving the table sort.
- **Records lists and the activity feed scroll past the first hundred
  rows.** Every bucket-backed records list (Records page, admin, patient /
  study / record-type pages, dashboard worklist) and the Activity tab load
  the next page as a sentinel element nears the viewport, with a Load more
  button as the fallback; a first-page refresh keeps the loaded depth.
- **Dashboard counters show true totals.** `/api/records/find` accepts an
  opt-in `include_total` flag and returns the exact `total` for the
  filtered set; the dashboard stat and worklist badges read it instead of
  counting the loaded rows.
- **The data forms follow the interface language.** formosh 0.12.0 ships a
  locale switch with a Russian catalogue of every string it renders
  built-in, and both formosh hosts — the record execution form and the
  record type edit form — now pass the interface locale through it. A
  Russian interface no longer shows "Submit" / "Reset" under Russian
  labels: buttons render as "Отправить" / "Сбросить", and validation
  messages, Yes/No values ("Да" / "Нет") and upload errors come
  translated too. English stays the default locale, and per-key
  overrides remain available through formosh's `messages` attribute.
  The bump also picks up formosh's re-validate-on-Reset fix, so Submit
  reflects the reset form's validity.
- **Records tables show and sort by the study date.** The shared
  study/series cell (Records page, patient detail) leads with the study's
  acquisition date (`2024-05-12 abdomen / MR - ABDOMEN`), so same-named
  studies are tellable apart at a glance, and the column is sortable
  server-side (`study_date_asc` / `study_date_desc`, NULLS LAST for
  patient-level records, keyset-cursor safe). Masking is unchanged:
  non-superusers still see the `1976-01-01` sentinel for anonymized patients,
  and the sort follows it: those rows order on the sentinel, so neither the
  ordering nor the paging cursor gives away the stored date.
- **Universal search (omnibox) across all identifiers.** `POST /api/search`
  (admin-gated) resolves one free-form query route-by-shape: `auto_id` (bare
  digits or `f"{anon_id_prefix}_{auto_id}"`, guarded against int4 overflow),
  dotted UIDs — the anonymized `2.25.*` convention first, then raw
  study/series UIDs (each study-then-series; a series hit resolves to its
  parent study) — per-study anonymization hashes when
  `anon_per_study_patient_id` is on, and DICOM LO PatientIDs; when no exact
  lookup hit, it falls back to an `ilike` search over patient
  id/name/anon_name. The Gleam frontend gains a `/search?q=…` page and a
  navbar omnibox (En/Ru). **Downstream migration:** the framework ships no
  migrations of its own, so the new indexes on `study.anon_uid` /
  `series.anon_uid` need one generated in the project —
  `clarinet db migrate create -m "add anon_uid indexes"` (review the
  generated file: autogenerate diffs against the live database and may
  bundle unrelated pending model changes), then `clarinet db migrate`.
- **The NRRD header to LPS grid resolver is public.**
  `clarinet.services.image.nrrd_grid_from_header(header, source=None, *,
  spatial=slice(0, 3))` and its `NrrdGrid` result place a pynrrd header's
  `space directions`/`spacings`/`space origin` into spacing, direction and origin
  in LPS, applying the same `space` rule as `Image.read_nrrd` and
  `LayeredSegmentation.read_header` — it is the one place that rule lives, so
  code parsing NRRD headers directly no longer has to reimplement it and assume
  LPS. Pure function of the header: no pynrrd, no disk. The frame constants it
  shares with the NIfTI paths are public alongside it as
  `clarinet.services.image.grid.LPS_TO_RAS` / `LAS_TO_LPS` (frozen, self-inverse).
- **`dicom_scp_enabled` names which process owns the C-MOVE listener.** A
  listening port belongs to one process and the PACS routes C-MOVE by
  destination AET to a host and port it was configured with, so on a c-move
  deployment every retrieving process needs its own registered `(AET, port)`.
  `None` (the default) owns a listener in the API when the retrieve mode is a
  c-move mode; `false` never does; `true` always does. A worker takes one only
  when asked — `--dicom` or `dicom_scp_enabled=true` — since the API already
  holds `dicom_aet:dicom_port` on such a deployment.
  `clarinet worker --dicom AET:PORT` now implies `true` alongside the AET, port
  and mode it already set, so the flag still works where one shared
  `EnvironmentFile` says otherwise, and warns when it overrides an explicit
  `false`. A bind collision in the API lifespan is now a `StartupError` naming
  the port, the AET and the ways out (the worker still surfaces the same message
  as an `OSError`). A worker configured for a c-move mode but holding no
  listener now warns at startup, naming `--dicom AET:PORT`, instead of starting
  cleanly and failing at its first retrieve.
- **The anonymizer's retention policy is configurable.** `anon_retain_tags`
  keeps the listed DICOM tags — keywords or `GGGG,EEEE` pairs, top-level
  elements only — verbatim on the anonymized copy, on top of the
  `SeriesDescription` clarinet always kept; `["PatientSex", "PatientAge"]` is
  DICOM PS3.15's Retain Patient Characteristics option — what keeps sex and
  age — and a project that also needs the birth date adds
  `"PatientBirthDate"`.
  `anon_date_replacement` names a `YYYYMMDD` date that replaces the
  `00010101` / `00010101010101.000000+0000` sentinels the profile writes,
  recursively, at midnight. Both default off. An entry that does not resolve,
  names one of the identity tags the anonymizer replaces itself (`PatientID`,
  `PatientName`, the Study/Series/SOP Instance UIDs, `FrameOfReferenceUID`) or
  names a private tag fails at settings load.

### Breaking

- **`httpx` is replaced by `httpx2` as Clarinet's HTTP client.** `httpx2`
  is the Pydantic-maintained fork of httpx 0.28.1: the same public API
  under its own import name, which Starlette's `TestClient` already
  prefers and FastAPI ships in its `standard` extra. `ClarinetClient`,
  `SlicerClient`, the Loki log sink and the RabbitMQ Management API
  helpers all build and catch `httpx2` objects now, and `httpx` and
  `httpcore` leave the dependency tree. The two packages share no classes:
  `except httpx.ReadTimeout` does not catch what an `httpx2` client raises,
  and an `httpx.Timeout` does not pass for `ClarinetClient(timeout=...)`.
  **Downstream migration:** code that uses the `ClarinetClient.client`
  handle, builds its `timeout`, reads the responses it returns or catches a
  transport exception imports `httpx2` instead of `httpx` and declares
  `httpx2` among its own dependencies; `ClarinetAPIError`, which wraps
  every transport failure of a `ClarinetClient` request, is unchanged. Two
  behaviour differences come with the fork. TLS verification loads the
  operating system's trust store instead of certifi's bundled roots —
  `SSL_CERT_FILE` / `SSL_CERT_DIR` and `verify_ssl=False` still work, but
  a private CA that was trusted by upgrading certifi now has to be
  installed into the system store. The default User-Agent is
  `python-httpx2/<version>`, and the library's loggers are `httpx2` and
  `httpcore2.*`. `certifi` is no longer a runtime requirement — nothing in
  Clarinet imports it, and only dev and docs dependencies reach it — so
  its security floor moved to `[tool.uv] constraint-dependencies`.
- **formosh 0.11.0 drops the `x-*` schema extensions.** `x-widget`, `x-accept`,
  `x-max-file-size`, `x-addable` and `x-removable` on JSON Schema nodes are
  ignored — formosh logs one `console.warn` naming the paths where it found
  them. A field hidden with `"x-widget": "hidden"`, the way the Slicer docs
  kept validator-filled fields out of the form, now renders as an ordinary
  input. Move each hint to the record type's UiSchema (`ui_schema`, or the
  `{name}.ui_schema.json` sidecar): `{"x_min": {"ui:widget": "hidden"}}`.
  Clarinet's own schemas carried none of these keys.
- **`clarinet.api.masking.mask_records` is async and takes a repository.**
  `await mask_records(records, user, repo)` (and the new single-record
  `mask_record`) resolve the viewer-list anon UIDs through
  `RecordRepository.get_viewer_anon_uids`. `mask_record_patient_data` gains an
  optional UID map; called without one it all but empties the viewer lists, so
  use it only where they are not returned.
- **Writing a record's viewer lists is admin-only.** `PATCH /api/records/{id}`
  with `viewer_study_uids` / `viewer_series_uids` now answers **403** unless the
  caller is an admin (superuser or `admin` role); an empty body stays a no-op
  read under the old `MutableRecordDep` rule. Pipelines are unaffected — the
  service token resolves to admin — and the frontend never writes these fields.
  Each list is capped at 1000 entries (**422** past that).
- **`ClarinetError.with_context` is removed.** It shared its name with
  `CustomHTTPException.with_context` but, unlike that method after #548, rewrote
  the exception in place and returned it. Nothing in clarinet called it; pass
  the message to the constructor instead (`PipelineError("Broker unreachable")`).
- **Self-registration is opt-in, and DICOMweb needs a role (security).**
  `POST /api/auth/register` was public and produced an active account, while
  `/dicom-web/*` asked only for an authenticated user and has no per-record
  check — anyone who could reach the server could mint an account and query the
  PACS. Registration now answers **403** unless `registration_enabled = true`
  (admins create accounts via `/api/user`; the login page hides its Register
  link, driven by `registration_enabled` in `/api/info`), and the DICOMweb
  router requires an admin or a user holding at least one role. Deployments on
  `dicomweb_backend = "external"` must repoint the nginx `auth_request` from
  `/api/auth/session/validate` to the new `GET /api/auth/dicomweb-access`
  (200/401/403) — the old target admits role-less sessions; see
  `docs/orthanc-dicomweb-proxy.md`.
- **The DICOM core moved to the `dimsechord` package.** `clarinet.services.dicom`
  no longer exports `DicomOperations`, `StorageHandler`, `StorageMode`,
  `StorageConfig`, `AssociationConfig`, `RetrieveRequest` or
  `QueryRetrieveLevel.PATIENT` — they described the inline SCU/SCP, now deleted.
  The generic Q/R models (`DicomNode`, `StudyQuery`/`SeriesQuery`/`ImageQuery`,
  `StudyResult`/`SeriesResult`/`ImageResult`, `RetrieveResult`,
  `BatchStoreResult`, `QueryRetrieveLevel`) are still importable from
  `clarinet.services.dicom` and `...dicom.models`, but they are now dimsechord
  **dataclasses**, not Pydantic models: construction is keyword-only and
  `.model_dump()` / `.model_validate()` are gone (use `dataclasses.asdict`).
  `DicomClient` keeps its full method surface and gains `dicom_retrieve_mode`
  dispatch, so `get_study` / `get_series` / `get_*_to_memory` run C-MOVE-to-self
  under a c-move mode instead of falling back to C-GET. Two wire-level changes
  come with the upgrade: Q/R now uses the **Study Root** information model
  exclusively (Patient-Root-only peers will refuse the context), and the C-GET
  path — which `dicom_retrieve_mode` still selects by default — negotiates
  dimsechord's 26 curated storage classes with compressed transfer syntaxes
  rather than 120 classes uncompressed-only: a peer sending compressed objects
  now works, while a SOP class outside the curated set (X-Ray Angiographic,
  Nuclear Medicine, Digital Mammography, Enhanced XA, Breast Tomosynthesis and
  the VL family among them) comes back as a short series rather than an
  error. The C-MOVE path keeps the wider coverage: the Storage SCP accepts
  pynetdicom's 120 `StoragePresentationContexts` with every transfer syntax,
  because an acceptor matches the requester's proposals instead of proposing
  its own, so the 128-context budget never binds.
- **`RecordType.unique_by` replaces `unique_per_user`.** `unique_by:
  frozenset[str] | None` (subset of `{"user", "parent"}`) replaces the boolean
  `unique_per_user`: at most one record of the type may exist per unique
  combination of the selected scopes, within the type's own DICOM-level
  context; `None` disables the constraint (TOML spelling of off is `false` —
  TOML has no null); an empty set is rejected (use `None`, or `max_records=1`
  for one-per-level). Default is now `{"user", "parent"}`, versus the old
  implicit `unique_per_user=True` (`{"user"}` only) — a type that also sets
  `parent_record_id` now additionally partitions by parent, so distinct
  parents may each hold their own record where previously only one existed
  for the whole type+user. The deprecated `unique_per_user=True/False` kwarg
  still works on `RecordDef` and in TOML/API payloads (translates to
  `{"user"}`/`None`, emits `DeprecationWarning`; an explicit `unique_by` in
  the same payload wins). Bound-tuple rule: a `"user"`-selecting type's check
  is skipped while the candidate record is unassigned (pools stay creatable)
  and closes at claim/assign time; a `{"parent"}`-only type has no such gap
  and dedupes at creation. New `{parent_id}` file-pattern placeholder (the FK
  column, load-independent) lets an OUTPUT pattern discriminate by parent
  instance — unlike `{origin_type}`, which names only the parent's *type*.
- **Output-path uniqueness is validated fail-fast.** Every non-collection
  OUTPUT `FileRef` that hasn't opted out via `allow_path_collision=True` must
  embed the placeholder needed to keep coexisting records from overwriting
  each other's file: `{user_id}` for a `"user"` partition, `{parent_id}` for
  a `"parent"` partition, the RecordType's own level-UID placeholder when the
  file's own level is coarser than the RecordType's, and `{id}` when
  `unique_by=None` allows 2+ coexisting records with nothing else to
  distinguish them. Violations raise `RecordConstraintViolationError` at
  RecordType config load (Python/TOML) and at RecordType `POST`/`PATCH` — the
  PATCH guard re-validates the *merged* effective state, so a patch that
  breaks its own OUTPUT patterns is rejected immediately rather than failing
  at the next startup.
- **`parent_record_id` is now `ON DELETE CASCADE` (was `SET NULL`).** Deleting
  a record now cascades to its descendants at the DB level instead of
  orphaning them with a null parent. The framework's own cascade-delete flow
  (`RecordRepository.delete_records`, behind `DELETE /api/admin/records/{id}`)
  already pre-collects the full subtree before deleting and emits one
  `RecordEvent`/SSE `deleted` per collected id, so that path is unaffected.
  Accepted trade: a record removed purely as a side effect of the DB-level
  CASCADE — any delete path that doesn't pre-collect descendants — emits no
  `RecordEvent` for the cascaded rows.
- **SQLite now enforces foreign keys.** `PRAGMA foreign_keys=ON` is set on
  every file-based SQLite connection (`:memory:` test pools are unaffected).
  `ON DELETE CASCADE`/`SET NULL` FKs that were previously metadata-only on
  SQLite now actually fire, and a write that used to silently leave a
  dangling reference now fails outright. At startup, `DatabaseManager` runs
  `PRAGMA foreign_key_check` and logs a `WARNING` per violation found in a
  pre-existing database — diagnostic only, it never aborts startup.
- **Downstream migration.** Generate an Alembic migration adding
  `recordtype.unique_by` (nullable JSON) and
  `recordtypefilelink.allow_path_collision` (bool, `server_default=false`),
  and changing the `record.parent_record_id` FK to `ON DELETE CASCADE`. Do
  not let a plain `server_default`-driven backfill populate `unique_by` — it
  mis-backfills every existing row. Backfill via a `CASE` on the old
  `unique_per_user` column instead: `true → '["user"]'`, `false`/`NULL` →
  `NULL`. This is not optional: any existing `shared_editing=True` row
  necessarily has `unique_per_user=False` (an already-enforced invariant),
  and the new column's own `server_default` is `["parent", "user"]` —
  backfilling with the server_default instead of the `CASE` would give those
  rows a `unique_by` containing `"user"`, immediately violating
  "`shared_editing` requires `'user' not in unique_by`". The backfilled
  value is durable only for types whose config pins `unique_by` (or still
  passes the legacy `unique_per_user` kwarg/key): on first startup the
  reconciler self-heals any type whose config leaves `unique_by` unset
  toward the new default `["parent", "user"]`, overwriting the backfilled
  `["user"]` — pin `unique_by` explicitly for every type that must keep
  the legacy per-user semantics. Before relying on
  the new SQLite FK enforcement, audit for pre-existing dangling
  `parent_record_id` rows (the startup audit only warns, it doesn't fix),
  and expect legacy duplicate rows that violate the new default partition to
  need resolution — `clarinet_nir_liver`'s migration drops 25 pre-existing
  duplicate `review` records for exactly this reason.
- **`plan/` files now import via the `clarinet_plan.` prefix (single root).**
  At startup an in-memory anchor package `clarinet_plan` is rooted at the one
  `config_tasks_path`; every plan file is a submodule of it. Sibling-by-stem
  imports (`from record_types import ...`, `from utils.x import y`,
  `from tasks import ...`) no longer resolve — use
  `from clarinet_plan.record_types import ...` /
  `from clarinet_plan.utils.x import y` (or a relative `from .x import y`). A
  leftover un-prefixed import fails at startup with a migration hint naming the
  correct spelling. No directory is ever placed on `sys.path`.
- **`recordflow_paths` must live inside `config_tasks_path`.** A flow directory
  outside the single root raises `ConfigLoadError` at startup.
- **File and directory names on import paths must be valid Python identifiers.**
  `2_phase_flow.py`, `my-utils/`, or a keyword segment fail at startup with a
  message naming the file/dir to rename.
- **A `X.py` + `X/` name collision under the root is rejected** (Python would
  silently import only one) — rename or remove one.
- **Hydrator-file default names changed**: `config_schema_hydrators_file`
  `hydrators.py` → `schema_hydrators.py`; `config_context_hydrators_file`
  `context_hydrators.py` → `slicer_hydrators.py`. The setting names are
  unchanged — projects that set them explicitly are unaffected; projects on the
  defaults must rename the files (or pin the old names in `settings.toml`).
- **Ops**: the `call:` node-id in pipeline payloads now uses the
  `clarinet_plan.`-rooted module name. On upgrade, drain pipeline queues and
  restart the API and all workers together so both sides agree on the id format.
- **Slicer segmentation geometry guards.**
  `SlicerHelper.load_segmentation` now raises `SlicerHelperError` when a loaded
  `.seg.nrrd`'s reference geometry does not match the active source volume (when
  one is set), instead of silently re-gridding the mask onto the volume (which
  masked the projection Z-flip class of bug). The `SlicerHelper` set-operations
  (`subtract_segmentations` — both operands — / `merge_as_pool` /
  `binarize_and_split_islands`) now classify an empty labelmap export: a
  genuinely empty source is tolerated (warning + no-op / empty result),
  while a source that *carries* voxels but exports empty — a flipped/foreign grid
  that does not overlap the reference extent — raises pointing at
  `conform_seg_to_grid`. **Downstream migration:** projects with historically
  foreign-grid segmentations must conform them to their volume grid
  (`conform_seg_to_grid`) **before** upgrading — otherwise interactive Slicer
  scripts that `load_segmentation` a misaligned mask start raising. The
  empty-source set-op change is non-breaking (strictly more tolerant than the
  previous opaque `arrayFromVolume` crash).
- **Slicer set-ops fail fast on grid mismatch, not just empty export (#415).**
  `subtract_segmentations` / `binarize_and_split_islands` / `merge_as_pool` now raise
  `SlicerHelperError` when a non-empty input segmentation's reference geometry differs
  from the source volume grid (a partially-overlapping foreign grid that previously
  slipped past the empty-export guard). Pass `resample=True` to opt back into the
  legacy re-grid behavior. Genuinely-empty sources are still tolerated.
- **RecordType config drift now self-heals on reconcile (#389).** The config
  reconciler now heals any config-unset field that has a concrete (non-None)
  model default toward that default on restart — previously such a field, once
  drifted in the DB (migration backfill, manual SQL, a past `model !=
  server_default` mismatch), never reconciled. This covers every boolean flag
  (`unique_per_user`, `editable`, `mask_patient_data`, `parent_required`,
  `inherit_user_from_parent`, `shared_editing`) plus `min_records`, `level`, and
  `viewer_mode`; fields whose default is `None` (`max_records`,
  `edit_window_days`, `role_name`, …) keep the "unset = leave the DB row
  untouched" contract. Every heal is logged.
  **Downstream migration** — for a config-managed type that leaves a flag unset
  and whose DB value drifted from that flag's default:
  - `unique_per_user` also had its `server_default` aligned `false()`→`true()` to
    match the model default; it heals to `True`, and if the type already holds
    multiple records per user, new record creation then returns 409
    `UNIQUE_PER_USER`.
  - `editable` heals to `True`, which **re-opens** finished records to
    non-superusers (weakens the submit-time lock) wherever the DB had drifted to
    `False`.
  - `mask_patient_data` heals to `True` — strictly more masking (fail-safe).
  Set the affected flag explicitly in that type's config to keep the old value.
- **`SlicerHelper.subtract_segmentations` runs the shared correspondence
  engine.** Removal verdicts follow the identical `correspond()` →
  `Difference()` → `KeepPlan` path as `Segmentation.difference`, with operands
  labeled per segment on the Slicer side (vs autolabel components server-side),
  with one shared parameter set: new keyword-only `strategy=` (override built
  from bundle symbols) and `granularity="label"|"union"` (per-segment default vs
  the legacy sum-over-union flattening). The method now **requires the
  correspondence bundle** — it raises `SlicerHelperError` regardless of operand
  content unless the script ran with `include_correspondence=True`; record
  open/validate and the submit-path validator now always include the bundle, and
  ad-hoc `/exec` opts in via the new `SlicerExecRequest.include_correspondence`
  field. Verdicts shift in three cases vs the legacy voxel loop: fragmented
  sub-threshold overlap is now kept by default (`granularity="union"` restores
  removal), the ratio boundary tightened from `>` to `>=`, and with both scalars
  set the ratio wins (`max_overlap` is ignored). The scalars→strategy derivation
  is shared as `strategy_from_thresholds` in
  `clarinet.services.image.correspondence` and ships inside the bundle.
- **`conform_seg_to_grid` raises on a `FOREIGN` grid pair by default.** It
  previously resampled unconditionally, including onto an unrelated study's
  grid. It now classifies the pair first (`SAME` no-op, `REARRANGED` exact
  index rearrangement, `FOREIGN` raises `GeometryMismatchError`) and only
  resamples a foreign pair when the caller passes `allow_resample=True`. Also
  gained a 4-D `(L, X, Y, Z)` layered `.seg.nrrd` repair path (preserves every
  segment's name/label value/layer verbatim), alongside the existing 3-D path.
  **Downstream migration:** a script relying on the old unconditional resample
  for genuinely unrelated grids must add `allow_resample=True`; a same-study
  pair that was always `SAME`/`REARRANGED` needs no change.
- **`Image.read`/`Image.read_nrrd` raise `ImageReadError` on a 4-D NRRD, and on
  a 3-D NRRD whose `space directions` or `space origin` are present without a
  supported `space` field.** A 4-D `.seg.nrrd` previously built a silently-wrong
  NaN-valued grid instead of raising — read it via `LayeredSegmentation` or
  `grid_io.read_grid` instead. A NRRD with `space directions` but no (or an
  unrecognized) `space` was previously treated as LPS regardless, silently
  misreading third-party RAS/LAS files; `space` is now honored (LPS as-is,
  RAS/LAS converted, anything else raises). The same rule now covers the
  `spacings` + `space origin` header shape, which used to keep a space-less
  origin raw (the last silent-mislabel path); a `spacings`-only header with no
  `space` **and** no `space origin` still reads as-is.
  `LayeredSegmentation.read_header` applies the identical rule to 4-D headers —
  both readers now resolve spacing, direction and origin through one shared
  helper, so a `spacings` header's implicit axes are converted out of its
  declared space too (identity in RAS is `diag(-1, -1, 1)` in LPS; converting
  only the origin left the volume X/Y-mirrored). That shared path also fixes
  `LayeredSegmentation` ignoring a 4-D header's `spacings` outright (#578),
  which had it report the `(1, 1, 1)` default while `Image.read_nrrd` honored
  the real value. **Downstream migration:** a
  clarinet-written NRRD from before 2026-03-08 that carries `space directions`
  or `space origin` without a `space` field now fails to read — stamp it once
  with the new `clarinet.services.image.declare_nrrd_space(path, "LPS")`
  (idempotent; refuses to relabel a file that already declares a different
  space); see `clarinet/docs/migration-orientation-0.10.17.md`.
  The resolver behind both readers is public:
  `clarinet.services.image.nrrd_grid_from_header` / `NrrdGrid` (new
  `nrrd_space.py`); `declare_nrrd_space` lives in `nrrd_repair.py` and stays
  exported from the facade; the LPS/RAS frame constants are
  `clarinet.services.image.grid.LPS_TO_RAS` / `LAS_TO_LPS`. Only a direct
  `from clarinet.services.image.image import ...` breaks, and only for the
  three module-level names that left `image.py`: `declare_nrrd_space`,
  `nrrd_space_transform` and `nrrd_space_to_lps` (the last two are now
  package-internal to `nrrd_space.py`, reached through the resolver).
- **DICOM→NIfTI conversion changes on-disk grid layout for every
  newly-converted volume (grid epoch).** The in-plane axis order now follows
  `ImageOrientationPatient` end-to-end (array, spacing, and direction move
  together — the internal row/column swap is gone), and the canonical slice
  sense is now the side of the IOP normal (`det = normal · slice > 0`,
  universal for non-degenerate series) instead of a fixed +dominant-axis
  convention. The change is always an exact, physically-equivalent index
  rearrangement (`REARRANGED`, zero voxel drift — never `FOREIGN`, never a
  mirror), but every legacy segmentation now sits on a different index grid
  than a freshly re-converted volume of the same series. **Blast radius:** any
  project comparing a pre-epoch segmentation against a re-converted volume by
  voxel index. **Remediation:** re-convert affected volumes, then conform
  legacy segmentations once against the new grid (`conform_seg_to_grid`,
  idempotent, exact for `REARRANGED` pairs) — see the conversion-orientation
  epoch section in `clarinet/docs/migration-orientation-0.10.17.md`.
  `coco_to_segmentation` was updated in lockstep (mask transposed onto the
  internal (x, y) axes; the NIfTI-convention flip moved to the width axis), so
  its physical output for a given COCO file + reference volume is unchanged
  across the epoch.
- **File patterns may no longer interpolate record data.** A
  `FileDefinition.pattern` containing `{data.FIELD}` (or bare `{data}`) is now
  rejected when the configuration loads. Migration: replace it with `{id}`,
  `{parent_id}` or `{user_id}`, or declare one `FileDefinition` per variant. If
  files already exist on disk under the old name, rename them to match the new
  pattern — the resolved filename changes with the pattern. This restriction is
  temporary and tracked by #552. **This rejection aborts startup** — the
  process does not come up — unlike the stored-row case below, which the
  running app tolerates by skipping just that one definition.
- **A file pattern must still render to a valid name when an optional
  placeholder is absent.** `{parent_id}`, `{user_id}`, `{study_uid}` and
  `{series_uid}` are legitimately empty for a parentless, unassigned,
  patient-level or study-level record, so a pattern that leans on one of them
  for a whole path segment degenerates: `{parent_id}.txt` → `.txt`,
  `{user_id}` → `""`, `{study_uid}/mask.nrrd` → `/mask.nrrd`, `{parent_id}.` →
  `.`. All four are now rejected when the configuration loads. Migration: give
  the affected segment some literal text — `report_{parent_id}.txt`,
  `seg_{user_id}.nrrd`, `study_{study_uid}/mask.nrrd`. Patterns resting on
  `{id}`, `{patient_id}`, `{record_type.name}` or `{origin_type}` need no
  change; those are never absent. **Collections (`multiple=True`) are exempt** —
  their placeholders are replaced with `*` and globbed rather than rendered, so
  `{parent_id}.nrrd` globs to `*.nrrd` and stays legal. `Files.resolve` now
  refuses a collection outright (`ValueError`) instead of rendering one, and
  the consumers that walk a whole registry skip collections before reaching it
  — see Fixed. `FileValidator.validate` no longer renders one either: a
  required collection INPUT is reported missing without rendering it (the
  verdict it already reached by rendering a wildcard to nothing), so the
  exemption is enforced by every in-tree consumer; matching collections by
  glob is issue #562. A *stored*
  row that violates the rule is
  skipped from `RecordType.file_registry` with a WARNING rather than being
  fatal (see Security below).
- **A file pattern may only use placeholders the renderer knows.** Every
  `{name}` in a `FileDefinition.pattern` must be one of `{id}`, `{parent_id}`,
  `{user_id}`, `{patient_id}`, `{study_uid}`, `{series_uid}`, `{origin_type}`
  or `{record_type.name}`; any other *name-shaped* placeholder is rejected when
  the configuration loads. Brace groups the renderer never substitutes are
  unaffected and keep rendering literally — `set{1}.nrrd` and
  `seg_{studyuid:s}.nrrd` stay legal, because `{1}` and a format spec are not
  placeholders as far as the renderer is concerned. Previously an unrecognised name silently substituted `""`, so a typo
  like `{studyuid}` either failed later at the working-directory join — a 500
  on every read of that record, including the Slicer open endpoint — or, in
  `{studyuid}.nrrd`, quietly resolved to the hidden file `.nrrd` and kept
  working against the wrong path. Migration: fix the spelling. **Collections
  (`multiple=True`) are exempt**, as they are from the rule above: a collection
  globs rather than renders and substitutes `*` for every placeholder whatever
  it is named, so `slice_{n}.dcm` → `slice_*.dcm` remains a legal
  positional-wildcard idiom.
- **Setting `Record.clarinet_storage_path` on record creation is now
  admin-only.** A non-admin supplying a non-`None` value is rejected (403) at
  the `POST /api/records` route — the only client-facing path that accepts the
  field. Creating a record without the field is unaffected. Both admitted
  caller kinds are covered: a superuser, and a non-superuser holding the
  built-in `admin` role.
- **Creating a record requires the record type's role (security).**
  `POST /api/records` answers **403** to a non-admin caller that does not hold
  the type's `role_name` (a `role_name = NULL` type is admin-only), and
  `POST /api/slicer/records/{id}/open|validate` answer **403** for a record of
  another role. No in-repo caller is affected — the create form is admin-only,
  RecordFlow and workers use the service token. Rationale under Security.
- **Finishing a record now returns 422 when an OUTPUT file pattern cannot be
  safely resolved.** `POST /api/records/{id}/data` and
  `POST /api/records/{id}/submit` reject the submission with 422 when a
  `role=OUTPUT` `FileDefinition.pattern` would render to a path outside the
  record's working directory. The check runs before the submission is
  persisted, so a rejected submit leaves the record's data and status
  untouched (re-matched INPUT file links may already have committed); a backstop
  check during the post-submit checksum scan can also reject, after the
  record's own data has committed. Neither PATCH variant is affected — they
  update data without re-running the output-path checks. The detail names the
  offending file definition and the reason; it does **not** echo the value
  that tripped the guard, which with `{data.*}` banned can only be a stored
  identity field the caller may not be entitled to see.
- **A record whose `patient_id` is exactly `.` or `..` can no longer finish.**
  Both are legal under `PATIENT_ID_REGEX` (`^[A-Za-z0-9._\-^]{1,64}$`) but
  render to a bare directory reference, so a submit against a pattern
  interpolating `{patient_id}` now returns 422 where it previously succeeded
  with a logged warning. No known deployment holds such a patient id; rename
  it if one does.
- **Grid-conformance declarations on `FileDefinition` (`grid_conform_to` /
  `on_grid_mismatch`).** A file may declare that its on-disk voxel grid must
  match another file bound to the same RecordType, checked with the same
  `grid_relation` three-way taxonomy (`SAME`/`REARRANGED`/`FOREIGN`) as the
  rest of this changelog's grid work. Config load (Python/TOML, and
  RecordType `POST`/`PATCH`) rejects an unresolvable declaration: a
  reference not bound to the same RecordType, a reference whose effective
  DICOM level is finer than the declaring file's, the declaring file's
  effective DICOM level finer than the RecordType's own, `multiple=True` on
  either side, a self-reference, or a pattern `read_grid` cannot classify. At
  runtime an INPUT mismatch is never repaired or deleted, since a record
  does not own its inputs — it blocks the record at creation or the
  `preparing`→`pending` exit (check-files only withholds an existing
  block's auto-unblock, never causes one), or raises a 422 if a
  submission's own re-validation catches it first; an OUTPUT mismatch is
  enforced pre-commit, on all four submission endpoints —
  `POST`/`PATCH /records/{id}/submit` and
  `POST`/`PATCH /records/{id}/data` (the latter two because `POST /data`
  defaults to `status=finished` and is functionally a submission) — per
  `on_grid_mismatch`: `reject` (the default) 409s without touching the
  file, `conform` repairs an exactly-repairable `REARRANGED` pair via
  `conform_seg_to_grid` when the subject is already uint8 on disk (else
  409s untouched — the repair forces a uint8 cast and would otherwise
  silently quantize a wider format), still 409s a `FOREIGN` one, `delete`
  removes the file and 409s either verdict. **`delete` is irreversible
  and is armed even on a metadata-only `PATCH /data`** — an accepted
  hazard, not a bug; see the adoption order in `docs/grid-workflows.md`.
  **Downstream migration:** generate an Alembic revision adding two
  nullable columns, `filedefinition.grid_conform_to` and
  `filedefinition.on_grid_mismatch` (both `str`, no backfill needed) — the
  framework ships no migrations of its own.
- Both grid-mismatch rejections carry a machine-readable `code`:
  `GRID_MISMATCH` on the submit-time INPUT 422 (`InputGridMismatchError`, a
  `ValidationError` — a plain missing-input 422 stays code-less) and on
  every OUTPUT-guard 409 (`OutputGridMismatchError`, a
  `BusinessRuleViolationError`), so a client branches on the code and lets
  the status say which side. The INPUT 422 is logged at `WARNING` without a
  traceback, like the 409s, instead of `ERROR` with one.
- `POST /records/{id}/validate-files` previews the OUTPUT side of the guard
  read-only: every declared OUTPUT grid pair present on disk is run through
  the same `decide()` table, and each pair a submission would reject or
  delete is reported as a `grid_mismatch` error naming the action and the
  reason, so a client learns about a coming 409 before it submits; a pair
  `conform` would repair passes, and nothing is repaired or deleted.
  `check-files` stays INPUT-only by design — its verdict drives the
  `blocked` auto-unblock.
- **CORS is off by default and `POST /api/pipelines/sync` needs an admin
  (security).** A frontend served from another origin must now be listed in
  `cors_origins` (`CLARINET_CORS_ORIGINS`, exact origins only). Anonymous
  `POST /api/pipelines/sync` answers 401; the `X-Internal-Token` service token
  qualifies as admin. Rationale under Security.
- **`DatabaseStrategy.invalidate_user_cache` and `DatabaseStrategy.evict_token`
  are gone.** The general API keeps no user cache to evict; drop the calls.
  `session_cache_ttl_seconds` now governs only the `/dicom-web` cache. Test
  fixtures that override `current_active_user` (or `current_role_holder`) to
  reach `/dicom-web` must also override
  `clarinet.api.dependencies.current_dicomweb_user`.

### Changed

- **The package metadata names the AGPL-3.0 license the repository ships.**
  `pyproject.toml` declared `license = "MIT"` from the first commit on — a
  template leftover — while `LICENSE` has held the GNU AGPL-3.0 text since
  April 2026, so every wheel paired the AGPL text with `License: MIT` and the
  GitHub page said AGPL-3.0. The project now declares `AGPL-3.0-only` as a
  PEP 639 license expression, the README names the license, and `LICENSE` is
  restored to the verbatim FSF text (two lines of its appendix had been
  re-wrapped). The terms do not change: the code has been AGPL-3.0 since the
  `LICENSE` file landed; only what tooling reports about it does.
- **The request session ends with the path operation function.** `SessionDep`
  (`clarinet/utils/database.py`) is now the single declaration of the per-request
  `AsyncSession` and carries FastAPI's `scope="function"`: the session is committed and
  closed when the handler returns, before the response is sent. Consequences, for every
  route: a commit failure at the end of a request is an error response instead of a 200
  sent before the failure; `BackgroundTasks` run after the session is closed; a
  `StreamingResponse` no longer keeps a connection during transmission. **Downstream:**
  custom routers keep working through `SessionDep` / `CurrentUserDep`; code that relied on
  the request session staying open after the handler returned — a background task or a
  streaming generator touching the session or lazy-loading from an ORM object — must load
  what it needs before returning, or open its own session with
  `db_manager.get_async_session_context()`. Do not declare `Depends(get_async_session)`
  directly: that reintroduces the old lifetime for every route that uses both (#673).
  Also, `get_user_db` (`clarinet/api/auth_config.py`) is now a plain coroutine factory: call
  `await get_user_db(session)` instead of `async for`, and declare `get_user_db` overrides
  as plain coroutines rather than `yield` generators (a `yield` override taking
  `SessionDep` raises `DependencyScopeError`).
- **`record_id` int32 bounds use the shared `DbPositiveInt32` alias.** Inline
  `ge=1, le=2147483647` literals on pipeline, admin, workflow and record
  endpoints now come from `DbPositiveInt32` (`Gt(0)`/`Le(int32 max)`), and
  `PipelineTaskRunFind.record_id` plus `RecordBase`/`RecordRead`
  `parent_record_id` gain the same positive-int32 constraint. Runtime
  validation is unchanged (`422` outside `[1, 2147483647]`), but OpenAPI spells
  the lower bound as `exclusiveMinimum: 0` instead of `minimum: 1` — regenerate
  OpenAPI-derived schemas if a strict schema diff matters.
- **Generated `alembic.ini` sets `path_separator = os`.** Alembic >= 1.16 emits
  `DeprecationWarning: No path_separator found in configuration` on every command
  when only the legacy `version_path_separator` is set — a single
  `tests/migration` run produced ~97 of them, and every downstream project sees
  the same noise. The generated template now writes both keys; older Alembic
  versions (the floor is 1.11) ignore the new key and keep reading
  `version_path_separator`. **Existing projects** keep their pre-generated
  `alembic.ini`, so add the one line `path_separator = os` next to
  `version_path_separator = os` to silence the warning there too.
- **SQLAlchemy upgraded 2.0.59 → 2.1.10.** One observable change for
  downstream code: an illegal lazy-load in async SQLAlchemy can now surface as
  `sqlalchemy.exc.StatementError` wrapping `MissingGreenlet` (`.orig`) — on
  sqlite under 2.1 it is wrapped, while asyncpg and <=2.0 raise
  `MissingGreenlet` directly — so exception handlers and `pytest.raises`
  assertions must accept both — see the eager-loading guidance in
  `docs/kb/persistence.md`. Dev-facing: SQLAlchemy's own mypy
  plugin is removed in 2.1 and dropped from the mypy config
  (`pyproject.toml`), and `session.execute()` results now need explicit
  `Result`/`Row` annotations (applied across the repositories and the DB
  scrubber).

### Deprecated

- **`export_segmentation(reference_volume=)` → `conform_to=`; removed in the
  release after this one (tracked in #628).** The old parameter compared two
  in-memory Slicer objects that Slicer's own load-time canonicalization had
  already flipped identically, so it could not detect the mirror it existed to
  catch (see the new `docs/grid-workflows.md`). `conform_to=<path to the
  reference volume file>` reads the reference's **on-disk** grid instead and
  classifies the segmentation node's current grid against it: `SAME` exports
  as-is, `REARRANGED` re-grids exactly onto the reference before exporting
  (layer/label-preserving for every layer representation — shared, separate,
  or mixed; caller's node untouched), `FOREIGN` raises without writing; the
  written file is then re-read and re-classified, deleting it on any
  post-write mismatch, including a strict per-segment check: any source
  segment with voxels that has no voxeled counterpart in the written file
  (matched by name) also deletes the file and raises, naming the lost
  segment(s). Nothing breaks on upgrade: `reference_volume=` still works —
  passing it at all (even `None`) emits a `DeprecationWarning` plus a
  `[SlicerHelper] WARNING` line in the Slicer console, then runs the old
  in-scene check before exporting; with `conform_to` also passed, only
  `conform_to` applies. `assert_segmentation_matches_volume` stays public as an
  in-scene foreign-grid check, but it is not the export guard. **Downstream
  migration:** replace `export_segmentation(name, path, reference_volume=<node>)`
  with `export_segmentation(name, path, conform_to=<volume file path>)`.

### Fixed

- **The generated `alembic.ini` example works with multiple version directories.**
  Existing projects must edit their own file to use the example. Put
  `version_path_separator = os` on a line by itself and change both
  `%%(here)s` placeholders in `version_locations` to `%(here)s`. Use
  `%(here)s/alembic/versions` for the third directory so it works outside
  the project. Separate directories with a colon on POSIX or a semicolon
  on Windows, adjusting them if you move the file between platforms.
- **Framed scripts keep stdout for their own output.** The `@script` frame no
  longer writes to stdout: its run epilogue (the tally summary with recorded
  failures and the `DRY-RUN` rerun hint), `ctx.would()` dry-run lines and the
  `ctx.confirm()` refusal notice now go to stderr, so a framed script whose
  stdout is piped or redirected (a roster or export stream) carries only what
  the script itself prints. The terminal view is unchanged. **Downstream:** to
  keep or page a dry-run plan redirect stderr (`script.py &> plan.txt`,
  `script.py 2>&1 | less`); tests that assert would-lines or the summary on
  `capsys.readouterr().out` must read `.err`, and negative assertions such as
  `not in out` should check both streams (#722).
- **An open `/api/events` stream no longer holds a pooled DB connection.**
  `get_async_session` checks out a connection eagerly and FastAPI released `yield`
  dependencies only after the response ended, so every open SSE stream pinned one of the
  20 pool connections — and on PostgreSQL an idle-in-transaction `AccessShareLock` on
  `access_token`, `user` and the role tables — until the client disconnected; twenty open
  tabs starved the rest of the API. The request session now ends with the path operation
  function (#673).
- **`Image.on_disk_dtype` answers only from a header the image itself read.**
  An image built with `Image(template=...)` — every `reindex_to()` and
  set-operation result — inherited the template's NRRD header and reported
  the template's on-disk dtype (or `None`) for a file it was never read
  from, while a NIfTI-derived image already raised. The property now raises
  `ImageError` until the image has read a file of its own; reads, `save()`
  and the conform dtype guard behave as before (#531).
- **The fail-reason box gets the shared textarea sizing.** The "Mark as
  Failed" reason field carried the generic `form-input` class, so it missed
  the `min-height: 100px` and vertical-only resize that `.form-textarea`
  adds; the status-override dropdown on the record page was likewise the
  only raw `<select>` without `form-select`. Both now carry their
  element-specific class — the dropdown renders exactly as before (#839).
- **`clarinet quality init` writes the same files on every host.** The payload
  was read with universal newlines but written with the platform default, so
  Windows Python turned every LF into CRLF: a project scaffolded there got a
  `Makefile`, `mypy.ini` and `.ruff.toml` that differed from a Linux scaffold
  on every line, `clarinet quality update` run from another OS rewrote whole
  files, and `make help` printed stray carriage returns on Linux. The quality,
  agent-docs and `deploy systemd` writers now write UTF-8 with LF. A project
  scaffolded on Windows before this fix gets LF files from one
  `clarinet quality update` (#831).
- **`LayeredSegmentation.read_header` rejects a non-4-D NRRD with
  `ImageReadError`.** Fed a 3-D volume — the job of `Image.read_nrrd` — the
  4-D layered reader escaped with a bare `IndexError` or numpy `ValueError`
  from the shared grid resolver, or with a `declare_nrrd_space` hint that
  does not apply, and a 5-D header was silently read as 4-D with its last
  axis dropped. The header arity is now checked before any geometry is
  resolved, and the error names `Image.read_nrrd` (#584).
- **Uppercase image extensions are read like their lowercase twins.** `Image.read`,
  `Image.read_slice`, `read_grid`, `conform_seg_to_grid` and `is_conform_repairable`
  match `.nii` / `.nii.gz` / `.nrrd` case-insensitively, so `MASK.NRRD` or `CT.NII.GZ`
  no longer raise "Unsupported file extension", and a 4-D `.SEG.NRRD` takes the
  layer-preserving repair path instead of being misclassified. Before, a
  grid-conformance declaration whose pattern used an uppercase extension passed
  config-load validation (`validate_grid_conformance` already matched
  case-insensitively) and then failed every submission with a 409 `GRID_MISMATCH`
  blaming the extension. Unsupported extensions are still rejected, and the error
  text keeps the suffix exactly as written on disk (#570).
- **An unresolvable grid-conformance declaration is a 409, not a 500.** A
  `grid_conform_to` pair declared at a level finer than the record's own, or
  bound as a collection (`multiple=True`), is rejected at config load — but a
  row that reached the database outside `RecordTypeCreate` had no runtime
  net: the submit-time OUTPUT guard let a bare `KeyError` escape as a generic
  500 on all four submit/data endpoints and on `validate-files`, and a
  collection surfaced as a 422 quoting an internal message with no `code`.
  Both shapes now take the guard's usual `409` with `code: GRID_MISMATCH`,
  naming the pair; `validate-files` reports them as a `grid_mismatch` error.
  `UnsafePathError` still propagates unchanged.
- **`FileRef` validates by keyword and reports bad input as a `ValidationError`.**
  The hand-written `FileRef.__init__` declared `file` positional-only, and
  pydantic calls `FileRef(**data)` on every validation path of a model with a
  custom `__init__` — so `FileRef.model_validate(...)`, the keyword form
  `FileRef(file=...)`, nested `RecordDef(files=[{...}])` dicts and
  `RecordDef.model_validate(rd.model_dump())` round-trips all raised a raw
  `TypeError: __init__() missing 1 required positional argument: 'file'`,
  even when the payload was merely invalid. `file` is now positional-or-keyword
  and defaults to the module's `_UNSET` sentinel, forwarded only when passed
  (the `FileDef.__init__` pattern), so a missing or mistyped file surfaces as
  a `ValidationError` with its field location; `FileRef(seg_mask, "input")`
  is unchanged (#508).
- **A 422 with a machine-readable `code` keeps its code in the SPA.** The
  frontend's 422 handling only recognised the field-errors envelope and
  reduced every other 422 to `ServerError(422, detail)`, so the INPUT
  grid-mismatch verdict (`code=GRID_MISMATCH`) and the malformed-patient-id
  rejection (`code=INVALID_PATIENT_IDENTIFIER`) lost their `code` and
  `metadata`, while the same codes on 409 arrived as `StructuredError`.
  Both now decode as `StructuredError` like any other `4xx` with a `code`;
  field-level errors and plain `{"detail"}` 422s are unchanged (#573).
- **The Slicer toolbar and the workflow graph follow the theme tokens.** Both
  surfaces hard-coded `white`, the graph nodes and edges kept the pre-redesign
  indigo / cyan / amber / violet / green palette, and the edge labels referenced a
  `--text-muted` token that was never defined, so the grey fallback always
  applied (4.3:1 on the canvas — under the 4.5:1 AA minimum for 11 px text).
  They now use `--surface`, the semantic washes and `--text-secondary`
  (6.1:1), so a themed install recolours them with the rest of the UI. The
  stylesheet also declares `color-scheme: light` on `:root`, so native
  controls, scrollbars and the canvas no longer follow a dark OS theme inside
  the light-only interface (#769).
- **Sub-path deployments read their own Slicer storage-path cookie.** The
  per-client storage path rode on one shared `clarinet_storage_path_client`
  cookie for every project on a host: the `Cookie` header carries no `Path`
  attribute, Starlette resolves same-name cookies last-wins, and browsers send
  longer-path cookies first — so a header-less form submit could hand a
  sub-path deployment the root project's value. The cookie name is now derived
  per deployment (`clarinet_storage_path_client` on root,
  `clarinet_storage_path_client_<hex of the base path>` under a sub-path), so
  each deployment reads its own cookie and the value no longer depends on
  cookie order. The frontend mirrors saves from path-scoped localStorage into
  the scoped cookie and re-syncs it at startup, so paths saved after #653
  migrate automatically with no manual re-save; the stale legacy cookie is
  expired at `Path={base_path}/` without touching the root `Path=/` cookie.
  Narrow pre-#653 case: a sub-path browser holding only the old unscoped
  cookie (no path-scoped localStorage) may show an empty Settings field once —
  save Settings once, mirroring the #653 advice to check Settings once per
  project (#654).
- **Confirm and fail prompts close on navigation.** Confirm delete/unassign/
  restart and fail-record modals no longer stay open after a route change
  (including browser Back), so confirming a stale prompt can no longer
  delete, unassign, or restart a different record or patient (#840).
- **Row Restart on `/records` now asks for confirmation.** The records-list
  Restart action opens the same confirmation as record-page Restart, and
  confirming runs the restart by the modal's stored `record_id` from a
  shared root-level handler that updates the cache and shows toasts even if
  you navigate away before the request finishes (#841).
- **UIDs nested in DICOM sequences are anonymized instead of leaking raw
  PACS identifiers.** `dicom-anonymizer` applies its rule tables to
  top-level tags only, so `ReferencedSeriesSequence` and per-frame
  functional groups kept raw `SeriesInstanceUID` / `ReferencedSOPInstanceUID`
  values, linking anonymized SEG and enhanced multi-frame objects back to
  raw instances, while the two `X/Z/U*` reference sequences were blanked
  into hollow, IOD-violating items. A recursive post-pass now remaps every
  `U`-table UID at any depth with the same salted hash — a nested reference
  equals the anonymized UID of its target — and `ReferencedImageSequence` /
  `SourceImageSequence` keep their items with remapped UIDs (no double
  hashing; `dicom-anonymizer` floored at `>=2.1.0` for its
  `base_rules_gen` hook). Deploying does not re-anonymize studies already
  marked done (the skip-guard still skips them), and a re-run produces the
  same top-level UIDs and disk paths — purge the leaked series (notably SEG
  and multi-frame objects sent to `anon_extra_pacs_nodes`) from the
  destination PACS before re-running, or the re-C-STORE of the same
  `SOPInstanceUID` may be rejected as a duplicate. Nested dates inside such
  sequences are not addressed (#735) — this fixes the nested-UID leak
  (#631).
- **A failed Quarto render now says why.** The error stored in the render's
  `status.json` and logged by the worker kept the first 2000 characters of
  quarto's output — for a multi-chapter book, the progress lines of its
  opening chapters — while quarto prints the failing traceback last, so the
  cause was lost. The message now carries the end of quarto's output (up to
  4000 characters trimmed to a line boundary, with terminal escape codes
  removed and carriage-return progress updates on separate lines) and, when
  text was omitted, a marker naming the dropped size and the complete log's
  path on the server: quarto now also writes its full output to
  `quarto.<format>.log` in the render directory (removed with it by
  `clarinet quarto cleanup`). A render that times out stops its process
  tree and reports the last lines quarto had written instead of nothing,
  and a render that left its output pipes empty falls back to that log.

### Security

- **Viewer launch URIs no longer expose an anonymized patient's real
  identifiers.** `GET /api/records/{id}/viewers` and
  `GET /api/records/{id}/viewers/{name}` built their Weasis, template and OHIF
  links from the raw record, so a non-superuser who holds the record type's
  role could read the real PatientID and SeriesInstanceUID straight from the
  URI; the OHIF link also paired the anonymized StudyInstanceUID with the
  original SeriesInstanceUID, a combination the DICOMweb cache rejects. The
  identifiers now come from the caller's masked record, so a URI carries
  exactly what `GET /api/records/{id}` returns to the same client. Callers
  who already see real identifiers — superusers and record types with
  `mask_patient_data=False` — now get a consistent real study/series pair
  instead of the mixed one, and each opted-out request is audit-logged like
  the record itself (#644).
- **`ClarinetClient(log_requests=True)` logs metadata only.** The per-request
  DEBUG lines no longer carry request or response bodies or the raw URL. They
  show the method, the route with every non-static path segment masked as
  `{id}`, top-level JSON key names, query parameter names, the status and the
  response size. Bodies held `patient_id` filters and record payloads, and the
  login form put the password on the log record, where `scrub_sensitive` does
  not reach (#482).
- **Security floors are raised to the first patched releases of the current
  Dependabot advisories.** `aiohttp` rises to `>=3.14.4`, `mako` to `>=1.4.2`,
  `pillow` to `>=13.0.0`, `pyjwt` to `>=2.15.0` and `tornado` to `>=6.6.1`, and
  three more runtime transitive dependencies get a floor as a base dependency:
  `certifi>=2026.10.18`, `dnspython>=2.9.2` and `multidict>=6.9.1`. The
  dev/docs-only ones (`urllib3>=2.8.0`, `werkzeug>=3.1.9`,
  `graphql-core>=3.2.12`) are constrained in `[tool.uv]
  constraint-dependencies`, restored for that purpose, and `black` rises to
  `>=26.10.1` in the dev group. In the lock, `yarl` moves to 1.25.1, as
  aiohttp 3.14.5 requires; it gets no floor of its own. Pillow 13 changes a
  few edge cases (saving I-mode images as PNG, `ImageColor.getcolor()` for
  `RGBa`/`La`, duplicate TIFF tags) and removes some private or little-used
  APIs; Clarinet does not import PIL, so only a downstream project that
  imports it is affected. A downstream environment pinned below any of the
  new floors no longer resolves until it upgrades.
- **The general API no longer caches authenticated users.** Every route outside
  `/dicom-web` checks the session and the `X-Internal-Token` admin row against
  the database on each request, so a revoked, limit-evicted or deactivated
  session and a removed role take effect on the next request — no code path has
  to remember to evict a cache any more (#650, #660), and `clarinet session
  revoke-user` / `clarinet admin reset-password` reach the API at once.
  `/dicom-web`, where OHIF sends a request per frame, keeps a TTL-only cache: a
  session cookie that passed is reused for `session_cache_ttl_seconds` (30 s;
  `0` disables) and never evicted early, so image access outlives a revocation,
  deactivation, role removal, expiry or idle timeout by up to that long. Session activity (`last_accessed`)
  is written at most every
  `min(60 s, max(idle_timeout − session_cache_ttl_seconds, 0) / 2)` (60 s with
  the idle timeout off; the TTL comes out of the idle budget so an image-only
  session is not logged out under a short idle timeout while the TTL stays below
  it, #680) as a plain
  `UPDATE`, so a session deleted mid-request no longer turns that request into
  a 500 (#665).
- **The nginx authz cache for the external DICOMweb backend is keyed on the
  client IP as well.** The reference `auth_request` cache in
  `docs/orthanc-dicomweb-proxy.md` keyed its verdict on the session cookie alone, so
  with `session_ip_check` on a cookie replayed from another address was served the
  owner's warm cached 200 for as long as the owner kept viewing — the IP check only ran
  on a cache miss. The documented `proxy_cache_key` is now
  `{base_path}:$cookie_clarinet_session|$remote_addr`, the same (cookie, client IP)
  pair the builtin `/dicom-web` cache uses. Deployments that copied the snippet must
  add `|$remote_addr` to `proxy_cache_key` and reload nginx; behind a load balancer,
  configure the realip module first (#679).
- **Changing a password logs out the user's existing sessions.** `PUT
  /api/user/{id}` with a `password` and `clarinet admin reset-password` rehashed
  the password but left every session valid, so a reset never locked out
  whoever held the old one. Both now revoke all of the user's sessions —
  including the caller's own when admins change their own password (#651).
- **Deactivating or deleting the admin ends `X-Internal-Token` access at once.**
  The service token resolves to the admin row, which was cached for 5 minutes
  and never invalidated, so a deactivated, demoted or deleted admin kept full
  service-token superuser access until the TTL ran out. The service token now
  re-reads the admin row on every request (#600).
- **Failed logins and `X-Internal-Token` guesses are throttled.** Login had no
  rate limit or lockout, and the service token — derived from `admin_password`,
  accepted on every endpoint — was a second, cheaper oracle for the same secret.
  Failures are now counted per account-and-client-IP and per client IP in a
  fixed window (the account counter is scoped to the IP so a peer who knows an
  email cannot lock its owner out from the owner's own machine):
  past `login_max_failures_per_account` (5) or `login_max_failures_per_ip` (20)
  `POST /api/auth/login` answers **429** with `Retry-After` for the rest of
  `login_lockout_minutes` (15; `0` disables), even for the correct password. A
  wrong service token spends the same per-IP budget and a locked IP has the
  header ignored; loopback is exempt on that path. Counters are in-memory and
  reset on API restart. Behind a proxy on another host, set
  `FORWARDED_ALLOW_IPS` to that proxy's IP (never `*`) so clients are told apart.
- `PATCH /api/records/{id}` now requires mutation rights on the record
  (`MutableRecordDep`: superuser, assigned user, unassigned record, or a
  `shared_editing` type) and masks patient data in the response like every
  other record endpoint. Before, any authenticated user could send an
  empty-body PATCH for an arbitrary record id and receive its unmasked
  identifiers; a role-holder now gets **403** on records assigned to someone
  else. Closes #555.
- **Two more endpoints of that class.** `POST /api/slicer/records/{id}/open`
  and `/validate` loaded any record by id behind "authenticated" alone, built
  its Slicer context (patient identifiers, file paths) and pushed it to a
  Slicer at the *caller's* IP; they now use `AuthorizedRecordDep` like
  `GET /api/records/{id}`. `POST /api/records` let any authenticated account —
  a role-less one included — create records of any type for any patient and
  answered with the patient's unmasked identity; creating now requires an admin
  (superuser or `admin` role) or the record type's role — a `role_name = NULL`
  type is admin-only — and the response is masked like every other record
  endpoint. `POST /api/records/{id}/invalidate` was the last record-returning
  handler that skipped masking and now masks too. The caller-visible change is
  described under Breaking.
- **A role-holder can no longer take a colleague's record.**
  `PATCH /api/records/{id}/user` checked only read access, so any holder of the
  type's role could re-target a record assigned to someone else — to themselves
  or anyone — and then pass the owner check of every `MutableRecordDep`
  endpoint. Assigning also forced `inwork`, so it re-opened finished records
  past their edit lock. A non-admin may now only claim for themselves an
  unassigned `pending`/`inwork` record (the frontend's auto-assign on opening a
  free record keeps working); anything else is **403**, and reassignment stays
  with admins. `POST /api/records/{id}/fail`, `/invalidate` and — per target
  record — `PATCH /api/records/bulk/status` had the same weak gate and now
  require `MutableRecordDep` rights. `MutableRecordDep` now lets any admin
  (superuser or `admin` role) past the owner check, not only superusers,
  matching what the frontend already offered them. Closes #620; closes the
  non-admin path of #629.
- `POST /api/records/{id}/check-files` now requires `MutableRecordDep` rights
  too. It writes — unblocks a `blocked` record (audited as the caller), stores
  checksums and output-file links, fires `on_file_change` flows — but only
  checked read access, so a role-holder could run it on a colleague's record.
  They now get **403**; pipelines and RecordFlow call it with the service
  token and are unaffected. An unassigned record — which a `blocked` one
  usually is — stays open to every role-holder, so the auto-unblock is not
  owner-only. `validate-files` stays the read-only report (#632).
- Rendered file paths are now confined to the record's working directory. A
  substituted value containing `/`, `\`, or NUL is rejected, and a value that
  is exactly `.` or `..` is rejected separately; the joined path is then
  checked for containment (plus a NUL-byte rejection, below). The join is
  otherwise containment *only* — it accepts
  a dot-leading basename, because a hidden file is not an escape and
  rejecting it would hard-fail the legitimate absent-placeholder renders
  described under Breaking. Closes #521.
- A `RecordFileLink.filename` row persisted with a traversal before this release
  is now refused at read time instead of being followed. No migration is needed —
  the guard is the remediation.
- A legacy `FileDefinition.pattern` that fails the path-safety validator is now
  skipped from `RecordType.file_registry` (logged as a WARNING, once per
  process per record-type/definition/pattern rather than once per request —
  the pattern is in the key because `sync_file_links` reassigns it in place)
  instead of nulling the
  entire registry for that record type. **Residual — read this before
  upgrading:** everything that reads `file_registry` simply stops seeing the
  definition, so the affected file loses six behaviours at once, not just the
  one previously listed here:
  1. the `required=True, role=INPUT` "missing file" gate stops firing, so a
     record can no longer be marked `blocked` for it;
  2. it is never checksummed, so its `RecordFileLink` is never created and the
     file stays untracked;
  3. file-change triggers stop firing — a RecordFlow
     `file(x).on_update().invalidate_all_records(...)` silently dies;
  4. `clear_output_files` and `delete_record_cascade` no longer collect it, so
     the file is **left on disk** after the record is deleted;
  5. `ctx.files.resolve("name")` in a pipeline task raises `KeyError`, which
     retries and lands in the DLQ;
  6. the single-file download endpoint 404s for it.

  A WARNING is therefore not cosmetic. **A `LIKE '%{data.%'` scan is necessary
  but no longer sufficient** — this release adds two further config-load
  rejections (unknown placeholder, degenerate worst-case render), and a stored
  row failing either is skipped with the same six consequences while matching
  no `{data.` pattern. Before release, validate *every* stored pattern rather
  than grepping for one shape:

  ```python
  # against a copy of the deployment's DB
  from clarinet.files import validate_file_pattern

  for name, pattern, multiple in rows:  # SELECT name, pattern, multiple FROM filedefinition
      try:
          validate_file_pattern(pattern, is_collection=multiple)
      except ValueError as exc:
          print(f"{name}: {pattern!r} — {exc}")
  ```

  Every line printed is a definition that will be dropped from
  `RecordType.file_registry` after the upgrade.
- A rendered name containing a NUL byte is now refused by the containment
  check itself. `os.path.normpath` and `Path.is_relative_to` are pure string
  operations and passed it through, and `Path.is_file()` answers `False` for
  such a path rather than raising — so a poisoned `RecordFileLink.filename`
  was indistinguishable from a missing file and went unreported. Reachable
  from the persisted-filename path, which has no value guard upstream of the
  join.
- A `clarinet_storage_path` that is not absolute, or that carries a `..`
  component, is now refused at path-resolution time. A trailing slash or a
  doubled separator stays legal — neither enables traversal, and a stored row
  may already hold one. This is deliberately narrower than full
  containment: the field is *by design* a root disjoint from
  `settings.storage_path` (an admin-only per-record storage-root override, not
  a subdirectory selector), so no containment check applies — a well-formed
  absolute path set by an admin, or already present in the database, is still
  honoured. This residual is accepted, not an oversight.
- **Three unauthenticated surfaces are closed.** `/ohif/*` joined the URL onto
  the OHIF directory without confining the result, and Starlette passes `..`
  through un-normalized, so `/ohif/%2e%2e/<file>` read anything the process can
  (settings with the admin password, patient DICOM); nginx normalizes the URL
  and masked it, a directly exposed port did not. CORS listed `"*"` with
  credentials allowed, which makes Starlette echo any `Origin` back — it is now
  off unless the new `cors_origins` setting (`CLARINET_CORS_ORIGINS`) lists
  exact origins (`"*"` and `"null"` are rejected); the SPA and OHIF are
  same-origin and need none. This stops another origin *reading* API responses
  and sending preflighted writes (JSON, PATCH, DELETE); a bodiless POST is a
  "simple request" and another app on the same site can still send one with
  the `SameSite=Lax` cookie — not closed here. `POST /api/pipelines/sync` wrote
  to the DB with no auth and now requires an admin. The caller-visible changes
  are described under Breaking.
- `clarinet ohif install` extracts the OHIF tarball with `filter="data"`, as the
  Quarto installer already did, so a malicious or compromised tarball (download
  or `--from-file`) can no longer write outside the temporary extraction dir: a
  `..` member, an escaping link or a special file aborts the install, and a
  leading `/` is stripped. Both `ohif install` and
  `quarto install` now report an unsafe or corrupt tarball as a logged error
  with exit code 1 instead of a traceback. Closes #604.
- **Security floors now ship in the wheel.** The floors for vulnerable transitive
  dependencies lived only in `[tool.uv] constraint-dependencies`, which binds
  this repo's `uv.lock` but is not written to the wheel's `Requires-Dist`, so a
  downstream install could still resolve the vulnerable releases. They are now
  base dependencies: `aiohttp>=3.14.3`, `anyio>=4.14.2`, `cryptography>=50.0.0`,
  `idna>=3.15`, `mako>=1.3.12`, `pillow>=12.3.0`, `pyjwt>=2.13.0`,
  `starlette>=1.3.1`, `tornado>=6.5.8`; `fastapi` rises to `>=0.133.0`, the first
  release that allows starlette 1.x. A downstream environment pinned below any
  of these no longer resolves until it upgrades.
- **`viewer_study_uids` / `viewer_series_uids` are masked.** Record masking
  rewrote `study_uid`, `series_uid` and the nested study/series but returned the
  viewer lists verbatim, so the raw StudyInstanceUIDs / SeriesInstanceUIDs a
  pipeline wrote there reached non-superusers on every record endpoint. A raw
  entry is now replaced by the anon UID of the matching study/series of the
  record's own patient, a known anon UID is kept, the record's own study/series
  follow its top-level `study_uid` / `series_uid` (raw until the study is
  anonymized), and anything else — not anonymized yet, unknown, another
  patient's raw UID — is dropped. Writing the lists is now admin-only (see
  Breaking): a user-written list would make the masked response reveal whether
  a study belongs to the record's patient. Closes #592.
- **`orjson` is replaced by `jiter` as the serializer behind
  `clarinet.utils.serialization`.** No orjson release through 3.13.0 fixes
  CVE-2026-120506 or CVE-2026-111186, heap overflows in `dumps()` (closing
  nested arrays, numbers after strings), and the maintainer shipped 3.12.0 and
  3.13.0 without a fix; Clarinet's runtime code only ever called `dumps()`
  (client request bodies, log sinks, DLQ payloads), so the two `loads()`
  advisories never applied. `jiter.dumps` writes the same bytes as orjson for
  log lines, UUIDs, naive datetimes, `date` and non-UTC offsets. Three wire
  differences. An aware UTC `datetime` becomes `2026-12-28T10:00:00Z` instead
  of `…+00:00`: client bodies carrying one change form, and so does record
  data submitted through the client, since it is stored as sent (the API
  parses both datetime forms into the same value). A `Decimal` becomes a JSON
  number instead of a string, so a `str`-typed API field rejects it. In client
  request bodies a non-finite float becomes the non-standard `NaN` / `Infinity`
  token instead of `null` — and record data rejects it on arrival.
  Non-finite floats: record data (every `/data` submit, update, prefill and
  `?status=failed` path plus `POST /records/`) rejects `NaN`/`Infinity` with
  **422** whose structured `errors` entries carry `code: "non_finite_float"`
  and the JSON Pointer `path`; `RecordType` `data_schema`/`ui_schema` also
  reject non-finite floats with 422 via Pydantic field validation (standard
  `detail` list, not `errors`). Python's JSON parser accepts `NaN`/`Infinity`
  tokens while PostgreSQL `JSONB`, browser `JSON.parse` and strict DLQ
  consumers reject them. DLQ payloads and JSON log lines keep `jiter`'s
  compact bytes for everything else but serialize non-finite floats/Decimals
  in failed task `args`/`kwargs` or context as `null` (as orjson did) and log
  a warning listing their JSON Pointer paths, so a DLQ message is always
  parseable and never silently lost.

### Added

- **Series-subset anonymization + multi-PACS C-STORE fan-out.**
  `AnonymizationService.anonymize_study(..., series_uids=[...])` restricts a run
  to an explicit series selection, with strict validation — empty / unknown /
  filter-excluded UIDs raise `AnonymizationFailedError` naming each offending
  UID. `AnonymizationOrchestrator.run` and `run_anonymization` pass
  `series_uids` through kwarg-only (never read from `msg.payload`). A subset
  run still persists the study-granular `anon_uid` but marks its Record data
  with `series_uids`, so the skip-guard treats it as not-done and a later
  whole-study run on the same record re-runs instead of being wrongly
  skipped. Separately, `settings.anon_extra_pacs_nodes` wires extra C-STORE
  destinations on every construction path (orchestrator/worker factory and
  the HTTP DI factory); per-node failure counts land in
  `AnonymizationResult.send_failed_by_node`, and the opt-in
  `settings.anon_fail_on_send_error` raises the new `AnonymizationSendError`
  before `study.anon_uid` persists.
- `find_records` (`ClarinetClient` and the pipeline sync wrapper) now logs a
  warning when a wide-scope call (no `series_uid`/`study_uid` filter) is
  truncated at the first cursor page, pointing the caller at `iter_records`.
- **RAM-lean `Image` reads (opt-in, additive).** `read`/`read_nifti`/`read_nrrd` take
  `load_data=False` (grid + `shape`/`has_data` from the header only — the #452 fix) and
  `dtype=` (cast once off-disk, no forced float64; `dtype=None` keeps float64 for
  filtering). New `read_slice()` (single 2-D slice), read-only `dataobj` proxy (NIfTI),
  and `unload()`/`close()`/context-manager for deterministic frees. `Segmentation`
  reads now route at uint8 (a mask never passes through float64 — observably identical).
- **`LayeredSegmentation`** — first-class 4-D overlapping-segment NRRD (Slicer format)
  over one shared 3-D grid: `from_layers().save()` (raw, Slicer-native interleaved 4-D,
  fill-in-place) and `read_header`/`read_layer`/`read_layer_slice`/`iter_layers`.
- **Opt-in correspondence engine in Slicer scripts + `SlicerHelper.detect_overlaps`.**
  `SlicerService.execute(..., include_correspondence=True)` prepends the image
  `correspondence/` engine (flattened from live source, numpy-only) into the script
  payload so it is callable inside Slicer; default `False` is unchanged. New
  non-destructive `SlicerHelper.detect_overlaps(seg_a, seg_b, *, resample=False)`
  returns one `{name_a, name_b, inter, size_a, size_b, dice, iou, centroid_distance_mm}`
  dict per overlapping segment pair (`[]` when disjoint or a source is empty), reusing
  the same reference-grid guards as `subtract_segmentations`; raises `SlicerHelperError`
  unless the bundle was included. Additive — no new dependency.
- **`clarinet.scripting` frame for downstream operational scripts.** New
  `@script` decorator + `ScriptCtx` (`from clarinet.scripting import script,
  ScriptCtx`) synthesize a single-command typer app with standard options
  `--commit`/`--limit`/`--yes`/`--api-base`, an `asyncio.run` bridge, tally
  summary, and exit codes (1 on recorded failures). Safe default: scripts are
  dry-run unless `--commit`. Lazy `ctx.client` builds a `ClarinetClient` from
  settings only when touched; the service token is never a CLI flag. `typer`
  becomes a hard dependency; a downstream-author doc page ships via
  `clarinet agent init/update`. Additive — no existing behavior changes.
- **Anonymization guide in the downstream agent-docs bundle.** `clarinet agent init|update`
  now installs `.claude/rules/clarinet/anonymization.md`: the `anonymize-study` RecordDef,
  wiring `anonymize_study_pipeline` into a flow, adding project fields via
  `run_anonymization(..., extra_record_data=...)`, the `record.data` success/skip/error
  branches, the skip-guard, the `anon_*` settings, and the `anon migrate-paths` /
  `anon scrub-db` operator commands. `workflows.md` § Built-in tasks gains
  `anonymize_study_pipeline` and `prefetch_dicom_web`, and now spells out that task-name
  collisions are on the **bare function name** (`{namespace}:{function_name}`, not
  module-qualified). The `research` project template ships the same doc.

### Improved

- Cross-flow imports now work in **both** sort directions (native module cache),
  and a flow file's `.call()` callbacks survive across a multi-file load — the
  per-file `call_function_registry.reset()` that erased earlier files' callbacks
  is fixed.

### Changed

- **Entity detail pages are quieter.** On the record and patient pages the
  Activity feed — and, for admins, the record's Workflow graph — now sit at
  the bottom, after the action buttons, collapsed until clicked; an expanded
  section stays open while a dialog comes and goes. The record page is
  titled by its record type instead of "Record Execution"; study and series
  pages by description, date and series number instead of the raw DICOM
  UID. The Patient card (study page) folds into the info card as patient
  link, name and anon ID (the anon ID still hidden in per-study
  anonymization); the Parent Study card (series page) becomes its Study and
  Patient rows. The study, series and patient pages drop their "Back to …"
  buttons (the record page keeps its contextual one) and the per-row "View"
  buttons (the id or date is the link); Delete Study / Delete Patient moved
  from the header to the bottom of the page, and the patient's PACS search
  lives in the Studies card header.
- **The record page's Activity feed is admin-only.** Regular users no longer
  see the section, and the page no longer requests the record's events and
  pipeline runs for them. The endpoints (`GET /api/records/{id}/events`,
  `/runs`) are unchanged and still answer to anyone with record access.
- Hard invalidation (`POST /records/{id}/invalidate`, RecordFlow
  `invalidate_records()`) now always fires `on_status("pending")` flows —
  even when the record was already `pending`. Previously an already-pending
  record was reset silently and its flows never re-ran, so stale prefills
  survived re-invalidation. Downstream impact: every action reachable from
  `on_status("pending")` (and from flows without a status trigger) must be
  idempotent — it re-runs on every hard re-invalidation.
- The RecordFlow engine cuts invalidation cycles at runtime: a record whose
  flows are already dispatching in the current cascade is still invalidated,
  but its flows are skipped with an `Invalidation cycle detected` ERROR log.
  Mutually-invalidating flows remain a configuration error.
- `mode` on the invalidate endpoint and in `InvalidateRecordsAction` is now
  validated as `"hard" | "soft"` — a typo returns 422 / fails at flow
  definition instead of silently behaving like soft mode.
- `GET /api/pipelines/runs` now advertises a `[1, 2147483647]` (int32) bound on
  the `record_id` query filter — an out-of-range value returns 422 at the API
  boundary instead of reaching PostgreSQL as a `NumericValueOutOfRange`.
- Default `project_description` changed from `"Medical Imaging Framework"` to
  `"Imaging Research Framework"`, matching the framework's domain-agnostic
  framing (docs, agent rules, and the bundled demo no longer assume a medical
  use case). Projects that set `project_description` explicitly are unaffected.

### Fixed

- **Pipeline runs lists have a total order.** Run lists order by
  `started_at DESC, id DESC`, so offset paging no longer repeats or skips
  runs that share a start time.
- **The users list is no longer truncated at 100.** The admin users request
  asks for the API's 1000-row cap.
- **Keyset paging on `changed_at` ties works on SQLite.** Stored timestamps
  without fractional seconds (`CURRENT_TIMESTAMP` defaults) no longer compare
  as a string prefix of a microsecond cursor literal, so a page after a second
  with many records cannot repeat the same page forever.
- **Fresh installs no longer crash at startup on SQLAlchemy 2.1.** Clarinet
  now depends on `sqlalchemy[asyncio]`. SQLAlchemy 2.1 ships greenlet only
  under that extra and sqlmodel asks for plain SQLAlchemy, so every install
  resolved outside `uv.lock` — the offline dependency bundle for the VM
  deploy, a downstream app's fresh venv — landed without greenlet and the
  `clarinet` CLI died at its first import of `sqlalchemy.ext.asyncio`:
  `db init`, `ohif install` and `quarto install` failed during the deploy,
  and the API answered 502 behind nginx. Lock-based installs are unchanged.
  A `dist/deps` wheel cache downloaded from a pre-fix wheel has no greenlet
  wheel (SQLAlchemy 2.1 does not ask for it), and the cache is reused as long
  as its `.extras` marker matches, so the next offline VM deploy fails at
  `pip install --no-index`: delete the cache or re-run `make build-deps`
  first (#734).
- **JSON responses no longer raise a FastAPI deprecation warning.** The app set
  `ORJSONResponse` as its default response class, and FastAPI deprecates that
  class in every version Clarinet accepts (0.133 and later), so each response
  rendered through it raised a `FastAPIDeprecationWarning` — printed once per
  process, and pointing at `fastapi/routing.py` rather than at the app. The app
  now keeps the FastAPI default, which serializes typed routes straight from
  Pydantic to JSON bytes instead of model → dict → orjson. Response bodies are
  byte-identical, with one exception: an integer beyond 64 bits inside a
  free-form `Any` field (such as record data) no longer fails the whole
  response with a 500 and is returned as a JSON number, which JavaScript
  readers read with lost precision above 2^53. A project route without a
  response model no longer has its return value rendered by orjson: UUID,
  datetime and enum values are handled the same way, while a NaN or Infinity
  float now fails the response instead of being written as `null`.
- **`clarinet quarto new` no longer fails on the default Quarto 1.4.557.**
  Generating the default `reference.docx` (no `--from-docx`, none in the
  reports folder yet) exited 1 with `pandoc produced no output`: that Quarto's
  `quarto pandoc` sends the docx to stderr, corrupted, instead of stdout.
  Pandoc now writes the file itself (`-o`), and the result replaces
  `reference.docx` only once it validates as a docx, so a failed run no longer
  leaves a file the next `quarto new` would reuse (#684).
- **The New record form's parent picker offers every record of the patient you
  can see.**
  It listed only records of the selected study, and only those the browser
  happened to have cached, so a parent on another study (a control-MRI form
  whose parent is the pre-ablation MRI) or at patient level could never be
  picked, and on `/records/new` the list was often empty. The form now loads
  the patient's records from `POST /records/find` and groups them: this study,
  patient level, then each other study newest first; each option shows the
  record type's label, the series for series-level records, and the status.
  Switching the patient also clears a parent picked for the previous one,
  which was otherwise submitted with the new patient.
- **Migrations autogenerated on SQLite now apply on PostgreSQL.** The
  generated `alembic/env.py` had no `render_item` hook, so autogenerate compiled
  the models' dialect-aware boolean `server_default`s (`sql_expression.true()` /
  `.false()`) with the database it was connected to — on SQLite, the scaffold
  default, that baked `sa.text('1')` / `sa.text('0')` into the migration, and
  PostgreSQL rejected `BOOLEAN DEFAULT 0` with `DatatypeMismatch`, in the initial
  `CREATE TABLE` as in every later `ADD COLUMN`. `clarinet init-migrations` now
  writes an `env.py` that passes `clarinet.utils.migrations.render_item`, which
  renders them as `sa.true()` / `sa.false()` — compiled by whichever database
  applies the migration (#450). **Downstream migration:** `env.py` is only
  written when missing, so an existing project adds
  `from clarinet.utils.migrations import render_item` and passes
  `render_item=render_item` to `context.configure(...)` in
  `run_migrations_online()`; `clarinet init-migrations` and
  `clarinet db migrate create` warn while it is missing. In migrations already
  generated on SQLite, replace
  `server_default=sa.text('0')` / `sa.text('1')` on `sa.Boolean()` columns with
  `sa.false()` / `sa.true()` before running them on PostgreSQL — editing an
  applied revision is safe, Alembic tracks revision ids, not file contents. The
  hand edit to `env.py` is superseded by the `run_env()` shim (the
  `alembic/env.py` entry below).
- **`clarinet db migrate create` on SQLite no longer emits a migration that
  cannot be applied.** Five UUID columns (`user.id`, `userroleslink.user_id`,
  `record.user_id`, `record_event.actor_id`, `access_token.user_id`) used
  PostgreSQL's `UUID` type; SQLite reflects that declared name as `NUMERIC`, so
  every autogenerate emitted five `alter_column` ops SQLite rejects (#655).
  They now use the portable `sqlalchemy.Uuid`: PostgreSQL DDL is unchanged
  (`UUID`), SQLite gets `CHAR(32)`. **Downstream migration:** none on
  PostgreSQL. A SQLite database created before this release still declares
  `UUID`: once its `alembic/env.py` is the `run_env()` shim (entry below), its
  next autogenerated revision rebuilds the five columns in batch mode without
  data loss — apply it. Its generated `downgrade()` starts with
  `raise NotImplementedError`; keep it: converting the columns back to the
  reflected `NUMERIC` keeps only each hex UUID's leading numeric prefix
  (`3fa85f…` → 3, `abcdef…` → 0): with several users two ids usually collapse
  to the same number and the rebuild aborts on a UNIQUE constraint, otherwise
  every id is silently corrupted. With an older
  `env.py` the five `alter_column` ops recur in every autogenerated revision
  and SQLite rejects them, so switch to the shim first.
- **`func.now()` server defaults are rendered portably.** Autogenerated on
  PostgreSQL they landed as `sa.text('now()')`, which SQLite rejects;
  `render_item` now writes `sa.func.now()`, compiled by whichever database
  applies the migration (`record.changed_at`, `record_event.occurred_at`,
  `pipeline_task_run.created_at` / `updated_at`). **Downstream migration:**
  none; a revision generated on PostgreSQL that must also run on SQLite
  replaces `server_default=sa.text('now()')` with `server_default=sa.func.now()`
  and, if it adds the column to an existing table, moves that `add_column`
  into `with op.batch_alter_table(...) as batch_op:` — SQLite rejects
  `ADD COLUMN` with a non-constant default on a populated table, and only the
  batch form rebuilds it instead (revisions generated through `run_env()`
  already are).
- **`alembic/env.py` now delegates to the framework.** `clarinet init-migrations`
  writes a short `env.py` that calls `clarinet.utils.migrations.run_env()`,
  so env-level fixes ship with the package instead of as hand edits. `run_env()`
  sets `compare_type=True` (the floor is now `alembic>=1.12`) and
  `render_as_batch=True` — added columns and type, nullability
  and index changes render as batch operations: plain `ALTER`s on
  PostgreSQL, table rebuilds on SQLite where needed (it has no `ALTER COLUMN`) — so a
  revision applies on both, whichever database generated it (#655).
  Foreign-key and unique-constraint changes still need a hand-written step,
  because the framework's constraints are unnamed, and offline `--sql` output
  cannot include a SQLite table rebuild (it needs reflection). A project that
  needs other `context.configure()` options passes them as keyword arguments,
  e.g. `run_env(include_object=...)`, instead of forking `env.py`.
  **Downstream migration:**
  replace `alembic/env.py` with the shim below, keeping any project model
  imports above the `run_env()` call; `clarinet init-migrations` and
  `clarinet db migrate create` warn until you do. Already-generated revisions
  are unaffected. The generated file is the same code plus a docstring.

  ```python
  import sys
  from pathlib import Path

  sys.path.insert(0, str(Path(__file__).parent.parent))

  from clarinet.utils.migrations import run_env  # noqa: E402

  run_env()
  ```
- **Projects deployed under sub-paths of one host no longer share browser
  settings.** localStorage is per-origin, so `/nir_liver`, `/rtk_lung_seg`, …
  all read and wrote the same `clarinet:*` keys: the Slicer storage path saved
  in one project was sent to every other, along with records-list filters and
  home-page group state. Keys are now prefixed `clarinet{root_url}:`; root
  deploys keep `clarinet:` and are unaffected. After upgrading, sub-path
  projects start with fresh filters and group state once; the Settings page
  picks the storage path up from the per-project cookie — check it once per
  project, since a value saved while the leak was live may belong to another
  project.
- **Projects deployed under sub-paths of one host no longer log each other
  out.** Every project set `clarinet_session; Path=/`, so logging in to one
  overwrote the session of every other. The cookie is now `Path={root_url}`;
  login and logout also expire the old `Path=/` cookie, which would otherwise
  shadow the scoped one. The cookie name is unchanged. **Upgrade notes:**
  upgrade every project on a host together — one still on an older release keeps
  setting `Path=/` and logs the others out; users log in once more per project.
  In nginx, give each project its own authz location (`{base_path}/_clarinet_authz`) and namespace its cache key,
  `proxy_cache_key {base_path}:$cookie_clarinet_session|$remote_addr;` (see
  `docs/orthanc-dicomweb-proxy.md`). A root deploy (`root_url=""`) on the same
  host as sub-path projects still collides; give it its own `cookie_name`.
- The patient, study, series and record-type info cards lay out as a
  label/value grid, as the record page always did — every label used to
  stack above its value (the grid rule only matched a `<dl>` nested inside
  `.record-metadata`). On phones they stack to one column like the record
  page.
- The workflow graph hint (record page, admin Workflow page) says
  Ctrl+scroll to zoom — a plain wheel scrolls the page, as intended.
- **`dicom_max_concurrent_associations` now caps the worker too.** The cap
  lives in each process's memory and only the API lifespan installed it, so
  `clarinet worker` — which runs the DICOM pipeline tasks — opened associations
  without limit. Both now call `clarinet.services.dicom.install_association_cap()`
  at startup, so the worker drops from unlimited to 8 concurrent associations
  by default; raise the setting if worker retrieve throughput falls. The limit
  is per process, not fleet-wide: the API plus N workers can hold (N+1) × the
  setting at once. A value below 1 is now rejected when settings load (#551).
- **A short DICOM retrieve is no longer cached or converted as a whole one.**
  Every consumer of `RetrieveResult` checked only `num_completed == 0`, so a
  C-MOVE that timed out part-way (`status="timeout"`) — or a C-GET whose SOP
  class got no presentation context (`num_failed > 0` under `warning_0xb000`) —
  was cached, prefetched or converted as complete, and OHIF showed the study
  short with no error. `retrieve_is_complete()` (exported from
  `clarinet.services.dicom`) now decides: `ensure_series_cached` raises and
  `convert_series_to_nifti` refuses to convert. `ensure_study_cached` keeps the
  series whose arrivals reach their C-FIND instance count
  (`series_instance_counts()`, passed as the new optional `expected_counts=`)
  and retrieves every requested series the study retrieve left out — short, or
  never sent — on its own, raising if that is short too: WADO-RS study metadata
  and the preload widget (`POST /dicom-web/preload`, now ending on `error`, not
  `ready`) report the failure instead of serving a short series.
  `prefetch_dicom_web` publishes only the series that arrived whole, then
  **fails** naming the rest — including per-series retrieves that return
  nothing, which used to log an error and succeed — so its retry fetches only
  them; a study that cannot be retrieved whole now shows up as failed task runs
  (and a DLQ entry once retries run out). A series the PACS *refuses* outright
  (`retrieve_was_refused()`: nothing arrived, every instance failed — X-Ray
  Radiation Dose SR on c-get, Siemens CSA Non-Image in either mode) can never
  arrive, so the viewer is served the study without it and prefetch skips it
  once a per-series run sees it, both with a warning;
  `ensure_series_cached` raises `SeriesRefusedError` for it. A PACS that omits
  the C-MOVE sub-operation counters on pending responses makes dimsechord
  report `timeout` on complete retrieves, which now fail `ensure_series_cached`
  and `convert_series_to_nifti`; the paths with a C-FIND count compensate, the
  rest needs a dimsechord fix (#538).
- **A file's changed `pattern`, `description` or `multiple` now reaches the
  database on reconcile.** The config reconciler's file-link diff compared only
  some of a file definition's fields, so a change to one of these three alone
  reconciled as `unchanged` and the stored row kept the old value until some
  other change on a type binding the file forced a sync. The diff now compares
  every row-level and binding field (#565).
- **Concurrent requests no longer overwrite each other's error `detail`.**
  `CustomHTTPException.with_context` set `detail` on the shared module-level
  exceptions (`CONFLICT`, `NOT_FOUND`, …) and returned them, so two requests
  raising the same status could swap messages before the response was sent —
  turning, for example, a recoverable "already finished" 409 into one a client
  treats as fatal. It now returns a new exception and leaves the shared ones
  untouched (#548).
- **A failed Slicer open no longer leaves the previous record's id behind.**
  The record id stored in Slicer survives `mrmlScene.Clear(0)` and was only
  re-set at the end of the open script, so an open that failed part-way left
  the previous record's id guarding a cleared or half-loaded scene, and
  validating that record passed the record-mismatch guard. The pre-open scene
  reset now drops the id first; validating after a failed open fails with
  "No record was opened" until the record is reopened (#608).
- **Anonymization keeps one `FrameOfReferenceUID` per series.** Only Study,
  Series and SOP Instance UIDs were hashed; every other UID dicomanonymizer
  replaces got a fresh random value per instance, so each slice claimed its own
  frame of reference and viewers (OHIF MPR, scout lines) could not build a
  volume. All replaced UIDs now go through the salted hash — consistent across
  instances, runs and processes — except DICOM-standard `1.2.840.10008.*` UIDs
  (SOP classes inside replaced sequences), which are now kept (#505).
  **Operator note:** studies anonymized before this fix keep the broken
  per-instance values. A study with no `anonymize-study` Record re-runs by
  POSTing `/api/dicom/studies/{uid}/anonymize` again (raw mode has no
  skip-guard). A tracked study is skipped by the guard, and there is no HTTP/CLI
  switch: re-run from code via `run_anonymization(msg, ctx, series_uids=[...])`
  or `AnonymizationOrchestrator.run(..., series_uids=[...])`, listing every
  series the filter includes (an explicit list bypasses the guard; a
  filter-excluded UID raises). Keep `save_to_disk` on so `dcm_anon/` is
  rewritten. Study/Series/SOP anon UIDs are unchanged by the re-run, so first
  delete the anonymized study (`anon_study_uid`) on every destination PACS — one
  that does not overwrite existing instances (Orthanc's default) keeps the old
  copies — and `{storage_path}/dicomweb_cache/<anon_study_uid>/`, which OHIF
  otherwise keeps serving until cache cleanup (restart the API or wait out the
  30-minute memory tier too).
- **Config errors from `reconcile_config` get the `STARTUP FAILED` banner.** An
  undefined role, an unconfigured viewer, an unregistered validator/hydrator or
  a cross-type shared-file mismatch raised a plain `ConfigurationError` /
  `RecordConstraintViolationError` past the lifespan's `ConfigLoadError`
  handler, aborting startup with a raw traceback and no structured critical
  log; both now become `StartupError(component="Config")`. In python config
  mode a `ValueError` from a `FileDef` reference or record-type validation
  likewise becomes `ConfigLoadError` instead of escaping raw (#566, #529).
- **Worker fingerprint check honours `api_verify_ssl`.** The startup diagnostic
  built its `ClarinetClient` without `verify_ssl`, so a self-signed deployment
  logged a spurious "Could not verify worker fingerprint" on every start (#588).
- **Per-node C-STORE failure counts accumulate.** Two anonymization destinations
  resolving to the same `aet@host:port` label overwrote each other's count,
  under-reporting `send_failed_by_node` and letting `anon_fail_on_send_error`
  miss a real failure (#493).
- **File checksum scan tolerates a concurrent delete.** `compute_file_checksum`
  returned `None` for a missing file but raised `FileNotFoundError` when the
  file vanished between the existence check and the read (#563).
- **Swallowed pipeline notification failures keep their traceback.**
  `logger.warning(..., exc_info=True)` is a stdlib idiom loguru ignores; the
  pipeline task wrapper now logs through loguru's exception path (#557).
- **Importing `clarinet.settings` no longer mutates the process locale.** The
  module called `locale.setlocale(LC_TIME, "en-US")` at import time; on
  Windows that succeeded (the C runtime accepts hyphenated tags) but left
  `LC_TIME` in a form CPython's `locale.py` cannot parse, so the next
  `locale.getlocale(LC_TIME)` call anywhere in the process — `_strptime` on
  `import pandas` inside a pipeline task, for one — raised
  `ValueError: unknown locale: en-US`. Nothing in clarinet uses
  locale-sensitive `strftime` codes, so the call is gone on every platform,
  along with the Windows skip on the pandera codegen test that hid the
  symptom (#451).
- **`ClarinetClient` owns an explicit httpx timeout, and transport errors
  name their exception.** The client built its `httpx.AsyncClient` without a
  `timeout`, so httpx's 5 s default governed every phase of every request; one
  `iter_records` page at `batch=500` crosses it on record types that serialize
  slowly, and the failure surfaced as a bare `HTTP error:` because
  `str(httpx.ReadTimeout(""))` is empty. The default is now
  `httpx.Timeout(60.0, connect=5.0)` (`clarinet.client.DEFAULT_TIMEOUT`),
  overridable per instance with the new `timeout=` keyword; `download_report`'s
  per-call `request_timeout` still wins. `ClarinetAPIError` wraps transport
  errors with `repr()`, e.g. `HTTP error: ReadTimeout('')` — anything matching
  the old message text should match on the class name instead (#586).
- **`PATCH /types/{name}` no longer answers with an empty `file_registry`
  after a successful sync.** `sync_file_links(clear_existing=True)` deleted the
  old `RecordTypeFileLink` rows with `session.delete()` and then reassigned
  `record_type.file_links`; the deleted links were still in the loaded
  collection, and their remove events — through pydantic's value-based
  `__eq__` on link models — knocked the freshly inserted links out of the new
  collection. The rows were right, but the response was served from that same
  identity-mapped object and carried `"file_registry": []` until the next
  request. In TOML mode the same stale object fed the background
  `export_record_type_to_toml`, so every such PATCH also rewrote `{name}.toml`
  without its `[[file_registry]]` tables. Links now go through the relationship
  itself (`delete-orphan` cascade), so the response and the export list the
  files just synced. `POST /types` was never affected (#567).
  **Operator note (TOML mode):** re-save (PATCH) any record type whose
  registry was edited through the API while this bug was live. The DB links
  survived restarts — an absent `file_registry` key leaves them untouched — but
  a fresh bootstrap from those TOML files would create the types without links.
- **`Files.resolve` no longer renders a collection**, which turned a *legal*
  `multiple=True` pattern into a 500. Collections are exempt from the
  config-load render rules on the grounds that they glob rather than render —
  but `resolve` had no `multiple` branch (unlike `checksums`), so
  `{study_uid}/x.dcm` on a patient-level record rendered to `/x.dcm` and raised
  `UnsafePathError`. `build_slicer_context` loops `resolve` over the whole
  registry catching `(KeyError, ValueError)`, and `UnsafePathError` is
  deliberately neither, so `POST /slicer/records/{id}/open` failed uncaught for
  every user of that record. `Files.resolve` now raises `ValueError` naming the
  definition and pointing at `Files.glob()`, and — because that list is not a
  fallback but a hard `ScriptArgumentError` (422) — the Slicer context loop
  skips collections before reaching it, so a record type declaring one opens
  normally. `Files.exists` branches to `glob` for a collection, and
  `RecordQuery.file_path` reports one as `PipelineStepError` rather than
  letting a bare `ValueError` escape to TaskIQ.
  **Downstream note:** project code that called `ctx.files.resolve(name)` on a
  `multiple=True` definition previously received a meaningless path (every
  placeholder substituted, e.g. `slice_.dcm`) and now gets a `ValueError`. Such
  a call was already broken — it can only have resolved to a file that does not
  exist — but it fails loudly now rather than silently. Use `ctx.files.glob()`
  for collections.
- The demo's anonymization wrapper (`examples/demo`) no longer shadows the built-in
  task. It was named `anonymize_study_pipeline`, and `@pipeline_task` derives
  `task_name` as `{namespace}:{function_name}` — not module-qualified — so it
  registered under the same key as the framework built-in and `register_task()`
  raised `PipelineConfigError`. The demo only escaped this because `have_dicom`
  defaults to `false`; draining its own `dicom` queue requires a worker with
  `have_dicom = true`, which imports the built-in and collides, so the example could
  not run the task it demonstrates. Renamed to `anonymize_study_with_type`. The
  underlying collision-by-bare-name design is tracked in #466.
- RecordFlow patient-scope context is no longer silently truncated at the first
  cursor page. `RecordFlowEngine._get_record_context` and the
  `call_registered_callable` pipeline task aggregated records via
  `find_records(patient_id=..., limit=1000)`, which returns only the first page —
  for a patient with >1000 records everything past it was dropped, skewing
  condition and action evaluation. Both now page through all records via
  `iter_records`.
- `get_study_hierarchy` no longer silently caps the study's records at the
  first 1000 — it aggregates every record via `iter_records`.
- Project-template agent docs (`.claude/rules/workflows.md`) no longer document
  the `FileResolver` API removed in 0.7.0 — the `ctx.files` section is re-synced
  with the canonical `Files` facade docs shipped by `clarinet agent init`.
- **DICOM→NIfTI slice-axis orientation from ground-truth `ImagePositionPatient`
  (#453).** `read_dicom_series` now recomputes the slice-axis sense and origin from
  the first/last file's `ImagePositionPatient`
  (`clarinet.services.image.orientation.ground_truth_slice_geometry`) before
  canonicalization, instead of trusting SimpleITK's `GetDirection()` sign. On long
  axial series with sub-mm spacing wobble SimpleITK could return a slice-axis sign
  inconsistent with GDCM file order, producing an anatomically flipped volume.
  Correctly-read series are byte-identical — only affected series change on
  re-conversion. New `is_volume_misoriented(volume_nifti, dicom_dir)` detection
  primitive backs the per-project migration (`clarinet/docs/migration-orientation-0.10.17.md`).
- Pipeline audit rows for patient-less tasks (e.g. Quarto report renders) are no
  longer lost. `PipelineMessage` declares `patient_id`/`study_uid` as required
  `str`, so patient-less tasks carry `""` sentinels; `AuditMiddleware` forwarded
  them verbatim, the `''` patient id violated the patient FK, and the audit POST
  failed — no run row (the task itself was unaffected). The middleware now sends
  `NULL` for absent patient/study/series ids and `PipelineTaskRunCreate`
  re-normalizes `''` → `NULL` at the API boundary (covers stale workers
  mid-rolling-upgrade); the `GET /api/pipelines/runs` `patient_id` filter now
  treats `''` as absent. The empty patient-id path needs no backfill — those
  inserts always failed on the FK — but `''` `study_uid`/`series_uid` values
  from patient-level dispatches did insert historically: downstream projects
  should normalize legacy rows (`UPDATE pipeline_task_run SET study_uid = NULL
  WHERE study_uid = ''`, same for `series_uid`). A prod DB that dropped the
  patient FK as a stopgap must also normalize `''` patient ids before
  re-adding it.
- **Conform-on-export re-grids per layer; shared-layer segmentations
  preserved (#500).** `export_segmentation(conform_to=...)`'s `REARRANGED`
  repair previously read each segment through
  `arrayFromSegmentBinaryLabelmap`, which returns all-zero voxels for
  segments stored in a shared binary-labelmap layer — the normal
  representation of a loaded `.seg.nrrd` with non-overlapping segments — so a
  shared-layer (or mixed shared+separate) source lost some or all of its
  segments' voxels on conform-export, and custom label values did not
  survive even when voxels did. The repair now groups segments by their
  shared labelmap layer, resamples each layer's multi-label image onto the
  reference grid in one shot (nearest-neighbor — exact for the REARRANGED
  signed-permutation relation), and imports it via
  `ImportLabelmapToSegmentationNode`, which bakes each segment's label value
  into its own voxels; names and colors are restored by matching the baked
  value back to the source. This preserves every segment's voxels and custom
  label values for any layer representation — shared, separate, or mixed.
  Imported segment ids may differ from the source's (not part of the
  conformance contract; validators match by name). The post-write guard also
  tightened: it now fails closed on any single segment's voxel loss (matched
  by name, duplicate names compared by count), not just total loss — a
  mixed-representation source that previously lost only its shared-layer
  segments silently now raises instead. A source whose segments are *all*
  voxel-less has no layer to import, so the re-grid materializes the
  reference extent as an all-zero labelmap; without it Slicer's writer emits
  a degenerate 1×1×1 file and the post-write grid check deletes it.
- The record-type edit UI no longer strips file-definition fields on save. The
  form round-tripped only part of `FileDefinitionRead`, and the backend treats
  a submitted `file_registry` as authoritative, so every save nulled
  `grid_conform_to`, `on_grid_mismatch` and `level` on the global
  `FileDefinition` row and reset `allow_path_collision` on the binding — in
  TOML mode the background export then persisted the loss to disk. All ten
  read fields now round-trip, pinned by a parity test against
  `FileDefinitionRead.model_fields`.
- An `on_grid_mismatch="conform"` repair no longer risks the original OUTPUT.
  The repair is written to a hidden sibling temp file, re-read and
  re-classified from disk, and only then atomically moved over the original —
  a repair that fails, or lands on a still-mismatched grid, now 409s with the
  original bytes intact instead of having already overwritten them in place.
  The temp file is unique per repair — two concurrent repairs of one record
  no longer share it — and is removed on any failure, not only an
  `ImageError`: an orphaned dotfile would otherwise be matched by `Path.glob`
  in any overlapping collection pattern on every check-files run.
- A `conform` repair on the update paths (`PATCH /records/{id}/data`,
  `PATCH /records/{id}/submit`) now syncs stored output checksums and fires
  file-change triggers. Only the POST paths ran the post-commit output sync,
  so a PATCH-triggered repair left `RecordFileLink.checksum` describing the
  pre-repair bytes and no downstream file flow ever saw the mutation.
- OUTPUT grid-mismatch 409s now carry both grids' summaries (shape, spacing,
  origin, direction), matching what the INPUT side already reported — the
  message previously named only the `RelationKind`.
- Config load now rejects two grid-conformance declarations it used to accept:
  a `grid_conform_to` pointing at a file that itself declares one (chains and
  cycles — enforcement order is undefined and a repaired reference silently
  invalidates its dependents), and an `on_grid_mismatch` set without a
  `grid_conform_to` (the action could never run). An INPUT file referencing an
  OUTPUT of the same RecordType is legal but now logs a `WARNING` — the record
  stays blocked until that OUTPUT exists.
- Two RecordTypes can no longer disagree about a shared file. A
  `FileDefinition` row is shared by every type binding it and was upserted
  once per type in config order, so a type that bound `seg` without the
  `grid_conform_to` another type declared left the row in whichever state
  reconciled last, flipped it on every restart and silently switched the
  guard off — the #499 hole in config form (the same last-write-wins already
  applied to `pattern`, `description`, `multiple` and `level`). Config load
  now rejects the disagreement before any DB write, naming the file, the
  fields and both types. `POST`/`PATCH /types` fill the row-level fields a
  file entry omits from the stored row before validating and writing, so a
  partial entry from one type can no longer null another type's declaration,
  and a type binding a guarded file without its reference is rejected with a
  409 instead of blocking its records at runtime. An explicit change through
  one type still rewrites the shared row for every binder — now logged as a
  `WARNING` naming the file, the changed fields and the other binders; in
  TOML mode only the edited type is re-exported, so the next startup rejects
  the disagreement until the other types' TOML files match (follow-up: #564,
  re-validate and re-export sibling types).
- **A non-admin keeps the picked task type and lands on the dashboard after
  each answer.**
  The "take a task" picker on the home page reset to the placeholder every
  time the page was remounted, and the claim → answer → back loop remounts
  it for every record, so a user working through a pool had to pick the same
  type again each time. The pick now lives in the browser's localStorage
  (swept on logout, like the worklist collapse state) and is restored on
  return; while the pool offers no task of that type, nothing is selected.
  The auto-return after a completing submit stayed on the record whenever the
  originating page was unknown — after a page refresh or on a direct link —
  leaving non-admins on a finished record; they now go to the dashboard, the
  only page they can take the next task from. Admins and edit-window
  re-submits of finished records are unchanged.

## 0.7.0 — Post-submit edit locking (RecordType.editable / edit_window_days)

### Added

- `RecordType.editable` (bool, default `true`) — when `false`, finished
  records of the type cannot be changed by non-superusers. Every API path
  that could alter a submitted answer returns 409: `PATCH /data`,
  `PATCH /submit`, any status change of a finished record (`PATCH /status`,
  `PATCH /bulk/status`), and hard invalidation (`POST /invalidate`).
  Superusers (including pipeline service tokens) and in-process service
  calls (RecordFlow triggers) bypass the lock. Enforcement lives in
  `RecordService` (`acting_user` parameter; `None` = trusted caller) and
  raises `RecordEditLockedError` → 409.
- `RecordType.edit_window_days` (int | null, default `null`) — bounds
  re-editing of finished records to N days after `finished_at`; `null`
  disables the limit, `0` locks immediately at submit. Applies only while
  `editable` is `true`.
- `RecordRead.is_editable` (computed) — server-side editability verdict;
  the frontend record form and Re-submit button now honor it (superusers
  still see the edit UI).
- Both flags are settable in TOML and Python config modes
  (`RecordDef(..., editable=False, edit_window_days=30)`).

### Notes

- Schema change: new columns `recordtype.editable` (NOT NULL, server
  default `true`) and `recordtype.edit_window_days` (nullable) —
  downstream projects must generate an Alembic migration
  (`make db-migration && make db-upgrade`).
- Defaults preserve current behavior; no action needed unless you want to
  lock answers after submission.

## 0.6.0 — Opt-in user_id inheritance from parent records

### Breaking

- `POST /api/records` no longer inherits `user_id` from the parent record
  unconditionally. Inheritance now requires the created record's type to
  have the new `RecordType.inherit_user_from_parent` flag enabled (and no
  explicit `user_id` in the payload). Downstream projects relying on the
  implicit behavior must set `inherit_user_from_parent = true` on the
  affected record types in their config.
- Schema change: new boolean column `recordtype.inherit_user_from_parent`
  (NOT NULL, server default `false`) — downstream projects must generate
  an alembic migration (`make db-migration && make db-upgrade`).

### Notes

- RecordFlow's `inherit_user` flag is unaffected — it inherits from the
  *triggering* record (a separate axis from parent inheritance).
- Parent existence validation and the inheritance decision moved from the
  router into `RecordService.create_record`.
- An inherited `user_id` is re-checked against `unique_per_user` (the
  route-level constraint check runs before inheritance and cannot see it);
  a duplicate now returns 409 `UNIQUE_PER_USER`.
- The flag is settable in both config modes: TOML and Python
  (`RecordDef(..., inherit_user_from_parent=True)`).

## 0.3.0 — Per-project queue namespacing

### Breaking

- Pipeline queue names now include the project namespace:
  `{settings.pipeline_task_namespace}.{default,gpu,dicom,dead_letter}`,
  where `pipeline_task_namespace` is normalized from `settings.project_name`.
  For the default `project_name = "Clarinet"` the queues remain
  `clarinet.default`/`.gpu`/`.dicom`/`.dead_letter` — backward compatible.
  Projects with a custom `project_name` now get isolated queues
  (e.g. `liver.default`, `liver.gpu`, ...).
- Removed module-level constants `DEFAULT_QUEUE`, `GPU_QUEUE`, `DICOM_QUEUE`,
  `DLQ_QUEUE` from `clarinet.services.pipeline.broker`.  Use the new
  `settings.default_queue_name`, `settings.gpu_queue_name`,
  `settings.dicom_queue_name`, `settings.dlq_queue_name` properties instead.
- Removed `extract_routing_key()` — routing keys now equal the full queue
  name, eliminating the suffix-based scheme that caused cross-project
  collisions on a shared exchange.
- `get_broker()` is preserved as a backward-compat shim equivalent to
  `get_broker_for(settings.default_queue_name)`.  New code should use
  `get_broker_for(queue_name)` (per-queue broker registry).

### Added

- `clarinet.services.pipeline.get_broker_for(queue_name)` — per-queue
  broker registry; tasks are bound to the broker for their declared queue
  at decoration time, so `task.kicker().kiq()` always publishes to the
  correct queue.  Closes the H0 routing bug where tasks like
  `anonymize_study_pipeline` did not reach `clarinet.dicom`.
- `clarinet.services.pipeline.get_all_brokers()` — snapshot of created
  brokers (used by API lifespan to start/stop them all).
- `clarinet.services.pipeline.is_registered(queue_name)` — public check
  for whether a broker for *queue_name* has been created.
- `clarinet.services.pipeline.reset_brokers()` — clears the broker
  registry; the caller is responsible for shutting brokers down first
  (otherwise the open AMQP connection leaks).
- `clarinet.services.pipeline.load_task_modules()` — promoted from the
  worker-private `_load_task_modules`; used by both the worker and the
  API lifespan.
- `Pipeline.step(task, queue=...)` now raises `PipelineConfigError` if the
  explicit queue conflicts with the task's bound queue
  (`task._pipeline_queue`).  Previously this was silently re-routed
  through the wrong broker.
- `PipelineChainMiddleware._dispatch_next_step` validates that the next
  step's queue matches the registered task's bound queue and emits a
  `chain_failure` to the DLQ on mismatch.

### Migration notes

- **Workers AND the API server must be restarted** after upgrading to
  pick up the new queue names.  The API now imports flow files at
  startup (so it can dispatch via the right per-queue broker) — any
  exception in a flow file now fails API startup as well as worker
  startup.  Make sure flow files are import-safe.
- Old queues (e.g. `clarinet.default` on a project whose `project_name`
  is not `"Clarinet"`) will remain in RabbitMQ with stale messages —
  drain or delete them via the Management UI.
- Downstream projects: replace
  `from clarinet.services.pipeline import DEFAULT_QUEUE` (and friends)
  with `from clarinet.settings import settings; settings.default_queue_name`
  (and friends).  Confirm `project_name` in `settings.toml` reflects the
  intended namespace.
