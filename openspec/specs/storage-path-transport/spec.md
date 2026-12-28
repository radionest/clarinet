# storage-path-transport Specification

## Purpose
TBD - created by archiving change storage-cookie-name-isolation. Update Purpose after archive.
## Requirements
### Requirement: Storage path header takes precedence over cookies

`get_client_storage_path` in `clarinet/api/dependencies.py` SHALL prefer a non-empty `X-Clarinet-Storage-Path-Client` request header over any cookie. An empty header value SHALL fall through to the deployment's own cookie. A whitespace-only header value SHALL continue to bypass the cookie entirely and be rejected by validation, returning `None`.

#### Scenario: Non-empty header overrides any cookie

- **WHEN** a request carries `X-Clarinet-Storage-Path-Client: //share/from_header` together with storage-path cookies (root legacy, scoped, or both)
- **THEN** `get_client_storage_path` returns `//share/from_header`
- **AND** no cookie value is consulted

#### Scenario: Empty header falls through to the scoped cookie

- **WHEN** a sub-path request carries an empty `X-Clarinet-Storage-Path-Client` header and a valid scoped cookie
- **THEN** `get_client_storage_path` returns the scoped cookie value

#### Scenario: Whitespace-only header is rejected without consulting cookies

- **WHEN** a request carries a whitespace-only `X-Clarinet-Storage-Path-Client` header value
- **THEN** `get_client_storage_path` returns `None`
- **AND** no cookie is read as a fallback

### Requirement: Cookie name is derived deterministically from the deployment base path

`storage_cookie_name_for_base_path(base_path: str) -> str` in `clarinet/api/dependencies.py` SHALL return `"clarinet_storage_path_client"` when the base path normalizes to `""` (root), and `"clarinet_storage_path_client_" + normalized.encode("utf-8").hex()` otherwise, where normalization is `base_path.rstrip("/")`. The Gleam mirror `cookie_name_for(base_path: String) -> String` in `clarinet/frontend/src/utils/client_settings.gleam` SHALL produce byte-identical names for the same `config.base_path()` input. The names for the pinned vectors are exactly: `""` → `clarinet_storage_path_client`; `/sub` → `clarinet_storage_path_client_2f737562`; `/liver` → `clarinet_storage_path_client_2f6c69766572`; `/nir/lung-ct.v2` → `clarinet_storage_path_client_2f6e69722f6c756e672d63742e7632`; `/a-b` → `clarinet_storage_path_client_2f612d62`; `/a_b` → `clarinet_storage_path_client_2f615f62`.

#### Scenario: Root base path keeps the legacy name

- **WHEN** `storage_cookie_name_for_base_path` is called with `""` or with `"/"` (which normalizes to `""`)
- **THEN** it returns `"clarinet_storage_path_client"`

#### Scenario: Sub-path base paths map to distinct hex-suffixed names

- **WHEN** `storage_cookie_name_for_base_path` is called with `/sub`, `/liver`, `/nir/lung-ct.v2`, `/a-b`, or `/a_b`
- **THEN** it returns exactly `clarinet_storage_path_client_2f737562`, `clarinet_storage_path_client_2f6c69766572`, `clarinet_storage_path_client_2f6e69722f6c756e672d63742e7632`, `clarinet_storage_path_client_2f612d62`, or `clarinet_storage_path_client_2f615f62` respectively
- **AND** different base paths never collide on one cookie name

#### Scenario: Trailing slash does not change the cookie name

- **WHEN** `storage_cookie_name_for_base_path` is called with `/sub/`
- **THEN** it returns `clarinet_storage_path_client_2f737562`, the same name as for `/sub`

### Requirement: Root deployments keep reading the legacy cookie

A deployment whose resolved base path normalizes to `""` SHALL look up exactly `clarinet_storage_path_client` in `request.cookies` and MUST NOT read any hex-suffixed cookie name.

#### Scenario: Root request with legacy cookie uses its value

- **WHEN** a root request carries a valid `clarinet_storage_path_client` cookie and no storage-path header
- **THEN** `get_client_storage_path` returns that cookie value

#### Scenario: Root request ignores hex-suffixed cookies

- **WHEN** a root request carries only `clarinet_storage_path_client_2f737562` and no legacy cookie
- **THEN** `get_client_storage_path` returns `None`

### Requirement: Sub-path deployments read only their own scoped cookie

A deployment whose resolved base path is non-empty SHALL look up only `storage_cookie_name_for_base_path(base_path)` in `request.cookies` via a plain dict get. It MUST NOT read `clarinet_storage_path_client` under any condition — the legacy cookie MUST be ignored whether it appears before or after the scoped cookie on the wire, and whether it travels on the same `Cookie` header line or a separate one. Cookie order MUST NOT be used to select a value: RFC 6265 Section 4.2.2 states servers SHOULD NOT rely upon the serialization order, and `Path`/`Domain` are not returned in the `Cookie` header.

#### Scenario: Legacy cookie first on the wire is ignored

- **WHEN** a `/sub` request carries `clarinet_storage_path_client=<root value>` followed by `clarinet_storage_path_client_2f737562=<sub value>` on one `Cookie` header line
- **THEN** `get_client_storage_path` returns `<sub value>`

#### Scenario: Legacy cookie last on the wire is ignored

- **WHEN** a `/sub` request carries `clarinet_storage_path_client_2f737562=<sub value>` followed by `clarinet_storage_path_client=<root value>` on one `Cookie` header line
- **THEN** `get_client_storage_path` returns `<sub value>`
- **AND** Starlette last-wins resolution cannot substitute the root value

#### Scenario: Legacy cookie on a separate Cookie header line is ignored

- **WHEN** a `/sub` request carries the legacy cookie and the scoped cookie on two separate `Cookie` header lines in either order
- **THEN** `get_client_storage_path` returns the scoped cookie value

#### Scenario: Only the legacy cookie present means no cookie value

- **WHEN** a `/sub` request carries only `clarinet_storage_path_client=<root value>`
- **THEN** `get_client_storage_path` returns `None`

### Requirement: Missing scoped cookie falls back to settings

When a sub-path request carries no readable scoped cookie, `get_client_storage_path` SHALL return `None`, and `build_slicer_context_async` SHALL then use `settings.storage_path_client` as the client base (the existing fallback path in `clarinet/services/slicer/context.py`).

#### Scenario: Root-only cookie present on a sub-path submit

- **WHEN** a header-less formosh submit arrives at a `/sub` deployment carrying only the root `Path=/` legacy cookie
- **THEN** `get_client_storage_path` returns `None`
- **AND** the Slicer context `effective_client_base` is built from `settings.storage_path_client`, not from the root cookie value

#### Scenario: No storage cookies at all

- **WHEN** a sub-path request carries no storage-path cookie at all
- **THEN** `get_client_storage_path` returns `None`
- **AND** `settings.storage_path_client` is used

### Requirement: Scoped cookie decoding and validation are unchanged with no cross-name fallback

The scoped cookie value SHALL be percent-decoded with `unquote` exactly once (not `unquote_plus`, not twice) and validated exactly as today: strip surrounding whitespace, empty → `None`, length ≤ 512, printable ASCII `0x20..0x7E`, returning `None` without raising. An invalid, oversize, or non-ASCII scoped cookie value MUST yield `None` and MUST NEVER cause a fallback read of the legacy `clarinet_storage_path_client` cookie. Warning logs SHALL attribute the checked value to `"<cookie name> cookie"`.

#### Scenario: Valid URL-encoded scoped value is decoded once

- **WHEN** a `/sub` request carries `clarinet_storage_path_client_2f737562=%2F%2Fshare%2Fsub_client`
- **THEN** `get_client_storage_path` returns `//share/sub_client`

#### Scenario: Invalid scoped value never falls back to the legacy cookie

- **WHEN** a `/sub` request carries a scoped cookie whose value is oversize (more than 512 characters), non-ASCII, or empty after stripping, together with a valid legacy root cookie
- **THEN** `get_client_storage_path` returns `None`
- **AND** the legacy cookie value is never returned

### Requirement: Frontend mirrors the scoped cookie and never touches foreign scopes

`clarinet/frontend/src/utils/client_settings.gleam` SHALL use `cookie_name_for(config.base_path())` wherever it reads or writes the storage-path cookie. On `save` it SHALL set the scoped cookie with `Path` equal to `config.base_path()` followed by `/` (root: `Path=/` and the legacy name, with behaviour and effect set identical to today), and when the base path is non-empty it SHALL additionally delete the legacy cookie scoped to that same path. It MUST NOT write or delete any cookie outside its own `Path={base_path}/` scope — in particular it MUST NEVER set or delete the root `Path=/` legacy cookie from a sub-path deployment — and MUST NOT emit `set_cookie` and `delete_cookie` for the same cookie name in one `effect.batch`. The startup sync `sync_cookie_from_local_storage()` SHALL be wired into the existing `effect.batch` in `clarinet/frontend/src/main.gleam` `init`; on a sub-path it SHALL take its value ONLY from path-scoped `localStorage` (MUST NOT go through the cookie fallback of `load_sync`), SHALL set the scoped cookie when a non-empty path is stored, and SHALL delete both the scoped and the stale legacy cookie at `Path={base_path}/` when no path is stored; it MUST be a no-op on root and MUST NEVER copy any cookie value into the scoped cookie.

#### Scenario: Save on a sub-path writes the scoped cookie and cleans the stale legacy at its own path

- **WHEN** the user saves a non-empty storage path on a deployment at `/sub`
- **THEN** the effects set `clarinet_storage_path_client_2f737562` with `Path=/sub/` and delete `clarinet_storage_path_client` with `Path=/sub/`
- **AND** no effect targets the root `Path=/` legacy cookie

#### Scenario: Save on a sub-path with an empty path deletes only its own scope

- **WHEN** the user clears the storage path and saves on `/sub`
- **THEN** the effects delete `clarinet_storage_path_client_2f737562` and `clarinet_storage_path_client`, both with `Path=/sub/`
- **AND** the root `Path=/` legacy cookie survives

#### Scenario: Save on root is unchanged

- **WHEN** the user saves a storage path on a root deployment
- **THEN** the effects are exactly today's: set or delete `clarinet_storage_path_client` with `Path=/`
- **AND** no hex-suffixed cookie is written

#### Scenario: Same-name set and delete never share one batch

- **WHEN** `save` or the startup sync builds its cookie effect list
- **THEN** no `effect.batch` contains both `set_cookie` and `delete_cookie` for the same cookie name

#### Scenario: Startup sync on a sub-path restores from localStorage

- **WHEN** the SPA loads at `/sub` and path-scoped `localStorage` holds a non-empty storage path
- **THEN** the startup sync sets the scoped cookie with `Path=/sub/` and deletes the legacy cookie with `Path=/sub/`

#### Scenario: Startup sync with no localStorage path deletes stale cookies

- **WHEN** the SPA loads at `/sub` and path-scoped `localStorage` holds no storage path
- **THEN** the startup sync deletes the scoped cookie and the legacy cookie at `Path=/sub/` and sets no cookie

#### Scenario: Startup sync on root is a no-op

- **WHEN** the SPA loads at a root deployment
- **THEN** the startup sync emits no effects
- **AND** the legacy `Path=/` cookie is untouched

#### Scenario: Startup sync never copies a cookie value

- **WHEN** the SPA loads at `/sub` while a foreign root `Path=/` legacy cookie exists and path-scoped `localStorage` holds no storage path
- **THEN** the scoped cookie is not populated from any cookie value
- **AND** the stale legacy cookie at `Path=/sub/` is deleted

