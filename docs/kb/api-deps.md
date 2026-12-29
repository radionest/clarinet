---
applies_to:
  - "clarinet/api/dependencies.py"
  - "clarinet/api/routers/**"
---

# API — DI Aliases & Reference

Deep reference: [Backend architecture](../../docs/kb/architecture.md), [Domain model](../../docs/kb/domain-model.md) (roles, capabilities, masking).

## Dependency Injection Aliases (dependencies.py)

Reuse these — don't create new `Depends()` wrappers:

```python
# Auth
CurrentUserDep      = Annotated[User, Depends(current_active_user)]
OptionalUserDep     = Annotated[User | None, Depends(optional_current_user)]
SuperUserDep        = Annotated[User, Depends(current_superuser)]
AdminUserDep        = Annotated[User, Depends(current_admin_user)]   # is_superuser OR 'admin' role
DicomWebUserDep     = Annotated[User, Depends(current_dicomweb_user)]  # /dicom-web only: current_role_holder + TTL-only cookie cache

# Session & pagination
SessionDep          = Annotated[AsyncSession, Depends(get_async_session, scope="function")]  # declared in clarinet.utils.database; ends with the handler
PaginationDep       = Annotated[PaginationParams, Depends()]

# Repositories
UserRepositoryDep, StudyRepositoryDep,
PatientRepositoryDep, SeriesRepositoryDep, RecordRepositoryDep,
RecordTypeRepositoryDep, FileDefinitionRepositoryDep, PipelineDefinitionRepositoryDep,
PipelineTaskRunRepositoryDep, RecordEventRepositoryDep

# Services
UserServiceDep, StudyServiceDep, RecordServiceDep, RecordTypeServiceDep, AdminServiceDep, SlicerServiceDep,
AnonymizationServiceDep, ReportServiceDep, QuartoReportServiceDep

# Registries (from app.state; empty fallback when lifespan bypassed)
ReportRegistryDep, QuartoReportRegistryDep, ViewerRegistryDep

# DICOM
DicomClientDep, PacsNodeDep

# DICOMweb proxy
DicomWebCacheDep, DicomWebProxyServiceDep

# File registry
ProjectFileRegistryDep  # dict | None from app.state

# Slicer per-client override — read header-first (X-Clarinet-Storage-Path-Client),
# then the deployment-scoped cookie: clarinet_storage_path_client for root,
# clarinet_storage_path_client_<lowercase hex of utf8 base_path> for a sub-path
# (storage_cookie_name_for_base_path); URL-decoded with unquote once. On a
# sub-path the old unscoped cookie is NOT read. Both transports are set by the
# frontend from per-project localStorage; None when absent, blank, or rejected.
# Consumed by build_slicer_context_async to override settings.storage_path_client.
ClientStoragePathDep    # Annotated[str | None, Depends(get_client_storage_path)]
```

### RBAC Dependencies

```python
AuthorizedRecordDep = Annotated[Record, Depends(authorize_record_access)]   # record read access
MutableRecordDep    = Annotated[Record, Depends(authorize_mutable_record_access)]  # + admin/owner/unassigned/shared_editing
AuditActorDep       = Annotated[UUID | None, Depends(get_audit_actor)]  # current user id, or None for X-Internal-Token (system)
```

- `get_user_role_names(user)` — returns `set(user.role_names)`; delegates to the `User.role_names` computed_field, which logs a warning when `roles` was not eagerly loaded
- `is_admin(user)` — `is_superuser` OR membership in the built-in `admin` role. The single definition for every caller that can import it: `current_admin_user` turns it into a 403, and the sites that branch on it inline read it directly (the `clarinet_storage_path` guard and the create-time `check_record_type_role` and the owner bypass on `PATCH /{id}/user` and the viewer-list write guard on `PATCH /{id}` in `record.py`, the owner bypass in `authorize_mutable_record_access`, actor-email masking in the record audit feed, `SseConnection.is_admin`). Never re-spell the predicate inline. One copy survives in `models/capability.py::resolve_capabilities`, which is derived from primitives and cannot import this module
- `authorize_record_access` — checks superuser -> role_name match -> raises `AuthorizationError`
- `authorize_mutable_record_access` (`MutableRecordDep`) — builds on `AuthorizedRecordDep`; mutation allowed for an admin (`is_admin` — superuser or `admin` role; a non-superuser admin still needs the type's role for the read gate), the assigned user, or an unassigned record. Additionally bypasses the owner check when `record.record_type.shared_editing` is `True`; any role-holder may then mutate the record regardless of `user_id`
- `require_mutable_config(request)` — raises `AuthorizationError` when `app.state.config_mode == "python"` (RecordType mutations disabled — Python files are the single source of truth)
- `current_admin_user` — passes `is_superuser=True` OR membership in the built-in `admin` role; used by `admin.py`, `study.py`, `user.py` (router-level on `study.py`, per-endpoint elsewhere), and `dicom.py` (search/import only — `anonymize_study` stays `current_superuser`).
- `current_role_holder` — passes an admin (`is_admin`) or a user with at least one role; 403 otherwise. For routers with no per-object authorization of their own (the `/dicom-web` router uses its cached twin, `current_dicomweb_user`): a role-less account — e.g. freshly self-registered — must not reach patient data just by being authenticated.
- `current_dicomweb_user` (`DicomWebUserDep`) — `current_role_holder` for `/dicom-web`: a session cookie that passed is reused for `session_cache_ttl_seconds` (`0` disables), keyed by `(token, client IP)`, never evicted. Caches only cookie-resolved users (never the `X-Internal-Token` admin) and never 401/403. The only auth cache in the app — do not add eviction calls. Tests that override `current_active_user` for `/dicom-web` must override this too. Any auth or verdict cache must key on every input of the checks a hit skips (expiry, IP, idle, role) or accept the gap in writing: this one keys on `(token, client IP)` because a token-only key let a cookie replayed from another IP bypass `session_ip_check` while the owner kept the entry warm. A hit also skips `read_token`'s `last_accessed` write, so `read_token` subtracts `session_cache_ttl_seconds` from the idle budget (#680). Change how the TTL behaves and that formula together.
- `require_capability(capability)` — dependency factory; `capability` is a
  `Capability` enum member. Admits a user whose effective capabilities
  (`resolve_capabilities`, `clarinet/models/capability.py`) include it.
  Superuser/`admin` implicitly hold every capability.
- `ReportsAccessDep = Annotated[User, Depends(require_capability(Capability.REPORTS))]`
  — used by `reports.py` and `quarto_reports.py`.

Projects grant capabilities to roles in `settings.toml`:

```toml
[role_capabilities]
analyst = ["reports"]
```
Roles named here are auto-created at startup; unknown capabilities fail-fast.

- `await mask_records(records, user, repo)` / `await mask_record(record, user, repo)` — converts `Record` -> `RecordRead` + masks patient data for non-superusers; `repo` resolves the viewer-list anon UIDs. Lives in `clarinet/api/masking.py` (not `dependencies.py`); used by `record.py`. The sync `mask_record_patient_data` without a UID map all but empties the viewer lists (only the record's own study/series stay) — use it only where they are not returned

### Factory pattern for new repos/services

```python
async def get_X_repository(session: SessionDep) -> XRepository:
    return XRepository(session)

XRepositoryDep = Annotated[XRepository, Depends(get_X_repository)]
```

## DICOMweb Proxy Router Endpoints (dicomweb.py)

Mounted at `/dicom-web` (outside `/api` prefix for OHIF compatibility).
Conditional on `settings.dicomweb_enabled`. All endpoints and the router use `DicomWebUserDep` / `current_dicomweb_user` (admin or ≥1 role; a passed session cookie is reused for `session_cache_ttl_seconds`).

| Endpoint | DICOMweb | Backend |
|---|---|---|
| `GET /studies` | QIDO-RS | C-FIND Study |
| `GET /studies/{uid}/metadata` | WADO-RS | C-FIND series -> C-GET all -> metadata |
| `GET /studies/{uid}/series` | QIDO-RS | C-FIND Series |
| `GET /studies/{uid}/series/{uid}/instances` | QIDO-RS | C-FIND Image |
| `GET /studies/{uid}/series/{uid}/metadata` | WADO-RS | C-GET -> cache -> metadata |
| `GET /.../instances/{uid}/frames/{frames}` | WADO-RS | cached .dcm -> pixel data |
| `GET /studies/{uid}/series/{uid}/archive` | — | ensure cached -> ZIP of in-memory datasets |
| `POST /preload` | — | start background preload (1–20 study UIDs) -> `{task_id}` |
| `GET /preload/progress/{task_id}` | — | poll preload progress |

OHIF static files served at `/ohif` (conditional on `settings.ohif_enabled`).
