---
type: Subsystem
title: Imaging stack
description: How Clarinet talks to imaging systems — the async DICOM client against PACS, the DICOMweb proxy and its four-tier cache behind OHIF, and the HTTP integration with 3D Slicer.
tags: [dicom, pacs, dicomweb, ohif, slicer, imaging]
timestamp: 2026-07-24T18:17:36Z
---

Three integrations, each pointing at a different consumer of the same images.

```mermaid
flowchart LR
    PACS["PACS - Orthanc"]
    DC["DicomClient - dimsechord"] <--> PACS
    DW["DICOMweb proxy + cache"] --> DC
    OHIF["OHIF Viewer at /ohif"] --> DW
    SL["3D Slicer on the user's desktop"] <--> PACS
    API["Clarinet API"] --> SL
    API --> DC
```

## DICOM client

`clarinet/services/dicom/` — `DicomClient` is the async facade. The DIMSE core
beneath it (SCU, Storage SCP, presentation contexts, C-FIND result mapping) is
the [`dimsechord`](https://pypi.org/project/dimsechord/) package, shared with
other services that speak DICOM; the synchronous pynetdicom work crosses over
via `asyncio.to_thread()`. What stays in Clarinet is the retrieve-mode
dispatch, the SCP lifecycle, anonymization and the series filter.

- **Retrieve mode is a setting, not a call site.** `dicom_retrieve_mode`
  selects C-GET (default) or C-MOVE-to-self for every `get_*` call, so the same
  code works against a PACS that offers only one of them. The c-move path is
  delegated to dimsechord's `retrieve_via_move`, which registers a collect
  session on the Storage SCP, moves with `dicom_aet` as the destination, and
  takes the instance count from what actually arrived.
- **Which mode.** The 128-context association budget forces a choice. The C-GET
  SCU has to *propose* storage contexts, so it negotiates 26 curated classes (10
  image ones across their compressed transfer syntaxes, 16 non-image ones
  uncompressed); the Storage SCP only *accepts* — matching whatever the peer
  proposes — so it covers pynetdicom's 120 `StoragePresentationContexts` with
  every transfer syntax without spending the budget. c-get needs nothing from
  the network, but a class outside those 26 — X-Ray Radiation Dose SR, X-Ray
  Angiographic, Nuclear Medicine, Digital Mammography, Enhanced XA, Breast
  Tomosynthesis, the VL family — comes back as a short series rather than an
  error. c-move needs a route back and covers pynetdicom's 120 classes; a class
  outside those — private (Siemens CSA Non-Image) or a newer standard one
  (Radiopharmaceutical Radiation Dose SR) — is refused in both modes.
- **Short retrieves.** `num_completed` cannot tell a whole retrieve from a
  short one — a timed-out C-MOVE and a C-GET with failed sub-operations both
  return what did arrive. `retrieve_is_complete()` reads `status` and
  `num_failed` instead, and every cache, prefetch and conversion consumer checks
  it: a short series is never cached or converted, and a short study keeps only
  the series whose arrivals reach their C-FIND instance count — the rest are
  retrieved one series at a time. A series the peer *refuses* (nothing arrived,
  every instance failed: usually a SOP class this side cannot store) can never
  arrive, so the viewer is served the study without it, with a warning; prefetch
  skips it once a per-series run sees it, which needs C-FIND counts.
- `clarinet/services/dicom/scp.py` owns the Storage SCP singleton
  (`dimsechord.StorageSCP`). It accepts 120 storage classes with every transfer
  syntax, so a PACS may send compressed objects verbatim instead of failing
  sub-operations.
- **Listener ownership.** A port belongs to one process and the PACS routes
  C-MOVE by destination AET, so each retrieving process needs its own registered
  `(AET, port)`: `storage_scp_wanted()` decides for the API, a worker takes one
  only when asked (`clarinet worker --dicom AET:PORT`, or `dicom_scp_enabled=true`
  per process), and `dicom_scp_enabled=false` opts a process out. A collision
  names the port and the ways out rather than falling
  back to a port the PACS cannot route to — as a `StartupError` in the API, and
  as the same message on an `OSError` in the worker.
- dimsechord's SCU holds a global **`threading.Semaphore`** (not asyncio — it is
  acquired inside the `to_thread` worker) limiting concurrent associations
  across DICOMweb, anonymization and import; sized from
  `dicom_max_concurrent_associations` by `install_association_cap()`, which
  both the app lifespan and `run_worker` call. It is per process, not fleet-wide: the API plus N workers can
  hold (N+1) × the setting at once.
- `AssociationError` — an unreachable or refusing PACS — maps to 409 in
  `api/exception_handlers.py`, as it did before. Routers let it propagate.
- `store_instances_batch` sends many datasets over **one** association, versus
  `store_instance` which opens one per dataset. Anonymization uses it per series,
  fanning out to every destination node sequentially; one node's failure never
  aborts the rest.
- `SeriesFilter` drops non-image series (SR, KO, PR, tiny series) at import
  and/or anonymization time. Pure logic over a `SeriesFilterCriteria` DTO, so it
  works from both C-FIND results and DB models.

Connection settings live under `pacs_*` and `dicom_*` (env: `CLARINET_PACS_HOST`
and friends). The test PACS is Orthanc on `localhost:4242`, AET `ORTHANC`, with
its REST API on `:8042` (HTTP auth on the deploy VM, stock `orthanc:orthanc`).
Stock Orthanc answers C-FIND/C-GET from an unregistered AET with zero matches
rather than an error, so the DICOM tests register their calling AET and seed a
synthetic dataset themselves — see `require_test_pacs()` in `tests/utils/dicom.py`.

Anonymization, and the path contract that governs where anonymized files land,
are covered in [Files and the anonymized-path contract](./files-and-anonymization.md).

## DICOMweb proxy

`clarinet/services/dicomweb/` translates QIDO-RS and WADO-RS into C-FIND/C-GET
so OHIF can display images from a PACS that speaks only DICOM Q/R. OHIF is
served at `/ohif` and the proxy at `/dicom-web` — same origin, so session
cookies just work. This built-in proxy is one of two options: `dicomweb_backend`
defaults to `builtin`, but can be set to `external` to point OHIF at a real
DICOMweb server instead, which then requires `dicomweb_external_root`.

Four tiers, checked in order:

1. **Memory** — `TTLCache` of `MemoryCachedSeries`, O(1) by SOPInstanceUID, LRU
   eviction (`dicomweb_memory_cache_ttl_minutes`, `..._max_entries`).
2. **`dcm_anon/`** — anonymized files written by `AnonymizationService` into the
   working folder. The files never expire; the *resolved-path* cache does, and
   its TTL bounds how long a negative cache entry can hide an
   anonymize-after-first-read race. Force it with
   `DicomWebCache.invalidate_dcm_anon_path(study_uid, series_uid)`.
3. **Disk** — `{storage_path}/dicomweb_cache/{study}/{series}/*.dcm` plus a
   `.cached_at` marker. DICOM on the PACS is immutable, so staleness is a
   non-concept and the read path returns whatever is present. Lifecycle is owned
   solely by `DicomWebCacheCleanupService` (TTL and size eviction, both off the
   event loop) — keep `dicomweb_cache_cleanup_enabled=True` or disk growth is
   unbounded.
4. **C-GET into memory**, returned immediately, with a background
   `asyncio.create_task` persisting to disk under a semaphore
   (`dicomweb_disk_write_concurrency`, default 4).

An `asyncio.Lock` per `(study_uid, series_uid)` prevents duplicate C-GETs, and a
study-level lock does the same for `ensure_study_cached()`, which retrieves all
missing series in a **single** study-level C-GET instead of N per-series ones.
Only a series that study retrieve left out — short, or never sent — gets a
retrieve of its own, and one that is short on its own too raises: the viewer
gets an error rather than a study with a short series. A refused series is left
out instead.

Two ways to warm the cache without going through the viewer:
`POST /dicom-web/preload` (1–20 study UIDs, cached sequentially so the PACS is
not flooded, progress polled by `task_id`), and the `prefetch_dicom_web`
pipeline task, which runs in a worker, writes straight to the disk tier and
bypasses the memory tier entirely — the safe choice for bulk RecordFlow triggers.
After a short retrieve the task publishes the series that arrived whole and
fails naming the rest, so its retry fetches only those, one series at a time —
given C-FIND instance counts, a study too large to arrive within
`dicom_cmove_timeout` still ends up cached, as long as each of its series fits
in that budget.

## 3D Slicer

`clarinet/services/slicer/` posts Python scripts to the Slicer instance running
on the **user's own desktop** (`http://{client_ip}:{settings.slicer_port}`), so
the client is short-lived and per-request, with no pooling.
`SlicerService.execute()` composes the script from the cached `helper.py` DSL,
the hydrated context, and the user code.

`helper.py` runs *inside* Slicer, not in Clarinet — it is read as text and
shipped as payload, and carries `_Dummy` stubs so it stays importable without
Slicer. `PacsHelper` inside it does C-FIND plus C-GET/C-MOVE through
`ctkDICOMQuery`/`ctkDICOMRetrieve`, and both `retrieve_study` and
`retrieve_series` are **local-first**: they check `slicer.dicomDatabase` before
touching the network, which makes reopening a study near-instant.

PACS parameters are hybrid. `build_slicer_context()` injects `pacs_host`,
`pacs_port` and `pacs_aet` unconditionally, and that branch always wins for
API-driven calls; only the per-user `calling_aet`/`move_aet` come from Slicer's
QSettings. **A deployment that configured PACS only in Slicer must still set
`CLARINET_PACS_HOST`/`PORT`/`AET`**, or record-open loads target the defaults.

The storage prefix visible to the user's Slicer is per-client: the
`X-Clarinet-Storage-Path-Client` header (with a cookie fallback that survives
form submits stripping custom headers), then `settings.storage_path_client`,
then no translation at all. The fallback cookie is per-deployment —
`clarinet_storage_path_client` on root,
`clarinet_storage_path_client_<lowercase hex of the base path>` under a
sub-path (`storage_cookie_name_for_base_path`; `base_path` is the same
`root_path` value used by `create_app` and `<base href>`) — and a sub-path
backend never reads the root's `Path=/` cookie: the `Cookie` header carries no
`Path` attribute and same-name cookies resolve last-wins server-side, so
cookie order cannot be relied upon (RFC 6265 §4.2.2).
`get_client_storage_path` enforces ≤512 bytes and
printable ASCII (0x20–0x7E), rejecting silently rather than raising so a bad
header cannot break the unrelated endpoints that share the dependency. The path
*content* is deliberately not parsed — UNC, a mounted POSIX path, a drive
letter and `smb://…` are all legitimate, and Slicer on the client machine is
the authority on what works locally. The frontend keeps the value in
localStorage under a key namespaced by the app's base path
(`storage.prefix_for`), so apps under different sub-paths of one host keep
separate values; on a sub-path it re-mirrors the stored value into the scoped
cookie at startup, so saves made after #653 migrate automatically — only a
sub-path browser that last saved before #653 (only the old unscoped cookie, no
path-scoped localStorage) may see an empty Settings field once until an
explicit Save. The session cookie is scoped to `root_url` for the same reason.

### `__execResult` — how a validator writes into a record

A `slicer_result_validator` script can assign `__execResult = {...}` and those
keys are merged into `record.data` on save. The flow is: submit → validate
against the schema (pass 1) → run the validator in Slicer → merge
`__execResult` over the validated data, **validator wins** on collisions →
re-validate the merged dict (pass 2) → persist.

The canonical use is a field marked `"ui:widget": "hidden"` in the record
type's UiSchema: the form does not render it, the validator computes it.
Presentation hints live in the UiSchema only — formosh removed its `x-*` JSON
Schema extensions in 0.11 and ignores a leftover `"x-widget": "hidden"`.
**Do not mark such fields `required`** — pass 1 runs against the still-empty
form and would 422 before Slicer ever runs. For a presence guarantee, use a
custom Python validator with `run_on_partial=False`, which runs during pass 2.

This merge exists because HTTP callbacks from a validator are impossible: at
that moment the record is `inwork` and mid-transition, so prefill rejects it,
`PATCH /data` rejects it, and `POST /data` would recurse.

## Image processing

`clarinet/services/image/` is a synchronous, CPU-bound library (NIfTI/NRRD read
and write, DICOM series read-only, segmentation morphology and set operations,
a component-correspondence engine). Call it from pipeline tasks inside
`asyncio.to_thread()`. Full behavioural reference:
[`docs/image-service.md`](../image-service.md). See also
[`docs/grid-workflows.md`](../grid-workflows.md) for the voxel-grid model,
grid-relation classification (SAME/REARRANGED/FOREIGN), and conform-on-export.

Conform-on-export is the write boundary: a segmentation leaving Slicer is
re-gridded onto the reference volume's on-disk grid, whatever labelmap-layer
representation it happens to carry (segments sharing one layer, each on its
own, or a mix), and the written file is verified before it is allowed to
survive. Both halves are fail-closed — a grid that cannot be repaired, or an
export that dropped any single segment's voxels, deletes the artifact and
raises rather than shipping a silently wrong mask.
