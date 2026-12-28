## Why

On a host serving several Clarinet deployments under one origin, every deployment reads the same override cookie: `clarinet/api/dependencies.py` does `request.cookies.get("clarinet_storage_path_client")`. Starlette 1.10.0 `cookie_parser` builds one dict with last-wins overwrite, and `Request.cookies` `update()`s that dict across every `cookie` header line, so among same-name cookies the last one parsed wins. Browsers order the `Cookie` header by cookie path length (longer `Path` first), so a sub-path deployment receives the root deployment's `Path=/` cookie last and adopts its value. RFC 6265 Section 4.2.2 says servers SHOULD NOT rely upon the serialization order, and `Path`/`Domain` attributes are not returned in the `Cookie` header, so neither order nor attributes can disambiguate same-name cookies server-side.

Only header-less formosh submits (`POST`/`PATCH /records/{id}/submit` for record types with a `slicer_result_validator`) consume the cookie, and a wrong value becomes a wrong `effective_client_base` in `_translate_paths_for_client` (`clarinet/services/slicer/context.py:294-296`): Slicer path translation points at another deployment's client share.

## What Changes

- Name the storage-path override cookie per deployment: the root deployment keeps the legacy `clarinet_storage_path_client`; a sub-path deployment uses `clarinet_storage_path_client_<lowercase hex of utf-8 base_path>` (for example `/sub` → `clarinet_storage_path_client_2f737562`). The name is produced by a public pure helper on each side: `storage_cookie_name_for_base_path` in `clarinet/api/dependencies.py` and `cookie_name_for` in `clarinet/frontend/src/utils/client_settings.gleam`, with byte-identical output.
- Backend (`clarinet/api/dependencies.py`): `get_client_storage_path` resolves the deployment `base_path` in priority order — `request.scope["app"].root_path`, else `request.scope["root_path"]`, else `settings.root_url` — and reads only the resulting cookie name. Header-first precedence and all edge semantics stay exactly as they are (non-empty header wins; empty header falls to the cookie; whitespace-only header is rejected without consulting the cookie); `unquote` once; validation block unchanged.
- Frontend mirror (`clarinet/frontend/src/utils/client_settings.gleam`): `save` writes/deletes the scoped cookie at `Path={base_path}/` and, on a sub-path only, deletes the stale legacy cookie at that same path — never touching the root `Path=/` cookie; `set_cookie` and `delete_cookie` of the same name never share one `effect.batch`; the `load_sync` cookie fallback reads the scoped name.
- Startup self-heal: new `sync_cookie_from_local_storage()` mirrors the path-scoped `localStorage` value into the scoped cookie and deletes the stale sub-path legacy cookie at `Path={base_path}/`; it is a no-op on root and never copies a cookie value; wired into the existing `effect.batch` in `clarinet/frontend/src/main.gleam` `init`.
- Docs and `CHANGELOG.md` updated, including the accepted upgrade compromise (automatic migration for post-#653 savers via path-scoped `localStorage`; a narrow pre-#653 sub-path case may show an empty Settings field once until an explicit Save).

## Capabilities

### New Capabilities

- `storage-path-transport`: per-deployment transport of the client storage-path override — header precedence, deterministic scoped cookie naming, server-side cookie read rules, frontend cookie mirror and startup self-heal, and the `settings.storage_path_client` fallback.

### Modified Capabilities

None — `openspec/specs/` has no storage-path transport capability today.

## Impact

- Backend: `clarinet/api/dependencies.py`; backend tests: `tests/test_slicer_context.py`.
- Frontend: `clarinet/frontend/src/utils/client_settings.gleam`, `clarinet/frontend/src/main.gleam`; frontend tests: `clarinet/frontend/test/client_settings_test.gleam`.
- Docs: `CHANGELOG.md`, `.claude/rules/api-deps.md`, `.claude/rules/api-urls.md`, `docs/kb/imaging-stack.md`, `clarinet/services/slicer/CLAUDE.md`.
- OpenSpec: this change folder `openspec/changes/storage-cookie-name-isolation/` (incl. `.openspec.yaml`).
- No DB schema, HTTP API schema, dependency or lockfile change; no other `openspec/` paths.

## Non-Goals

- No session-cookie or `_scope_cookie_name` changes; `clarinet/api/auth_config.py` and session-auth files untouched.
- No `clarinet/settings.py` changes; no global change to how `request.cookies` is parsed elsewhere.
- No `gleam_formosh`/`rsvp` changes; cookie transport is NOT moved to formosh headers (separate follow-up, not tracked here); `clarinet/frontend/src/utils/http_client.gleam` header path untouched.
- No lockfile/manifest changes (`uv.lock`, `pyproject.toml`, `gleam.toml`, `manifest.toml`).
- No `record_types/edit` (`PATCH /records/types/{name}`) behaviour change — that form does not use `ClientStoragePathDep`.
- No raw `Cookie` header parsing, no first-match/last-match order heuristics, no `__Host-`/`__Secure-` cookie prefixes.
