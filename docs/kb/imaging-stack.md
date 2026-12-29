---
type: Subsystem
title: Imaging stack
description: How Clarinet talks to imaging systems — the async DICOM client against PACS, the DICOMweb proxy and its four-tier cache behind OHIF, and the HTTP integration with 3D Slicer.
tags: [dicom, pacs, dicomweb, ohif, slicer, imaging]
timestamp: 2026-07-24T18:17:36Z
applies_to:
  - "clarinet/services/image/**"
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

Guide sections: [Architecture](./dicom-client.md#architecture),
[Retrieve modes](./dicom-client.md#retrieve-modes),
[Short retrieves](./dicom-client.md#short-retrieves),
[Settings](./dicom-client.md#settings-clarinetsettingspy),
[Series Filter](./dicom-client.md#series-filter),
[Association Semaphore](./dicom-client.md#association-semaphore),
[Errors](./dicom-client.md#errors),
[Anonymization API surface](./dicom-client.md#anonymization-api-surface).

Anonymization, and the path contract that governs where anonymized files land,
are covered in [Files and the anonymized-path contract](./files-and-anonymization.md).

## DICOMweb proxy

`clarinet/services/dicomweb/` translates QIDO-RS and WADO-RS into C-FIND/C-GET
so OHIF can display images from a PACS that speaks only DICOM Q/R. OHIF is
served at `/ohif` and the proxy at `/dicom-web` — same origin, so session
cookies just work. `dicomweb_backend` picks between this built-in proxy and an
external DICOMweb server — see
[Settings](./dicomweb-proxy.md#settings-clarinetsettingspy).

Guide sections: [Architecture](./dicomweb-proxy.md#architecture),
[Four-tier cache](./dicomweb-proxy.md#four-tier-cache),
[Populating the disk tier from the pipeline](./dicomweb-proxy.md#populating-the-disk-tier-from-the-pipeline),
[Flow](./dicomweb-proxy.md#flow),
[Settings](./dicomweb-proxy.md#settings-clarinetsettingspy),
[Disk cache cleanup service](./dicomweb-proxy.md#disk-cache-cleanup-service),
[Key conventions](./dicomweb-proxy.md#key-conventions).

## 3D Slicer

`clarinet/services/slicer/` posts Python scripts to the Slicer instance running
on the **user's own desktop** (`http://{client_ip}:{settings.slicer_port}`), so
the client is short-lived and per-request, with no pooling.
`SlicerService.execute()` composes the script from the cached `helper.py` DSL,
the hydrated context, and the user code. A `slicer_result_validator` script can
assign `__execResult = {...}` and those keys are merged into `record.data` on
save. The flow is: submit → validate against the schema (pass 1) → run the
validator in Slicer → merge `__execResult` over the validated data, **validator
wins** on collisions → re-validate the merged dict (pass 2) → persist — see
[`__execResult` Result-Merging Contract](./slicer-service.md#__execresult-result-merging-contract).

Guide sections: [Overview](./slicer-service.md#overview),
[Architecture](./slicer-service.md#architecture-6-files),
[Key Details](./slicer-service.md#key-details),
[Settings](./slicer-service.md#settings-clarinetsettingspy),
[Per-client storage path override](./slicer-service.md#per-client-storage-path-override),
[Helper DSL](./slicer-service.md#helper-dsl-helperpy),
[PacsHelper](./slicer-service.md#pacshelper-helperpy),
[Router Endpoints](./slicer-service.md#router-endpoints-clarinetapiroutersslicerpy),
[Testing](./slicer-service.md#testing),
[Context Builder](./slicer-service.md#context-builder-contextpy),
[Context Hydration](./slicer-service.md#context-hydration-context_hydrationpy),
[exec scope in `_build_script`](./slicer-service.md#exec-scope-in-_build_script-servicepy).

## Image processing

`clarinet/services/image/` is a synchronous, CPU-bound library (NIfTI/NRRD read
and write, DICOM series read-only, segmentation morphology and set operations,
a component-correspondence engine). Call it from pipeline tasks inside
`asyncio.to_thread()`. Full behavioural reference
([`docs/image-service.md`](../image-service.md)): cross-format spacing, set
operation semantics, the HU correction pipeline, the COCO converter and the
DICOM reader. See also
[`docs/grid-workflows.md`](../grid-workflows.md) for the voxel-grid model,
grid-relation classification (SAME/REARRANGED/FOREIGN), and conform-on-export.
It also carries the `Grid`/`GridRelation`/`RelationKind` vocabulary, the
dev-API decision table, and the design rationale and live-Slicer probe
evidence behind the conform-on-export/canonical-conversion machinery.

Conform-on-export is the write boundary: a segmentation leaving Slicer is
re-gridded onto the reference volume's on-disk grid, whatever labelmap-layer
representation it happens to carry (segments sharing one layer, each on its
own, or a mix), and the written file is verified before it is allowed to
survive. Both halves are fail-closed — a grid that cannot be repaired, or an
export that dropped any single segment's voxels, deletes the artifact and
raises rather than shipping a silently wrong mask.

### Modules

| File | Purpose |
|---|---|
| `image.py` | `Image` class — base NIfTI/NRRD/DICOM I/O with spacing/shape |
| `grid.py` | `Grid` value object, `grid_relation` classifier, and the `LPS_TO_RAS` / `LAS_TO_LPS` frame constants — pure numpy + stdlib, ships in the Slicer bundle |
| `grid_io.py` | `read_grid`, `classify_pair`, `assert_same_grid_on_disk` — disk-level grid IO over `Image` / `LayeredSegmentation` |
| `nrrd_space.py` | NRRD `space` resolution: `nrrd_grid_from_header` / `NrrdGrid` (exported) turn header fields into spacing/direction/origin in LPS — pure function of the header, no pynrrd, no disk |
| `nrrd_repair.py` | `declare_nrrd_space` (exported) — one-time `space` stamp for legacy space-less NRRDs; atomic temp + `os.replace` |
| `segmentation.py` | `Segmentation(Image)` — labeled masks, morphology, set operations, ROI filtering |
| `layered_segmentation.py` | `LayeredSegmentation` — 4-D `(L,X,Y,Z)` overlapping-segment NRRD (Slicer format) over one shared 3-D grid |
| `dicom_volume.py` | DICOM series → 3D numpy volume (used by `Image.read_dicom_series()`) |
| `coco2nii.py` | COCO JSON polygon annotations → `Segmentation` |
| `orientation.py` | Ground-truth DICOM slice-axis geometry from IPP; `is_volume_misoriented()` detection primitive |
| `correspondence/` | Pluggable component-correspondence engine (measures x matching x set operations) backing the Segmentation set ops |

### Supported Formats

- **NIfTI** (.nii, .nii.gz): read + write via nibabel
- **NRRD** (.nrrd): read + write via pynrrd
- **DICOM** series: read-only via SimpleITK/GDCM (write requires UID generation — out of scope)

### Key Design

- **Synchronous API**: all operations are CPU-bound; wrap with `asyncio.to_thread()` in pipeline tasks
- **Segmentation dtype**: always `np.uint8` (max 255 labels)
- **Isotropic threshold**: `_ISOTROPIC_Z_THRESHOLD = 200` — volumes with Z < 200 use spacing-aware morphology; larger volumes use ball structuring element for performance
- **Exceptions**: `ImageError`, `ImageReadError`, `ImageWriteError` from `clarinet.exceptions.domain`; `OrientationUnverifiable` (subclasses `ImageError`) from `orientation.py`
- **RAM-lean reads (opt-in)**: `read(path, load_data=False)` → grid + `shape`/`has_data` only (the #452 lean path); `read(path, dtype=np.int16|bool|...)` casts once off-disk (no forced float64; `dtype=None` keeps float64). `read_slice(path, i, axis=2)` returns one 2-D slice; `dataobj` is a read-only NIfTI proxy. `unload()`/`close()`/`with Image() as im:` free the volume (and mmap) deterministically.
- **LayeredSegmentation** (`layered_segmentation.py`): 4-D `(L,X,Y,Z)` overlapping-segment NRRD (Slicer format) over one shared 3-D grid — composition, not a 4-D `Segmentation`. `from_layers().save()` (raw, layer/list-axis-first — Slicer-native, fill-in-place; layers interleaved on disk) + `read_header`/`read_layer`/`read_layer_slice`/`iter_layers`. Default write: one segment per layer, label 1. `read_header` raises `ImageReadError` on a header whose `sizes` is not length 4 (a 3-D volume goes to `Image.read_nrrd`).
- **NRRD `space` is strict**: `space directions` or `space origin` without a supported `space` (LPS/RAS/LAS) raises `ImageReadError` in `Image.read_nrrd` and `LayeredSegmentation.read_header` alike — never assume LPS in a reader. Both go through the one resolver `nrrd_grid_from_header` (`nrrd_space.py`, exported from `clarinet.services.image`), which converts spacing, **direction** and origin together: a `spacings`-only header is axis-aligned in its *declared* space, so identity axes in RAS are `diag(-1, -1, 1)` in LPS. Carve-out: no `space` and no `space origin` means nothing to place, so `spacings` are read verbatim. A legacy space-less file is repaired once with `declare_nrrd_space(path, "LPS")` (`nrrd_repair.py`) (idempotent header stamp; refuses to relabel a different declared space, a detached `.nhdr`, or a header with non-ASCII bytes pynrrd would drop).

### Dependencies

- `numpy`, `nibabel`, `scikit-image`, `pynrrd` (declared in `pyproject.toml` image extra)
- `SimpleITK` (DICOM series reader in `dicom_volume.py`); `pydicom` (used by anonymizer/dicomweb/dicom services)

### Integration with Pipeline

Pipeline tasks should call image service functions inside `asyncio.to_thread()`:
```python
volume = await asyncio.to_thread(image.read, path)
```
