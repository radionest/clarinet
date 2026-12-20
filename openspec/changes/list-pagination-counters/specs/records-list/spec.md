## ADDED Requirements

### Requirement: Records lists page past the first hundred rows

Every surface that renders a record bucket — the Records page, the Admin records
section, the patient, study and record-type detail pages and each dashboard
worklist group — SHALL let the user reach every record of that bucket through a
shared load-more control rendered under the rows. The control MUST request the
next page when its sentinel approaches the viewport and when its "Load more"
button is clicked, and the returned page MUST be appended after the rows
already shown. The control MUST NOT render while the bucket has no
`next_cursor`. While a page is in flight the control SHALL show a loading
indicator in place of the sentinel and the button.

#### Scenario: Sentinel reaches the viewport

- **WHEN** a bucket shows 100 of 250 matching records and the sentinel scrolls
  within the prefetch margin of the viewport
- **THEN** one load-more request is issued for that bucket
- **AND** the next 100 records appear after the first 100 with no duplicate
  record id

#### Scenario: Button fallback

- **WHEN** the sentinel has not triggered (for example IntersectionObserver is
  unavailable) and the user clicks "Load more"
- **THEN** the same load-more request is issued and the page is appended

#### Scenario: Last page

- **WHEN** a page lands with no `next_cursor`
- **THEN** neither the sentinel nor the button renders

#### Scenario: Sentinel re-arms after each page

- **WHEN** a page has landed and the sentinel is still within the prefetch
  margin
- **THEN** the next page is requested once

#### Scenario: A page fails to load

- **WHEN** a load-more request fails
- **THEN** the rows already loaded stay on screen
- **AND** the failure is surfaced and the button requests the page again on
  click

### Requirement: One page request in flight per bucket

A load-more request for a bucket whose status is `LoadingMore` MUST be ignored:
no second request with the same cursor and no change to the bucket.

#### Scenario: Trigger repeats mid-flight

- **WHEN** a bucket is `LoadingMore` with a `next_cursor` and another load-more
  request arrives for it
- **THEN** no request is issued
- **AND** the bucket's status and rows are unchanged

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
trimmed to the 1000 leading rows of the current order.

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
