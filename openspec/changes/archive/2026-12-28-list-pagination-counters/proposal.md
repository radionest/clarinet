## Why

Every records list in the SPA stops at 100 rows: the cache fetches one page of 100 and only the dashboard worklist offers a "Load more" button. The dashboard counters are worse — they count the loaded page, so the admin "Records" stat and the worklist status badges can never show more than 100. Three more lists (users, audit events, pipeline runs) are truncated silently by the server's default `limit=100` because the client sends no paging parameters.

## What Changes

**Exact totals on record pages**
- From: `RecordPage` carries `items` / `next_cursor` only; the dashboard derives its counters from the loaded rows (`clarinet/frontend/src/pages/home.gleam:343`, `:519`).
- To: `POST /records/find` accepts `include_total` (default `false`) and answers with `total` — an exact count over the same filter and RBAC criteria as the items. First-page fetches request it; dashboard counters display it.
- Impact: additive and non-breaking. Old clients get no `total` and no count query runs. The cursor payload stays `v1` (D18).

**Infinite scroll on every records list**
- From: one page of 100 on `/records`, `/admin` and the patient, study and record-type detail pages; a button only on the dashboard worklist.
- To: a shared load-more control — an IntersectionObserver sentinel that requests the next page as it approaches the viewport, plus the existing "Load more" button as the fallback — on all six surfaces.
- Impact: one page request in flight per bucket. `FetchMoreMsg` (`clarinet/frontend/src/cache.gleam:341-363`) currently issues a second request with the same cursor when re-triggered mid-flight, which an automatic trigger makes likely.

**Refresh keeps the loaded depth**
- From: every SSE invalidation refetches page 1, collapsing a scrolled list back to 100 rows (`cache.gleam:525-543`).
- To: a stale bucket refetches `min(max(loaded rows, 100), 1000)` rows in one request.

**Activity feed and users list**
- From: the events and runs tabs request the server's default 100 rows with no way to load more; `GET /user/` is fetched without `limit`, so assigned-user emails stop resolving past 100 users.
- To: explicit `skip` / `limit` paging with the same load-more control on both tabs (record, patient and global feeds); the users list is requested at the server cap (1000); pipeline runs gain an `id` tie-break so offset pages cannot repeat or skip rows.
- Impact: `/pipelines/runs` and `/records/{id}/runs` keep their primary order (`started_at` descending) and become deterministic within equal start times.

Out of scope: the patients / studies / series lists (unpaginated collections, a separate keyset change), global search (a single page of 25 by design), the parent-record picker (already requests 1000), list virtualization.

## Capabilities

### New Capabilities

- `records-list`: paging past the first hundred rows (sentinel + button, one page request in flight per bucket), exact totals for `POST /records/find`, dashboard counters that display them, and depth-preserving refresh. The capability is introduced by the active change `study-date-records-list` and is not yet in `openspec/specs/`; this change adds requirements to it and both deltas fold into one spec at archive.
- `offset-list-paging`: the audit events and pipeline runs feeds page by `skip` / `limit` past the first hundred rows with deduplicated appends and depth-preserving refresh; pipeline runs have a total order; the users list is fetched up to the server cap.

### Modified Capabilities

None — `openspec/specs/` holds no capability covering list paging or counters.

## Impact

- Backend: `clarinet/models/record.py` (`include_total`, `total`), `clarinet/repositories/record_repository.py` (`find_page(..., include_total=)` counts inline with `select(func.count())` over a subquery of the criteria statement before keyset `where`/`limit`), `clarinet/api/routers/record.py` (pass-through; `include_total` joins `extra_excludes`), `clarinet/repositories/pipeline_task_run_repository.py` (order tie-break).
- Frontend: `src/cache.gleam`, `src/cache/bucket.gleam`, `src/api/record_page.gleam`, `src/api/audit.gleam`, `src/api/users.gleam`, new `src/utils/list_paging.gleam`, `src/utils/load_more_sentinel.{gleam,ffi.mjs}`, `src/components/load_more.gleam`; consumers `src/components/records_list.gleam`, `src/components/activity_feed.gleam`, `src/pages/home.gleam`, `src/pages/admin.gleam`, `src/pages/records/list.gleam`, `src/pages/patients/detail.gleam`, `src/pages/studies/detail.gleam`, `src/pages/record_types/detail.gleam`, `src/main.gleam` (sentinel registration).
- Tests: `tests/integration/test_record_page.py` (32 → 39), `tests/integration/test_pipeline_audit_endpoints.py` (17 → 18), `tests/integration/test_user_crud.py` (8 → 9); frontend `test/cache/bucket_test.gleam`, `test/cache_sse_test.gleam`, `test/home_test.gleam`, `test/detail_pages_layout_test.gleam`, new `test/utils/list_paging_test.gleam`, `test/load_more_test.gleam`, `test/activity_feed_paging_test.gleam`.
- Docs: `.claude/rules/frontend-page-contract.md` §5, `.claude/rules/api-urls.md` (two rows), `CHANGELOG.md`.
- No DB migration and no new dependency — IntersectionObserver is a browser API and the FFI is about thirty lines of JS. The IntersectionObserver bridge itself has no automated test and is verified manually (see `tasks.md`).
