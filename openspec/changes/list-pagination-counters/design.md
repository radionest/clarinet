## Context

Facts the design leans on (line numbers at the change's base, `798fa634`):

- **The cap is one constant.** `clarinet/frontend/src/cache.gleam:865` and `:876`
  call `records.find_records(filter, cursor, 100)` for the first page and for
  every next page; the server accepts `limit` 1–1000
  (`clarinet/models/record.py:481`).
- **Buckets already carry the paging state.** `Bucket(key, status, items,
  next_cursor)` (`cache/bucket.gleam:63-70`); `BucketMoreLoaded` appends
  (`cache.gleam:406-429`); `bucket_has_more` is "cursor present"
  (`cache.gleam:600-606`). Only the dashboard renders a button
  (`pages/home.gleam:617-641`).
- **Counters count the loaded page.** `pages/home.gleam:343` — `list.length`
  of the admin bucket's rows for the "Records" stat — and `:519` — the same per
  status group for the worklist badges.
- **Refresh collapses to page 1.** `RefetchStaleBuckets`
  (`cache.gleam:525-543`) and the stale branch of `FetchBucketMsg`
  (`:319-336`) call `fetch_bucket_effect(key, None)`, and `BucketLoaded`
  replaces the rows (`:365-382`).
- **`FetchMoreMsg` has no in-flight guard** (`cache.gleam:341-363`): a trigger
  that lands while a bucket is `LoadingMore` issues a second request with the
  same `next_cursor`, and both responses append.
- **The server derives list criteria in one place.**
  `_build_record_search_criteria` (`clarinet/api/routers/record.py:1234-1262`)
  unpacks `query.model_dump(exclude=extra_excludes)` into
  `RecordSearchCriteria`; `find_page`
  (`clarinet/repositories/record_repository.py:1535-1619`) turns it into the
  WHERE clause in `_build_criteria_query` (`:1381-1490`), whose joins are all
  N:1.
- **Lustre 5.6 event wiring.** `event.on(name, decoder)` attaches the listener
  on the node that carries the attribute (`lustre/vdom/reconciler.ffi.mjs:537-553`);
  effects cannot reach the DOM. Web components are registered once in
  `main.init` (`clarinet/frontend/src/main.gleam:86-91`, formosh); browser FFI
  lives next to its Gleam module (`src/utils/*.ffi.mjs`).
- **Offset lists.** `GET /user/`, `/pipelines/runs`, `/records/{id}/runs`,
  `/admin/records/events` and `/records/{id}/events` take `skip` / `limit`
  (default 100, cap 1000 — `clarinet/api/dependencies.py:148-160`) and return
  bare lists. The SPA sends no parameters (`src/api/users.gleam:11`,
  `src/api/audit.gleam:129-206`); `src/components/activity_feed.gleam` owns
  that data for the record, patient and global sources. Audit events are
  ordered `occurred_at DESC, id DESC`; pipeline runs only by `started_at DESC`
  (`clarinet/repositories/pipeline_task_run_repository.py:84`, `:98`).

## Goals / Non-Goals

**Goals:**

- Every records list reaches every matching record without a visible cap.
- Dashboard counters show the true number, whatever the page size.
- A live-updating list does not yank the reader back to the top.
- The audit events and pipeline runs feeds load past their first hundred rows;
  user emails resolve past a hundred users.

**Non-Goals:**

- No paging for the patients / studies / series collections, no change to
  global search (25 rows by design) or to the parent-record picker.
- No list virtualization and no server-side estimated counts.
- No change to the keyset cursor payload (D18) or to the 100-row page size of
  next-page requests.

## Decisions

Registered in `openspec/decisions.md` as D34–D37 (coined 2026-12-08).

### D34: Exact totals ride `RecordPage` behind `include_total`

- **Choice**: `RecordSearchQuery` gains `include_total: bool = False` and
  `RecordPage` gains `total: int | None = None`. The router passes the flag to
  `find_page(..., include_total=)`, which counts with
  `select(func.count()).select_from(statement.order_by(None).subquery())` on
  the criteria statement before the keyset `where` and `limit` are applied —
  the statement's `selectinload` options can stay attached (checked on
  SQLAlchemy 2.0.48).
  The client sends `include_total: true` on first-page fetches only (`cursor`
  is `None`) and stores the answer on the bucket.
- **Rationale**: the criteria builder already encodes every filter and the
  caller's RBAC scope, so a total derived from it is by construction the
  number of rows the user can page through — exactly what a counter must show.
  A subquery count reproduces the list query's own row set, including the
  joins some filters add.
- **Alternative**: a dedicated `POST /records/counts` with a `group_by` —
  rejected. It is a second route and model that re-derive the same criteria and
  can drift from the list, and the dashboard would spend extra round trips on
  buckets whose first page it already loads. Estimated counts (`reltuples`,
  "1000+") were rejected too: research deployments count tens of thousands of
  rows over indexed filters, and `/admin/stats` already runs exact counts.

### D35: Sentinel is a custom element bridged through `event.on`

- **Choice**: `src/utils/load_more_sentinel.{gleam,ffi.mjs}` defines a
  `<clarinet-sentinel>` custom element, registered once in `main.init` next to
  formosh. Its `connectedCallback` observes the element with an
  `IntersectionObserver` (`rootMargin: "400px"`) and dispatches a bubbling
  `clarinet-sentinel-visible` event on each intersecting entry; `disconnectedCallback`
  disconnects the observer. An observer reports the initial state on the first
  render cycle after `observe()` (MDN, `IntersectionObserver.observe`), which is
  what re-arms the sentinel: the control swaps the sentinel for a loading
  indicator while a page is in flight, so the sentinel is inserted — and
  observed — again after every appended page, and one still inside the margin
  fires at once. `data-loaded` (rows loaded so far) is an observed attribute
  that re-observes the element on change, for the case where Lustre keeps the
  node instead of re-inserting it. The Gleam side attaches
  `event.on("clarinet-sentinel-visible", decode.success(on_visible))`.
  `src/components/load_more.gleam` renders the shared control —
  `control(loading, has_more, loaded, on_load_more, translate)`: a loading
  indicator while a page is in flight, otherwise the sentinel plus the "Load
  more" button when more rows remain, otherwise nothing.
- **Rationale**: Lustre attaches `event.on` listeners on the node itself and
  effects cannot touch the DOM, so a custom element is the only bridge that
  needs no runtime patch. IntersectionObserver works whichever element scrolls
  — these pages scroll the window — and fires before the list end is reached,
  so pages arrive without a visible pause. The button stays because it is the
  keyboard-reachable fallback and the retry affordance after a failed page.
- **Alternative**: `event.on("scroll", ..) |> event.throttle(..)` on the list
  wrapper — rejected: it only fires when the wrapper is its own scroll
  container, which would change every page's layout. A hex package for the
  observer — none exists for Lustre. List virtualization — rejected: lists stay
  in the hundreds of DOM rows.

### D36: Refresh refetches at the loaded depth

- **Choice**: the two first-page paths (`FetchBucketMsg` on a stale bucket and
  `RefetchStaleBuckets`) call `fetch_bucket_effect(key, None,
  list_paging.refresh_limit(loaded))` where
  `refresh_limit(n) = clamp(n, 100, 1000)`; a new bucket still requests 100.
  The activity feed's silent refresh and tab re-selection apply the same rule
  to their `limit`.
- **Rationale**: with infinite scroll, collapsing to the first page throws away
  what the reader scrolled for on every SSE invalidation. A first page with a
  larger `limit` is the same head of the list in the current order, so one
  request restores the depth and refreshes the total; refetching each loaded
  page separately would multiply requests for the same rows.
- **Alternative**: keep the collapse and show a "new records" pill — rejected:
  a second UX pattern to build and explain for one benefit the single request
  already gives.

### D37: Activity feed pages by offset with id-deduplicated appends

- **Choice**: `api/audit.gleam` gains `skip` / `limit` on the four feed
  loaders; the feed requests one probe row past what it shows
  (`list_paging.split_probe`), appends only rows whose id is not shown yet
  (`list_paging.append_new`), and keeps one request in flight per tab. The
  refresh request is capped at `list_paging.probe_limit` (`min(limit + 1,
  1000)`) because the server rejects `limit > 1000`; at the cap a full page
  is assumed to have more (`at_cap_more`).
  `PipelineTaskRunRepository.find` and `find_by_record` order by
  `started_at DESC, id DESC`.
- **Rationale**: the endpoints already page by `skip` / `limit` and the feed
  already owns generation tokens that drop stale responses, so paging rides the
  existing shape. Events already have a total order; runs need the tie-break
  because rows sharing a `started_at` would otherwise repeat or vanish across
  pages. A row inserted at the top between two pages shifts every offset by
  one, which repeats at most one row — absorbed by the dedup.
- **Alternative**: keyset cursors for the audit endpoints — rejected: a second
  paging style for lists that are read occasionally.

## Risks / Trade-offs

- [Risk] The IntersectionObserver bridge has no automated test (it needs a real
  DOM) → Mitigation: the FFI is about thirty lines with one job; the control's
  rendering is unit-tested; the manual check in `tasks.md` is a gate; the
  button is an always-present fallback.
- [Risk] `_build_record_search_criteria` unpacks `model_dump()` into
  `RecordSearchCriteria` — a new query field missing from `extra_excludes` is
  a 500 on every `/records/find` call → Mitigation: `include_total` joins the
  exclude set in the same edit, and the default-request endpoint test fails
  loudly if it does not.
- [Risk] A depth refetch costs more than a 100-row one → Mitigation: bounded by
  the 1000-row server cap; the 750 ms SSE debounce already coalesces bursts;
  deeper lists are trimmed to 1000 rows.
- [Risk] The count query adds latency to first pages → Mitigation: opt-in, same
  indexed criteria as the list, never sent with next-page requests.
- [Trade-off] The "Load more" button stays visible although the sentinel
  normally fires first → accepted (D35): it is the fallback and the retry.
- [Trade-off] A bucket deeper than 1000 rows is trimmed to 1000 on refresh →
  accepted (D36); the next cursor continues from there.
- [Trade-off] Offset pages of the feed can repeat one row after a live insert →
  accepted (D37); deduplicated on append.

## Migration Plan

- API: additive and opt-in; a client that ignores `include_total` sees no
  change. Deploying the SPA and the API together (one bundle, one release)
  needs no sequencing.
- Rollback: revert the release; no data or schema migration in either
  direction.

## Open Questions

None.
