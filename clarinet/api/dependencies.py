"""
Dependencies for FastAPI application with enhanced dependency injection.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from cachetools import TTLCache
from fastapi import Depends, HTTPException, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from clarinet.api.auth_config import (
    DatabaseStrategy,
    current_active_user,
    current_superuser,
    is_service_request,
    optional_current_user,
)
from clarinet.exceptions import ClarinetError
from clarinet.exceptions.domain import AuthorizationError
from clarinet.models import Record, User
from clarinet.models.capability import Capability, resolve_capabilities
from clarinet.repositories.file_definition_repository import FileDefinitionRepository
from clarinet.repositories.patient_repository import PatientRepository
from clarinet.repositories.pipeline_definition_repository import PipelineDefinitionRepository
from clarinet.repositories.pipeline_task_run_repository import PipelineTaskRunRepository
from clarinet.repositories.record_event_repository import RecordEventRepository
from clarinet.repositories.record_repository import RecordRepository
from clarinet.repositories.record_type_repository import RecordTypeRepository
from clarinet.repositories.report_repository import ReportRepository
from clarinet.repositories.series_repository import SeriesRepository
from clarinet.repositories.study_repository import StudyRepository
from clarinet.repositories.user_repository import UserRepository
from clarinet.services.admin_service import AdminService
from clarinet.services.anonymization_service import AnonymizationService, extra_pacs_from_settings
from clarinet.services.dicom import DicomClient
from clarinet.services.dicom.models import DicomNode
from clarinet.services.dicomweb import DicomWebCache, DicomWebProxyService
from clarinet.services.quarto_report_service import QuartoReportRegistry, QuartoReportService
from clarinet.services.record_service import RecordService
from clarinet.services.record_type_service import RecordTypeService
from clarinet.services.recordflow.engine import RecordFlowEngine
from clarinet.services.report_service import ReportRegistry, ReportService
from clarinet.services.slicer.service import SlicerService
from clarinet.services.study_service import StudyService
from clarinet.services.user_service import UserService
from clarinet.services.viewer import ViewerRegistry
from clarinet.settings import settings
from clarinet.types import DbPositiveInt32
from clarinet.utils.database import get_async_session
from clarinet.utils.file_registry_resolver import FileRegistryEntry
from clarinet.utils.logger import logger

# Type aliases for common dependencies
CurrentUserDep = Annotated[User, Depends(current_active_user)]
OptionalUserDep = Annotated[User | None, Depends(optional_current_user)]
SuperUserDep = Annotated[User, Depends(current_superuser)]
SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


async def get_client_ip(request: Request) -> str:
    """
    Get the client's IP address.

    Args:
        request: FastAPI request object

    Returns:
        Client IP address as string
    """
    if request.client is None:
        raise ClarinetError("Cant get client IP, because request.client is None!")
    client_host = request.client.host
    return client_host


_CLIENT_STORAGE_PATH_MAX_LEN = 512
_LEGACY_STORAGE_COOKIE_NAME = "clarinet_storage_path_client"


def storage_cookie_name_for_base_path(base_path: str) -> str:
    """Cookie name carrying the per-client storage path for one deployment.

    The name embeds the deployment base path (lowercase hex of its UTF-8
    bytes) so several deployments served under one origin get distinct
    cookies: Starlette resolves same-name cookies last-wins and the
    ``Cookie`` header carries no ``Path`` attribute, so a shared name makes
    a sub-path deployment read the root deployment's value. The root
    deployment keeps the legacy name; the Gleam frontend mirrors this
    contract byte-for-byte.
    """
    normalized = base_path.rstrip("/")
    if not normalized:
        return _LEGACY_STORAGE_COOKIE_NAME
    return f"{_LEGACY_STORAGE_COOKIE_NAME}_{normalized.encode('utf-8').hex()}"


async def get_client_storage_path(request: Request) -> str | None:
    """Extract per-client storage path override from request header or cookie.

    Reads ``X-Clarinet-Storage-Path-Client`` first; when absent or empty,
    falls back to the deployment's own storage-path cookie (URL-decoded —
    the frontend stores it ``encodeURIComponent``-escaped, decoded here with
    a single ``unquote``). The cookie name is derived from the deployment
    base path via ``storage_cookie_name_for_base_path``: the base path is
    resolved as ``scope["app"].root_path``, then ``scope["root_path"]``, then
    ``settings.root_url``. Root deployments read the legacy
    ``clarinet_storage_path_client`` cookie; a sub-path deployment reads only
    its hex-suffixed ``clarinet_storage_path_client_<hex>`` and NEVER the
    legacy name — on hosts serving several deployments under one origin the
    shared legacy name collides (Starlette resolves same-name cookies
    last-wins and the ``Cookie`` header carries no ``Path`` attribute), so
    cookie order must not decide the value either (RFC 6265 Section 4.2.2).
    Both transports are set by the frontend from ``localStorage`` (managed
    via the ``/settings`` page). The cookie transport exists so the value
    survives form-submits that strip custom headers (formosh ``rsvp.post``
    on records with a Slicer result validator). Header-first preserves the
    working ``/slicer/.../open`` path and any not-yet-updated client.
    Returns ``None`` when neither is present, blank, or rejected by
    validation — callers then fall back to ``settings.storage_path_client``
    (legacy global) inside ``build_slicer_context_async``.

    Validation (silent rejection, never raises — a bad header must not
    break unrelated endpoints that all share this Depends):
      * length <= 512 bytes — prevents oversized headers ending up in
        access logs verbatim;
      * printable ASCII only (0x20-0x7E) — HTTP headers are RFC 7230 latin-1,
        Unicode rides over inconsistently across browsers/proxies. The
        frontend already hints "ASCII only"; the backend enforces it.

    The path *content* is not parsed (UNC, mounted POSIX, drive letter,
    ``smb://...`` URI — all valid surfaces). Slicer on the client machine
    is the authority on what works locally.
    """
    raw = request.headers.get("X-Clarinet-Storage-Path-Client")
    source = "X-Clarinet-Storage-Path-Client header"
    if not raw:
        app_root_path = getattr(request.scope.get("app"), "root_path", None)
        if app_root_path is not None:
            base_path = app_root_path
        elif request.scope.get("root_path"):
            base_path = request.scope["root_path"]
        else:
            base_path = settings.root_url
        cookie_name = storage_cookie_name_for_base_path(base_path)
        cookie_raw = request.cookies.get(cookie_name)
        if cookie_raw:
            raw = unquote(cookie_raw)
            source = f"{cookie_name} cookie"
    if not raw:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    if len(stripped) > _CLIENT_STORAGE_PATH_MAX_LEN:
        logger.warning(
            f"Rejected {source}: length {len(stripped)} > {_CLIENT_STORAGE_PATH_MAX_LEN}"
        )
        return None
    if not all(0x20 <= ord(c) <= 0x7E for c in stripped):
        logger.warning(f"Rejected {source}: non-printable-ASCII characters")
        return None
    return stripped


ClientStoragePathDep = Annotated[str | None, Depends(get_client_storage_path)]


async def get_application_url(request: Request) -> str:
    """
    Get the base URL of the application.

    Args:
        request: FastAPI request object

    Returns:
        Base URL string including protocol, host, and port
    """
    host = request.url.scheme + "://" + request.url.netloc
    return f"{host}{settings.root_url}"


class PaginationParams:
    """Common pagination parameters."""

    def __init__(
        self,
        skip: int = Query(0, ge=0, le=100000, description="Number of items to skip"),
        limit: int = Query(100, ge=1, le=1000, description="Maximum number of items to return"),
    ):
        self.skip = skip
        self.limit = limit


PaginationDep = Annotated[PaginationParams, Depends()]

# Repository factory functions


async def get_user_repository(session: SessionDep) -> UserRepository:
    """Get user repository instance."""
    return UserRepository(session)


async def get_study_repository(session: SessionDep) -> StudyRepository:
    """Get study repository instance."""
    return StudyRepository(session)


async def get_patient_repository(session: SessionDep) -> PatientRepository:
    """Get patient repository instance."""
    return PatientRepository(session)


async def get_series_repository(session: SessionDep) -> SeriesRepository:
    """Get series repository instance."""
    return SeriesRepository(session)


async def get_file_definition_repository(session: SessionDep) -> FileDefinitionRepository:
    """Get file definition repository instance."""
    return FileDefinitionRepository(session)


async def get_record_repository(session: SessionDep) -> RecordRepository:
    """Get record repository instance."""
    return RecordRepository(session)


async def get_record_type_repository(session: SessionDep) -> RecordTypeRepository:
    """Get record type repository instance."""
    return RecordTypeRepository(session)


async def get_pipeline_definition_repository(
    session: SessionDep,
) -> PipelineDefinitionRepository:
    """Get pipeline definition repository instance."""
    return PipelineDefinitionRepository(session)


async def get_pipeline_task_run_repository(
    session: SessionDep,
) -> PipelineTaskRunRepository:
    """Get pipeline task run repository instance."""
    return PipelineTaskRunRepository(session)


async def get_record_event_repository(session: SessionDep) -> RecordEventRepository:
    """Get record event repository instance."""
    return RecordEventRepository(session)


# Repository type aliases
FileDefinitionRepositoryDep = Annotated[
    FileDefinitionRepository, Depends(get_file_definition_repository)
]
UserRepositoryDep = Annotated[UserRepository, Depends(get_user_repository)]
StudyRepositoryDep = Annotated[StudyRepository, Depends(get_study_repository)]
PatientRepositoryDep = Annotated[PatientRepository, Depends(get_patient_repository)]
SeriesRepositoryDep = Annotated[SeriesRepository, Depends(get_series_repository)]
RecordRepositoryDep = Annotated[RecordRepository, Depends(get_record_repository)]
RecordTypeRepositoryDep = Annotated[RecordTypeRepository, Depends(get_record_type_repository)]
PipelineDefinitionRepositoryDep = Annotated[
    PipelineDefinitionRepository, Depends(get_pipeline_definition_repository)
]
PipelineTaskRunRepositoryDep = Annotated[
    PipelineTaskRunRepository, Depends(get_pipeline_task_run_repository)
]
RecordEventRepositoryDep = Annotated[RecordEventRepository, Depends(get_record_event_repository)]


async def get_audit_actor(request: Request, user: CurrentUserDep) -> UUID | None:
    """Resolve the audit actor for the current request.

    ``None`` marks a system call: requests authenticated with a valid
    ``X-Internal-Token`` (pipeline workers, RecordFlow engine) act as the
    admin user but must not be attributed to a human in the audit trail.

    ``async`` although it never awaits: a plain ``def`` dependency runs in the
    threadpool, and ``is_service_request`` touches the failed-auth ``TTLCache``,
    which is not thread-safe and is otherwise used from the event loop only.
    """
    if is_service_request(request):
        return None
    return user.id


AuditActorDep = Annotated[UUID | None, Depends(get_audit_actor)]

# Service factory functions


def get_recordflow_engine(request: Request) -> RecordFlowEngine | None:
    """Get RecordFlow engine from app state (None when disabled)."""
    return getattr(request.app.state, "recordflow_engine", None)


async def get_user_service(user_repo: UserRepositoryDep) -> UserService:
    """Get user service instance with injected repository."""
    return UserService(user_repo)


async def get_study_service(
    study_repo: StudyRepositoryDep,
    patient_repo: PatientRepositoryDep,
    series_repo: SeriesRepositoryDep,
    request: Request,
) -> StudyService:
    """Get study service instance with injected repositories."""
    return StudyService(
        study_repo, patient_repo, series_repo, engine=get_recordflow_engine(request)
    )


async def get_record_service(
    record_repo: RecordRepositoryDep,
    event_repo: RecordEventRepositoryDep,
    request: Request,
) -> RecordService:
    """Get record service instance with injected repositories and engine."""
    return RecordService(record_repo, get_recordflow_engine(request), event_repo=event_repo)


async def get_record_type_service(
    record_type_repo: RecordTypeRepositoryDep,
    fd_repo: FileDefinitionRepositoryDep,
    session: SessionDep,
) -> RecordTypeService:
    """Get record type service instance with injected repositories."""
    return RecordTypeService(record_type_repo, fd_repo, session)


async def get_admin_service(
    record_repo: RecordRepositoryDep,
    record_type_repo: RecordTypeRepositoryDep,
    study_repo: StudyRepositoryDep,
    patient_repo: PatientRepositoryDep,
    user_repo: UserRepositoryDep,
) -> AdminService:
    """Get admin service instance with injected repositories."""
    return AdminService(record_repo, record_type_repo, study_repo, patient_repo, user_repo)


# Slicer service factory


async def get_slicer_service() -> SlicerService:
    """Get slicer service instance."""
    return SlicerService()


# Service type aliases
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
StudyServiceDep = Annotated[StudyService, Depends(get_study_service)]
RecordServiceDep = Annotated[RecordService, Depends(get_record_service)]
RecordTypeServiceDep = Annotated[RecordTypeService, Depends(get_record_type_service)]
AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]
SlicerServiceDep = Annotated[SlicerService, Depends(get_slicer_service)]


# DICOM dependencies


def get_dicom_client() -> DicomClient:
    """Get DICOM client instance."""
    return DicomClient(calling_aet=settings.dicom_aet, max_pdu=settings.dicom_max_pdu)


def get_pacs_node() -> DicomNode:
    """Get default PACS node configuration."""
    return DicomNode(
        aet=settings.pacs_aet,
        host=settings.pacs_host,
        port=settings.pacs_port,
    )


DicomClientDep = Annotated[DicomClient, Depends(get_dicom_client)]
PacsNodeDep = Annotated[DicomNode, Depends(get_pacs_node)]


# DICOMweb proxy dependencies


def get_dicomweb_cache(request: Request) -> DicomWebCache:
    """Get singleton DICOMweb cache from app state."""
    cache: DicomWebCache = request.app.state.dicomweb_cache
    return cache


def get_dicomweb_proxy_service(
    request: Request,
    client: DicomClientDep,
    pacs: PacsNodeDep,
) -> DicomWebProxyService:
    """Get DICOMweb proxy service instance with singleton cache."""
    cache = get_dicomweb_cache(request)
    return DicomWebProxyService(client=client, pacs=pacs, cache=cache)


DicomWebCacheDep = Annotated[DicomWebCache, Depends(get_dicomweb_cache)]
DicomWebProxyServiceDep = Annotated[DicomWebProxyService, Depends(get_dicomweb_proxy_service)]


# Anonymization dependencies


async def get_anonymization_service(
    study_repo: StudyRepositoryDep,
    patient_repo: PatientRepositoryDep,
    series_repo: SeriesRepositoryDep,
    client: DicomClientDep,
    pacs: PacsNodeDep,
) -> AnonymizationService:
    """Get anonymization service instance."""
    return AnonymizationService(
        study_repo,
        patient_repo,
        series_repo,
        client,
        pacs,
        extra_pacs=extra_pacs_from_settings(),
    )


AnonymizationServiceDep = Annotated[AnonymizationService, Depends(get_anonymization_service)]


# Project file registry dependency


def get_project_file_registry(
    request: Request,
) -> dict[str, FileRegistryEntry] | None:
    """Get project file registry from app state."""
    return getattr(request.app.state, "project_file_registry", None)


ProjectFileRegistryDep = Annotated[
    dict[str, FileRegistryEntry] | None, Depends(get_project_file_registry)
]


# Report registry / service dependencies


def get_report_registry(request: Request) -> ReportRegistry:
    """Get the SQL report registry from app state.

    Returns an empty registry when state is not initialized (e.g. schema tests
    or test fixtures that bypass lifespan).
    """
    return getattr(request.app.state, "report_registry", ReportRegistry([]))


ReportRegistryDep = Annotated[ReportRegistry, Depends(get_report_registry)]


async def get_report_service(registry: ReportRegistryDep) -> ReportService:
    """Get the report service with a fresh repository instance."""
    return ReportService(registry, ReportRepository())


ReportServiceDep = Annotated[ReportService, Depends(get_report_service)]


# Quarto report registry / service dependencies


def get_quarto_report_registry(request: Request) -> QuartoReportRegistry:
    """Get the Quarto report registry from app state.

    Returns an empty registry when state is not initialized (e.g. schema tests
    or fixtures that bypass lifespan).
    """
    return getattr(request.app.state, "quarto_report_registry", QuartoReportRegistry([]))


QuartoReportRegistryDep = Annotated[QuartoReportRegistry, Depends(get_quarto_report_registry)]


async def get_quarto_report_service(
    registry: QuartoReportRegistryDep,
    report_registry: ReportRegistryDep,
) -> QuartoReportService:
    """Get the Quarto report service (reuses the SQL report registry for data)."""
    return QuartoReportService(registry, report_registry)


QuartoReportServiceDep = Annotated[QuartoReportService, Depends(get_quarto_report_service)]


# Viewer plugin dependencies


def get_viewer_registry(request: Request) -> ViewerRegistry:
    """Get viewer plugin registry from app state.

    Returns an empty registry when state is not initialized (e.g. schema tests).
    """
    return getattr(request.app.state, "viewer_registry", ViewerRegistry())


ViewerRegistryDep = Annotated[ViewerRegistry, Depends(get_viewer_registry)]


def get_user_role_names(user: User) -> set[str]:
    """Extract role names from a user.

    Delegates to ``User.role_names`` (computed_field) which logs a warning
    when ``roles`` was not eagerly loaded — so regressions in eager-loading
    surface in logs instead of silently denying access.

    Args:
        user: User with roles relation (eagerly loaded in auth flow).

    Returns:
        Set of role name strings.
    """
    return set(user.role_names)


def is_admin(user: User) -> bool:
    """True for a superuser OR a member of the built-in 'admin' role.

    The single definition of "admin" for every caller that can reach it.
    ``current_admin_user`` turns it into a 403; the sites that must branch on it
    inline rather than gate a whole route read it directly — the
    ``clarinet_storage_path`` guard and the create-time
    ``check_record_type_role``, the owner bypass in
    ``authorize_mutable_record_access`` and on record assign, the viewer-list
    write guard on record PATCH, the actor-email
    masking in the record audit feed, and ``SseConnection.is_admin``, which
    decides whether a live event stream may carry admin-only frames.

    One further copy of the same predicate survives in
    ``models/capability.py::resolve_capabilities``, which is derived from
    primitives and deliberately cannot import this module.
    """
    return user.is_superuser or "admin" in get_user_role_names(user)


async def current_admin_user(
    user: Annotated[User, Depends(current_active_user)],
) -> User:
    """Require an active superuser OR a member of the built-in 'admin' role."""
    if is_admin(user):
        return user
    raise HTTPException(status_code=403, detail="Not authorized for admin operations")


AdminUserDep = Annotated[User, Depends(current_admin_user)]


async def current_role_holder(
    user: Annotated[User, Depends(current_active_user)],
) -> User:
    """Require an admin or a user holding at least one role.

    A role-less account (e.g. freshly self-registered) is authenticated but
    entitled to nothing. Routers with no finer-grained check of their own use
    this so such an account cannot reach patient data. The DICOMweb proxy uses
    its cached twin, ``current_dicomweb_user``.
    """
    return require_role_holder(user)


def require_role_holder(user: User) -> User:
    """The ``current_role_holder`` check for callers that resolve the user themselves.

    Raises:
        HTTPException: 403 when the user is neither an admin nor holds a role.
    """
    if is_admin(user) or get_user_role_names(user):
        return user
    raise HTTPException(status_code=403, detail="No role assigned")


# ponytail: TTL-only, never evicted — after a revoke, deactivation, password
# change, role removal, session expiry or idle timeout the user keeps /dicom-web
# access for up to session_cache_ttl_seconds. Only this read-only image path is cached (OHIF
# sends a request per frame); every other route checks the DB. Per-process,
# like the SSE bus: a second API worker keeps its own copy. Keyed by
# (token, client IP), not the token alone — otherwise a cookie replayed from
# another IP would be served from the entry the owner's own requests keep
# warm, bypassing read_token's session_ip_check for the TTL.
_dicomweb_user_cache: TTLCache[tuple[str, str | None], User] = TTLCache(
    maxsize=1000, ttl=max(settings.session_cache_ttl_seconds, 1)
)


async def current_dicomweb_user(request: Request, session: SessionDep) -> User:
    """``current_role_holder`` for ``/dicom-web``, reusing a cookie's verdict for the TTL.

    Same checks — service token, session cookie, active account, at least one
    role — but a session cookie that passed them is trusted for
    ``session_cache_ttl_seconds`` without another DB read (``0`` disables it).
    Only a user resolved from the cookie is cached: a request that also carries
    a valid ``X-Internal-Token`` resolves to the admin row, which must never be
    stored under the caller's cookie. Rejections are never cached.

    Raises:
        HTTPException: 401 without a valid session, 403 without a role.
    """
    token = request.cookies.get(settings.cookie_name)
    cacheable = settings.session_cache_ttl_seconds > 0
    cache_key = (token, request.client.host if request.client else None) if token else None
    if cache_key and cacheable and (cached := _dicomweb_user_cache.get(cache_key)) is not None:
        return cached
    cookie_user = await DatabaseStrategy(session, request).read_token(token, None)  # type: ignore[arg-type]
    user = require_role_holder(await current_active_user(request, session, cookie_user))
    if cache_key and cacheable and user is cookie_user:
        _dicomweb_user_cache[cache_key] = user  # read_token returns it detached
    return user


DicomWebUserDep = Annotated[User, Depends(current_dicomweb_user)]


def require_capability(capability: Capability) -> Callable[[User], Awaitable[User]]:
    """Build a dependency that admits a user holding ``capability``.

    Superusers and the ``admin`` role implicitly hold every capability (see
    ``resolve_capabilities``), so this is a strict generalization of
    ``current_admin_user`` scoped to a single feature area.
    """

    async def _require(user: CurrentUserDep) -> User:
        if capability in resolve_capabilities(user.role_names, user.is_superuser):
            return user
        raise HTTPException(
            status_code=403,
            detail=f"Missing required capability: {capability}",
        )

    return _require


ReportsAccessDep = Annotated[User, Depends(require_capability(Capability.REPORTS))]


async def authorize_record_access(
    record_id: Annotated[DbPositiveInt32, Path()],
    user: CurrentUserDep,
    repo: RecordRepositoryDep,
) -> Record:
    """Authorize access to a record based on user roles.

    Superusers can access any record. Non-superusers can only access records
    whose RecordType.role_name matches one of their roles. Records with
    role_name=NULL are superuser-only.

    Args:
        record_id: Record ID to authorize access for.
        user: Current authenticated user.
        repo: Record repository.

    Returns:
        Record with relations loaded.

    Raises:
        RecordNotFoundError: If record doesn't exist.
        AuthorizationError: If user lacks required role.
    """
    record = await repo.get_with_relations(record_id)

    if user.is_superuser:
        return record

    role_name = record.record_type.role_name
    if role_name is None:
        raise AuthorizationError("Insufficient permissions to access this record")

    user_roles = get_user_role_names(user)
    if role_name not in user_roles:
        raise AuthorizationError("Insufficient permissions to access this record")

    return record


AuthorizedRecordDep = Annotated[Record, Depends(authorize_record_access)]


async def authorize_mutable_record_access(
    record: AuthorizedRecordDep,
    user: CurrentUserDep,
) -> Record:
    """Authorize mutation access: admin (``is_admin``), assigned user, unassigned
    record, or any role-holder when the record type has ``shared_editing=True``."""
    if is_admin(user):
        return record
    if record.user_id is None or record.user_id == user.id:
        return record
    if record.record_type.shared_editing:
        return record
    raise AuthorizationError("Insufficient permissions to modify this record")


MutableRecordDep = Annotated[Record, Depends(authorize_mutable_record_access)]


def require_mutable_config(request: Request) -> None:
    """Raise AuthorizationError if config_mode is 'python'.

    In Python config mode, RecordType mutations are disabled because
    Python files are the single source of truth.

    Args:
        request: FastAPI request to access app state.

    Raises:
        AuthorizationError: If config_mode is 'python'.
    """
    if getattr(request.app.state, "config_mode", "toml") == "python":
        raise AuthorizationError("RecordType mutations disabled in Python config mode")
