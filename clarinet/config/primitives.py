"""Config-level models for RecordType definitions.

These primitives are used in Python config files (``record_types.py``) to
define RecordTypes in a declarative, type-safe way.
"""

import warnings
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field, field_validator

from clarinet.models.base import DicomQueryLevel, ViewerMode
from clarinet.models.file_schema import FileDefinitionRead, FileRole, GridMismatchAction
from clarinet.models.uniqueness import (
    DEFAULT_UNIQUE_BY,
    canonical_unique_by,
    legacy_unique_per_user,
)
from clarinet.utils.validators import validate_slug


def _coerce_dicom_level(value: Any) -> Any:
    """Coerce a string to DicomQueryLevel if possible."""
    if isinstance(value, str) and not isinstance(value, DicomQueryLevel):
        return DicomQueryLevel(value.upper())
    return value


def _coerce_file_role(value: Any) -> Any:
    """Coerce a string to FileRole if possible."""
    if isinstance(value, str) and not isinstance(value, FileRole):
        return FileRole(value.lower())
    return value


def _coerce_viewer_mode(value: Any) -> Any:
    """Coerce a string to ViewerMode if possible."""
    if isinstance(value, str) and not isinstance(value, ViewerMode):
        return ViewerMode(value)
    return value


# Sentinel marking "not passed" for optional constructor params below. Plain
# None cannot serve this role because it is itself a valid, meaningful value
# for some coerced fields (e.g. RecordDef.unique_by's "no uniqueness" case), so
# it must be distinguished from omission — a param is forwarded to pydantic
# only when the caller actually passed something, preserving pydantic's own
# defaults/required-ness for the omitted case.
_UNSET: Any = object()


class FileDef(BaseModel):
    """Shared file definition (equivalent to file_registry entry).

    Attributes:
        pattern: Pattern with placeholders for file name matching/generation.
        multiple: Whether this is a collection (glob) vs singular file.
        level: Informational DICOM level (PATIENT/STUDY/SERIES).
        description: Optional description of the file purpose.
        name: Derived from variable name in files_catalog module.
        grid_conform_to: Another FileDef (preferred) or its name — this file's
            on-disk voxel grid must match that file's. Passing the object is
            typo-proof; the name is resolved later, once the loader has
            assigned names from module variables.
        on_grid_mismatch: What to do with a mismatched OUTPUT file —
            ``conform`` / ``delete`` / ``reject``. Omitted means ``reject``.
    """

    pattern: str
    multiple: bool = False
    level: DicomQueryLevel
    description: str | None = None
    name: str = ""
    grid_conform_to: "FileDef | str | None" = None
    on_grid_mismatch: GridMismatchAction | None = None

    def __init__(
        self,
        *,
        pattern: str = _UNSET,
        multiple: bool = False,
        level: DicomQueryLevel | str = _UNSET,
        description: str | None = None,
        name: str = "",
        **kwargs: Any,
    ) -> None:
        """Give every field an explicit, correctly-typed constructor parameter.

        Only ``level``'s parameter widens (``DicomQueryLevel | str``, to accept
        the string form ``_coerce_level`` already coerces) — the field
        annotation stays ``DicomQueryLevel``; widening only the signature is
        what keeps this change static-only. Mirrors ``FileRef.__init__``.

        ``pattern`` and ``level`` have no pydantic default (both are
        required), so each is forwarded only when actually passed — omitting
        either still raises pydantic's own "field required" error instead of
        silently defaulting to a placeholder value. ``multiple``/``description``/
        ``name`` mirror their own pydantic default directly: neither is
        required nor coerced from a wider type, so there is nothing to guard
        with the ``_UNSET`` sentinel.
        """
        if pattern is not _UNSET:
            kwargs["pattern"] = pattern
        if level is not _UNSET:
            kwargs["level"] = level
        super().__init__(multiple=multiple, description=description, name=name, **kwargs)

    @field_validator("level", mode="before")
    @classmethod
    def _coerce_level(cls, v: Any) -> Any:
        """Accept string literals like ``"PATIENT"`` for level."""
        return _coerce_dicom_level(v)


FileDef.model_rebuild()


class FileRef(BaseModel, frozen=True):
    """Binds a FileDef to a RecordDef with a role.

    Supports positional arguments for convenience::

        FileRef(seg_mask, "input")
        FileRef(seg_mask, role=FileRole.INPUT)

    ``file`` may also be passed by keyword — the form pydantic itself uses on
    every validation path::

        FileRef(file=seg_mask, role="input")

    Attributes:
        file: Reference to a FileDef instance.
        role: File role in the processing pipeline.
        required: Whether this file is required.
        allow_path_collision: Opt out of the default path-collision guard —
            this binding may share its resolved path with another file of
            the record.
    """

    file: FileDef
    role: FileRole = FileRole.OUTPUT
    required: bool = True
    allow_path_collision: bool = False

    def __init__(
        self, file: FileDef = _UNSET, role: FileRole | str = FileRole.OUTPUT, **kwargs: Any
    ) -> None:
        """Accept ``file`` by position or keyword and forward it only when passed.

        pydantic calls ``FileRef(**data)`` on every validation path —
        ``model_validate``, nesting inside ``RecordDef.files``, ``model_dump()``
        round-trips — because this ``__init__`` is hand-written, so ``file`` has
        to be passable by keyword. It defaults to the ``_UNSET`` sentinel rather
        than to a concrete value so that a missing ``file`` is reported by
        pydantic as "Field required" instead of a raw ``TypeError`` from this
        signature.
        """
        if file is not _UNSET:
            kwargs["file"] = file
        super().__init__(role=role, **kwargs)

    @field_validator("role", mode="before")
    @classmethod
    def _coerce_role(cls, v: Any) -> Any:
        """Accept string literals like ``"input"`` for role."""
        return _coerce_file_role(v)


class RecordDef(BaseModel):
    """RecordType definition — maps to RecordTypeCreate fields.

    Attributes:
        name: Unique name for the record type (5-30 chars, lowercase slug).
        level: DICOM query level.
        description: Human-readable description.
        label: Short display label.
        role: Required user role name (alias for role_name).
        role_name: Required user role name.
        min_records: Minimum number of records.
        max_records: Maximum number of records.
        files: List of FileRef bindings.
        data_schema: JSON Schema dict or path to .json file.
        ui_schema: formosh ui-schema dict or path to .json file. Presentation hints
            (widgets, ordering, placeholders) layered on top of data_schema.
        slicer_script: Inline script or path to .py file.
        slicer_script_args: Arguments for slicer script.
        slicer_result_validator: Inline validator or path to .py file.
        slicer_result_validator_args: Arguments for result validator.
        slicer_context_hydrators: Names of Slicer context hydrators to run.
        data_validators: Names of cross-field RecordData validators to run.
        mask_patient_data: Mask patient/study/series identifiers for non-superusers
            once the patient is anonymized.
        unique_by: Uniqueness partition — at most one record of this type per
            unique combination of these scopes (subset of {"user", "parent"}).
            None disables the constraint. Default {"user", "parent"}. The
            deprecated ``unique_per_user`` kwarg (True/False) still works —
            it translates to {"user"}/None and emits a DeprecationWarning; an
            explicit unique_by wins over it.
        parent_required: Require a parent record at creation.
        inherit_user_from_parent: Child inherits user_id from its parent record.
        editable: Whether non-superusers may change a submitted (finished) record.
        edit_window_days: Days a finished record stays editable; None = no limit.
        shared_editing: Any role-holder may edit any record of this type;
            each edit reassigns ownership to the editor. Requires
            'user' not in unique_by.
        viewer_mode: How many series the viewer loads (single vs all series).
        allowed_viewers: Restrict the DICOM viewers shown for this type to these
            viewer names (matching ``ViewerInfo.name``); None/empty = all
            configured viewers.
    """

    name: str

    @field_validator("name")
    @classmethod
    def validate_name_slug(cls, v: str) -> str:
        """Enforce lowercase slug format: ``[a-z][a-z0-9]*(-[a-z0-9]+)*``."""
        return validate_slug(v)

    level: DicomQueryLevel = DicomQueryLevel.SERIES
    description: str | None = None
    label: str | None = None
    role_name: str | None = None
    min_records: int | None = 1
    max_records: int | None = None
    files: list[FileRef] = []
    data_schema: dict[str, Any] | str | None = None
    ui_schema: dict[str, Any] | str | None = None
    slicer_script: str | None = None
    slicer_script_args: dict[str, str] | None = None
    slicer_result_validator: str | None = None
    slicer_result_validator_args: dict[str, str] | None = None
    slicer_context_hydrators: list[str] | None = None
    data_validators: list[str] | None = None
    mask_patient_data: bool = True
    unique_by: frozenset[str] | None = Field(default_factory=lambda: frozenset(DEFAULT_UNIQUE_BY))
    parent_required: bool = False
    inherit_user_from_parent: bool = False
    editable: bool = True
    edit_window_days: int | None = None
    shared_editing: bool = False
    viewer_mode: ViewerMode = ViewerMode.SINGLE_SERIES
    allowed_viewers: list[str] | None = None

    def __init__(
        self,
        *,
        role: str | None = None,
        unique_per_user: bool | None = None,
        level: DicomQueryLevel | str = _UNSET,
        viewer_mode: ViewerMode | str = _UNSET,
        unique_by: Iterable[str] | bool | None = _UNSET,
        **kwargs: Any,
    ) -> None:
        """Accept ``role`` as a user-friendly alias for ``role_name`` and
        translate the deprecated ``unique_per_user`` flag into ``unique_by``.

        ``level`` / ``viewer_mode`` / ``unique_by`` are declared explicitly so the
        string and TOML forms their ``mode="before"`` validators coerce also
        type-check; ``**kwargs: Any`` still covers the remaining fields. Each is
        forwarded only when actually passed, so pydantic's declared defaults
        apply for omitted ones.
        """
        if role is not None and "role_name" not in kwargs:
            kwargs["role_name"] = role
        if level is not _UNSET:
            kwargs["level"] = level
        if viewer_mode is not _UNSET:
            kwargs["viewer_mode"] = viewer_mode
        if unique_by is not _UNSET:
            kwargs["unique_by"] = unique_by
        if unique_per_user is not None:
            warnings.warn(
                "unique_per_user is deprecated; use unique_by",
                DeprecationWarning,
                stacklevel=2,
            )
            if "unique_by" not in kwargs:  # explicit unique_by wins
                kwargs["unique_by"] = legacy_unique_per_user(unique_per_user)
        super().__init__(**kwargs)

    @field_validator("level", mode="before")
    @classmethod
    def _coerce_level(cls, v: Any) -> Any:
        """Accept string literals like ``"SERIES"`` for level."""
        return _coerce_dicom_level(v)

    @field_validator("viewer_mode", mode="before")
    @classmethod
    def _coerce_viewer_mode(cls, v: Any) -> Any:
        """Accept string literals like ``"all_series"`` for viewer_mode."""
        return _coerce_viewer_mode(v)

    @field_validator("unique_by", mode="before")
    @classmethod
    def _canonical_unique_by(cls, v: Any) -> Any:
        """Canonicalize unique_by via the shared partition validator."""
        return canonical_unique_by(v)


def fileref_to_file_definition(ref: FileRef) -> FileDefinitionRead:
    """Convert a FileRef to a FileDefinitionRead for config processing.

    ``grid_conform_to`` is reduced to a plain name here rather than in a field
    validator: ``_set_file_names_from_module`` assigns ``FileDef.name`` only
    after the config module is imported, so at construction time a referenced
    FileDef's name is still empty.

    Args:
        ref: FileRef binding a FileDef to a role.

    Returns:
        FileDefinitionRead ready for reconciler consumption.

    Raises:
        ValueError: A FileDef reference that never received a name — it was
            not a module-level variable in the config module.
    """
    grid_ref = ref.file.grid_conform_to
    if isinstance(grid_ref, FileDef):
        if not grid_ref.name:
            raise ValueError(
                f"grid_conform_to on file '{ref.file.name}' references a FileDef "
                f"with no name (pattern {grid_ref.pattern!r}) — it is not a "
                f"module-level variable in the config module, so its name was "
                f"never assigned. Assign it to a module-level variable, or pass "
                f"the name as a string."
            )
        grid_ref = grid_ref.name

    return FileDefinitionRead(
        name=ref.file.name,
        pattern=ref.file.pattern,
        description=ref.file.description,
        required=ref.required,
        multiple=ref.file.multiple,
        role=ref.role,
        level=ref.file.level,
        allow_path_collision=ref.allow_path_collision,
        grid_conform_to=grid_ref,
        on_grid_mismatch=ref.file.on_grid_mismatch,
    )


# Backward compatibility aliases
File = FileDef
RecordTypeDef = RecordDef
