"""Service layer for RecordType-related business logic.

Extracts create, update, and data-validation logic that previously lived
in the record router.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from jsonschema import Draft202012Validator, SchemaError

from clarinet.exceptions.domain import ValidationError
from clarinet.models.file_schema import FILE_DEFINITION_FIELDS
from clarinet.models.record import RecordType, RecordTypeCreate, RecordTypeRead
from clarinet.services.record_data_validation import run_record_validators
from clarinet.services.schema_hydration import hydrate_schema
from clarinet.utils.file_link_sync import sync_file_links
from clarinet.utils.logger import logger
from clarinet.utils.validation import validate_json_by_schema, validate_json_by_schema_partial
from clarinet.utils.validators import validate_finite_record_data

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from clarinet.models import Record
    from clarinet.models.file_schema import FileDefinitionRead
    from clarinet.models.record import RecordTypeOptional
    from clarinet.repositories.file_definition_repository import FileDefinitionRepository
    from clarinet.repositories.record_type_repository import RecordTypeRepository
    from clarinet.types import RecordData


class RecordTypeService:
    """Service for RecordType create/update and record-data validation.

    Args:
        record_type_repo: RecordType repository instance.
        fd_repo: FileDefinition repository instance.
        session: Async DB session (needed by ``sync_file_links`` and ``hydrate_schema``).
    """

    def __init__(
        self,
        record_type_repo: RecordTypeRepository,
        fd_repo: FileDefinitionRepository,
        session: AsyncSession,
    ):
        self.repo = record_type_repo
        self.fd_repo = fd_repo
        self.session = session

    async def create_record_type(
        self,
        record_type: RecordTypeCreate,
        constrain_unique_names: bool = True,
    ) -> RecordType:
        """Create a new RecordType with file links.

        Args:
            record_type: DTO for the new record type.
            constrain_unique_names: Enforce name uniqueness.

        Returns:
            Created RecordType with file links eagerly loaded.

        Raises:
            ValidationError: If data_schema is invalid JSON Schema. ``ui_schema``
                is a formosh presentation hint and is NOT JSON-Schema-validated
                here — only ``validate_json_safe`` runs on it via the Pydantic
                field validator.
            RecordTypeAlreadyExistsError: If name already taken.
            RecordTypeNotFoundError: If parent type doesn't exist.
            RecordConstraintViolationError: A file entry, once merged with the
                stored row it names, declares something this type cannot
                satisfy — e.g. it binds a guarded file without its reference.
        """
        file_defs = await self._merge_with_stored(record_type.file_registry or [])
        if file_defs:
            # The request body was validated against the entries as sent; the
            # merged entries are what will be written, so validate those.
            RecordTypeCreate(
                **record_type.model_dump(exclude={"file_registry"}), file_registry=file_defs
            )

        if record_type.data_schema is not None:
            _validate_json_schema(record_type.data_schema)

        if constrain_unique_names:
            await self.repo.ensure_unique_name(record_type.name)

        create_data = record_type.model_dump(exclude={"file_registry"})
        new_rt = RecordType(**create_data)
        new_rt.file_links = []
        self.session.add(new_rt)
        await self.session.flush()

        if file_defs:
            await sync_file_links(new_rt, file_defs, self.fd_repo, self.session)

        await self.session.commit()
        return await self.repo.get(new_rt.name)

    async def update_record_type(
        self,
        record_type_id: str,
        update: RecordTypeOptional,
    ) -> RecordType:
        """Update an existing RecordType.

        Args:
            record_type_id: Name/ID of the record type.
            update: Partial update DTO.

        Returns:
            Updated RecordType with file links eagerly loaded.

        Raises:
            ValidationError: If data_schema is invalid JSON Schema. ``ui_schema``
                is a formosh presentation hint and is NOT JSON-Schema-validated.
            RecordTypeNotFoundError: If record type or parent doesn't exist.

        Note:
            ``update_data`` uses ``exclude_none=True``, so explicitly sending
            ``{"ui_schema": null}`` (or ``data_schema: null``) is silently
            ignored — the column is not cleared. Pass an empty dict to reset.
            ``edit_window_days`` and ``unique_by`` are the exceptions: an
            explicit null reaches the column (removes the time limit /
            disables the uniqueness constraint — both real "off" values).
            A ``file_registry`` entry naming an already-stored file inherits
            the row-level fields it omits (``_merge_with_stored``).
        """
        record_type = await self.repo.get(record_type_id)

        if update.data_schema is not None:
            _validate_json_schema(update.data_schema)

        file_defs_set = "file_registry" in update.model_fields_set
        file_defs = update.file_registry if file_defs_set else None
        if file_defs:
            file_defs = await self._merge_with_stored(file_defs)
        update_data: dict[str, Any] = update.model_dump(
            exclude_unset=True,
            exclude_none=True,
            exclude={"file_registry"},
        )
        # exclude_none drops an explicit null, but for these two fields null is
        # meaningful (remove the time limit / disable uniqueness) — restore it.
        if "edit_window_days" in update.model_fields_set and update.edit_window_days is None:
            update_data["edit_window_days"] = None
        if "unique_by" in update.model_fields_set and update.unique_by is None:
            update_data["unique_by"] = None

        # Validate the *merged* effective state before writing anything: a
        # patch that flips unique_by/max_records/parent_required/file_registry
        # into a combination the existing OUTPUT patterns can't discriminate
        # must be rejected at PATCH time (path predicate + _validate_shared_editing,
        # both run via RecordTypeCreate model validation) — otherwise, in TOML
        # mode, it would export to disk and fail the next startup.
        current_dto = RecordTypeRead.model_validate(record_type)
        merged = current_dto.model_dump(exclude={"file_registry"})
        merged.update(update_data)
        effective_file_registry = (
            file_defs if (file_defs_set and file_defs is not None) else current_dto.file_registry
        )
        RecordTypeCreate(**merged, file_registry=effective_file_registry)

        if update_data:
            # exclude_unset=False: update_data is already exclude_none-filtered,
            # so a remaining None (edit_window_days/unique_by) must reach the
            # column — the repo's default would silently skip it.
            await self.repo.update(record_type, update_data, exclude_unset=False)

        if file_defs is not None:
            current = await self.repo.get(record_type_id)
            await sync_file_links(
                current, file_defs, self.fd_repo, self.session, clear_existing=True
            )
            await self.session.commit()

        return await self.repo.get(record_type_id)

    async def _merge_with_stored(
        self, file_defs: Sequence[FileDefinitionRead]
    ) -> list[FileDefinitionRead]:
        """Fill the row-level fields a file entry did not send from the stored row.

        A ``FileDefinition`` row is shared by every RecordType binding it, and
        ``sync_file_links`` writes every row-level field it is handed. An entry
        that names an existing file but omits, say, ``grid_conform_to`` would
        otherwise reset the shared row to the DTO default and silently switch
        off another type's guard. Only fields absent from the entry
        (``model_fields_set``) are filled in — an explicit value, including an
        explicit ``null``, still writes through. Binding-level fields (role,
        required, allow_path_collision) are never merged: they belong to this
        type's own link row.

        Callers validate the merged entries, so a type binding a guarded file
        without its reference is rejected at the request instead of blocking
        its records at runtime.
        """
        stored = await self.fd_repo.get_by_names(fd.name for fd in file_defs)
        merged: list[FileDefinitionRead] = []
        for fd in file_defs:
            row = stored.get(fd.name)
            if row is None:
                merged.append(fd)
                continue
            inherited = {
                name: getattr(row, name)
                for name in FILE_DEFINITION_FIELDS
                if name not in fd.model_fields_set
            }
            # An action only means something next to a reference. When the
            # merged reference is None — the entry removes it explicitly, or
            # the row never had one — a stored action must not ride along, or
            # the merged entry fails validation as an action without a
            # reference (a request the API accepted before the merge existed).
            if inherited.get("grid_conform_to", fd.grid_conform_to) is None:
                inherited.pop("on_grid_mismatch", None)
            merged.append(fd.model_copy(update=inherited) if inherited else fd)
        return merged

    async def validate_record_data(self, record: Record, data: RecordData) -> RecordData:
        """Validate record data: non-finite guard, schema, then Python validators.

        Pipeline:

        0. Non-finite float guard (`validate_finite_record_data`) — always runs,
           even when ``data_schema`` is ``None``; names offending JSON Pointer paths.
        1. JSON Schema validation against ``record.record_type.data_schema``
           (hydrated to resolve ``x-options`` → ``oneOf``). Failures yield a
           structured :class:`RecordDataValidationError`.
        2. Custom Python validators listed in ``record_type.data_validators``,
           via :func:`run_record_validators`. Errors are aggregated.

        Record must have the ``record_type`` relation eagerly loaded —
        ``run_record_validators`` and ``hydrate_schema`` both touch
        ``record.record_type``, which would raise ``MissingGreenlet`` on
        lazy-load inside an async session.

        Args:
            record: Record with record_type loaded.
            data: Data to validate.

        Returns:
            Validated data (unchanged — validators do not mutate).

        Raises:
            RecordDataValidationError: If non-finite floats, schema or validator
                checks fail (structured ``errors`` list in 422 payload).
            ValidationError: If the schema itself is invalid.
        """
        validate_finite_record_data(data)
        if record.record_type.data_schema:
            hydrated = await hydrate_schema(record.record_type.data_schema, record, self.session)
            validate_json_by_schema(data, hydrated)

        await run_record_validators(record, data, self.session, partial=False)

        return data

    async def apply_validator_result_merge(
        self,
        record: Record,
        validated_data: RecordData,
        exec_result: Any,
    ) -> RecordData:
        """Merge a Slicer validator's ``__execResult`` into already-validated data.

        Contract documented in ``clarinet/services/slicer/CLAUDE.md`` →
        "``__execResult`` Result-Merging Contract":

        * ``exec_result`` is the return value of ``SlicerService.execute()``.
        * If it is a non-empty dict, its keys are merged over ``validated_data``
          (validator wins on conflicts) and the merged dict is re-validated
          through :meth:`validate_record_data` (schema + custom Python validators).
        * If it is an empty dict / ``None``, the merge is skipped and
          ``validated_data`` is returned unchanged.
        * If it is any other type (e.g. ``list``, ``str``) the merge is skipped
          and a warning is logged. This is a defensive guard — the Slicer helper
          wrapper guarantees a dict, so a non-dict here means a downstream
          script broke the contract.

        Args:
            record: Record with ``record_type`` loaded (used for re-validation).
            validated_data: Output of an earlier :meth:`validate_record_data` call.
            exec_result: Raw return of ``slicer_service.execute()``.

        Returns:
            ``validated_data`` if the merge is skipped, otherwise the merged and
            re-validated data.

        Raises:
            RecordDataValidationError: If the merged data fails schema or
                custom-validator checks.
        """
        if not isinstance(exec_result, dict):
            if exec_result is not None:
                logger.warning(
                    f"slicer_validator_result_unexpected_type record_id={record.id} "
                    f"type={type(exec_result).__name__!r}"
                )
            return validated_data

        if not exec_result:
            return validated_data

        logger.info(
            f"slicer_validator_merge record_id={record.id} "
            f"keys={sorted(exec_result.keys())} "
            f"overrides={sorted(set(exec_result) & set(validated_data))}"
        )
        merged = {**validated_data, **exec_result}
        return await self.validate_record_data(record, merged)

    async def validate_record_data_partial(self, record: Record, data: RecordData) -> RecordData:
        """Validate record data against schema with ``required`` constraints removed.

        Same as :meth:`validate_record_data` but for prefill, where data is
        intentionally incomplete. Custom Python validators with the default
        ``run_on_partial=False`` are skipped — partial data may legitimately
        violate full-document invariants. Validators declared with
        ``run_on_partial=True`` still execute.

        Record must have the ``record_type`` relation eagerly loaded —
        ``run_record_validators`` and ``hydrate_schema`` both touch
        ``record.record_type``, which would raise ``MissingGreenlet`` on
        lazy-load inside an async session.

        Args:
            record: Record with record_type loaded.
            data: Data to validate.

        Returns:
            Validated data.

        Raises:
            RecordDataValidationError: If non-finite floats, schema or validator
                checks fail (non-finite check also runs when ``data_schema`` is None).
            ValidationError: If the schema itself is invalid.
        """
        validate_finite_record_data(data)
        if record.record_type.data_schema:
            hydrated = await hydrate_schema(record.record_type.data_schema, record, self.session)
            validate_json_by_schema_partial(data, hydrated)

        await run_record_validators(record, data, self.session, partial=True)

        return data


def _validate_json_schema(schema: dict[str, Any]) -> None:
    """Validate that a dict is a valid JSON Schema (Draft 2020-12).

    Raises:
        ValidationError: If schema is invalid.
    """
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        raise ValidationError(f"Data schema is invalid: {e}") from e
