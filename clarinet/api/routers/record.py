"""
Async record router for the Clarinet framework.

This module provides async API endpoints for managing records, record types, and record submissions.
Formerly known as task router.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    Query,
    Request,
    status,
)
from fastapi import (
    Path as FastAPIPath,
)
from fastapi.responses import FileResponse, JSONResponse
from sqlmodel import SQLModel
from starlette.responses import Response

from clarinet.api.auth_config import current_active_user
from clarinet.api.dependencies import (
    AuditActorDep,
    AuthorizedRecordDep,
    ClientStoragePathDep,
    CurrentUserDep,
    MutableRecordDep,
    PaginationDep,
    PipelineTaskRunRepositoryDep,
    RecordEventRepositoryDep,
    RecordRepositoryDep,
    RecordServiceDep,
    RecordTypeRepositoryDep,
    RecordTypeServiceDep,
    SeriesRepositoryDep,
    SessionDep,
    SlicerServiceDep,
    authorize_mutable_record_access,
    get_client_ip,
    get_user_role_names,
    is_admin,
    require_mutable_config,
)
from clarinet.api.masking import mask_record, mask_record_patient_data, mask_records
from clarinet.config.toml_exporter import (
    delete_record_type_files,
    export_data_schema_sidecar,
    export_record_type_to_toml,
    export_ui_schema_sidecar,
)
from clarinet.exceptions import CONFLICT, NOT_FOUND, CustomHTTPException
from clarinet.exceptions.domain import AuthorizationError
from clarinet.models import (
    PipelineTaskRunRead,
    Record,
    RecordContextInfoUpdate,
    RecordCreate,
    RecordEventRead,
    RecordFilterOptions,
    RecordOptional,
    RecordPage,
    RecordRead,
    RecordSearchFilter,
    RecordSearchQuery,
    RecordStatus,
    RecordTypeCreate,
    RecordTypeFind,
    RecordTypeOptional,
    RecordTypeRead,
    User,
)
from clarinet.repositories.record_repository import RecordSearchCriteria
from clarinet.services.file_validation import (
    FileValidationResult,
    report_record_files,
    validate_record_files,
)
from clarinet.services.grid_policy import enforce_output_grids
from clarinet.services.record_service import ensure_record_editable
from clarinet.services.schema_hydration import hydrate_schema
from clarinet.services.slicer.context import build_slicer_context_async
from clarinet.settings import settings
from clarinet.types import RecordData
from clarinet.utils.validators import validate_finite_record_data

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from clarinet.repositories.record_repository import RecordRepository
    from clarinet.services.record_service import RecordService
    from clarinet.services.record_type_service import RecordTypeService
    from clarinet.services.slicer.service import SlicerService


class FileCheckResult(SQLModel):
    """Response model for file check endpoint."""

    changed_files: list[str]
    checksums: dict[str, str]


router = APIRouter(
    tags=["Records"],
    responses={
        400: {"description": "Bad request (malformed body)"},
        401: {"description": "Not authenticated"},
        403: {"description": "Forbidden"},
        404: {"description": "Not found"},
        409: {"description": "Conflict"},
        422: {"description": "Validation error"},
    },
    dependencies=[Depends(current_active_user)],
)


# Record Type Endpoints


@router.get("/types", response_model=list[RecordTypeRead])
async def get_all_record_types(
    repo: RecordTypeRepositoryDep,
) -> list[RecordTypeRead]:
    """Get all record types."""
    types = await repo.list_all()
    return [RecordTypeRead.model_validate(rt) for rt in types]


@router.post("/types/find", response_model=list[RecordTypeRead])
async def find_record_type(
    find_query: RecordTypeFind,
    repo: RecordTypeRepositoryDep,
) -> list[RecordTypeRead]:
    """Find record types by criteria."""
    types = await repo.find(find_query)
    return [RecordTypeRead.model_validate(rt) for rt in types]


@router.post(
    "/types",
    response_model=RecordTypeRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_mutable_config)],
    responses={
        409: {
            "description": "Name already taken, or a file entry — merged with the "
            "stored definition it names — declares something this type cannot "
            "satisfy (e.g. binds a guarded file without its grid reference)"
        }
    },
)
async def add_record_type(
    record_type: RecordTypeCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    service: RecordTypeServiceDep,
    constrain_unique_names: bool = True,
) -> RecordTypeRead:
    """Create a new record type.

    In TOML mode, exports the created RecordType to a TOML file.
    """
    result = await service.create_record_type(record_type, constrain_unique_names)

    # Export to TOML in background (TOML mode only)
    if getattr(request.app.state, "config_mode", "toml") == "toml":
        folder = Path(getattr(request.app.state, "config_tasks_path", "./tasks/"))
        background_tasks.add_task(export_record_type_to_toml, result, folder)
        background_tasks.add_task(export_data_schema_sidecar, result, folder)
        background_tasks.add_task(export_ui_schema_sidecar, result, folder)

    return RecordTypeRead.model_validate(result)


@router.patch(
    "/types/{record_type_id}",
    response_model=RecordTypeRead,
    dependencies=[Depends(require_mutable_config)],
    responses={
        409: {
            "description": "The merged effective state violates a declaration "
            "constraint (output-path uniqueness, grid conformance — including a "
            "file entry that, merged with its stored definition, binds a guarded "
            "file without its reference)"
        }
    },
)
async def update_record_type(
    record_type_id: str,
    record_type_update: RecordTypeOptional,
    request: Request,
    background_tasks: BackgroundTasks,
    service: RecordTypeServiceDep,
) -> RecordTypeRead:
    """Update an existing record type.

    In TOML mode, exports the updated RecordType to a TOML file.
    """
    result = await service.update_record_type(record_type_id, record_type_update)

    # Export to TOML in background (TOML mode only)
    if getattr(request.app.state, "config_mode", "toml") == "toml":
        folder = Path(getattr(request.app.state, "config_tasks_path", "./tasks/"))
        background_tasks.add_task(export_record_type_to_toml, result, folder)
        background_tasks.add_task(export_data_schema_sidecar, result, folder)
        background_tasks.add_task(export_ui_schema_sidecar, result, folder)

    return RecordTypeRead.model_validate(result)


@router.get("/types/{record_type_id}", response_model=RecordTypeRead)
async def get_record_type(
    record_type_id: str,
    repo: RecordTypeRepositoryDep,
) -> RecordTypeRead:
    """Get a record type by ID."""
    rt = await repo.get(record_type_id)
    return RecordTypeRead.model_validate(rt)


@router.delete(
    "/types/{record_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Depends(require_mutable_config)],
)
async def delete_record_type(
    record_type_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    repo: RecordTypeRepositoryDep,
) -> None:
    """Delete a record type.

    In TOML mode, removes the corresponding TOML and schema files.
    """
    record_type = await repo.get(record_type_id)
    name = record_type.name
    await repo.delete(record_type)

    # Delete TOML files in background (TOML mode only)
    if getattr(request.app.state, "config_mode", "toml") == "toml":
        folder = Path(getattr(request.app.state, "config_tasks_path", "./tasks/"))
        background_tasks.add_task(delete_record_type_files, name, folder)


# Record Endpoints


@router.get("/available_types", response_model=dict[str, int])
async def get_my_available_record_types(
    repo: RecordRepositoryDep,
    user: User = Depends(current_active_user),
) -> dict[str, int]:
    """Get all record types available to the current user with record counts."""
    type_counts = await repo.get_available_type_counts(user.id, exclude_unique_violations=True)
    return {rt.name: count for rt, count in type_counts.items()}


@router.post(
    "/claim-next",
    response_model=RecordRead,
    responses={
        404: {"description": "No claimable record of this type in the pool"},
        409: {"description": "unique_by violated for this user and type"},
    },
)
async def claim_next_record(
    record_type_name: Annotated[str, Query(min_length=1)],
    service: RecordServiceDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
) -> RecordRead:
    """Claim a random unassigned pending record of ``record_type_name`` from the pool.

    Powers the dashboard "take a task" action: picks one random ``pending`` record
    with no assigned user that the caller may work on (role match, no
    ``unique_by`` conflict), assigns it to the caller and moves it to
    ``inwork``. The claimable scope is built by ``_build_record_search_criteria``
    exactly like the records list, so role filtering and unique-violation hiding
    stay consistent; the find-and-claim itself runs in
    ``RecordService.claim_random_from_pool``. 404 when the pool holds no
    claimable record of this type.
    """
    query = RecordSearchFilter(
        record_type_name=record_type_name,
        record_status=RecordStatus.pending,
        wo_user=True,
        # Attach user_id so ``exclude_unique_violations`` applies; for a
        # superuser it would clash with ``wo_user`` (user_id IS NULL), so drop it.
        user_id=None if user.is_superuser else user.id,
    )
    criteria = _build_record_search_criteria(query, user)
    record = await service.claim_random_from_pool(criteria, user.id, actor_id=actor)
    if record is None:
        raise NOT_FOUND.with_context(f"No available record of type '{record_type_name}' to claim")
    return await mask_record(record, user, service.repo)


@router.get("/{record_id}", response_model=RecordRead)
async def get_record(
    record: AuthorizedRecordDep,
    repo: RecordRepositoryDep,
    user: CurrentUserDep,
) -> RecordRead:
    """Get a record by ID."""
    return await mask_record(record, user, repo)


@router.get(
    "/{record_id}/schema",
    response_class=JSONResponse,
    responses={
        200: {"description": "Hydrated JSON Schema with x-options resolved"},
        204: {"description": "Record type has no data schema"},
    },
)
async def get_hydrated_schema(
    record: AuthorizedRecordDep,
    session: SessionDep,
) -> Response:
    """Return the record type's JSON Schema with ``x-options`` resolved.

    Args:
        record_id: ID of the record.

    Returns:
        Hydrated JSON Schema dict, or 204 if the record type has no data_schema.
    """
    schema = record.record_type.data_schema
    if not schema:
        return Response(status_code=204)
    hydrated = await hydrate_schema(schema, record, session)
    return JSONResponse(content=hydrated)


async def check_record_constraints(
    new_record: RecordCreate,
    repo: RecordRepositoryDep,
) -> None:
    """Check if a record can be created based on max_records and unique_by constraints.

    Args:
        new_record: Record creation payload.
        repo: Record repository.

    Raises:
        RecordConstraintViolationError: If max_records or unique_by is violated.
        RecordTypeNotFoundError: If the record type does not exist.
    """
    await repo.check_constraints(
        new_record.record_type_name,
        new_record.series_uid,
        new_record.study_uid,
        patient_id=new_record.patient_id,
        user_id=new_record.user_id,
        parent_record_id=new_record.parent_record_id,
    )


async def check_storage_path_admin_only(
    new_record: RecordCreate,
    user: CurrentUserDep,
) -> None:
    """Reject a non-null ``clarinet_storage_path`` from a non-admin caller.

    ``clarinet_storage_path`` redirects the record's entire working
    directory to an arbitrary absolute path (see
    ``clarinet/files/_resolver.py``) — the resolver rejects a malformed
    value, but a well-formed one is honoured verbatim, so only an admin may
    choose it. A caller who omits the field (leaves it ``None``) is
    unaffected — this only fires when it is explicitly set.

    Args:
        new_record: Record creation payload.
        user: Authenticated caller.

    Raises:
        CustomHTTPException: 403 if a non-admin caller set the field.
    """
    if new_record.clarinet_storage_path is None:
        return
    if is_admin(user):
        return
    raise CustomHTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only an admin may set clarinet_storage_path",
    )


async def check_record_type_role(
    new_record: RecordCreate,
    user: CurrentUserDep,
    record_type_repo: RecordTypeRepositoryDep,
) -> None:
    """Only an admin, or a holder of the record type's role, may create its records.

    Without it any authenticated account — a role-less one included — could
    create records for any patient. A type with ``role_name=None`` is
    admin-only. Deliberately ``is_admin`` (superuser OR ``admin`` role), to
    agree with ``check_storage_path_admin_only`` on this same endpoint — which
    is NOT the read rule: ``authorize_record_access`` does not recognise the
    ``admin`` role (superuser, or a holder of the type's role), so an
    ``admin``-role non-superuser without that role can create a record it
    cannot read back.

    Raises:
        AuthorizationError: 403 when the caller lacks the type's role.
        RecordTypeNotFoundError: If the record type does not exist.
    """
    if is_admin(user):
        return
    record_type = await record_type_repo.get(new_record.record_type_name)
    if record_type.role_name is None or record_type.role_name not in get_user_role_names(user):
        raise AuthorizationError("Insufficient permissions to create records of this type")


@router.post(
    "/",
    response_model=RecordRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {
            "description": "Record constraint violated: PARENT_REQUIRED, RECORD_LIMIT_REACHED, "
            "UNIQUE_PER_USER, or a level/UID mismatch — the type's level needs a "
            "study_uid / series_uid the payload lacks"
        }
    },
    # Role check first: a caller who may not create this type learns nothing
    # about its max_records / unique_by state.
    dependencies=[
        Depends(check_record_type_role),
        Depends(check_record_constraints),
        Depends(check_storage_path_admin_only),
    ],
)
async def add_record(
    new_record: RecordCreate,
    service: RecordServiceDep,
    actor: AuditActorDep,
    user: CurrentUserDep,
) -> RecordRead:
    """Create a new record.

    If the RecordType defines required input files and they are not yet
    present, the record is created with ``blocked`` status instead of
    raising a validation error.

    When ``parent_record_id`` is set, ``user_id`` is inherited from the
    parent record only if the RecordType has ``inherit_user_from_parent``
    enabled and no explicit ``user_id`` is provided.
    """
    record = await service.create_record(Record(**new_record.model_dump()), actor_id=actor)
    return await mask_record(record, user, service.repo)


@router.patch(
    "/bulk/status",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,  # Required: PEP 563 makes -> None a truthy ForwardRef, triggering FastAPI 204 body assertion
    responses={
        409: {
            "description": "A target record is finished and its type locks submitted records "
            "(non-superusers), or is still preparing and the new status is inwork/finished"
        }
    },
)
async def bulk_update_record_status(
    record_ids: list[Annotated[int, Body(ge=1, le=2147483647)]],
    new_status: RecordStatus,
    service: RecordServiceDep,
    user: CurrentUserDep,
    repo: RecordRepositoryDep,
    actor: AuditActorDep,
) -> None:
    """Update status for multiple records at once.

    Non-superusers need the type's role and ``MutableRecordDep`` rights on
    every target record. 409 when any target record is finished and its type
    locks submitted records (``editable`` / ``edit_window_days``) —
    non-superusers only — or when any target is ``preparing`` and the new
    status is ``inwork``/``finished``.
    """
    if not user.is_superuser:
        user_roles = get_user_role_names(user)
        for rid in record_ids:
            record = await repo.get_with_relations(rid)
            role_name = record.record_type.role_name
            if role_name is None or role_name not in user_roles:
                raise AuthorizationError(f"Insufficient permissions to access record {rid}")
            await authorize_mutable_record_access(record, user)
    await service.bulk_update_status(record_ids, new_status, acting_user=user, actor_id=actor)


@router.patch(
    "/{record_id}/status",
    response_model=RecordRead,
    responses={
        409: {
            "description": "The record is finished and its type locks submitted records "
            "(non-superusers), or is still preparing and the new status is inwork/finished"
        }
    },
)
async def update_record_status(
    record_id: int,
    record_status: RecordStatus,
    service: RecordServiceDep,
    _authorized_record: MutableRecordDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
) -> RecordRead:
    """Update a record's status.

    409 for non-superusers on any status change of a finished record whose
    type locks submitted records (``editable`` / ``edit_window_days``) —
    re-opening would let the user change the answer via a fresh POST — and
    on ``preparing`` → ``inwork``/``finished``: a preparing record must exit
    via ``pending``.
    """
    record, _ = await service.update_status(
        record_id, record_status, acting_user=user, actor_id=actor
    )
    return await mask_record(record, user, service.repo)


@router.patch(
    "/{record_id}/user",
    response_model=RecordRead,
    responses={
        409: {
            "description": "The record's type has unique_by and the user already holds "
            "a matching record (code=UNIQUE_PER_USER)"
        }
    },
)
async def assign_record_to_user(
    record_id: int,
    user_id: UUID,
    service: RecordServiceDep,
    authorized_record: AuthorizedRecordDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
) -> RecordRead:
    """Assign a record to a user.

    Non-admins may only claim for themselves an unassigned ``pending`` /
    ``inwork`` record — what the frontend's auto-assign on open does.
    Re-targeting a colleague's record would side-step the owner check of
    ``MutableRecordDep``, and assigning forces ``inwork``, so claiming a
    finished record would re-open it past its edit lock. Admins may assign
    anyone, but still only past the read gate: a non-superuser admin needs
    the type's role.
    """
    # ponytail: check-then-write, not atomic — a self-claim racing another assign
    # of the same free record: last wins. Fix with a conditional
    # UPDATE ... WHERE user_id IS NULL (a row lock alone won't do).
    if not is_admin(user) and (
        user_id != user.id
        or authorized_record.user_id is not None
        or authorized_record.status not in (RecordStatus.pending, RecordStatus.inwork)
    ):
        raise AuthorizationError(
            "Only an admin can assign another user, take an assigned record, "
            "or claim one that is not pending or inwork"
        )
    record, _ = await service.assign_user(record_id, user_id, actor_id=actor)
    return await mask_record(record, user, service.repo)


@router.patch("/{record_id}/context-info", response_model=RecordRead)
async def update_record_context_info(
    record_id: int,
    body: RecordContextInfoUpdate,
    service: RecordServiceDep,
    _authorized_record: MutableRecordDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
) -> RecordRead:
    """Replace ``context_info`` (markdown source) on a record.

    Permitted to admins (which includes pipeline service tokens), the
    record's assigned user, any role-authorised user when the record is
    unassigned, and — when the record type has ``shared_editing=True`` — any
    holder of its role. Pass ``null`` to clear the field. The rendered HTML
    is available on the response as ``context_info_html``.
    """
    record = await service.update_context_info(record_id, body.context_info, actor_id=actor)
    return await mask_record(record, user, service.repo)


async def _process_submission(
    *,
    record_id: int,
    record: Record,
    data: RecordData,
    user: User,
    repo: RecordRepository,
    service: RecordService,
    rt_service: RecordTypeService,
    is_update: bool,
    new_status: RecordStatus = RecordStatus.finished,
    slicer_service: SlicerService | None = None,
    session: AsyncSession | None = None,
    client_ip: str | None = None,
    client_storage_path: str | None = None,
    actor_id: UUID | None = None,
) -> RecordRead:
    """Validate, optionally run Slicer, and persist record data.

    Shared logic for POST/PATCH ``/data`` and ``/submit`` endpoints.

    Args:
        record_id: Record ID.
        record: Authorized ORM record.
        data: Submitted form data.
        user: Current user (for masking and user assignment).
        repo: Record repository (for parent/file operations).
        service: Record service (submit / update).
        rt_service: RecordType service (schema validation).
        is_update: ``True`` for PATCH (update), ``False`` for POST (submit).
        slicer_service: Optional Slicer service for validation.
        session: DB session, required when *slicer_service* is provided.
        client_ip: Client IP, required when *slicer_service* is provided.
        client_storage_path: Per-client Slicer storage prefix (from
            ``X-Clarinet-Storage-Path-Client`` header). Forwarded to
            ``build_slicer_context_async`` for the validator script.

    Returns:
        Masked ``RecordRead``.
    """
    # Skip validation when submitting with a non-finished status (e.g. failed) —
    # error data won't match the record type schema and files may not exist.
    skip_validation = not is_update and new_status != RecordStatus.finished
    validate_finite_record_data(data)

    validated_data = (
        data if skip_validation else await rt_service.validate_record_data(record, data)
    )
    record_read = RecordRead.model_validate(record)

    # Load parent once — reused by slicer context and file validation
    parent_read: RecordRead | None = None
    if record.parent_record_id is not None:
        parent_orm = await repo.get_with_relations(record.parent_record_id)
        parent_read = RecordRead.model_validate(parent_orm)

    # Run Slicer validation if configured
    if (
        not skip_validation
        and slicer_service is not None
        and session is not None
        and client_ip is not None
        and record_read.record_type.slicer_result_validator
    ):
        context = await build_slicer_context_async(
            record_read,
            session,
            parent=parent_read,
            client_storage_path=client_storage_path,
        )
        # Prepend record_id check — ensures validation runs on the same record that was opened
        validator_script = (
            "validate_record_id(record_id)\n" + record_read.record_type.slicer_result_validator
        )
        slicer_url = f"http://{client_ip}:{settings.slicer_port}"
        exec_result = await slicer_service.execute(
            slicer_url,
            validator_script,
            context,
            request_timeout=60.0,
            include_correspondence=True,
        )

        # If the validator returned __execResult, merge it into validated_data
        # (validator wins on conflicts) and re-validate. See
        # clarinet/services/slicer/CLAUDE.md → "__execResult Result-Merging Contract".
        validated_data = await rt_service.apply_validator_result_merge(
            record, validated_data, exec_result
        )

    # Inputs first, on the POST path only: validate_record_files never repairs
    # or deletes anything, so running it ahead of the OUTPUT guard below cannot
    # mangle anything — the risk there is one-directional. This also fixes the
    # diagnosis when both are invalid: a missing required input answers with
    # 422, not a destructive OUTPUT action followed by a 409 that doesn't name
    # the actual problem. PATCH never re-validates inputs here (is_update
    # skips this block), matching its pre-existing behavior.
    file_result: FileValidationResult | None = None
    if not is_update and not skip_validation:
        file_result = await validate_record_files(
            record_read,
            raise_on_invalid=True,
            parent=parent_read,
        )

    # Output grids are enforced pre-commit: the post-commit output sync
    # never raises, so this is the only point that can still reject.
    repaired: list[str] = []
    if not skip_validation:
        repaired = await enforce_output_grids(record_read, parent=parent_read)

    if is_update:
        updated, _ = await service.update_data(
            record_id, validated_data, acting_user=user, actor_id=actor_id
        )
        # A conform repair rewrote OUTPUT bytes; only submit_data runs the
        # post-commit output sync, so the update path must sync explicitly or
        # RecordFileLink.checksum keeps describing the pre-repair bytes and
        # downstream file triggers never fire for the mutation.
        if repaired:
            await service.sync_output_files(updated)
    else:
        if file_result and file_result.matched_files:
            await repo.set_files(record, file_result.matched_files)

        updated, _ = await service.submit_data(
            record_id,
            validated_data,
            new_status,
            user_id=user.id,
            actor_id=actor_id,
        )

    return await mask_record(updated, user, repo)


_SUBMIT_STATUSES = (RecordStatus.finished, RecordStatus.failed)


@router.post(
    "/{record_id}/data",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Invalid ?status=, the record is blocked, preparing or already "
            "finished, or an OUTPUT file's grid does not match its declared "
            "reference (code=GRID_MISMATCH)"
        }
    },
)
async def submit_record_data(
    record_id: int,
    authorized_record: MutableRecordDep,
    repo: RecordRepositoryDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    data: RecordData = Body(),
    submit_status: RecordStatus | None = Query(default=None, alias="status"),
) -> RecordRead:
    """Submit data for a record.

    Pass ``?status=failed`` to mark the record as failed (skips validation).
    """
    record = authorized_record
    target_status = submit_status or RecordStatus.finished

    if target_status not in _SUBMIT_STATUSES:
        raise CONFLICT.with_context(
            f"Invalid submit status '{target_status.value}'. "
            f"Allowed: {', '.join(s.value for s in _SUBMIT_STATUSES)}."
        )

    if record.status == RecordStatus.blocked:
        raise CONFLICT.with_context(
            "Record is blocked — prerequisites not met; see check-files or validate-files for details."
        )

    if record.status == RecordStatus.preparing:
        raise CONFLICT.with_context("Record is being prepared — preparation has not finished.")

    if record.status == RecordStatus.finished:
        raise CONFLICT.with_context("Record already finished. Use PATCH to update the record data.")

    return await _process_submission(
        record_id=record_id,
        record=record,
        data=data,
        user=user,
        repo=repo,
        service=service,
        rt_service=rt_service,
        is_update=False,
        new_status=target_status,
        actor_id=actor,
    )


@router.patch(
    "/{record_id}/data",
    response_model=RecordRead,
    responses={
        409: {
            "description": "The record is not finished, its type locks submitted records "
            "(non-superusers), or an OUTPUT file's grid does not match its declared "
            "reference (code=GRID_MISMATCH)"
        }
    },
)
async def update_record_data(
    record_id: int,
    authorized_record: MutableRecordDep,
    repo: RecordRepositoryDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    data: RecordData = Body(),
) -> RecordRead:
    """Update a record's data.

    409 when the record is not ``finished`` yet, when the record type forbids
    post-submit edits (``editable=False``) or the ``edit_window_days`` window
    has passed (non-superusers only), or when a declared OUTPUT file's grid
    does not match its declared reference (``code=GRID_MISMATCH``).
    """
    record = authorized_record

    if record.status != RecordStatus.finished:
        raise CONFLICT.with_context("Record is not finished yet. Use POST to submit record data.")

    ensure_record_editable(record, user)

    return await _process_submission(
        record_id=record_id,
        record=record,
        data=data,
        user=user,
        repo=repo,
        service=service,
        rt_service=rt_service,
        is_update=True,
        actor_id=actor,
    )


_PREFILL_STATUSES = (RecordStatus.pending, RecordStatus.blocked, RecordStatus.preparing)


async def _do_prefill(
    record_id: int,
    record: Record,
    data: RecordData,
    user: User,
    service: RecordService,
    rt_service: RecordTypeService,
) -> RecordRead:
    """Validate and persist prefill data without status change or triggers."""
    if record.status not in _PREFILL_STATUSES:
        raise CONFLICT.with_context(
            f"Record status '{record.status.value}' does not allow prefill. "
            f"Allowed: {', '.join(s.value for s in _PREFILL_STATUSES)}."
        )
    validated = await rt_service.validate_record_data_partial(record, data)
    updated, _ = await service.prefill_data(record_id, validated)
    return await mask_record(updated, user, service.repo)


@router.post(
    "/{record_id}/data/prefill",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Record already has data (use PUT to replace or PATCH "
            "to merge), or its status does not allow prefill "
            "(pending/blocked/preparing only)"
        }
    },
)
async def prefill_record_data_post(
    record_id: int,
    authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    user: CurrentUserDep,
    data: RecordData = Body(),
) -> RecordRead:
    """Set prefill data on a pending/blocked/preparing record. Errors if data already exists."""
    if authorized_record.data:
        raise CONFLICT.with_context(
            "Record already has data. Use PUT to replace or PATCH to merge."
        )
    return await _do_prefill(record_id, authorized_record, data, user, service, rt_service)


@router.put(
    "/{record_id}/data/prefill",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Record status does not allow prefill (pending/blocked/preparing only)"
        }
    },
)
async def prefill_record_data_put(
    record_id: int,
    authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    user: CurrentUserDep,
    data: RecordData = Body(),
) -> RecordRead:
    """Replace prefill data on a pending/blocked/preparing record."""
    return await _do_prefill(record_id, authorized_record, data, user, service, rt_service)


@router.patch(
    "/{record_id}/data/prefill",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Record status does not allow prefill (pending/blocked/preparing only)"
        }
    },
)
async def prefill_record_data_patch(
    record_id: int,
    authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    user: CurrentUserDep,
    data: RecordData = Body(),
) -> RecordRead:
    """Merge new data into existing prefill data on a pending/blocked/preparing record."""
    merged = {**(authorized_record.data or {}), **data}
    return await _do_prefill(record_id, authorized_record, merged, user, service, rt_service)


@router.post(
    "/{record_id}/submit",
    response_model=RecordRead,
    responses={
        409: {
            "description": "The record is blocked, preparing or already finished, or an "
            "OUTPUT file's grid does not match its declared reference (code=GRID_MISMATCH)"
        }
    },
)
async def submit_record_with_validation(
    record_id: int,
    authorized_record: MutableRecordDep,
    repo: RecordRepositoryDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    slicer_service: SlicerServiceDep,
    session: SessionDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    client_storage_path: ClientStoragePathDep,
    client_ip: str = Depends(get_client_ip),
    data: RecordData = Body(default={}),
) -> RecordRead:
    """Submit data for a record, running Slicer validation first if configured.

    For records with a ``slicer_result_validator``, the validator script is
    executed on the user's local Slicer instance before the data is saved.
    This ensures output files are written to disk before downstream triggers fire.

    Args:
        record_id: Record ID.
        data: Form data (may be empty for no-schema records).

    Returns:
        Updated record.

    Raises:
        SlicerError: If Slicer validation fails (-> 422).
        SlicerConnectionError: If Slicer is unreachable (-> 502).
    """
    record = authorized_record

    if record.status == RecordStatus.blocked:
        raise CONFLICT.with_context(
            "Record is blocked — prerequisites not met; see check-files or validate-files for details."
        )

    if record.status == RecordStatus.preparing:
        raise CONFLICT.with_context("Record is being prepared — preparation has not finished.")

    if record.status == RecordStatus.finished:
        raise CONFLICT.with_context("Record already finished. Use PATCH to update the record data.")

    return await _process_submission(
        record_id=record_id,
        record=record,
        data=data,
        user=user,
        repo=repo,
        service=service,
        rt_service=rt_service,
        is_update=False,
        slicer_service=slicer_service,
        session=session,
        client_ip=client_ip,
        client_storage_path=client_storage_path,
        actor_id=actor,
    )


@router.patch(
    "/{record_id}/submit",
    response_model=RecordRead,
    responses={
        409: {
            "description": "The record is not finished, its type locks submitted records "
            "(non-superusers), or an OUTPUT file's grid does not match its declared "
            "reference (code=GRID_MISMATCH)"
        }
    },
)
async def resubmit_record_with_validation(
    record_id: int,
    authorized_record: MutableRecordDep,
    repo: RecordRepositoryDep,
    service: RecordServiceDep,
    rt_service: RecordTypeServiceDep,
    slicer_service: SlicerServiceDep,
    session: SessionDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    client_storage_path: ClientStoragePathDep,
    client_ip: str = Depends(get_client_ip),
    data: RecordData = Body(default={}),
) -> RecordRead:
    """Re-submit data for a finished record, running Slicer validation first if configured.

    Args:
        record_id: Record ID.
        data: Form data (may be empty for no-schema records).

    Returns:
        Updated record.

    Raises:
        SlicerError: If Slicer validation fails (-> 422).
        SlicerConnectionError: If Slicer is unreachable (-> 502).
    """
    record = authorized_record

    if record.status != RecordStatus.finished:
        raise CONFLICT.with_context("Record is not finished yet. Use POST to submit record data.")

    # Fail fast — the service enforces the lock too, but only after the
    # Slicer validator has already run in the user's Slicer instance.
    ensure_record_editable(record, user)

    return await _process_submission(
        record_id=record_id,
        record=record,
        data=data,
        user=user,
        repo=repo,
        service=service,
        rt_service=rt_service,
        is_update=True,
        slicer_service=slicer_service,
        session=session,
        client_ip=client_ip,
        client_storage_path=client_storage_path,
        actor_id=actor,
    )


@router.patch("/{record_id}", response_model=RecordRead)
async def update_record(
    record_id: int,
    record_update: RecordOptional,
    repo: RecordRepositoryDep,
    authorized_record: MutableRecordDep,
    user: CurrentUserDep,
) -> RecordRead:
    """Update a record with partial data.

    Currently supports: viewer_study_uids, viewer_series_uids — admin-only
    (pipelines write them with the service token). A user-written list would
    turn the masked response into an oracle: whether an entry is kept or
    dropped tells if a study belongs to the record's patient (#592). An empty
    body is a no-op read open to ``MutableRecordDep``.
    Does NOT trigger RecordFlow (use PATCH /status for workflow transitions).
    """
    update_data = record_update.model_dump(exclude_unset=True)
    if not update_data:
        return await mask_record(authorized_record, user, repo)
    if not is_admin(user):
        raise AuthorizationError("Only an admin can set a record's viewer lists")
    updated = await repo.update_fields(record_id, update_data)
    return await mask_record(updated, user, repo)


@router.post("/{record_id}/validate-files")
async def validate_files_endpoint(
    record: AuthorizedRecordDep,
    repo: RecordRepositoryDep,
) -> FileValidationResult:
    """Read-only file report for a record: nothing is saved, repaired or deleted.

    INPUT files are validated as at creation/check-files; every declared
    OUTPUT grid pair present on disk is classified too, with its
    ``on_grid_mismatch`` quoted — a preview of what a submit would 409 on.

    Args:
        record_id: ID of the record to validate files for

    Returns:
        FileValidationResult with validation status and matched files
    """
    record_read = RecordRead.model_validate(record)
    parent_read = None
    if record.parent_record_id is not None:
        parent = await repo.get_with_relations(record.parent_record_id)
        parent_read = RecordRead.model_validate(parent)
    return await report_record_files(record_read, parent=parent_read)


@router.post("/{record_id}/check-files", response_model=FileCheckResult)
async def check_record_files(
    record_id: int,
    _authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    actor: AuditActorDep,
) -> FileCheckResult:
    """Compute current file checksums, compare with stored, trigger invalidation if changed.

    For ``blocked`` records, this endpoint also checks whether the required
    input files have appeared and auto-transitions to ``pending`` if so.
    """
    changed_files, checksums = await service.check_files(record_id, actor_id=actor)
    return FileCheckResult(changed_files=changed_files, checksums=checksums)


@router.get("/{record_id}/events", response_model=list[RecordEventRead])
async def get_record_events(
    record: AuthorizedRecordDep,
    user: CurrentUserDep,
    events_repo: RecordEventRepositoryDep,
    pagination: PaginationDep,
) -> list[RecordEventRead]:
    """Audit trail for this record, oldest first.

    ``actor_id=null`` marks system actions (pipeline workers, RecordFlow).
    The actor's email (``actor_name``) is exposed only to admins; other users
    with record access see the events but not the acting user's email. The
    ``patient_id`` is masked with the same policy as the record itself — a
    non-superuser never sees an anonymized patient's real id.
    """
    assert record.id is not None  # SQLModel PK after get
    events = await events_repo.list_for_record(
        record.id, skip=pagination.skip, limit=pagination.limit
    )
    caller_is_admin = is_admin(user)
    # Every event here belongs to ``record``, so its patient is the record's
    # patient; mask once and apply to all rows (mirrors get_record_pipeline_runs).
    masked_patient_id = mask_record_patient_data(RecordRead.model_validate(record), user).patient_id
    masked: list[RecordEventRead] = []
    for event in events:
        update: dict[str, str | None] = {"patient_id": masked_patient_id}
        if not caller_is_admin:
            # actor email is admin-only — other users with record access don't see it
            update["actor_name"] = None
        masked.append(RecordEventRead.model_validate(event).model_copy(update=update))
    return masked


def _mask_run_identifier(value: str | None, raw: str | None, substitute: str | None) -> str | None:
    """Mask one patient/study/series identifier on a pipeline run row.

    ``raw`` is the record's real identifier, ``substitute`` its masked
    counterpart from :func:`mask_record_patient_data`. When masking is not
    active (``substitute == raw``) the value passes through unchanged; when
    it is active, the record's own identifier is substituted and any other
    raw identifier is dropped instead of leaked.
    """
    if value is None or substitute == raw:
        return value
    return substitute if value == raw else None


@router.get("/{record_id}/runs", response_model=list[PipelineTaskRunRead])
async def get_record_pipeline_runs(
    record: AuthorizedRecordDep,
    user: CurrentUserDep,
    runs_repo: PipelineTaskRunRepositoryDep,
    pagination: PaginationDep,
) -> list[PipelineTaskRunRead]:
    """Pipeline task runs linked to this record, newest first.

    Patient/study/series identifiers are masked with the same policy as
    the record itself — raw identifiers of an anonymized patient never
    reach non-superusers.
    """
    assert record.id is not None  # SQLModel PK after get
    runs = await runs_repo.find_by_record(record.id, skip=pagination.skip, limit=pagination.limit)
    masked = mask_record_patient_data(RecordRead.model_validate(record), user)
    return [
        PipelineTaskRunRead.model_validate(run).model_copy(
            update={
                "patient_id": _mask_run_identifier(
                    run.patient_id, record.patient_id, masked.patient_id
                ),
                "study_uid": _mask_run_identifier(
                    run.study_uid, record.study_uid, masked.study_uid
                ),
                "series_uid": _mask_run_identifier(
                    run.series_uid, record.series_uid, masked.series_uid
                ),
            }
        )
        for run in runs
    ]


# Anything outside ``[A-Za-z0-9_.-]`` is replaced before going into the
# Content-Disposition header so a hostile or accidental filename (newline,
# double quote) cannot break the response framing.
_UNSAFE_OUTPUT_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]")


@router.get("/{record_id}/output-files/{file_name}")
async def download_output_file(
    record_id: Annotated[int, FastAPIPath(ge=1, le=2147483647)],
    file_name: Annotated[str, FastAPIPath(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")],
    _authorized_record: AuthorizedRecordDep,
    service: RecordServiceDep,
) -> FileResponse:
    """Download a single OUTPUT file by ``FileDefinition.name``.

    For ``multiple=True`` definitions returns the lexicographically first
    glob match for deterministic behavior — a dedicated ZIP endpoint will
    be added when serving the whole set is needed.
    """
    paths = await service.resolve_output_file(record_id, file_name)
    file_path = sorted(paths)[0]
    safe_name = _UNSAFE_OUTPUT_FILENAME_RE.sub("_", file_path.name) or "file"
    media_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    return FileResponse(path=file_path, filename=safe_name, media_type=media_type)


_MANUALLY_FAILABLE_STATUSES = (RecordStatus.pending, RecordStatus.inwork)


@router.post(
    "/{record_id}/fail",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Reason is whitespace-only, or the record status is not pending/inwork"
        }
    },
)
async def fail_record(
    record_id: int,
    authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    reason: str = Body(embed=True, min_length=1),
) -> RecordRead:
    """Manually mark a record as failed with a reason.

    Only records in ``pending`` or ``inwork`` status can be failed manually.
    """
    reason = reason.strip()
    if not reason:
        raise CONFLICT.with_context("Reason cannot be empty or whitespace-only.")

    if authorized_record.status not in _MANUALLY_FAILABLE_STATUSES:
        raise CONFLICT.with_context(
            f"Cannot fail record in '{authorized_record.status.value}' status. "
            f"Allowed: {', '.join(s.value for s in _MANUALLY_FAILABLE_STATUSES)}."
        )

    updated = await service.fail_record(record_id, reason, actor_id=actor)
    return await mask_record(updated, user, service.repo)


@router.post(
    "/{record_id}/invalidate",
    response_model=RecordRead,
    responses={
        409: {
            "description": "Hard mode on a finished record whose type locks submitted "
            "records (non-superusers)"
        }
    },
)
async def invalidate_record(
    record_id: int,
    _authorized_record: MutableRecordDep,
    service: RecordServiceDep,
    user: CurrentUserDep,
    actor: AuditActorDep,
    mode: Literal["hard", "soft"] = Body(default="hard"),
    source_record_id: int | None = Body(default=None),
    reason: str | None = Body(default=None),
) -> RecordRead:
    """Invalidate a record.

    Hard mode resets status to pending (keeps user assignment) and fires
    RecordFlow triggers — every call re-fires them, even when the record is
    already pending, re-running the cascade. Soft mode only appends the
    reason to context_info.

    Hard mode returns 409 for non-superusers when the record is finished and
    its type locks submitted records (``editable`` / ``edit_window_days``).

    Args:
        record_id: ID of the record to invalidate.
        mode: "hard" or "soft".
        source_record_id: ID of the record that triggered invalidation.
        reason: Human-readable reason for invalidation.

    Returns:
        Updated record.
    """
    record = await service.invalidate_record(
        record_id=record_id,
        mode=mode,
        source_record_id=source_record_id,
        reason=reason,
        acting_user=user,
        actor_id=actor,
    )
    return await mask_record(record, user, service.repo)


def _build_record_search_criteria(
    query: RecordSearchFilter,
    user: User,
    *,
    extra_excludes: set[str] | None = None,
) -> RecordSearchCriteria:
    """Build ``RecordSearchCriteria`` for /records/find endpoints.

    Regular users get their roles attached, ``include_unassigned=True``, and
    ``exclude_unique_violations=True`` so unassigned context-duplicates of
    unique_by types they already completed are hidden. Superusers get
    no role filter and no violation filter.
    """
    is_regular_user = not user.is_superuser
    role_names = get_user_role_names(user) if is_regular_user else None
    excludes = {"data_queries"}
    if extra_excludes:
        excludes |= extra_excludes
    # ``data_queries`` is stripped from ``model_dump`` (it does not round-trip
    # cleanly), then reattached from the source query — unless the caller
    # explicitly asked to drop it via ``extra_excludes``.
    data_queries = [] if extra_excludes and "data_queries" in extra_excludes else query.data_queries
    return RecordSearchCriteria(
        **query.model_dump(exclude=excludes),
        data_queries=data_queries,
        role_names=role_names,
        include_unassigned=is_regular_user,
        exclude_unique_violations=is_regular_user,
    )


# Distinct-value endpoint must ignore user-driven UI filters from the body
# and return the user's full RBAC scope — same options regardless of
# whether the UI has already applied a patient/type/user filter.
_FILTER_OPTIONS_EXCLUDES = {
    "patient_id",
    "patient_anon_id",
    "series_uid",
    "anon_series_uid",
    "study_uid",
    "anon_study_uid",
    "user_id",
    "record_type_name",
    "role_name",
    "level",
    "record_status",
    "parent_record_id",
    "wo_user",
    "data_queries",
}
_UNASSIGNED_SENTINEL = "__unassigned__"


@router.post("/filter-options", response_model=RecordFilterOptions)
async def get_record_filter_options(
    repo: RecordRepositoryDep,
    user: CurrentUserDep,
    query: RecordSearchFilter,
) -> RecordFilterOptions:
    """Distinct patient/record_type/user values within the caller's scope.

    RBAC scope (role_names, unique_by) is applied; user-driven UI
    filters in the body are IGNORED so the dropdowns always reflect the
    user's full accessible scope. For non-superusers, anonymized
    patient_ids are masked to their ``anon_id`` (see
    ``RecordRepository._mask_patient_ids``). The ``users`` list is
    prefixed with ``"__unassigned__"`` when scope contains any unassigned
    record.
    """
    criteria = _build_record_search_criteria(query, user, extra_excludes=_FILTER_OPTIONS_EXCLUDES)
    scope = await repo.get_filter_options(criteria, user)
    users = list(scope.users)
    if scope.has_unassigned:
        users.insert(0, _UNASSIGNED_SENTINEL)
    return RecordFilterOptions(
        patients=scope.patients,
        record_types=scope.record_types,
        users=users,
    )


@router.post("/find/random", response_model=RecordRead | None)
async def find_random_record(
    repo: RecordRepositoryDep,
    user: CurrentUserDep,
    query: RecordSearchFilter,
) -> RecordRead | None:
    """Find a single random record matching filter criteria."""
    criteria = _build_record_search_criteria(query, user)
    record = await repo.find_random(criteria)
    if record is None:
        return None
    return await mask_record(record, user, repo)


@router.post("/find", response_model=RecordPage)
async def find_records(
    repo: RecordRepositoryDep,
    user: CurrentUserDep,
    query: RecordSearchQuery,
) -> RecordPage:
    """Search records with cursor-based pagination."""
    criteria = _build_record_search_criteria(
        query, user, extra_excludes={"cursor", "limit", "sort", "include_total"}
    )
    result = await repo.find_page(
        criteria,
        cursor=query.cursor,
        limit=query.limit,
        sort=query.sort,
        include_total=query.include_total,
    )
    return RecordPage(
        items=await mask_records(result.records, user, repo),
        next_cursor=result.next_cursor,
        limit=query.limit,
        sort=query.sort,
        total=result.total,
    )


# Dependency functions (used by other parts of the application)


async def assign_user_to_record(
    record_id: int,
    service: RecordServiceDep,
    actor: AuditActorDep,
    user: User = Depends(current_active_user),
) -> Record:
    """Assign the current user to a record with uniqueness constraint check."""
    return await service.claim_record(record_id, user.id, actor_id=actor)


async def add_demo_records_for_user(
    user: User,
    repo: RecordRepositoryDep,
    series_repo: SeriesRepositoryDep,
    record_type_repo: RecordTypeRepositoryDep,
) -> None:
    """Add demo records for a new user."""
    series = await series_repo.get_random()

    record_types = await record_type_repo.find(RecordTypeFind(name="demo"))

    if not record_types:
        raise NOT_FOUND.with_context("No demo record types found")

    # Create a record for each demo record type
    records: list[Record] = []
    for record_type in record_types:
        if record_type.level not in ("SERIES", "STUDY"):
            continue

        new_record = RecordCreate(
            status=RecordStatus.pending,
            user_id=user.id,
            study_uid=series.study_uid,
            patient_id=series.study.patient_id,
            record_type_name=record_type.name,
            series_uid=series.series_uid if record_type.level == "SERIES" else None,
        )
        # No check_storage_path_admin_only here on purpose. `user` is the
        # record OWNER these demo records are created for, not the
        # authenticated caller, so passing it would authorize against the
        # wrong subject — granting or denying by the target user's roles.
        # The invariant is structural instead: RecordCreate is built field by
        # field just above and never takes clarinet_storage_path from input.
        # Anything that changes that must add the caller's own check.
        records.append(Record(**new_record.model_dump()))

    if records:
        await repo.create_many(records)
