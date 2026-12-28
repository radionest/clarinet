"""Tests for build_slicer_context() — Slicer script context builder.

Covers:
- Standard variables (working_folder, study_uid, series_uid) by level
- File paths from file_registry (FileDefinition names → resolved paths)
- output_file convenience alias (first OUTPUT file)
- Cross-level file resolution (e.g. master_model at PATIENT level)
- Custom slicer_script_args override
- Unresolved template warning
"""

import contextlib
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest

from clarinet.models.base import DicomQueryLevel
from clarinet.models.file_schema import FileDefinitionRead, FileRole
from clarinet.models.patient import PatientInfo
from clarinet.models.record import RecordRead
from clarinet.models.record_type import RecordTypeRead
from clarinet.models.study import SeriesBase, StudyBase
from clarinet.services.slicer.context import build_slicer_context, build_slicer_context_async
from tests.utils.test_helpers import host_root

TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
STORAGE = host_root("/storage")


def _make_record_read(
    *,
    level: DicomQueryLevel = DicomQueryLevel.STUDY,
    file_registry: list[FileDefinitionRead] | None = None,
    slicer_script_args: dict[str, str] | None = None,
    slicer_result_validator_args: dict[str, str] | None = None,
    patient_id: str = "PAT001",
    patient_anon_id: str | None = "CLARINET_1",
    patient_anon_name: str | None = "ANON_NAME",
    study_uid: str | None = "1.2.3.4",
    study_anon_uid: str | None = "ANON_STUDY",
    series_uid: str | None = None,
    series_anon_uid: str | None = None,
    user_id: UUID | None = TEST_USER_ID,
) -> RecordRead:
    """Build a minimal RecordRead for testing."""
    patient = PatientInfo(
        id=patient_id,
        name="Test Patient",
        anon_name=patient_anon_name,
        auto_id=1 if patient_anon_id else None,
    )

    study = None
    if study_uid:
        study = StudyBase(
            study_uid=study_uid,
            patient_id=patient_id,
            anon_uid=study_anon_uid,
            date=date(2024, 1, 1),
        )

    series = None
    if series_uid:
        series = SeriesBase(
            series_uid=series_uid,
            study_uid=study_uid or "",
            series_number=1,
            anon_uid=series_anon_uid,
        )

    record_type = RecordTypeRead(
        name="test-type",
        description="Test",
        label="Test",
        level=level,
        file_registry=file_registry or [],
        slicer_script="test.py",
        slicer_script_args=slicer_script_args,
        slicer_result_validator_args=slicer_result_validator_args,
    )

    return RecordRead(
        id=1,
        patient_id=patient_id,
        patient=patient,
        study_uid=study_uid,
        study=study,
        series_uid=series_uid,
        series=series,
        record_type_name="test-type",
        record_type=record_type,
        status="pending",
        user_id=user_id,
        clarinet_storage_path=STORAGE,
    )


# ---------------------------------------------------------------------------
# Standard variables
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_pacs_settings_in_context(mock_settings):
    """PACS connection params from settings are injected into context."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None
    mock_settings.pacs_host = "pacs.local"
    mock_settings.pacs_port = 4242
    mock_settings.pacs_aet = "ORTHANC"
    mock_settings.dicom_retrieve_mode = "c-move"

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    ctx = build_slicer_context(record)

    assert ctx["pacs_host"] == "pacs.local"
    assert ctx["pacs_port"] == 4242
    assert ctx["pacs_aet"] == "ORTHANC"
    assert "dicom_aet" not in ctx
    assert ctx["dicom_retrieve_mode"] == "c-move"


@pytest.mark.parametrize(
    ("mode", "expected_mode"),
    [
        ("c-get", "c-get"),
        ("c-get-study", "c-get-study"),
        ("c-move", "c-move"),
        ("c-move-study", "c-move-study"),
    ],
)
def test_get_pacs_helper_retrieve_mode(mode, expected_mode):
    """_get_pacs_helper passes dicom_retrieve_mode to PacsHelper."""
    import clarinet.services.slicer.helper as helper_mod
    from clarinet.services.slicer.helper import PacsHelper, _get_pacs_helper

    injected = {
        "pacs_host": "pacs.local",
        "pacs_port": "4242",
        "pacs_aet": "ORTHANC",
        "dicom_retrieve_mode": mode,
    }

    slicer_stub = PacsHelper(
        host="ignored", port=0, called_aet="ignored", calling_aet="MY_SLICER", move_aet="MY_SLICER"
    )

    try:
        helper_mod.__dict__.update(injected)
        with patch.object(PacsHelper, "from_slicer", return_value=slicer_stub):
            pacs = _get_pacs_helper()
    finally:
        for key in injected:
            helper_mod.__dict__.pop(key, None)

    assert pacs.retrieve_mode == expected_mode
    assert pacs.host == "pacs.local"
    assert pacs.port == 4242
    assert pacs.calling_aet == "MY_SLICER"
    assert pacs.move_aet == "MY_SLICER"


def test_get_pacs_helper_defaults_to_cget():
    """_get_pacs_helper defaults to retrieve_mode='c-get' when dicom_retrieve_mode is absent."""
    import clarinet.services.slicer.helper as helper_mod
    from clarinet.services.slicer.helper import PacsHelper, _get_pacs_helper

    injected = {
        "pacs_host": "pacs.local",
        "pacs_port": "4242",
        "pacs_aet": "ORTHANC",
    }

    slicer_stub = PacsHelper(host="ignored", port=0, called_aet="ignored", calling_aet="SLICER")

    try:
        helper_mod.__dict__.update(injected)
        with patch.object(PacsHelper, "from_slicer", return_value=slicer_stub):
            pacs = _get_pacs_helper()
    finally:
        for key in injected:
            helper_mod.__dict__.pop(key, None)

    assert pacs.retrieve_mode == "c-get"


def test_pacs_helper_rejects_invalid_retrieve_mode():
    """PacsHelper raises ValueError for unsupported retrieve_mode."""
    from clarinet.services.slicer.helper import PacsHelper

    with pytest.raises(ValueError, match="Unsupported retrieve_mode"):
        PacsHelper(
            host="localhost",
            port=4242,
            called_aet="ORTHANC",
            calling_aet="SLICER",
            retrieve_mode="invalid-mode",
        )


@patch("clarinet.services.slicer.context.settings")
def test_standard_vars_study_level(mock_settings):
    """STUDY level → working_folder + study_uid present."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    ctx = build_slicer_context(record)

    assert ctx["working_folder"] == str(Path(f"{STORAGE}/CLARINET_1/ANON_STUDY"))
    assert ctx["study_uid"] == "ANON_STUDY"
    assert "series_uid" not in ctx


@patch("clarinet.services.slicer.context.settings")
def test_standard_vars_series_level(mock_settings):
    """SERIES level → working_folder + study_uid + series_uid present."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        study_uid="1.2.3.4",
        study_anon_uid="ANON_STUDY",
        series_uid="1.2.3.4.5",
        series_anon_uid="ANON_SERIES",
    )
    ctx = build_slicer_context(record)

    assert ctx["working_folder"] == str(Path(f"{STORAGE}/CLARINET_1/ANON_STUDY/ANON_SERIES"))
    assert ctx["study_uid"] == "ANON_STUDY"
    assert ctx["series_uid"] == "ANON_SERIES"


@patch("clarinet.services.slicer.context.settings")
def test_standard_vars_patient_level(mock_settings):
    """PATIENT level → working_folder only (no study_uid/series_uid)."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.PATIENT,
        study_uid=None,
        study_anon_uid=None,
    )
    ctx = build_slicer_context(record)

    assert ctx["working_folder"] == str(Path(f"{STORAGE}/CLARINET_1"))
    assert "study_uid" not in ctx
    assert "series_uid" not in ctx


@patch("clarinet.services.slicer.context.settings")
def test_study_level_falls_back_for_unanon_study(mock_settings):
    """Slicer is the UI layer — open in-flight records under the raw UID
    instead of refusing the request, so the inspector can review data that
    has not been anonymized yet.
    """
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY, study_anon_uid=None)
    ctx = build_slicer_context(record)

    assert ctx["study_uid"] == "1.2.3.4"


@patch("clarinet.services.slicer.context.settings")
def test_series_level_falls_back_for_unanon_series(mock_settings):
    """SERIES-level Slicer context falls back to the raw series UID too."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        study_uid="1.2.3.4",
        study_anon_uid="ANON_STUDY",
        series_uid="1.2.3.4.5",
        series_anon_uid=None,
    )
    ctx = build_slicer_context(record)

    assert ctx["series_uid"] == "1.2.3.4.5"


@patch("clarinet.services.slicer.context.settings")
def test_record_id_in_context(mock_settings):
    """record_id is always present in context regardless of DICOM level."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    ctx = build_slicer_context(record)

    assert ctx["record_id"] == 1


# ---------------------------------------------------------------------------
# File paths from file_registry
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_file_paths_from_registry(mock_settings):
    """FileDefinition names → resolved absolute paths in context."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    seg_fd = FileDefinitionRead(
        name="segmentation_single",
        pattern="segmentation_single_{user_id}.seg.nrrd",
        role=FileRole.OUTPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        file_registry=[seg_fd],
    )
    ctx = build_slicer_context(record)

    expected = str(
        Path(f"{STORAGE}/CLARINET_1/ANON_STUDY/segmentation_single_{TEST_USER_ID}.seg.nrrd")
    )
    assert ctx["segmentation_single"] == expected


@patch("clarinet.services.slicer.context.settings")
def test_collection_definition_does_not_break_the_context(mock_settings):
    """A record type declaring a collection must still open in Slicer.

    ``unresolved`` is not a degradation list -- a non-empty one raises
    ``ScriptArgumentError``, which surfaces as 422. So anything the registry
    loop cannot resolve fails the whole endpoint, and a collection has no
    single path to resolve by design. Collections are skipped from this
    single-path layer (their value was never meaningful: the pattern rendered
    with every placeholder blanked, e.g. "slice_.dcm") rather than being
    allowed to fail it.
    """
    singular_fd = FileDefinitionRead(
        name="segmentation_single",
        pattern="segmentation_single_{user_id}.seg.nrrd",
        role=FileRole.OUTPUT,
    )
    collection_fd = FileDefinitionRead(
        name="slices",
        pattern="slice_{n}.dcm",
        role=FileRole.INPUT,
        multiple=True,
    )
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        file_registry=[collection_fd, singular_fd],
    )

    ctx = build_slicer_context(record)

    assert "slices" not in ctx  # no single path exists for a collection
    assert ctx["segmentation_single"].endswith(f"segmentation_single_{TEST_USER_ID}.seg.nrrd")


@patch("clarinet.services.slicer.context.settings")
def test_vanishing_collection_pattern_does_not_break_the_context(mock_settings):
    """The shape that caused the original 500, via the same skip.

    ``{study_uid}/x.dcm`` is legal for a collection (collections are exempt
    from the config-load render rules), but on a patient-level record it
    renders to "/x.dcm", which join_within refuses with UnsafePathError --
    which this loop's ``except (KeyError, ValueError)`` cannot catch.
    """
    collection_fd = FileDefinitionRead(
        name="frames",
        pattern="{study_uid}/x.dcm",
        role=FileRole.INPUT,
        multiple=True,
    )
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.PATIENT,
        file_registry=[collection_fd],
    )

    ctx = build_slicer_context(record)

    assert "frames" not in ctx


@patch("clarinet.services.slicer.context.settings")
def test_output_file_alias(mock_settings):
    """First OUTPUT file → output_file convenience alias."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    input_fd = FileDefinitionRead(
        name="master_model",
        pattern="master_model.seg.nii",
        role=FileRole.INPUT,
        level=DicomQueryLevel.PATIENT,
    )
    output_fd = FileDefinitionRead(
        name="master_projection",
        pattern="master_projection.seg.nrrd",
        role=FileRole.OUTPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        file_registry=[input_fd, output_fd],
        series_uid="1.2.3.4.5",
        series_anon_uid="ANON_SERIES",
    )
    ctx = build_slicer_context(record)

    expected_output = str(
        Path(f"{STORAGE}/CLARINET_1/ANON_STUDY/ANON_SERIES/master_projection.seg.nrrd")
    )
    assert ctx["output_file"] == expected_output
    assert ctx["master_projection"] == expected_output


@patch("clarinet.services.slicer.context.settings")
def test_cross_level_file_resolution(mock_settings):
    """master_model (PATIENT level) resolved from SERIES-level record."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    master_fd = FileDefinitionRead(
        name="master_model",
        pattern="master_model.seg.nii",
        role=FileRole.INPUT,
        level=DicomQueryLevel.PATIENT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        file_registry=[master_fd],
        series_uid="1.2.3.4.5",
        series_anon_uid="ANON_SERIES",
    )
    ctx = build_slicer_context(record)

    # master_model is PATIENT level, so resolved at patient dir
    expected = str(Path(f"{STORAGE}/CLARINET_1/master_model.seg.nii"))
    assert ctx["master_model"] == expected


# ---------------------------------------------------------------------------
# Custom args override
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_custom_args_override(mock_settings):
    """Custom slicer_script_args override auto-injected values."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        slicer_script_args={
            "target_study_uid": "{study_anon_uid}",
            "custom_var": "static_value",
        },
        series_uid="1.2.3.4.5",
        series_anon_uid="ANON_SERIES",
    )
    ctx = build_slicer_context(record)

    assert ctx["target_study_uid"] == "ANON_STUDY"
    assert ctx["custom_var"] == "static_value"


# ---------------------------------------------------------------------------
# Unresolved template warning
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_unresolved_template_skipped(mock_settings):
    """Unknown placeholder in custom args → key skipped (warning logged via loguru)."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        slicer_script_args={
            "bad_var": "{nonexistent_placeholder}",
            "good_var": "static_value",
        },
    )
    ctx = build_slicer_context(record)

    # Unresolvable key should not be in context
    assert "bad_var" not in ctx
    # Resolvable key should still be present
    assert ctx["good_var"] == "static_value"


# ---------------------------------------------------------------------------
# No output files → no output_file key
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_no_output_file_when_no_outputs(mock_settings):
    """No OUTPUT files in registry → output_file key absent."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    input_fd = FileDefinitionRead(
        name="some_input",
        pattern="input.nrrd",
        role=FileRole.INPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        file_registry=[input_fd],
    )
    ctx = build_slicer_context(record)

    assert "output_file" not in ctx
    assert "some_input" in ctx


# ---------------------------------------------------------------------------
# Async context builder (no hydrators)
# ---------------------------------------------------------------------------


@patch("clarinet.services.slicer.context.settings")
def test_origin_type_from_parent(mock_settings):
    """origin_type in file patterns resolved from parent when provided."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None
    mock_settings.pacs_host = "localhost"
    mock_settings.pacs_port = 4242
    mock_settings.pacs_aet = "ORTHANC"
    mock_settings.dicom_retrieve_mode = "c-get"

    seg_fd = FileDefinitionRead(
        name="segmentation",
        pattern="segmentation_{origin_type}_{user_id}.seg.nrrd",
        role=FileRole.OUTPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        file_registry=[seg_fd],
    )

    parent = _make_record_read(level=DicomQueryLevel.STUDY)
    parent_rt = RecordTypeRead(
        name="parent-seg",
        level=DicomQueryLevel.STUDY,
        file_registry=[],
    )
    parent = parent.model_copy(update={"record_type": parent_rt, "record_type_name": "parent-seg"})

    ctx = build_slicer_context(record, parent=parent)

    expected = str(
        Path(f"{STORAGE}/CLARINET_1/ANON_STUDY/segmentation_parent-seg_{TEST_USER_ID}.seg.nrrd")
    )
    assert ctx["segmentation"] == expected


@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_build_slicer_context_async_no_hydrators(mock_settings):
    """build_slicer_context_async without hydrators returns same as sync."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    mock_session = AsyncMock()

    ctx = await build_slicer_context_async(record, mock_session)

    assert ctx["working_folder"] == str(Path(f"{STORAGE}/CLARINET_1/ANON_STUDY"))
    assert ctx["study_uid"] == "ANON_STUDY"
    assert "series_uid" not in ctx


# ---------------------------------------------------------------------------
# Client path translation (storage_path_client)
# ---------------------------------------------------------------------------


_skip_windows = pytest.mark.skipif(sys.platform == "win32", reason="server-only path translation")


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_unc(mock_settings):
    """storage_path_client replaces server paths with UNC paths."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "//server/vol_storage"

    seg_fd = FileDefinitionRead(
        name="volume_nifti",
        pattern="volume.nii.gz",
        role=FileRole.INPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.SERIES,
        file_registry=[seg_fd],
        series_uid="1.2.3.4.5",
        series_anon_uid="ANON_SERIES",
    )
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["working_folder"] == "//server/vol_storage/CLARINET_1/ANON_STUDY/ANON_SERIES"
    assert ctx["volume_nifti"] == (
        "//server/vol_storage/CLARINET_1/ANON_STUDY/ANON_SERIES/volume.nii.gz"
    )


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_drive_letter(mock_settings):
    """storage_path_client with Windows drive letter."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "Z:"

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["working_folder"] == "Z:/CLARINET_1/ANON_STUDY"


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_disabled(mock_settings):
    """No translation when storage_path_client is None."""
    mock_settings.storage_path = "/storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["working_folder"] == str(Path(f"{STORAGE}/CLARINET_1/ANON_STUDY"))


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_non_path_values_unchanged(mock_settings):
    """Non-path context values (study_uid, pacs_host) are not affected."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "//server/vol_storage"
    mock_settings.pacs_host = "pacs.local"
    mock_settings.pacs_port = 4242
    mock_settings.pacs_aet = "ORTHANC"
    mock_settings.dicom_retrieve_mode = "c-get"

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["study_uid"] == "ANON_STUDY"
    assert ctx["pacs_host"] == "pacs.local"
    assert ctx["pacs_port"] == 4242


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_output_file(mock_settings):
    """output_file alias is also translated."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "//server/vol_storage"

    seg_fd = FileDefinitionRead(
        name="segmentation",
        pattern="seg.nrrd",
        role=FileRole.OUTPUT,
    )
    record = _make_record_read(
        level=DicomQueryLevel.STUDY,
        file_registry=[seg_fd],
    )
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["output_file"].startswith("//server/vol_storage/")
    assert ctx["segmentation"] == ctx["output_file"]


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_per_request_override(mock_settings):
    """Per-request client_storage_path overrides settings.storage_path_client."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "//server/vol_storage"

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(
        record, AsyncMock(), client_storage_path="/mnt/local_smb_mount"
    )

    assert ctx["working_folder"] == "/mnt/local_smb_mount/CLARINET_1/ANON_STUDY"


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_per_request_with_no_global(mock_settings):
    """Per-request client_storage_path works even when settings has none."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = None

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(
        record, AsyncMock(), client_storage_path="smb://host/share"
    )

    assert ctx["working_folder"] == "smb://host/share/CLARINET_1/ANON_STUDY"


@_skip_windows
@pytest.mark.asyncio
@patch("clarinet.services.slicer.context.settings")
async def test_client_path_translation_falls_back_to_settings(mock_settings):
    """No client_storage_path argument → fall back to settings (legacy behavior)."""
    mock_settings.storage_path = "/mnt/vol_storage"
    mock_settings.storage_path_client = "//server/vol_storage"

    record = _make_record_read(level=DicomQueryLevel.STUDY)
    record = record.model_copy(update={"clarinet_storage_path": "/mnt/vol_storage"})

    ctx = await build_slicer_context_async(record, AsyncMock())

    assert ctx["working_folder"] == "//server/vol_storage/CLARINET_1/ANON_STUDY"


@_skip_windows
def test_translate_paths_for_client_pure_function():
    """_translate_paths_for_client is pure: client_base=None returns unchanged context."""
    from clarinet.services.slicer.context import _translate_paths_for_client

    context = {
        "working_folder": "/mnt/vol_storage/CLARINET_1/ANON_STUDY",
        "study_uid": "ANON_STUDY",
        "pacs_port": 4242,
    }
    out = _translate_paths_for_client(context, "/mnt/vol_storage", None)
    assert out == context


@_skip_windows
def test_translate_paths_for_client_explicit_base():
    """_translate_paths_for_client with explicit client_base does the substitution."""
    from clarinet.services.slicer.context import _translate_paths_for_client

    context = {
        "working_folder": "/mnt/vol_storage/CLARINET_1/ANON_STUDY",
        "study_uid": "ANON_STUDY",
        "pacs_port": 4242,
    }
    out = _translate_paths_for_client(context, "/mnt/vol_storage", "//host/share")

    assert out["working_folder"] == "//host/share/CLARINET_1/ANON_STUDY"
    # Non-path strings without server prefix → pass through unchanged.
    assert out["study_uid"] == "ANON_STUDY"
    # Non-string values → pass through unchanged.
    assert out["pacs_port"] == 4242


@_skip_windows
def test_translate_paths_for_client_empty_base_treated_as_disabled():
    """Empty client_base string is treated like None (no translation)."""
    from clarinet.services.slicer.context import _translate_paths_for_client

    context = {"working_folder": "/mnt/vol_storage/CLARINET_1"}
    out = _translate_paths_for_client(context, "/mnt/vol_storage", "")
    assert out == context


@_skip_windows
def test_translate_paths_for_client_partial_prefix_not_matched():
    """Partial-prefix match (/mnt/vol vs /mnt/vol2) must NOT trigger
    substitution — `PurePosixPath.relative_to()` enforces segment-boundary
    matching. Regression guard for the invariant called out in
    `_translate_paths_for_client`'s docstring.
    """
    from clarinet.services.slicer.context import _translate_paths_for_client

    context = {
        "working_folder": "/mnt/vol2/data",
        "other_path": "/mnt/vol_other/data",
    }
    out = _translate_paths_for_client(context, "/mnt/vol", "//host/share")
    # Neither value should be touched — both fail relative_to("/mnt/vol")
    # at segment boundaries.
    assert out == context


# ---------------------------------------------------------------------------
# store_record_id / validate_record_id
# ---------------------------------------------------------------------------


def test_store_and_validate_record_id():
    """store_record_id + validate_record_id round-trip succeeds for same ID."""
    from clarinet.services.slicer.helper import store_record_id, validate_record_id

    store_record_id(42)
    validate_record_id(42)  # should not raise


def test_validate_record_id_mismatch():
    """validate_record_id raises on ID mismatch."""
    from clarinet.services.slicer.helper import (
        SlicerHelperError,
        store_record_id,
        validate_record_id,
    )

    store_record_id(42)
    with pytest.raises(SlicerHelperError, match=r"record_id=42.*record_id=99"):
        validate_record_id(99)


def test_reset_scene_script_drops_stored_record_id(monkeypatch):
    """The pre-open scene reset forgets the stored record id (#608).

    Otherwise an open that fails after the reset leaves the previous record's
    id guarding a cleared scene, and ``/validate`` on that record passes. The
    drop must come before anything that can raise: here ``layoutManager()``
    fails, as on a fresh Slicer, and the id is still gone.
    """
    import clarinet.services.slicer.helper as helper_mod
    from clarinet.services.slicer.helper import (
        SlicerHelperError,
        store_record_id,
        validate_record_id,
    )
    from clarinet.services.slicer.service import _RESET_SCENE_SCRIPT

    fake_slicer = MagicMock()
    fake_slicer.app.layoutManager.side_effect = RuntimeError("layout not ready")
    fake_slicer.modules = SimpleNamespace()
    monkeypatch.setattr(helper_mod, "slicer", fake_slicer)
    monkeypatch.setitem(sys.modules, "slicer", fake_slicer)

    store_record_id(42)
    with pytest.raises(RuntimeError, match="layout not ready"):
        exec(_RESET_SCENE_SCRIPT, {})

    with pytest.raises(SlicerHelperError, match="No record was opened"):
        validate_record_id(42)


# ---------------------------------------------------------------------------
# get_client_storage_path dependency (X-Clarinet-Storage-Path-Client)
# ---------------------------------------------------------------------------


def _make_request_with_header(
    header_value: str | None,
    *,
    cookie_value: str | None = None,
    cookie_name: str = "clarinet_storage_path_client",
    cookie_header: str | None = None,
    extra_cookie_lines: list[str] | None = None,
    root_path: str | None = None,
    app_root_path: str | None = None,
):
    """Build a minimal Starlette Request carrying the header and/or cookie(s).

    We bypass FastAPI's full request pipeline and construct an ASGI scope by
    hand — `get_client_storage_path` only reads `request.headers.get(...)` and
    `request.cookies.get(...)`, so the scope just needs a headers list (each
    `Cookie` header line is parsed into `request.cookies` by Starlette).
    `cookie_value` is the raw stored form under `cookie_name`, i.e. already
    `encodeURIComponent`-escaped as the frontend writes it. `cookie_header`
    replaces it with a complete raw `Cookie` header line (several `name=value`
    pairs allowed) and `extra_cookie_lines` appends further separate `Cookie`
    header lines. `root_path`/`app_root_path` populate the ASGI scope the way
    a sub-path deployment's does (`scope["root_path"]` / `scope["app"].root_path`).
    """
    from starlette.requests import Request

    headers: list[tuple[bytes, bytes]] = []
    if header_value is not None:
        headers.append((b"x-clarinet-storage-path-client", header_value.encode("latin-1")))
    if cookie_header is not None:
        headers.append((b"cookie", cookie_header.encode("latin-1")))
    elif cookie_value is not None:
        headers.append((b"cookie", f"{cookie_name}={cookie_value}".encode("latin-1")))
    for line in extra_cookie_lines or []:
        headers.append((b"cookie", line.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": headers,
    }
    if root_path is not None:
        scope["root_path"] = root_path
    if app_root_path is not None:
        scope["app"] = SimpleNamespace(root_path=app_root_path)
    return Request(scope)


@pytest.mark.asyncio
async def test_get_client_storage_path_header_absent():
    """Missing header → None (fallback to settings.storage_path_client)."""
    from clarinet.api.dependencies import get_client_storage_path

    assert await get_client_storage_path(_make_request_with_header(None)) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_header_blank_and_whitespace():
    """Blank or whitespace-only header → None."""
    from clarinet.api.dependencies import get_client_storage_path

    assert await get_client_storage_path(_make_request_with_header("")) is None
    assert await get_client_storage_path(_make_request_with_header("   ")) is None
    assert await get_client_storage_path(_make_request_with_header("\t \t")) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_valid_ascii_stripped():
    """Valid ASCII value is returned trimmed."""
    from clarinet.api.dependencies import get_client_storage_path

    assert (
        await get_client_storage_path(_make_request_with_header("  //host/share  "))
        == "//host/share"
    )


@pytest.mark.asyncio
async def test_get_client_storage_path_oversize_rejected():
    """Header >512 bytes is silently dropped (logged)."""
    from clarinet.api.dependencies import get_client_storage_path

    too_long = "/" + "a" * 600
    assert await get_client_storage_path(_make_request_with_header(too_long)) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_non_ascii_rejected():
    """Non-printable-ASCII (Unicode, control chars) silently dropped."""
    from clarinet.api.dependencies import get_client_storage_path

    # Latin-1 decodes the byte but the result contains chars > 0x7E.
    # The byte 0xE9 is "é" in latin-1, well outside printable ASCII.
    assert await get_client_storage_path(_make_request_with_header("\xe9-share")) is None
    # Control character (BEL).
    assert await get_client_storage_path(_make_request_with_header("\x07evil")) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_max_length_boundary():
    """Exactly 512 chars passes; 513 fails."""
    from clarinet.api.dependencies import get_client_storage_path

    at_limit = "a" * 512
    over_limit = "a" * 513
    assert await get_client_storage_path(_make_request_with_header(at_limit)) == at_limit
    assert await get_client_storage_path(_make_request_with_header(over_limit)) is None


# ---------------------------------------------------------------------------
# get_client_storage_path — cookie fallback (clarinet_storage_path_client)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_client_storage_path_cookie_only_url_decoded():
    """No header, cookie present → URL-decoded cookie value is returned.

    The frontend stores the cookie `encodeURIComponent`-escaped, so a POSIX
    mount like `/mnt/larisa_storage/nir_liver` arrives percent-encoded.
    """
    from clarinet.api.dependencies import get_client_storage_path

    encoded = "%2Fmnt%2Flarisa_storage%2Fnir_liver"
    request = _make_request_with_header(None, cookie_value=encoded)
    assert await get_client_storage_path(request) == "/mnt/larisa_storage/nir_liver"


@pytest.mark.asyncio
async def test_get_client_storage_path_cookie_unc_url_decoded():
    """Windows UNC cookie value decodes back to `//host/share`."""
    from clarinet.api.dependencies import get_client_storage_path

    encoded = "%2F%2Fhost%2Fshare"
    request = _make_request_with_header(None, cookie_value=encoded)
    assert await get_client_storage_path(request) == "//host/share"


@pytest.mark.asyncio
async def test_get_client_storage_path_header_wins_over_cookie():
    """Header is read first — a present header shadows the cookie entirely."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header("/from/header", cookie_value="%2Ffrom%2Fcookie")
    assert await get_client_storage_path(request) == "/from/header"


@pytest.mark.asyncio
async def test_get_client_storage_path_cookie_blank():
    """Empty cookie value → falls through to None (global fallback)."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(None, cookie_value="")
    assert await get_client_storage_path(request) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_cookie_non_ascii_after_decode_rejected():
    """Cookie that URL-decodes to non-printable-ASCII is silently dropped.

    `%C3%A9` is UTF-8 for "é"; after decode it lands outside 0x20-0x7E and the
    shared printable-ASCII guard rejects it (HTTP/header parity).
    """
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(None, cookie_value="%C3%A9-share")
    assert await get_client_storage_path(request) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_cookie_oversize_rejected():
    """Cookie decoding to >512 chars is silently dropped, same as the header."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(None, cookie_value="a" * 600)
    assert await get_client_storage_path(request) is None


# ---------------------------------------------------------------------------
# get_client_storage_path — per-deployment scoped cookie name (sub-path)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_client_storage_path_subpath_reads_scoped_cookie():
    """A /sub deployment reads its scoped cookie; an empty header falls to it."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fmnt%2Fsub",
        root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/mnt/sub"

    empty_header = _make_request_with_header(
        "",
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fmnt%2Fsub",
        root_path="/sub",
    )
    assert await get_client_storage_path(empty_header) == "/mnt/sub"


@pytest.mark.asyncio
async def test_get_client_storage_path_subpath_beats_legacy_cookie_first_on_wire():
    """Legacy root cookie before the scoped one on one line is ignored."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_header=(
            "clarinet_storage_path_client_2f737562=%2Fsub%2Fpath;"
            " clarinet_storage_path_client=%2Froot%2Fpath"
        ),
        root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_subpath_beats_legacy_cookie_last_on_wire():
    """Legacy root cookie after the scoped one cannot win (no last-wins)."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_header=(
            "clarinet_storage_path_client=%2Froot%2Fpath;"
            " clarinet_storage_path_client_2f737562=%2Fsub%2Fpath"
        ),
        root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_subpath_ignores_root_only_legacy_cookie():
    """Only the root legacy cookie present → None on a /sub deployment."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_header="clarinet_storage_path_client=%2Froot%2Fpath",
        root_path="/sub",
    )
    assert await get_client_storage_path(request) is None


@pytest.mark.asyncio
async def test_get_client_storage_path_subpath_scans_all_cookie_header_lines():
    """The scoped cookie is found even on a separate Cookie header line."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_header="clarinet_storage_path_client=%2Froot%2Fpath",
        extra_cookie_lines=["clarinet_storage_path_client_2f737562=%2Fsub%2Fpath"],
        root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_app_root_path_wins_over_scope_and_settings(monkeypatch):
    """scope["app"].root_path names the cookie, beating scope["root_path"]."""
    from clarinet.api.dependencies import get_client_storage_path
    from clarinet.settings import settings

    monkeypatch.setattr(settings, "root_url", "/third")
    request = _make_request_with_header(
        None,
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fsub%2Fpath",
        root_path="/other",
        app_root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_scope_root_path_used_without_app():
    """Without scope["app"], a trailing-slash scope root_path is normalized."""
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        None,
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fsub%2Fpath",
        root_path="/sub/",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_settings_root_url_used_when_scope_has_no_root_path(
    monkeypatch,
):
    """No app and no scope root_path: settings.root_url names the cookie."""
    from clarinet.api.dependencies import get_client_storage_path
    from clarinet.settings import settings

    monkeypatch.setattr(settings, "root_url", "/sub")
    request = _make_request_with_header(
        None,
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fsub%2Fpath",
    )
    assert await get_client_storage_path(request) == "/sub/path"


@pytest.mark.asyncio
async def test_get_client_storage_path_invalid_scoped_cookie_never_falls_back_to_root():
    """Invalid scoped cookie → None even with a valid legacy root cookie present."""
    from clarinet.api.dependencies import get_client_storage_path

    for bad_value in ["%C3%A9-share", "", "a" * 600]:
        request = _make_request_with_header(
            None,
            cookie_header=(
                "clarinet_storage_path_client=%2Froot%2Fok;"
                f" clarinet_storage_path_client_2f737562={bad_value}"
            ),
            root_path="/sub",
        )
        assert await get_client_storage_path(request) is None, bad_value


@pytest.mark.asyncio
async def test_get_client_storage_path_header_wins_over_scoped_cookie():
    """Regression control: header-first already holds; root ignores scoped cookies.

    Passes on the unmodified code too — a non-empty header shadows any cookie,
    and a root request (empty settings.root_url) never reads the hex-suffixed
    cookie name.
    """
    from clarinet.api.dependencies import get_client_storage_path

    request = _make_request_with_header(
        "/from/header",
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fsub%2Fpath",
        root_path="/sub",
    )
    assert await get_client_storage_path(request) == "/from/header"

    root_request = _make_request_with_header(
        None,
        cookie_name="clarinet_storage_path_client_2f737562",
        cookie_value="%2Fsub%2Fpath",
    )
    assert await get_client_storage_path(root_request) is None


# ---------------------------------------------------------------------------
# get_client_storage_path — ASGI cookie transport (real FastAPI at /sub)
# ---------------------------------------------------------------------------


def _make_subpath_asgi_app():
    """Build a real mini FastAPI app at root_path="/sub" (no DB, no lifespan).

    The seed routes set the cookies the way the frontend would — the legacy
    root cookie at ``Path=/`` and the scoped cookie at ``Path=/sub/`` — and
    the probe route runs `get_client_storage_path` on the incoming request,
    echoing the raw ``Cookie`` header back for assertions.
    """
    from urllib.parse import quote

    from fastapi import FastAPI, Request, Response

    from clarinet.api.dependencies import get_client_storage_path

    app = FastAPI(root_path="/sub")

    @app.get("/seed-both")
    async def seed_both():
        response = Response()
        response.set_cookie(
            "clarinet_storage_path_client",
            quote("//root-client/share", safe=""),
            path="/",
            samesite="lax",
        )
        response.set_cookie(
            "clarinet_storage_path_client_2f737562",
            quote("//sub-client/share", safe=""),
            path="/sub/",
            samesite="lax",
        )
        return response

    @app.get("/seed-root-only")
    async def seed_root_only():
        response = Response()
        response.set_cookie(
            "clarinet_storage_path_client",
            quote("//root-client/share", safe=""),
            path="/",
            samesite="lax",
        )
        return response

    @app.get("/api/probe")
    async def probe(request: Request):
        val = await get_client_storage_path(request)
        return {"val": val, "cookie_header": request.headers.get("cookie")}

    return app


@pytest.mark.asyncio
@pytest.mark.filterwarnings("ignore:The `root_path` parameter is deprecated")
async def test_storage_cookie_asgi_subpath_scoped_cookie_wins_over_root_jar_cookie():
    """Both cookies travel in one jar; the scoped one wins on the /sub probe."""
    import httpx

    app = _make_subpath_asgi_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://testserver"
    ) as client:
        await client.get("/sub/seed-both")
        response = await client.get("/sub/api/probe")

    data = response.json()
    assert "%2F%2Froot-client%2Fshare" in data["cookie_header"]
    assert "clarinet_storage_path_client_2f737562" in data["cookie_header"]
    assert data["val"] == "//sub-client/share"


@pytest.mark.asyncio
@pytest.mark.filterwarnings("ignore:The `root_path` parameter is deprecated")
async def test_storage_cookie_asgi_root_only_cookie_yields_none_on_subpath():
    """Only the root Path=/ cookie arrived → the /sub probe yields None."""
    import httpx

    app = _make_subpath_asgi_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://testserver"
    ) as client:
        await client.get("/sub/seed-root-only")
        response = await client.get("/sub/api/probe")

    data = response.json()
    assert "clarinet_storage_path_client=" in data["cookie_header"]
    assert data["val"] is None


# ---------------------------------------------------------------------------
# storage_cookie_name_for_base_path — pure helper contract (pinned vectors)
# ---------------------------------------------------------------------------


def test_storage_cookie_name_for_base_path_root_keeps_legacy():
    """Root deployment keeps the legacy cookie name."""
    from clarinet.api.dependencies import storage_cookie_name_for_base_path

    assert storage_cookie_name_for_base_path("") == "clarinet_storage_path_client"


def test_storage_cookie_name_for_base_path_matches_pinned_hex_vectors():
    """Pinned cross-language vectors (Gleam mirror must produce the same bytes)."""
    from clarinet.api.dependencies import storage_cookie_name_for_base_path

    expected = {
        "/sub": "clarinet_storage_path_client_2f737562",
        "/liver": "clarinet_storage_path_client_2f6c69766572",
        "/nir/lung-ct.v2": "clarinet_storage_path_client_2f6e69722f6c756e672d63742e7632",
        "/a-b": "clarinet_storage_path_client_2f612d62",
        "/a_b": "clarinet_storage_path_client_2f615f62",
    }
    for base_path, name in expected.items():
        assert storage_cookie_name_for_base_path(base_path) == name, base_path


def test_storage_cookie_name_for_base_path_normalizes_trailing_slash():
    """A trailing slash must not change the cookie name; "/" normalizes to root."""
    from clarinet.api.dependencies import storage_cookie_name_for_base_path

    assert (
        storage_cookie_name_for_base_path("/sub/")
        == storage_cookie_name_for_base_path("/sub")
        == "clarinet_storage_path_client_2f737562"
    )
    assert storage_cookie_name_for_base_path("/") == "clarinet_storage_path_client"


def test_storage_cookie_name_for_base_path_is_injective_and_token_safe():
    """Distinct base paths never collide; every name is a valid cookie token."""
    import re

    from clarinet.api.dependencies import storage_cookie_name_for_base_path

    inputs = ["", "/a", "/a_b", "/a-b", "/a/b", "/sub", "/nir/lung-ct.v2"]
    names = [storage_cookie_name_for_base_path(base_path) for base_path in inputs]
    assert len(set(names)) == len(inputs)
    for name in names:
        assert re.fullmatch(r"[A-Za-z0-9!#$%&'*+\-.^_`|~]+", name), name
    assert storage_cookie_name_for_base_path("/a-b") != storage_cookie_name_for_base_path("/a_b")


def test_validate_record_id_no_open():
    """validate_record_id raises when no record was opened."""
    # Clear any stored value from previous tests
    import clarinet.services.slicer.helper as helper_mod
    from clarinet.services.slicer.helper import SlicerHelperError, validate_record_id

    slicer_mod = helper_mod.slicer
    with contextlib.suppress(AttributeError):
        delattr(slicer_mod.modules, "_clarinet_record_id")

    with pytest.raises(SlicerHelperError, match="No record was opened"):
        validate_record_id(1)


def test_matrices_match_grid_guard():
    """_matrices_match: same grid (within float tol) vs Z-flip (the prod bug)."""
    from clarinet.services.slicer.helper import _matrices_match

    class _Mat:
        def __init__(self, rows):
            self._rows = rows

        def GetElement(self, r, c):
            return self._rows[r][c]

    base = _Mat(
        [[1.1875, 0, 0, -184.0], [0, 1.1875, 0, -116.0], [0, 0, 3.0, -40.27], [0, 0, 0, 1.0]]
    )
    # identical up to a sub-tol float round-trip → same grid
    roundtrip = _Mat(
        [[1.1875, 0, 0, -184.0], [0, 1.1875, 0, -116.0], [0, 0, 3.0, -40.2701], [0, 0, 0, 1.0]]
    )
    # Z direction +3 → -3, origin -40.27 → +172.73 (slice order reversed) → foreign grid
    z_flipped = _Mat(
        [[1.1875, 0, 0, -184.0], [0, 1.1875, 0, -116.0], [0, 0, -3.0, 172.73], [0, 0, 0, 1.0]]
    )

    assert _matrices_match(base, roundtrip)
    assert not _matrices_match(base, z_flipped)
