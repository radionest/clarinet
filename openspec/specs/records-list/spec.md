# records-list Specification

## Purpose
TBD - created by archiving change list-pagination-counters. Update Purpose after archive.
## Requirements
### Requirement: Records lists page past the first hundred rows

Every surface that renders a record bucket — the Records page, the Admin records
section, the patient, study and record-type detail pages and each dashboard
worklist group — SHALL let the user reach every record of that bucket through a
shared load-more control rendered under the rows. The control MUST request the
next page when its sentinel approaches the viewport and when its "Load more"
button is clicked, and a successful page MUST be appended after the rows already
shown without repeating record ids, rendered in server page order with no
client-side re-sorting. The control MUST NOT render while the bucket has no
`next_cursor`. While a page is in flight the control SHALL show a loading
indicator in place of the sentinel and the button. When a load-more request
fails, the loaded rows and `next_cursor` SHALL be kept and the failed state
SHALL render only the "Load more" retry button with no scroll sentinel, so a
failed page never auto-retries on scroll; the sentinel renders again only when
the control is idle, not in the failed state and `next_cursor` is still present
(a retry in flight shows only the loading indicator).

#### Scenario: Sentinel reaches the viewport

- **WHEN** a bucket shows 100 of 250 matching records and the sentinel scrolls
  within the prefetch margin of the viewport
- **THEN** one load-more request is issued for that bucket
- **AND** the next 100 records appear after the first 100 in server page order
  with no duplicate record id

#### Scenario: Button fallback

- **WHEN** the sentinel has not triggered (for example IntersectionObserver is
  unavailable) and the user clicks "Load more"
- **THEN** the same load-more request is issued and the page is appended

#### Scenario: Last page

- **WHEN** a page lands with no `next_cursor`
- **THEN** neither the sentinel nor the button renders

#### Scenario: Sentinel re-arms after each page

- **WHEN** a load-more page lands successfully with more records remaining and
  the sentinel is still within the prefetch margin
- **THEN** the sentinel is rendered again and the next page is requested once

#### Scenario: A page fails to load

- **WHEN** a load-more request fails with a non-authentication error
- **THEN** the rows already loaded stay on screen and `next_cursor` is unchanged
- **AND** the failure is surfaced as an error notification and only the "Load
  more" button renders, with no scroll sentinel
- **AND** the sentinel stays hidden (no automatic retry) until the control is
  idle, not in the failed state and `next_cursor` is still present

#### Scenario: Retrying after a failed page succeeds

- **WHEN** a load-more request has failed and the user clicks "Load more"
- **THEN** a request for the same next page is issued from the unchanged cursor
  and the loading indicator replaces the button
- **AND** on success the new records are appended and, if more records remain,
  the scroll sentinel is rendered again alongside the button
- **AND** on another failure only the button renders again with the loaded rows
  still on screen

#### Scenario: Session expiry during a page load

- **WHEN** a load-more request fails with an authentication error (401)
- **THEN** the session-expiry logout flow runs and navigates to login rather
  than showing an in-place retry banner

#### Scenario: Detail pages render server page order

- **WHEN** a study or record-type detail bucket holds records with ids 30, 20,
  10 in that server page order
- **THEN** the detail records table renders ids 30, 20, 10 in that order
  without re-sorting them by id on the client

### Requirement: One page request in flight per bucket

A bucket MUST have at most one next-page request in flight: a load-more request
MUST be ignored with no request issued and no model change while a next-page
request is in flight (`loading_more`, even after invalidation moved the status
from `LoadingMore` to `Stale`), while a first-page refresh is in flight
(`refreshing`), while status is `Loading` or `LoadingMore`, or while
`next_cursor` is absent. First-page fetches (`FetchBucketMsg` on a non-fresh
bucket, `RefetchStaleBuckets`) SHALL bump the bucket's first-page generation
and reset the next-page in-flight and failure flags. Responses carrying a
superseded generation, or arriving for a missing bucket, MUST be ignored
without model changes or error notifications. A next-page response for the
current generation SHALL clear `loading_more` and append only unseen record ids
after the rows already shown while keeping `total` and any `Stale` status, or on
failure keep rows, cursor and `Stale` status and surface the error.

#### Scenario: Trigger repeats mid-flight

- **WHEN** a bucket has a next-page request in flight (`loading_more` true,
  status `LoadingMore`, `next_cursor` set) and another load-more request arrives
- **THEN** no request is issued
- **AND** the bucket's state is unchanged

#### Scenario: Invalidation during a next-page request

- **WHEN** an SSE invalidation marks a bucket stale while its next-page request
  is still in flight, another load-more trigger arrives before it lands, and
  that page response lands successfully before the debounced
  `RefetchStaleBuckets` refetch starts
- **THEN** no second next-page request is issued while the first is in flight
  and the loading indicator remains shown until the page lands
- **AND** that page lands with the unchanged current generation, appends its
  unseen rows after the loaded rows and keeps the `Stale` status instead of
  flipping to `Live`
- **AND** when its 750 ms debounce timer then fires, the pending stale-bucket
  refetch runs and fetches a first page

#### Scenario: Late superseded page response

- **WHEN** a next-page request is in flight, a first-page refetch starts a newer
  generation, and the earlier next-page response then arrives (success or error)
- **THEN** the late response is ignored: rows, cursor, `total`, status and the
  in-flight refresh state are unchanged
- **AND** no error notification is emitted for a late failed page response

#### Scenario: Overlapping page rows are deduplicated

- **WHEN** a successful next-page response for the current generation repeats
  some record ids already held in the bucket
- **THEN** each record id appears once, existing rows keep their positions and
  only unseen rows are appended after them

### Requirement: Exact totals on record pages

`POST /records/find` SHALL accept `include_total` (default `false`). When it is
`true` the response SHALL carry `total`: the exact number of records matching
the request's filter criteria within the caller's RBAC scope, computed
independently of `cursor` and `limit`. When it is `false` or absent, `total`
MUST be `null` and no count query MUST run. The cursor payload version MUST
remain `"v": 1`.

#### Scenario: Total on the first page

- **WHEN** the client posts `{"patient_id": "PAGE_PAT", "limit": 3,
  "include_total": true}` and 8 records match
- **THEN** the response holds 3 items, a `next_cursor` and `total` 8

#### Scenario: Total ignores the cursor

- **WHEN** the client fetches the second page of the same query with
  `include_total: true`
- **THEN** `total` is still 8

#### Scenario: Not requested

- **WHEN** the client posts the same query without `include_total`
- **THEN** the response `total` is `null`

#### Scenario: Total is scoped by the filters

- **WHEN** the client posts `{"patient_id": "NONEXISTENT", "include_total": true}`
- **THEN** the response holds no items and `total` 0

#### Scenario: Total follows the caller's scope

- **WHEN** a regular user's query hides records excluded by the unique-by
  violation filter
- **THEN** `total` equals the number of records reachable by paging that query
  to its end

### Requirement: Dashboard counters show server totals

The admin dashboard "Records" stat and each worklist group badge SHALL display
the bucket's `total` once its first page has loaded, not the number of loaded
rows, and SHALL keep displaying it as further pages load. While no `total` is
loaded they SHALL display the number of loaded rows.

#### Scenario: Admin records stat

- **WHEN** the admin overview bucket holds 100 loaded rows with `total` 250
- **THEN** the "Records" stat shows 250

#### Scenario: Worklist badge

- **WHEN** the "pending" worklist group holds 100 loaded rows with `total` 180
- **THEN** the group header shows 180

#### Scenario: Counter survives a second page

- **WHEN** the user loads the second page of a bucket whose `total` is 250
- **THEN** the counter still shows 250

#### Scenario: Total not loaded yet

- **WHEN** a bucket's first page has not arrived
- **THEN** its counter shows 0

### Requirement: Refresh keeps the loaded depth

When a bucket with N loaded rows is refetched after invalidation — SSE-driven
or on revisit — the client SHALL issue a single first-page request with
`limit` `min(max(N, 100), 1000)` and `include_total: true`, so the list keeps
its depth and its total is refreshed. A bucket deeper than 1000 rows SHALL be
trimmed to the 1000 leading rows of the current order. While that first-page
refresh is in flight no next-page request MUST start, and its response MUST
apply only if the bucket's first-page generation still matches it.

#### Scenario: Three pages loaded

- **WHEN** a bucket holds 300 rows and an SSE event marks it stale
- **THEN** one request is issued with `limit` 300 and `include_total: true`
- **AND** the bucket holds the 300 leading rows of the current order with a
  `next_cursor` after them

#### Scenario: Deeper than the cap

- **WHEN** a bucket holds 2500 rows and is refetched
- **THEN** one request is issued with `limit` 1000
- **AND** the bucket holds 1000 rows with a `next_cursor`

#### Scenario: Next-page requests are unchanged

- **WHEN** the user loads the next page of a bucket
- **THEN** the request carries `limit` 100 and no `include_total`

#### Scenario: No next page during a first-page refresh

- **WHEN** a first-page refresh is in flight (`refreshing` true, including a
  silent stale-bucket refetch that still shows `Stale` status)
- **THEN** a load-more trigger issues no next-page request and leaves the
  bucket unchanged

