---
applies_to:
  - "clarinet/services/dicomweb/**"
---

# DICOMweb Proxy Service

Deep reference: [Imaging stack](./imaging-stack.md).

Translates DICOMweb HTTP requests (QIDO-RS, WADO-RS) into DICOM C-FIND/C-GET
operations via the existing `DicomClient`, enabling OHIF Viewer to display images
from a traditional PACS (Orthanc) that only supports DICOM Q/R.

## Architecture

```
dicomweb/
  models.py      # MemoryCachedSeries (in-memory with __slots__)
  converter.py   # DICOM JSON conversion (StudyResult/SeriesResult/ImageResult → tags)
  multipart.py   # WADO-RS multipart/related response builder + frame extraction
  cache.py       # DicomWebCache — four-tier cache (memory + dcm_anon + disk + PACS) with background persistence
  cleanup.py     # DicomWebCacheCleanupService — periodic disk cache TTL + size eviction
  service.py     # DicomWebProxyService — main entry point
  __init__.py    # Public API re-exports
```

## Four-tier cache

```
Request → 1. Memory cache (cachetools.TTLCache[str, MemoryCachedSeries], O(1) lookup + LRU eviction)
        ↓ miss
        → 2. dcm_anon ({storage_path}/{patient}/{study}/{series}/dcm_anon/*.dcm — files have no TTL; resolved-path cache has one)
        ↓ miss
        → 3. Disk cache ({storage_path}/dicomweb_cache/{study}/{series}/*.dcm)
        ↓ miss
        → 4. Retrieve to memory → return immediately
          → background asyncio.Task writes .dcm to dicomweb_cache/
```

- **Memory tier**: `TTLCache` holds `MemoryCachedSeries` with `dict[str, Dataset]` keyed by SOPInstanceUID. TTL controlled by `dicomweb_memory_cache_ttl_minutes`, max entries by `dicomweb_memory_cache_max_entries` (LRU eviction).
- **dcm_anon tier**: Anonymized DICOM files written by `AnonymizationService` into working folder `dcm_anon/` subdirectories. The DICOM files themselves have no TTL — they persist until manually deleted. Path resolution renders `settings.disk_path_template` against Study/Patient/Series loaded from the DB and caches both hits and misses in `_dcm_anon_path_cache` (`TTLCache`, default `dicomweb_dcm_anon_path_cache_ttl_seconds=300`). The TTL bounds the negative-cache staleness window so an "anonymize-after-first-read" race recovers automatically; for an immediate invalidation use `DicomWebCache.invalidate_dcm_anon_path(study_uid, series_uid)`.
- **Disk tier**: `.dcm` files + `.cached_at` marker. Read-path returns any present entry — DICOM on the PACS is immutable, so staleness is a non-concept. Lifecycle (TTL- and size-based eviction) is owned exclusively by `DicomWebCacheCleanupService`, driven by `dicomweb_cache_ttl_hours` and `dicomweb_cache_max_size_gb`. `dicomweb_cache_cleanup_enabled=True` is the de-facto contract for bounding disk growth. Loaded into memory on first access after restart.
- **Retrieve tier**: `DicomClient.get_*_to_memory()` — a C-GET, or a C-MOVE-to-self when `dicom_retrieve_mode` is a c-move mode. The cache calls the same method either way; the transport is the client's business (see `docs/kb/dicom-client.md`).
- **Background persistence**: After the retrieve to memory, `asyncio.create_task` writes datasets to disk via `asyncio.to_thread`, guarded by `_disk_write_semaphore` (default 4) to avoid flooding the thread pool. On shutdown, pending tasks are cancelled.

### Populating the disk tier from the pipeline

Two ways to warm the disk cache without going through OHIF:

1. **HTTP preload** — `POST /dicom-web/preload` (body `{"study_uids": [...]}`, 1–20 UIDs) via `DicomWebProxyService.start_preload()`. The worker caches studies **sequentially** (one study-level C-GET at a time — same rationale as `ensure_study_cached`: don't overload the PACS with associations) and aggregates progress across all of them; poll via `GET /dicom-web/preload/progress/{task_id}`. Fail-fast: an error on study N reports `status="error"` but studies 1..N-1 stay warm, so a retry resumes faster. A study with a series that arrives only partially, even on its own, is such an error (a series the PACS refuses outright is left out with a warning). Progress entries live in a TTLCache (4h) — an expired task_id polls as `not_found`. Fills both memory (API process) and disk tiers. Triggered from the frontend preload widget. Caveat: memory tier holds whole datasets → N concurrent preloads can bloat API server RAM.
2. **Pipeline task** — `prefetch_dicom_web` in `clarinet/services/pipeline/tasks/cache_dicomweb.py`. Runs in a worker process, does a direct `client.get_study(output_dir=...)` into a temp dir under `cache_base` (same filesystem for atomic `shutil.move`), then publishes files into `dicomweb_cache/{study}/{series}/` with a `.cached_at` marker. After a short retrieve it publishes only the series that arrived whole (by C-FIND count after the study-level retrieve; after per-series ones by the series' own status or, failing that, its C-FIND count), then raises `PipelineStepError` naming the rest — the retry fetches just those, per series (given C-FIND counts; without them a short study-level retrieve publishes nothing and the retry is study-level again). Given the C-FIND instance counts, a study too large to arrive within `dicom_cmove_timeout` still ends up cached, as long as each of its series fits in that budget. A series the PACS refuses outright is skipped with a warning. Bypasses memory tier entirely — safe for bulk RecordFlow triggers (`record('x').on_finished().do_task(prefetch_dicom_web)`). Memory tier warms lazily on the next OHIF request via `_load_from_disk`.

## Flow

```
OHIF (iframe/tab) → DICOMweb HTTP → FastAPI /dicom-web/ router
  → DicomWebProxyService → DicomWebCache (memory/disk)
    → DicomClient (C-FIND/C-GET) → Orthanc PACS
```

- **QIDO-RS** (search): translates query params → `StudyQuery`/`SeriesQuery`/`ImageQuery` → C-FIND → DICOM JSON response
- **WADO-RS metadata**: ensure_series_cached → `asyncio.to_thread(convert_datasets_to_dicom_json)` (CPU-bound `to_json_dict()` runs off event loop) → DICOM JSON with BulkDataURIs
- **WADO-RS frames**: ensure_series_cached → O(1) `instances.get(sop_uid)` → extract pixel data → multipart/related response
- **WADO-RS study metadata**: C-FIND series → `ensure_study_cached()` — single study-level C-GET instead of N per-series C-GETs

## Settings (`clarinet/settings.py`)

| Setting | Default | Description |
|---|---|---|
| `dicomweb_enabled` | `True` | Mount `/dicom-web` router |
| `dicomweb_backend` | `builtin` | `builtin` serves the built-in proxy below; `external` points OHIF at a real DICOMweb server instead |
| `dicomweb_external_root` | `None` | Required when `dicomweb_backend="external"` — the absolute path (leading `/`, e.g. `/pacs-web`) of that external server |
| `dicomweb_cache_ttl_hours` | `24` | Disk cache TTL in hours |
| `dicomweb_cache_max_size_gb` | `10.0` | Max disk cache size in GB |
| `dicomweb_memory_cache_ttl_minutes` | `30` | In-memory cache TTL in minutes |
| `dicomweb_memory_cache_max_entries` | `200` | Max series in memory TTLCache (LRU eviction) |
| `dicomweb_cache_cleanup_enabled` | `True` | Enable periodic disk cache cleanup |
| `dicomweb_cache_cleanup_interval` | `86400` | Cleanup interval in seconds (default: 24h) |
| `dicomweb_disk_write_concurrency` | `4` | Max concurrent background disk write threads |
| `ohif_enabled` | `True` | Mount OHIF static files at `/ohif` |

## Disk cache cleanup service

`DicomWebCacheCleanupService` (in `cleanup.py`) runs as a background `asyncio.Task` during app lifespan. It periodically calls:

1. `cache.evict_expired()` — removes series dirs with `.cached_at` older than TTL
2. `cache.evict_by_size()` — if total disk size exceeds `dicomweb_cache_max_size_gb`, removes oldest entries first

Both methods run off the event loop via `asyncio.to_thread()`. The service follows the same pattern as `SessionCleanupService`. Stored in `app.state.dicomweb_cleanup` (conditional on `dicomweb_cache_cleanup_enabled`).

## Dependencies

- `DicomWebCache` is a singleton stored in `app.state.dicomweb_cache` (created in lifespan, shutdown on exit)
- `DicomWebCacheCleanupService` stored in `app.state.dicomweb_cleanup` (started after cache init, stopped before cache shutdown)
- Injected via `get_dicomweb_cache(request: Request)` in `clarinet/api/dependencies.py`
- `DicomWebProxyServiceDep` gets the singleton cache + per-request client/pacs

## Key conventions

- Same-origin serving: OHIF at `/ohif`, DICOMweb at `/dicom-web` — cookies work automatically
- Cache uses `asyncio.Lock` per (study_uid, series_uid) to prevent duplicate C-GETs; study-level lock (`{study_uid}/__STUDY__`) prevents duplicate study C-GETs
- `ensure_study_cached()` retrieves all missing series in one study-level C-GET, groups by SeriesInstanceUID, caches unexpected series (SR/KO/PR) too
- A short retrieve (`retrieve_is_complete` false — see `docs/kb/dicom-client.md` → Short retrieves) is never cached as whole: `ensure_series_cached()` raises; `ensure_study_cached()` caches only series vouched for by `expected_counts` (C-FIND counts, passed by both service call sites), then retrieves each requested series still missing — short, or never sent — on its own via `ensure_series_cached()`, so study metadata errors instead of serving a short series. A series the PACS refuses outright (`SeriesRefusedError`) is logged and left out
- `FileNotFoundError` raised when cached instance not found (router handles as 404)
- `RetrieveResult.instances` is `dict[str, Dataset]` keyed by SOPInstanceUID (not a list)
