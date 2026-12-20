## ADDED Requirements

### Requirement: Activity feed pages past the first hundred rows

The events and runs tabs of the activity feed — record, patient and global
sources — SHALL load their first page with explicit `skip` and `limit` and
SHALL render the shared load-more control (sentinel and "Load more" button)
while more rows remain. Whether more rows remain MUST be derived from a probe
row: the client requests one row more than it shows and drops the extra —
except at the 1000-row server cap, where the request carries no probe row and
a full page is treated as having more rows; the next load-more ends the feed
if none remain.

#### Scenario: Second page of events

- **WHEN** the global feed shows 100 of 150 events and the next page is
  requested
- **THEN** the client requests the rows after the 100th, one more than the page
  size
- **AND** the feed shows 150 events and renders no load-more control

#### Scenario: One request in flight

- **WHEN** the next page is requested again while it is still loading
- **THEN** no second request is issued
- **AND** the tab's loading state is unchanged

### Requirement: Appended feed rows are deduplicated

Rows arriving on a later page whose id is already shown MUST be dropped, and
the order of the rows already shown MUST NOT change.

#### Scenario: Live insert shifts the offset

- **WHEN** a new event lands at the top of the feed between the first and the
  second page, so the second page repeats the last event of the first
- **THEN** that event is shown once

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
every user's email resolves on the lists that show it.

#### Scenario: More than a hundred users

- **WHEN** the deployment has 150 users and an admin opens a page that shows
  the assigned-user column
- **THEN** all 150 users are cached and every email resolves

#### Scenario: The server accepts the cap

- **WHEN** a client calls `GET /user/?limit=1000`
- **THEN** the response is 200 and holds every user
