---
applies_to:
  - "clarinet/frontend/**"
---

# Frontend Development Guide

How the SPA sits in the overall system: [Backend architecture](./architecture.md).

Gleam + Lustre SPA. MVU (Model-View-Update) architecture. Single JS bundle served by FastAPI at `{root_url}/clarinet_frontend.js` via the SPA catch-all — there is no `/static` mount.

Detailed MVU reference is split across three knowledge base pages (all read when editing `clarinet/frontend/src/**/*.gleam`): `docs/kb/frontend-page-contract.md` (page MVU contract, Shared/OutMsg, effects, cache, errors), `docs/kb/frontend-routing-forms.md` (API layer, routing, list pattern, forms, server-sanitized HTML), and `docs/kb/frontend-reference.md` (decoder gotchas, logging, pitfalls, toolchain). This page is the high-level overview.

## Stack

- **Lustre** — web framework (MVU). Pages are self-contained MVU modules.
- **Modem** — client-side routing. All paths go through `config.base_path()` (sub-path deploy).
- **gleam_fetch** — HTTP. Session cookies attached automatically; no manual token handling.
- **formosh** — form web-component (private repo `git@github.com:radionest/gleam_formosh.git`).
- **plinth** — DOM / browser FFI (window, global timers, localStorage).

Full dep list in `gleam.toml`. Test runner: `gleeunit`.

## Architecture Overview

```
src/
├── clarinet_frontend.gleam  # Bundle entry (must match package name)
├── main.gleam               # App root: init, update dispatch, view dispatch, route → page wiring
├── router.gleam             # Route type, parse_route, route_to_path, auth/admin guards
├── store.gleam              # Model (global state), Msg (app-level), PageModel union
├── shared.gleam             # Shared (read-only context) + OutMsg (page → main commands)
├── cache.gleam              # Self-contained MVU for entity caches (studies/records/...)
├── preload.gleam            # Self-contained MVU for viewer preload modal
├── config.gleam             # base_path() — reads sub-path prefix at boot
├── api/                     # HTTP clients (one file per backend resource) + models.gleam + types.gleam
├── components/              # Reusable UI: layout.gleam, forms/ (base, patient_form, record_form)
├── pages/                   # Self-contained MVU page modules (see contract below)
└── utils/                   # load_status, logger, dom, permissions, viewer, status, storage, json_utils, record_filters, url (silent replaceState), table_sort
```

## Page Module Contract

[1. Page Module Contract (exact signatures)](./frontend-page-contract.md#1-page-module-contract-exact-signatures)

[13. Where to Look When Stuck](./frontend-reference.md#13-where-to-look-when-stuck)

## Adding a New Page — Checklist

1. Add the variant in `router.gleam`: `Route` type, `route_to_path`, `parse_route`, and `requires_auth` / `requires_admin_role` / `section` if applicable.
2. Create `pages/<area>/<name>.gleam` implementing the MVU contract above.
3. In `store.gleam`: add `NewPageModel(page.Model)` to `PageModel` union and `NewPageMsg(page.Msg)` to `Msg`.
4. In `main.gleam`:
   - Import the page module with an alias (`import pages/area/name as area_name_page`).
   - Add a `store.NewPageMsg(...) -> delegate_page_update(...)` arm to the top-level `update`.
   - Add a branch to `init_page_for_route` mapping `router.NewRoute(...) -> init_page(model, page.init(arg, _), ...)`.
   - Add a branch to `view_content`'s page dispatch calling `element.map(page.view(pm, shared), store.NewPageMsg)`.
   - If the page owns timers/subscriptions, add it to `cleanup_current_page` and export `pub fn cleanup(model) -> Effect(Msg)` from the page.
5. Rebuild: `make frontend-build`.

Everything is type-checked end-to-end — forgetting one of steps 3/4 is a compile error, not a runtime surprise.

## Building

```bash
make frontend-build      # Production (minified), output: clarinet/static/clarinet_frontend.js
make frontend-deps       # Install Gleam deps
```

Dev iteration (from `clarinet/frontend/`): `gleam run -m lustre/dev build`.

Requires `bun` system-wide. [Frontend](./architecture.md#frontend)

## Auth (Frontend Contract)

- Auth state = `Option(User)` in `store.Model.user`. Cookie `clarinet_session` is attached automatically by `gleam_fetch`.
- On boot, `main.init` calls `auth.get_current_user()` (session check). While `checking_session: True`, route-change redirects are suppressed.
- [6. Error Handling Idiom](./frontend-page-contract.md#6-error-handling-idiom)
- Logout: `shared.Logout` → `store.Logout` → `auth.logout()` → `reset_for_logout` + `modem.push(Login)`.

Backend auth contract: [Authentication and Sessions](./auth-and-sessions.md) — the frontend only cares that the cookie is set/cleared by the server.

## Testing

- Unit tests in `clarinet/frontend/test/` (gleeunit). Run from `clarinet/frontend/`: `gleam test`.
- E2E tests (Playwright) live in `deploy/test/e2e/` — **selectors target real Gleam components**, see `docs/kb/e2e-tests.md` (read when editing those paths).

## Anti-patterns

[12. Common Pitfalls](./frontend-reference.md#12-common-pitfalls)

[5. Cache Access Rules](./frontend-page-contract.md#5-cache-access-rules)

The `OpenCreateRecordModal(args)` flow and the four args variants (Patient/Study/Series/Record) are documented in `docs/kb/frontend-page-contract.md` §2.
