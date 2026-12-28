## Context

A host can serve several Clarinet deployments under one origin: a root deployment (`Path=/`) and sub-path deployments (for example `Path=/sub/`). Both today write and read the same cookie name `clarinet_storage_path_client`. Starlette 1.10.0 `cookie_parser` builds one dict with last-wins overwrite and `Request.cookies` `update()`s across every `cookie` header line, and browsers send longer-`Path` cookies first — so on a header-less formosh submit the sub-path deployment parses the root deployment's value last and wins with it. RFC 6265 Section 4.2.2 says servers SHOULD NOT rely upon the serialization order, and `Path`/`Domain` are not returned in the `Cookie` header, so a server cannot tell same-name cookies apart. The only consumer is `get_client_storage_path` (`clarinet/api/dependencies.py`) feeding `_translate_paths_for_client`'s `effective_client_base` (`clarinet/services/slicer/context.py:294-296`).

All decisions below were approved by the operator (`.superpowers/sdd/sdd-plan-storage-cookie-name-isolation/approved-decisions.md`) and are binding.

## Decisions

### Cookie name contract shared by Python and Gleam

The normalized `base_path` is `""` for root, else a path with a leading `/` and no trailing `/` (the format of `config.base_path()` and of `root_path.rstrip("/")`). Root keeps the legacy name `"clarinet_storage_path_client"`, unchanged. A sub-path deployment uses `"clarinet_storage_path_client_" + lowercase_hex(utf8_bytes(base_path))`.

Python (`clarinet/api/dependencies.py`): `normalized = base_path.rstrip("/")`; `f"{_LEGACY_STORAGE_COOKIE_NAME}_{normalized.encode('utf-8').hex()}"`, exposed as the public pure function `storage_cookie_name_for_base_path(base_path: str) -> str`. Gleam (`clarinet/frontend/src/utils/client_settings.gleam`): `base_path |> bit_array.from_string |> bit_array.base16_encode |> string.lowercase`; `base16_encode` yields UPPERCASE hex, so `string.lowercase` is mandatory, and `string.to_utf8` does not exist in the pinned stdlib 1.3.1. Both sides produce byte-identical names.

Pinned vectors (tests use these as literals, never computed via the helper under test): `""` → `clarinet_storage_path_client`; `/sub` → `clarinet_storage_path_client_2f737562`; `/liver` → `clarinet_storage_path_client_2f6c69766572`; `/nir/lung-ct.v2` → `clarinet_storage_path_client_2f6e69722f6c756e672d63742e7632`; `/a-b` → `clarinet_storage_path_client_2f612d62`; `/a_b` → `clarinet_storage_path_client_2f615f62`.

This follows the established industry pattern of per-instance cookie namespacing on a shared host: WordPress hashes the site URL into auth-cookie names via `COOKIEHASH`, and Nextcloud namespaces its cookies with the per-instance `instanceid`. A per-deployment name is what makes same-name `Path` duplicates impossible in the first place, instead of trying to tell them apart after the fact.

- Rejected: `__Host-` prefix — the spec requires `Path=/` and no `Domain`, so a cookie scoped to `Path=/sub/` cannot carry it.
- Rejected: `__Secure-` prefix — it requires the `Secure` attribute, breaking stands that run on plain HTTP.

### Backend: base-path resolution and scoped cookie lookup

In `get_client_storage_path` the request's `base_path` is resolved in priority order:

1. `request.scope["app"].root_path` when the scope has `"app"` and `getattr(app, "root_path", None) is not None` — the normalized `root_path` from `create_app(root_path=...)` (`clarinet/api/app.py:574,590`) is the same value that feeds `FastAPI.root_path` and `<base href="$BASE_PATH/">` (`app.py:680`), so it is authoritative for the deployment this app instance serves; it is the primary source.
2. Else `request.scope.get("root_path")` when truthy (covers ASGI mounts where the app may not be in the scope).
3. Else `settings.root_url` — the last resort, matching `app = create_app(root_path=settings.root_url)` (`app.py:775`); `settings` is already imported in the module.

The base path is passed to `storage_cookie_name_for_base_path` (its `.rstrip("/")` makes normalization idempotent) and the fallback reads `cookie_raw = request.cookies.get(cookie_name)` — a plain Starlette dict `.get`. On a sub-path the legacy `clarinet_storage_path_client` cookie is NEVER read, under any condition. Header-first logic and its edge semantics stay EXACTLY as they are: `raw = request.headers.get("X-Clarinet-Storage-Path-Client")`, cookie fallback only under `if not raw:` (empty header falls to the cookie; whitespace-only header bypasses the cookie and is then dropped by the validator). The value is `unquote(cookie_raw)` exactly once (not `unquote_plus`, not twice) with `source = f"{cookie_name} cookie"` for the existing warning logs; the validation block (strip, empty, `<= 512`, printable ASCII `0x20..0x7E`, return `None` without raising) stays untouched. The docstring of `get_client_storage_path` is updated (header-first, per-deployment cookie name in root vs sub-path form, `encodeURIComponent`/`unquote` once, why the legacy cookie is not read on a sub-path, why cookie order is not used per RFC 6265 Section 4.2.2).

- Rejected: parsing the raw `Cookie` header to compare `Path` attributes or to pick a first-match value — `Path`/`Domain` are not sent in the `Cookie` header (RFC 6265 Section 4.2.2) and serialization order is not something servers SHOULD rely upon, so neither order nor attributes can identify which same-name cookie is which; a hand-rolled parser would also duplicate Starlette's parsing (`SimpleCookie` included).

### Frontend cookie mirror

In `clarinet/frontend/src/utils/client_settings.gleam`, replace the private `const cookie_name` with `const legacy_cookie_name = "clarinet_storage_path_client"` and add `import gleam/bit_array`. Add the public `pub fn cookie_name_for(base_path: String) -> String` (public because tests and module logic use it; its docstring states the input contract — the `config.base_path()` form — and the mirrored Python contract): root `""` → `legacy_cookie_name`, else `legacy_cookie_name <> "_" <> (base_path |> bit_array.from_string |> bit_array.base16_encode |> string.lowercase)`.

`load_sync()` keeps reading path-scoped `localStorage` via `storage.load_dict_sync`; in the `result.lazy_unwrap` cookie fallback it reads `cookie.get_cookie(cookie_name_for(config.base_path()))`; its docstring is updated.

`save(settings)`: `base = config.base_path()`, `cookie_path = base <> "/"`, `name = cookie_name_for(base)`. `cookie_effects` is a list of `Effect` — never `set_cookie` + `delete_cookie` of the SAME name in one `effect.batch`: `Some(p)` → `[cookie.set_cookie(name, p, cookie_path, cookie_max_age_seconds)]` plus `[cookie.delete_cookie(legacy_cookie_name, cookie_path)]` only when `name != legacy_cookie_name`; `None` → `[cookie.delete_cookie(name, cookie_path)]` plus `[cookie.delete_cookie(legacy_cookie_name, cookie_path)]` only when `name != legacy_cookie_name`. Return `effect.batch([storage_effect, ..cookie_effects])` where `storage_effect` is the existing `storage.save_dict(...)` / `storage.remove(...)`. On root the behaviour and effect set are identical to today's, because `name == legacy_cookie_name` there.

### Startup self-heal mirror and wiring

Add `pub fn sync_cookie_from_local_storage() -> Effect(msg)` in `client_settings.gleam`: `base = config.base_path()`, `name = cookie_name_for(base)`.

- Root (`name == legacy_cookie_name`) → `effect.none()` — root is not migrated at all.
- Sub-path → read ONLY path-scoped `localStorage`: `data = storage.load_dict_sync(storage.Local, settings_key)`, and `local_path` from `dict.get(data, storage_path_field)` via `case` (`Ok(p) -> non_empty(p)`, `Error(_) -> None` — `dict.get` returns `Result`). `Some(p)` → `effect.batch([set_cookie(name, p, cookie_path, cookie_max_age_seconds), delete_cookie(legacy_cookie_name, cookie_path)])`; `None` → `effect.batch([delete_cookie(name, cookie_path), delete_cookie(legacy_cookie_name, cookie_path)])`.
- `clarinet/frontend/src/main.gleam`: add `client_settings.sync_cookie_from_local_storage(),` to the existing `effect.batch([...])` in the private `init` (the `utils/client_settings` import already exists). No other change.

- Rejected: calling `load_sync()` in the startup sync — its cookie fallback could copy a foreign root `Path=/` cookie into this sub-path's scoped cookie.
- Rejected: copying the legacy cookie into the scoped cookie at startup — JS `document.cookie`, like the server, cannot see `Path` attributes and cannot tell a sub-path legacy cookie from the root `Path=/` cookie, so the copied value could belong to another deployment.

### Accepted upgrade compromise

A user who saved the path after #653 has it in path-scoped `localStorage` (`clarinet{base_path}:client_settings`) and migrates automatically on SPA load — no manual Settings re-save needed. Narrow legacy case: a sub-path browser whose path was saved BEFORE #653 (only the old unscoped cookie `Path=/sub/`, no path-scoped `localStorage`) and never re-saved since. Copying that legacy cookie into the scoped cookie at startup is deliberately FORBIDDEN (see the startup decision): the stale sub-path legacy cookie is deleted at startup, and for this narrow case the Settings field may be empty once until an explicit Save. This compromise is accepted and goes into `CHANGELOG.md`.

`record_types/edit` (`PATCH /records/types/{name}`) does NOT use `ClientStoragePathDep` — this change makes no claim about that form. The session cookie, `_scope_cookie_name`, `auth_config.py`, `settings.py`, `gleam_formosh`/`rsvp`, HTTP API schemas, and the `http_client.gleam` header path are not changed. Cookie transport is NOT moved to formosh headers in this PR (separate follow-up).

## Risks / Trade-offs

- **Hex-suffixed names are opaque in DevTools:** `clarinet_storage_path_client_2f737562` does not read as `/sub`. The pinned vectors are documented here and in the spec and docs, and `cookie_name_for`/`storage_cookie_name_for_base_path` make the derivation one lookup away; operators debugging cookies can recompute the suffix from the deployment base path.
- **Narrow pre-#653 upgrade gap:** the one manual re-save for browsers that saved a sub-path path only before #653 is an accepted trade-off; the alternative (copying a cookie JS cannot attribute) risks silently adopting another deployment's path, which is the bug being fixed.
- **Base-path source drift:** if a deployment is mounted so that none of the three sources matches its URL prefix, it falls back to root naming; the priority order above mirrors how the app itself derives `root_path`, so this coincides with the deployment not being a sub-path deployment at all.
