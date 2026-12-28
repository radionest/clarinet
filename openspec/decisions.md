# Decision register

This file owns every globally-cited decision namespace for the project: `D<n>`
for study and pipeline design decisions, `F<n>` for the clarinet framework-API
mapping. It is a sibling of `openspec/specs/`, belongs to no change, and is
never moved or archived — a `→ D<n>` or `→ F<n>` pointer from source, tests or
documentation resolves here permanently.

**This file answers "why", and nothing else.** An entry states a choice this
project made and the date it was settled — not the evidence that supported it,
and not what else was tried.
How a dependency *behaves* is not a decision and belongs in the code, or in the
path-scoped rule that loads where it is acted on.

A change drafts its decisions in its own `design.md`, where they are argued and
revised, and writes each one here when the number is coined. A superseded entry
is revised in place with its revision date, never deleted. An entry whose
content turns out to be mechanism is **retired** to a one-line stub naming the
date and where the content went, so every pointer still resolves.

A number is never reused. Numbers are unique within a namespace, not across
them. `D<n>` entries sit under `###` sections and ascend within one, and the
index maps every one of them to its section; `## Framework mapping` holds
retired `F<n>` stubs only.

Archiving a change MUST, after the delta-spec sync and before moving the change
directory, append every decision the change coined to this register and leave a
one-line pointer in its `design.md`. Same stop-on-failure semantics as the spec
sync: on failure nothing moves.

Before coining a decision number, check it against this register AND every
other change's `design.md`. Numbers are unique within a namespace across all
changes, active and archived.

## Decisions

### Index

| # | Section | Decision |
|---|---|---|
| D15 | [Admin CLI password reset](#d15-admin-cli-password-reset-targets-any-existing-user) | `admin reset-password` targets any existing user; the `is_superuser` guard was a false restriction |
| D16 | [Date-first ISO rendering of the studyseries cell](#d16-date-first-iso-rendering-of-the-studyseries-cell) | the shared study/series cell leads with the ISO study date, no separate column, no locale formatting |
| D17 | [study_date sort key with a STUDY_ALIAS join](#d17-study_date-sort-key-with-a-study_alias-join) | `study_date_asc`/`study_date_desc` sort via a per-query `aliased(Study)` outerjoin, NULLS LAST, id tie-break |
| D18 | [Keyset cursor stays v1](#d18-keyset-cursor-stays-v1) | study-date cursors ride the unmodified v1 payload; dates encode as ISO strings |
| D19 | [Frontend sort mirror](#d19-frontend-sort-mirror) | `StudyDateAsc`/`StudyDateDesc` ADT + header key `"study_date"`; page update arms stay generic |
| D20 | [Masked rows show the 1976-01-01 sentinel](#d20-masked-rows-show-the-1976-01-01-sentinel) | masked study dates display the API sentinel verbatim; the UI never special-cases it |
| D30 | [Retention is an operator-owned verbatim keep-list of top-level tags](#d30-retention-is-an-operator-owned-verbatim-keep-list-of-top-level-tags) | `anon_retain_tags` keeps listed tags verbatim, top-level only; the retaining project owns auditing their values |
| D31 | [Identity tags and private tags are reserved](#d31-identity-tags-and-private-tags-are-reserved) | the identity tags the anonymizer replaces itself and private tags are rejected in the retain list, never silently overridden |
| D32 | [Date replacement is a recursive post-pass on the library's sentinels](#d32-date-replacement-is-a-recursive-post-pass-on-the-librarys-sentinels) | `anon_date_replacement` overwrites the DA/DT sentinels after the profile pass; `None` keeps them |
| D33 | [The study_date sort orders and pages on the date the viewer is shown](#d33-the-study_date-sort-orders-and-pages-on-the-date-the-viewer-is-shown) | non-superusers sort masked studies on the sentinel and get it in the cursor; the stored date never reaches them |
| D34 | [Exact totals ride `RecordPage` behind `include_total`](#d34-exact-totals-ride-recordpage-behind-include_total) | `POST /records/find` answers `include_total` with an exact count over the list's own criteria; no separate counting endpoint |
| D35 | [Sentinel is a custom element bridged through `event.on`](#d35-sentinel-is-a-custom-element-bridged-through-eventon) | `<clarinet-sentinel>` + IntersectionObserver dispatch a custom event; the "Load more" button stays as the fallback and the retry-only control after a failed page |
| D36 | [Refresh refetches at the loaded depth](#d36-refresh-refetches-at-the-loaded-depth) | a stale list is refetched with `limit` = rows shown (100–1000) in one request instead of page 1 |
| D37 | [Activity feed pages by offset with id-deduplicated appends](#d37-activity-feed-pages-by-offset-with-id-deduplicated-appends) | `skip` / `limit` plus a probe row, rows deduplicated by id, `skip` advancing by server rows consumed; pipeline runs tie-break on `id` |
| D38 | [Nested reference UIDs are remapped by a root-bounded post-pass](#d38-nested-reference-uids-are-remapped-by-a-root-bounded-post-pass) | one recursive pass after the library call remaps `U` UIDs at any depth the profile does not reach; `X/Z/U*` reference sequences are kept via `base_rules_gen` |

## Decision entries

### D15: Admin CLI password reset targets any existing user

Settled 2026-10-02 (change: `admin-reset-any-user`). The CLI password-reset
helper matches by email and resets regardless of `is_superuser`; renamed
`reset_admin_password` → `reset_user_password`. The dropped guard read as
security but protected nothing — CLI access already implies shell access to
the server and its database. Sessions are revoked on reset (inherited from
`update_password`'s #651 semantics; the pre-#651 "no revocation" stance
died with the API path's own change).

### D16: Date-first ISO rendering of the study/series cell

Settled 2026-10-29 (change: `study-date-records-list`). The shared
study/series cell renders the study part as `<ISO study date>
<study_description>` (`2024-05-12 abdomen`), with the series part and the
`" / "` join unchanged; records without a study keep `-`. No separate
column and no locale formatting — the ISO date arrives from Pydantic as-is,
and the fixed-width leading token is what makes repeated descriptions
scannable down the column.

### D17: study_date sort key with a STUDY_ALIAS join

Settled 2026-10-29 (change: `study-date-records-list`). `POST /records/find`
gains `study_date_asc` / `study_date_desc`, resolved through a new
`_SortColumnKind.STUDY_ALIAS` and a per-query `aliased(Study)` outerjoin in
`find_page`, mirroring the existing `MODALITY_ALIAS` pattern. Null study
dates sort last in both directions and the order tie-breaks on
`Record.id ASC` — both provided by the generic keyset paths. Like
`MODALITY_ALIAS`, `extract_key` reads the eager-loaded relationship, so
`selectinload(Record.study)` must stay in `_build_criteria_query`.

### D18: Keyset cursor stays v1

Settled 2026-10-29 (change: `study-date-records-list`). Study-date cursors
use the unmodified version-1 payload: the `date` encodes as an ISO string
through the existing `_to_json_safe` fallback and decodes via
`date.fromisoformat` in the spec's `cast_cursor`. Additive sort orders must
not invalidate previously issued cursors.

### D19: Frontend sort mirror

Settled 2026-10-29 (change: `study-date-records-list`). The frontend
`SortOrder` ADT gains `StudyDateAsc` / `StudyDateDesc`, the header column
key is `"study_date"`, and `sort_to_backend_string` emits the backend
strings verbatim. The consuming pages' `ColumnHeaderClicked` arms are
generic (`table_sort.next_sort` / `write_sort`) and take no page changes;
distinct constructors keep distinct cache-bucket keys via `key_to_topic`.

### D20: Masked rows show the 1976-01-01 sentinel

Settled 2026-10-29 (change: `study-date-records-list`). Rows masked by
`mask_patient_data` display the API's `1976-01-01` sentinel as the leading
date token, exactly as the Studies section already does. The UI never
special-cases the sentinel: it renders whatever date the payload carries.

### D30: Retention is an operator-owned verbatim keep-list of top-level tags

Settled 2026-12-03 (change: `anon-retention-settings`). `anon_retain_tags`
names DICOM keywords or `GGGG,EEEE` pairs that the anonymizer keeps verbatim,
as keep rules on top of the hardcoded `SeriesDescription` one; top-level
elements only. Retention is never "clean": the retaining project owns auditing
its cohort's values. A list over named DICOM option presets because every
preset but "retain" needs scrubbing the library does not implement; for sex
and age the list is DICOM PS3.15's Retain Patient Characteristics option.

### D31: Identity tags and private tags are reserved

Settled 2026-12-03 (change: `anon-retention-settings`). `PatientID`,
`PatientName`, `StudyInstanceUID`, `SeriesInstanceUID`, `SOPInstanceUID` and
`FrameOfReferenceUID` cannot appear in `anon_retain_tags`, nor can a private
tag: both raise at settings load and in `DicomAnonymizer`. The six are the
anonymized copy's identity — a retain rule silently wins over the
anonymizer's own setters; a private tag is removed before the profile pass,
so retaining one would silently do nothing. A warning was rejected as no
control for a setting that re-identifies patients.

### D32: Date replacement is a recursive post-pass on the library's sentinels

Settled 2026-12-03 (change: `anon-retention-settings`). `anon_date_replacement`
overwrites the `00010101` and `00010101010101.000000+0000` sentinels after the
profile pass, at every nesting depth; `None` keeps them and times stay
midnight. A post-pass because the library's extra rules reach top-level tags
only while the sentinel also lands inside processed sequences, and patching
the library would be module-global. A per-patient date shift would also keep
age at study and study order, but needs the pre-walk originals and its own
setting — deferred.

### D33: The study_date sort orders and pages on the date the viewer is shown

Settled 2026-12-08 (change: `study-date-records-list`). `study_date_asc` /
`study_date_desc` order and keyset-page a non-superuser's rows on the study
date that viewer is shown — `MASKED_STUDY_DATE` wherever
`mask_record_patient_data` replaces the date — and the cursor key of such a
row is the sentinel; superusers sort on the stored date. The cursor is plain
base64 JSON and an ordering is itself a statement about stored values, so
sorting on `Study.date` handed non-superusers every masked study's real
acquisition date. The sentinel is defined once, in
`clarinet/models/study.py`, for the mask and the sort alike.
### D34: Exact totals ride `RecordPage` behind `include_total`

Settled 2026-12-08 (change: `list-pagination-counters`). `POST /records/find`
takes `include_total` (default `false`) and answers with `total` — an exact
count over the same criteria as the items, RBAC scope included — rather than
getting a separate counting endpoint. The criteria builder already encodes
every filter and the caller's scope, so a total derived from it is by
construction the number of rows the user can page through; a second route would
re-derive the same criteria and could drift from the list. The count is opt-in
because only first-page fetches need it. Estimated counts were rejected:
research deployments count tens of thousands of rows over indexed filters, and
`/admin/stats` already runs exact counts.

### D35: Sentinel is a custom element bridged through `event.on`

Settled 2026-12-08 (change: `list-pagination-counters`). Infinite scroll uses a
`<clarinet-sentinel>` custom element registered once in `main.init`: an
IntersectionObserver dispatches a bubbling custom event that the element's
`event.on` turns into the page's load-more message, and the "Load more" button
stays as the fallback. Lustre 5.6 attaches `event.on` listeners on the node
itself and effects cannot reach the DOM, so a custom element is the only bridge
that needs no runtime patch; IntersectionObserver works with whichever element
scrolls, and these pages scroll the window. A `scroll` listener with
`event.throttle` was rejected because it needs an inner scroll container, and
list virtualization because lists stay in the hundreds of DOM rows.

Refined 2026-12-28: sentinel auto re-arm applies after successful pages only.
After a failed page the control renders the button alone (`retry_only`) and
omits the sentinel node entirely, so the observer cannot auto-retry in a loop —
a retry is an explicit user action taken while loaded rows and cursor or
offset are kept.

### D36: Refresh refetches at the loaded depth

Settled 2026-12-08 (change: `list-pagination-counters`). A stale list is
refetched with a `limit` equal to the number of rows already shown — at least
100, at most 1000 — in one request, instead of the first 100. With infinite
scroll, collapsing to the first page throws away what the reader scrolled for
on every SSE invalidation; a first page with a larger limit is the same head of
the list, so one request restores the depth and refreshes the total. The cost
grows with depth, bounded by the server's 1000-row cap; deeper lists are
trimmed to their 1000 leading rows.

Refined 2026-12-28: next-page requests are barred while a first-page refresh is
in flight, and responses are matched to the first-page generation current at
dispatch, so an older page cannot overwrite refreshed rows or flip a pending
`Stale` invalidation back to `Live` before it is refetched.

### D37: Activity feed pages by offset with id-deduplicated appends

Settled 2026-12-08 (change: `list-pagination-counters`). Audit events and
pipeline runs keep `skip` / `limit` paging: the feed requests one probe row
past the page size to learn whether more remain (none at the 1000-row cap,
where a full page is assumed to have more), drops rows whose id is already
shown, and pipeline runs gain an `id` tie-break so pages are stable. The
endpoints already take `skip` / `limit`; keyset cursors would add a second
paging style for lists that are read occasionally. Small overlaps from rows
inserted at the top between pages are absorbed by id dedup.

Refined 2026-12-28: `skip` tracks server rows consumed rather than unique
displayed count so bursts larger than a page or all-duplicate pages still
advance instead of stalling; load-more generations are decoupled from refresh
generations so a silent refresh neither clears an in-flight page's busy flag
nor invalidates its result; and a failed load-more keeps rows on screen and
offers button-only retry with a global error (401 escalates to logout alone)
rather than auto-retrying or replacing the list with an error page.

### D38: Nested reference UIDs are remapped by a root-bounded post-pass

Settled 2026-12-28 (change: `fix-anon-nested-uids`). The library applies its
rules top-level only and blanks `X/Z/U*` items, so one post-pass after the
library call remaps `U` UIDs at any depth it does not reach and keeps the two
`X/Z/U*` reference sequences (`ReferencedImageSequence`, `SourceImageSequence`)
— neutralized to `keep` through the public `base_rules_gen` — with remapped
UIDs. Library-owned sequences are skipped at the root only, so nothing is hashed
twice and a `SourceImageSequence` nested in per-frame groups is still reached.
Top-level behaviour and the 2023 rule tables are unchanged. Hardcoding the
sequences of #631 was rejected because about 300 unhandled SQ tags carry `U`
UIDs; patching library-private tables was rejected as module-global and
upgrade-fragile. Retention stays top-level only (D30), and rejecting UID / SQ
retain tags is #737, not this decision.

## Framework mapping

(retired `F<n>` stubs only)
