# offset-list-paging Specification

## Purpose
TBD - created by archiving change list-pagination-counters. Update Purpose after archive.
## Requirements
### Requirement: Activity feed pages past the first hundred rows

The events and runs tabs of the activity feed — record, patient and global
sources — SHALL load their first page with explicit `skip` and `limit` and
SHALL render the shared load-more control (sentinel and "Load more" button)
while more rows remain. Whether more rows remain MUST be derived from a probe
row: the client requests one row more than it shows and drops the extra —
except at the 1000-row server cap, where the request carries no probe row and
a full page is treated as having more rows; the next load-more ends the feed
if none remain. Load-more requests MUST pass `skip` equal to the tab's tracked
count of server rows consumed (`events_offset` / `runs_offset`), not the number
of unique displayed rows. At most one load-more request per tab MUST be in
flight; a silent SSE refresh MUST NOT clear the load-more busy state or
invalidate the in-flight load-more's page generation, so no overlapping
load-more starts and the in-flight page still settles and clears its busy flag.

#### Scenario: Second page of events

- **WHEN** the global feed shows 100 of 150 events and the next page is
  requested
- **THEN** the client requests the rows after the 100th, one more than the page
  size
- **AND** the feed shows 150 events and renders no load-more control

#### Scenario: One request in flight

- **WHEN** the next page is requested again while it is still loading
- **THEN** no second request is issued
- **AND** the tab's paging-busy state is unchanged

#### Scenario: Silent refresh during a load-more request

- **WHEN** a load-more request is in flight on a tab, a silent SSE refresh runs
  and delivers its refreshed first-page rows before the load-more settles, and
  another load-more is triggered in that window
- **THEN** the tab keeps paging busy (`loading_more` stays true) and issues no
  second load-more request while the first is still running
- **AND** when the in-flight page settles for its own page generation its busy
  flag is cleared, unseen rows are appended without duplicates and the server
  offset advances monotonically

#### Scenario: Filter change or retry during a load-more request

- **WHEN** a load-more request is in flight and the user changes a filter or
  triggers retry on that tab
- **THEN** the tab resets its server offset to 0 and its load-more busy flag to
  false and starts a fresh first-page load
- **AND** the previously in-flight load-more response is discarded on arrival
  and a later load-more request starts cleanly

### Requirement: Appended feed rows are deduplicated

Rows arriving on a later page whose id is already shown MUST be dropped without
changing the order of the rows already shown, and unseen rows MUST be appended
after them. A successful load-more MUST advance the tab's server offset by the
fetched page length after dropping the probe row (never below the displayed row
count), not by the number of unique rows appended; first-page and silent-refresh
results MUST set the offset to the number of kept rows received.

#### Scenario: Live insert shifts the offset

- **WHEN** a new event lands at the top of the feed between the first and the
  second page, so the second page repeats the last event of the first
- **THEN** that event is shown once

#### Scenario: Large live burst at the top

- **WHEN** a burst of new rows at the top between requests makes most of a
  fetched 100-row page already shown (for example 96 of 100 rows already shown
  on the global feed)
- **THEN** existing rows keep their order and only the unseen rows are appended
- **AND** the next load-more request advances `skip` by the 100 rows consumed
  from the server rather than only by the few appended rows

#### Scenario: All-duplicate page still advances the offset

- **WHEN** a fetched next page consists of 100 rows that are all already shown
  plus a probe row indicating more remain
- **THEN** the displayed rows are unchanged and no duplicate ids appear
- **AND** the next load-more request advances `skip` past those 100 consumed
  rows instead of re-requesting the same offset indefinitely

### Requirement: Failed feed load-more surfaces an error and retries manually

When a load-more request fails, the loaded rows, `has_more` and the server
offset MUST remain unchanged and the tab MUST NOT switch to its inline
first-page failure view. A non-authentication failure MUST emit a global error
notification via `OutMsg.ShowError` (mapped by `shared.activity_out` to
`shared.ShowError`) and render only the "Load more" button without the scroll
sentinel so the sentinel cannot auto-retry; clicking that button MUST clear the
failure flag, show the loading state and request the same `skip` / `limit`
window again. An authentication failure MUST emit `AuthExpired` (mapped to
logout) without a duplicate generic error banner. A load-more start, a
successful load-more or first-page result, a filter reload or retry MUST clear
the failure flag.

#### Scenario: Non-authentication load-more failure

- **WHEN** an events or runs load-more request fails with a non-authentication
  error while more rows remain
- **THEN** the loaded rows stay on screen and a global error notification is
  surfaced
- **AND** only the "Load more" button renders, with no scroll sentinel, so no
  automatic retry occurs

#### Scenario: Manual retry after a failed load-more

- **WHEN** the user clicks "Load more" after a failed load-more request
- **THEN** the failure flag clears, the loading indicator replaces the button
  and a request for the same failed `skip` offset is issued
- **AND** if that request succeeds and more rows remain, the rows append and
  the scroll sentinel is rendered again; if it fails again, only the button
  renders

#### Scenario: Authentication failure on load-more

- **WHEN** an events or runs load-more request fails with an authentication
  error (401)
- **THEN** only `AuthExpired` is emitted (mapped to logout), with no additional
  generic error notification

### Requirement: Feed refresh keeps the loaded depth

A silent SSE refresh and a tab re-selection SHALL request `max(100, loaded
rows)` rows, capped at 1000, so a scrolled feed keeps its depth; the result
replaces the rows shown.

#### Scenario: Refresh at depth

- **WHEN** 250 events are shown and an SSE event triggers a silent refresh
- **THEN** the client requests the first 251 rows
- **AND** the feed shows 250 events with the load-more control still rendered

### Requirement: Pipeline runs have a total order

`GET /pipelines/runs` and `GET /records/{id}/runs` SHALL order runs by
`started_at` descending, tie-broken by `id` descending.

#### Scenario: Runs with equal start times page without repeats

- **WHEN** three runs share the same `started_at` and the client pages
  `GET /pipelines/runs` with `limit=1`
- **THEN** the three pages return the three runs in descending `id` order,
  each exactly once

### Requirement: The users list is not truncated silently

The SPA SHALL request `GET /user/` with `limit=1000`, the server's cap, so that
assigned-user emails resolve from all users returned within that cap (every
user on a deployment with at most 1000 users) on the lists that show it.

#### Scenario: More than a hundred users

- **WHEN** the deployment has 150 users and an admin opens a page that shows
  the assigned-user column
- **THEN** all 150 users are cached and every email resolves

#### Scenario: The server accepts the cap

- **WHEN** more than 100 users exist and a client calls `GET /user/?limit=1000`
- **THEN** the response is 200 and returns more than 100 users — all existing
  users up to the 1000-row cap — with no duplicate user ids

