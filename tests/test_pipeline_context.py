"""Unit tests for Pipeline TaskContext system.

Tests Files, RecordQuery, TaskContext, build_task_context, pipeline_task
decorator, sync wrappers, and auto_submit — no RabbitMQ, no DB.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from clarinet.exceptions.domain import AnonPathError, PipelineStepError, UnsafePathError
from clarinet.files import Files, _patterns, _resolver
from clarinet.models.base import DicomQueryLevel
from clarinet.models.file_schema import FileDefinitionRead, FileRole, RecordFileLinkRead
from clarinet.models.record import RecordRead
from clarinet.models.study import SeriesRead, StudyRead
from clarinet.services.pipeline.context import (
    RecordQuery,
    TaskContext,
    _resolve_pattern_from_dict,
    build_task_context,
)
from clarinet.services.pipeline.message import PipelineMessage
from clarinet.services.pipeline.sync_wrappers import (
    SyncPipelineClient,
    SyncRecordQuery,
    _call_async,
)
from tests.utils.test_helpers import host_root

# ── Helpers ────────────────────────────────────────────────────────────────


def _make_file_def(
    name: str = "segmentation",
    pattern: str = "seg.nrrd",
    *,
    role: FileRole = FileRole.OUTPUT,
    required: bool = True,
    multiple: bool = False,
    level: DicomQueryLevel | None = None,
) -> FileDefinitionRead:
    return FileDefinitionRead(
        name=name,
        pattern=pattern,
        role=role,
        required=required,
        multiple=multiple,
        level=level,
    )


def _make_record_type_read(
    name: str = "ct-segmentation",
    level: DicomQueryLevel = DicomQueryLevel.SERIES,
    file_registry: list[FileDefinitionRead] | None = None,
) -> MagicMock:
    rt = MagicMock()
    rt.name = name
    rt.level = level
    rt.file_registry = file_registry or []
    return rt


def _make_patient(
    patient_id: str = "PAT001",
    anon_id: str | None = "CLARINET_1",
    anon_name: str | None = "Anon Patient",
    auto_id: int | None = 1,
) -> MagicMock:
    p = MagicMock()
    p.id = patient_id
    p.anon_id = anon_id
    p.anon_name = anon_name
    p.auto_id = auto_id
    return p


def _make_study(
    study_uid: str = "1.2.3.4.5",
    anon_uid: str | None = "9.8.7.6.5",
    patient_id: str = "PAT001",
    date: Any = None,
    modalities_in_study: str | None = None,
) -> MagicMock:
    s = MagicMock()
    s.study_uid = study_uid
    s.anon_uid = anon_uid
    s.patient_id = patient_id
    s.date = date
    s.modalities_in_study = modalities_in_study
    return s


def _make_series(
    series_uid: str = "1.2.3.4.5.6",
    anon_uid: str | None = "9.8.7.6.5.4",
    study_uid: str = "1.2.3.4.5",
    modality: str | None = None,
    series_number: int | None = None,
) -> MagicMock:
    s = MagicMock()
    s.series_uid = series_uid
    s.anon_uid = anon_uid
    s.study_uid = study_uid
    s.modality = modality
    s.series_number = series_number
    return s


def _make_record_read(
    record_id: int = 42,
    patient_id: str = "PAT001",
    study_uid: str = "1.2.3.4.5",
    series_uid: str = "1.2.3.4.5.6",
    level: DicomQueryLevel = DicomQueryLevel.SERIES,
    file_registry: list[FileDefinitionRead] | None = None,
    file_links: list[RecordFileLinkRead] | None = None,
    data: dict | None = None,
) -> MagicMock:
    record = MagicMock(spec=RecordRead)
    record.id = record_id
    record.patient_id = patient_id
    record.study_uid = study_uid
    record.series_uid = series_uid
    record.user_id = None
    record.data = data or {}
    record.clarinet_storage_path = None
    record.file_links = file_links
    record.parent_record_id = None

    record.patient = _make_patient(patient_id)
    record.study = _make_study(study_uid)
    record.series = _make_series(series_uid)
    record.record_type = _make_record_type_read(level=level, file_registry=file_registry or [])
    return record


# ── _resolve_pattern_from_dict ─────────────────────────────────────────────


class TestResolvePatternFromDict:
    """Tests for _resolve_pattern_from_dict."""

    def test_simple_replacement(self):
        result = _resolve_pattern_from_dict("result_{id}.json", {"id": 42})
        assert result == "result_42.json"

    def test_dotted_path(self):
        result = _resolve_pattern_from_dict(
            "birads_{data.BIRADS_R}.txt",
            {"data": {"BIRADS_R": 4}},
        )
        assert result == "birads_4.txt"

    def test_missing_key_returns_empty(self):
        result = _resolve_pattern_from_dict("file_{missing}.txt", {"id": 1})
        assert result == "file_.txt"

    def test_no_placeholders(self):
        result = _resolve_pattern_from_dict("static_name.nrrd", {"id": 1})
        assert result == "static_name.nrrd"


# ── build_working_dirs (Files(record)._dirs) ─────────────────────────────────


class TestBuildWorkingDirs:
    """Tests for working-dir computation via Files(record)."""

    @patch("clarinet.files._resolver.settings")
    def test_series_level_record(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read(level=DicomQueryLevel.SERIES)

        dirs = Files(record)._dirs

        assert DicomQueryLevel.PATIENT in dirs
        assert DicomQueryLevel.STUDY in dirs
        assert DicomQueryLevel.SERIES in dirs
        assert dirs[DicomQueryLevel.PATIENT] == Path("/data/CLARINET_1")
        assert dirs[DicomQueryLevel.STUDY] == Path("/data/CLARINET_1/9.8.7.6.5")
        assert dirs[DicomQueryLevel.SERIES] == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4")

    @patch("clarinet.files._resolver.settings")
    def test_study_level_record(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read(level=DicomQueryLevel.STUDY)
        record.series = None
        record.series_uid = None

        dirs = Files(record)._dirs

        assert DicomQueryLevel.PATIENT in dirs
        assert DicomQueryLevel.STUDY in dirs
        assert DicomQueryLevel.SERIES not in dirs

    @patch("clarinet.files._resolver.settings")
    def test_patient_level_record(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read(level=DicomQueryLevel.PATIENT)
        record.series = None
        record.study = None
        record.study_uid = None
        record.series_uid = None

        dirs = Files(record)._dirs

        assert DicomQueryLevel.PATIENT in dirs
        assert DicomQueryLevel.STUDY not in dirs
        assert DicomQueryLevel.SERIES not in dirs
        assert dirs[DicomQueryLevel.PATIENT] == Path("/data/CLARINET_1")

    @patch("clarinet.files._resolver.settings")
    def test_missing_patient_anon_raises_in_safe_mode(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read()
        record.patient.anon_id = None

        with pytest.raises(AnonPathError, match="Patient has no anon_id"):
            Files(record)

    @patch("clarinet.files._resolver.settings")
    def test_missing_patient_anon_with_fallback_uses_raw(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read()
        record.patient.anon_id = None

        dirs = Files(record, fallback=True)._dirs

        assert dirs[DicomQueryLevel.PATIENT] == Path("/data/PAT001")

    @patch("clarinet.files._resolver.settings")
    def test_missing_study_anon_raises_in_safe_mode(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read()
        record.study.anon_uid = None

        with pytest.raises(AnonPathError, match="Study has no anon_uid"):
            Files(record)

    @patch("clarinet.files._resolver.settings")
    def test_missing_series_anon_raises_in_safe_mode(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read()
        record.series.anon_uid = None

        with pytest.raises(AnonPathError, match="Series has no anon_uid"):
            Files(record)

    @patch("clarinet.files._resolver.settings")
    def test_custom_storage_path(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/default"
        record = _make_record_read()
        record.clarinet_storage_path = host_root("/custom")

        dirs = Files(record)._dirs

        assert str(dirs[DicomQueryLevel.PATIENT]).startswith(
            str(Path(record.clarinet_storage_path))
        )


# ── build_working_dirs_from_patient (_resolver leaf) ───────────────────────


class TestBuildWorkingDirsFromPatient:
    """Tests for _resolver.build_working_dirs_from_patient."""

    @patch("clarinet.files._resolver.settings")
    def test_returns_patient_only(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        patient = _make_patient()

        dirs = _resolver.build_working_dirs_from_patient(patient)

        assert dirs == {DicomQueryLevel.PATIENT: Path("/data/CLARINET_1")}

    @patch("clarinet.files._resolver.settings")
    def test_strict_mode_raises_on_unanon(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        patient = _make_patient(anon_id=None)

        with pytest.raises(AnonPathError, match="Patient has no anon_id"):
            _resolver.build_working_dirs_from_patient(patient)


# ── fields_from (_patterns leaf / Files(record)._fields) ────────────────────


class TestBuildFields:
    """Tests for _patterns.fields_from (replaces FileResolver.build_fields)."""

    def test_extracts_basic_fields(self):
        record = _make_record_read(record_id=42, patient_id="P001")
        fields = _patterns.fields_from(record)

        assert fields["id"] == 42
        assert fields["patient_id"] == "P001"
        assert fields["study_uid"] == "1.2.3.4.5"
        assert fields["series_uid"] == "1.2.3.4.5.6"
        assert fields["user_id"] is None

    def test_flattens_data(self):
        record = _make_record_read(data={"BIRADS_R": 4, "side": "left"})
        fields = _patterns.fields_from(record)

        assert fields["data"]["BIRADS_R"] == 4
        assert fields["data"]["side"] == "left"

    def test_includes_record_type_name(self):
        record = _make_record_read()
        fields = _patterns.fields_from(record)

        assert fields["record_type"]["name"] == "ct-segmentation"

    def test_includes_origin_type(self):
        record = _make_record_read()
        fields = _patterns.fields_from(record)

        assert fields["origin_type"] == "ct-segmentation"


# ── FileResolver.from_record / TaskContext.files_for ─────────────────────────


class TestFromRecord:
    """Tests for FileResolver.from_record() and TaskContext.files_for()."""

    @patch("clarinet.files._resolver.settings")
    def test_resolves_like_manual_construction(self, mock_files_settings: MagicMock):
        mock_files_settings.storage_path = "/data"
        fd = _make_file_def(name="seg", pattern="seg_{id}.nrrd")
        record = _make_record_read(record_id=7, file_registry=[fd])

        auto = Files(record)

        assert auto.resolve("seg") == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4/seg_7.nrrd")

    @patch("clarinet.files._resolver.settings")
    def test_files_for_builds_for_another_record(self, mock_files_settings: MagicMock):
        mock_files_settings.storage_path = "/data"
        fd = _make_file_def(name="seg", pattern="seg.nrrd")
        own = _make_record_read(record_id=1, file_registry=[fd])
        other = MagicMock(spec=RecordRead)
        other.id = 2
        other.patient_id = "PAT001"
        other.study_uid = "1.2.3.4.5"
        other.series_uid = "1.2.3.4.5.6"
        other.user_id = None
        other.data = {}
        other.clarinet_storage_path = None
        other.file_links = None
        other.parent_record_id = None
        other.patient = _make_patient(anon_id="CLARINET_OTHER")
        other.study = _make_study(study_uid="1.2.3.4.5", anon_uid="9.8.7.6.5")
        other.series = _make_series(series_uid="1.2.3.4.5.6", anon_uid="9.8.7.6.5.4")
        other.record_type = _make_record_type_read(level=DicomQueryLevel.SERIES, file_registry=[fd])
        ctx = TaskContext(
            files=Files(own),
            records=MagicMock(),
            client=MagicMock(),
            msg=MagicMock(),
        )

        other_resolver = ctx.files_for(other)

        assert other_resolver is not ctx.files
        assert other_resolver.resolve("seg") == Path(
            "/data/CLARINET_OTHER/9.8.7.6.5/9.8.7.6.5.4/seg.nrrd"
        )

    @patch("clarinet.files._resolver.settings")
    def test_sync_files_for(self, mock_files_settings: MagicMock):
        from clarinet.services.pipeline.sync_wrappers import SyncTaskContext

        mock_files_settings.storage_path = "/data"
        fd = _make_file_def(name="seg", pattern="seg.nrrd")
        own = _make_record_read(record_id=1, file_registry=[fd])
        other = MagicMock(spec=RecordRead)
        other.id = 2
        other.patient_id = "PAT001"
        other.study_uid = "1.2.3.4.5"
        other.series_uid = "1.2.3.4.5.6"
        other.user_id = None
        other.data = {}
        other.clarinet_storage_path = None
        other.file_links = None
        other.parent_record_id = None
        other.patient = _make_patient(anon_id="CLARINET_OTHER")
        other.study = _make_study(study_uid="1.2.3.4.5", anon_uid="9.8.7.6.5")
        other.series = _make_series(series_uid="1.2.3.4.5.6", anon_uid="9.8.7.6.5.4")
        other.record_type = _make_record_type_read(level=DicomQueryLevel.SERIES, file_registry=[fd])
        ctx = SyncTaskContext(
            files=Files(own),
            records=MagicMock(),
            client=MagicMock(),
            msg=MagicMock(),
        )

        assert ctx.files_for(other).resolve("seg") == Path(
            "/data/CLARINET_OTHER/9.8.7.6.5/9.8.7.6.5.4/seg.nrrd"
        )

    @patch("clarinet.files._resolver.settings")
    def test_record_without_file_registry(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        record = _make_record_read()
        record.record_type.file_registry = None  # exercise the `or []` guard

        resolver = Files(record)

        assert resolver.dir() == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4")
        with pytest.raises(KeyError):
            resolver.resolve("anything")


# ── Files.dir ───────────────────────────────────────────────────────────────


class TestFileResolverDir:
    """Tests for Files.dir()."""

    def test_default_level(self):
        dirs = {
            DicomQueryLevel.PATIENT: Path("/data/P1"),
            DicomQueryLevel.STUDY: Path("/data/P1/S1"),
            DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1"),
        }
        resolver = Files.empty()
        resolver._dirs = dirs
        resolver._level = DicomQueryLevel.SERIES
        assert resolver.dir() == Path("/data/P1/S1/SE1")

    def test_explicit_level(self):
        dirs = {
            DicomQueryLevel.PATIENT: Path("/data/P1"),
            DicomQueryLevel.STUDY: Path("/data/P1/S1"),
            DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1"),
        }
        resolver = Files.empty()
        resolver._dirs = dirs
        resolver._level = DicomQueryLevel.SERIES
        assert resolver.dir(DicomQueryLevel.PATIENT) == Path("/data/P1")

    def test_missing_level_raises(self):
        dirs = {DicomQueryLevel.PATIENT: Path("/data/P1")}
        resolver = Files.empty()
        resolver._dirs = dirs
        resolver._level = DicomQueryLevel.PATIENT
        with pytest.raises(KeyError):
            resolver.dir(DicomQueryLevel.SERIES)


# ── Files.resolve ───────────────────────────────────────────────────────────


class TestFileResolverResolve:
    """Tests for Files.resolve()."""

    def test_simple_pattern(self):
        fd = _make_file_def(pattern="seg.nrrd")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1")}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        assert resolver.resolve(fd) == Path("/data/P1/S1/SE1/seg.nrrd")

    def test_pattern_with_placeholders(self):
        fd = _make_file_def(pattern="result_{id}.json")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1")}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        resolver._fields = {"id": 42}
        assert resolver.resolve(fd) == Path("/data/P1/S1/SE1/result_42.json")

    def test_overrides(self):
        fd = _make_file_def(pattern="result_{id}.json")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1")}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        resolver._fields = {"id": 42}
        assert resolver.resolve(fd, id=99) == Path("/data/P1/S1/SE1/result_99.json")

    def test_resolve_by_name(self):
        fd = _make_file_def(name="segmentation", pattern="seg.nrrd")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1")}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        assert resolver.resolve("segmentation") == Path("/data/P1/S1/SE1/seg.nrrd")

    def test_cross_level_resolution(self):
        fd = _make_file_def(pattern="model.onnx", level=DicomQueryLevel.PATIENT)
        resolver = Files.empty()
        resolver._dirs = {
            DicomQueryLevel.PATIENT: Path("/data/P1"),
            DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1"),
        }
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        assert resolver.resolve(fd) == Path("/data/P1/model.onnx")

    def test_unknown_name_raises(self):
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1")}
        resolver._level = DicomQueryLevel.SERIES
        with pytest.raises(KeyError):
            resolver.resolve("nonexistent")


# ── Files.exists ────────────────────────────────────────────────────────────


class TestFileResolverExists:
    """Tests for Files.exists()."""

    def test_exists_true(self, tmp_path: Path):
        (tmp_path / "seg.nrrd").touch()
        fd = _make_file_def(pattern="seg.nrrd")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: tmp_path}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        assert resolver.exists(fd) is True

    def test_exists_false(self, tmp_path: Path):
        fd = _make_file_def(pattern="seg.nrrd")
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: tmp_path}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        assert resolver.exists(fd) is False


# ── Files.glob ──────────────────────────────────────────────────────────────


class TestFileResolverGlob:
    """Tests for Files.glob()."""

    def test_glob_multiple(self, tmp_path: Path):
        (tmp_path / "slice_001.dcm").touch()
        (tmp_path / "slice_002.dcm").touch()
        (tmp_path / "other.txt").touch()
        fd = _make_file_def(name="slices", pattern="slice_{n}.dcm", multiple=True)
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.SERIES: tmp_path}
        resolver._level = DicomQueryLevel.SERIES
        resolver._registry = {fd.name: fd}
        result = resolver.glob(fd)
        assert len(result) == 2
        assert all("slice_" in p.name for p in result)


# ── RecordQuery ──────────────────────────────────────────────────────────────


class TestRecordQuery:
    """Tests for RecordQuery."""

    @pytest.mark.asyncio
    async def test_find_delegates_to_client(self):
        client = AsyncMock()
        client.find_records_advanced = AsyncMock(return_value=[])
        files = MagicMock(spec=Files)
        rq = RecordQuery(client=client, files=files)

        result = await rq.find("ct_seg", series_uid="1.2.3")

        assert result == []
        client.find_records_advanced.assert_awaited_once_with(
            record_type_name="ct_seg",
            series_uid="1.2.3",
            study_uid=None,
            patient_id=None,
            record_status=None,
            limit=100,
        )

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_file_path_happy(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        fd = _make_file_def(name="segmentation", pattern="seg.nrrd")
        record = MagicMock(spec=RecordRead)
        record.id = 42
        record.patient_id = "PAT001"
        record.study_uid = "1.2.3.4.5"
        record.series_uid = "1.2.3.4.5.6"
        record.user_id = None
        record.data = {}
        record.clarinet_storage_path = None
        record.file_links = None
        record.parent_record_id = None
        record.patient = _make_patient()
        record.study = _make_study()
        record.series = _make_series()
        record.record_type = _make_record_type_read(
            level=DicomQueryLevel.SERIES, file_registry=[fd]
        )

        client = AsyncMock()
        client.find_records_advanced = AsyncMock(return_value=[record])
        files = MagicMock(spec=Files)
        rq = RecordQuery(client=client, files=files)

        result = await rq.file_path("ct_seg", file="segmentation", series_uid="1.2.3")

        assert result == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4/seg.nrrd")

    @pytest.mark.asyncio
    async def test_file_path_no_record_raises(self):
        client = AsyncMock()
        client.find_records_advanced = AsyncMock(return_value=[])
        files = MagicMock(spec=Files)
        rq = RecordQuery(client=client, files=files)

        with pytest.raises(PipelineStepError, match="No record found"):
            await rq.file_path("ct_seg", file="segmentation", series_uid="1.2.3")

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_file_path_uses_file_links(self, mock_settings: MagicMock):
        mock_settings.storage_path = "/data"
        fd = _make_file_def(name="segmentation", pattern="seg_{id}.nrrd")
        link = RecordFileLinkRead(name="segmentation", filename="seg_42.nrrd", checksum=None)
        record = MagicMock(spec=RecordRead)
        record.id = 42
        record.patient_id = "PAT001"
        record.study_uid = "1.2.3.4.5"
        record.series_uid = "1.2.3.4.5.6"
        record.user_id = None
        record.data = {}
        record.clarinet_storage_path = None
        record.file_links = [link]
        record.parent_record_id = None
        record.patient = _make_patient()
        record.study = _make_study()
        record.series = _make_series()
        record.record_type = _make_record_type_read(
            level=DicomQueryLevel.SERIES, file_registry=[fd]
        )

        client = AsyncMock()
        client.find_records_advanced = AsyncMock(return_value=[record])
        files = MagicMock(spec=Files)
        rq = RecordQuery(client=client, files=files)

        result = await rq.file_path("ct_seg", file="segmentation", series_uid="1.2.3")

        # Should use the filename from file_links, not resolve pattern
        assert result == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4/seg_42.nrrd")

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_file_path_persisted_filename_traversal_is_refused(
        self, mock_settings: MagicMock
    ):
        # A RecordFileLink row written before the guard existed (or by a path
        # that bypassed validation) must be refused at read time rather than
        # followed. No migration: the guard IS the remediation.
        mock_settings.storage_path = "/data"
        fd = _make_file_def(name="mask", pattern="mask_{id}.nrrd")
        link = RecordFileLinkRead(name="mask", filename="../../etc/passwd", checksum=None)
        record = _make_record_read(file_registry=[fd], file_links=[link])

        client = AsyncMock()
        client.find_records_advanced = AsyncMock(return_value=[record])
        files = MagicMock(spec=Files)
        rq = RecordQuery(client=client, files=files)

        with pytest.raises(UnsafePathError):
            await rq.file_path("ct_seg", file="mask", series_uid="1.2.3")


# ── build_task_context ───────────────────────────────────────────────────────


class TestBuildTaskContext:
    """Tests for build_task_context."""

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_from_record_id(self, mock_files_settings: MagicMock):
        mock_files_settings.storage_path = "/data"
        fd = _make_file_def(name="seg", pattern="seg.nrrd")
        record = MagicMock(spec=RecordRead)
        record.id = 42
        record.patient_id = "PAT001"
        record.study_uid = "1.2.3.4.5"
        record.series_uid = "1.2.3.4.5.6"
        record.user_id = None
        record.data = {}
        record.clarinet_storage_path = None
        record.file_links = None
        record.parent_record_id = None
        record.patient = _make_patient()
        record.study = _make_study()
        record.series = _make_series()
        record.record_type = _make_record_type_read(
            level=DicomQueryLevel.SERIES, file_registry=[fd]
        )

        client = AsyncMock()
        client.get_record = AsyncMock(return_value=record)
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5", record_id=42)

        ctx = await build_task_context(msg, client)

        client.get_record.assert_awaited_once_with(42)
        assert isinstance(ctx, TaskContext)
        assert isinstance(ctx.files, Files)
        assert isinstance(ctx.records, RecordQuery)
        assert ctx.client is client
        assert ctx.msg is msg

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_from_series_uid(self, mock_files_settings: MagicMock):
        mock_files_settings.storage_path = "/data"
        series = MagicMock(spec=SeriesRead)
        series.series_uid = "1.2.3.4.5.6"
        series.anon_uid = "9.8.7.6.5.4"
        series.study_uid = "1.2.3.4.5"
        series.modality = None
        series.series_number = None
        series.study = _make_study(study_uid="1.2.3.4.5", anon_uid="9.8.7.6.5")
        series.study.patient = _make_patient()

        client = AsyncMock()
        client.get_series = AsyncMock(return_value=series)
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5", series_uid="1.2.3.4.5.6")

        ctx = await build_task_context(msg, client)

        client.get_series.assert_awaited_once_with("1.2.3.4.5.6")
        assert DicomQueryLevel.SERIES in ctx.files._dirs

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_from_study_uid(self, mock_files_settings: MagicMock):
        mock_files_settings.storage_path = "/data"
        study = MagicMock(spec=StudyRead)
        study.study_uid = "1.2.3.4.5"
        study.anon_uid = "9.8.7.6.5"
        study.patient_id = "PAT001"
        study.date = None
        study.modalities_in_study = None
        study.patient = _make_patient()

        client = AsyncMock()
        client.get_study = AsyncMock(return_value=study)
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5")

        ctx = await build_task_context(msg, client)

        client.get_study.assert_awaited_once_with("1.2.3.4.5")
        assert DicomQueryLevel.PATIENT in ctx.files._dirs
        assert DicomQueryLevel.STUDY in ctx.files._dirs
        assert DicomQueryLevel.SERIES not in ctx.files._dirs

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_origin_type_from_parent(self, mock_files_settings: MagicMock):
        """origin_type is overridden from parent when parent_record_id is set."""
        mock_files_settings.storage_path = "/data"
        record = MagicMock(spec=RecordRead)
        record.id = 42
        record.patient_id = "PAT001"
        record.study_uid = "1.2.3.4.5"
        record.series_uid = "1.2.3.4.5.6"
        record.user_id = None
        record.data = {}
        record.clarinet_storage_path = None
        record.file_links = None
        record.parent_record_id = 10
        record.patient = _make_patient()
        record.study = _make_study()
        record.series = _make_series()
        record.record_type = _make_record_type_read(level=DicomQueryLevel.SERIES, file_registry=[])

        parent = MagicMock(spec=RecordRead)
        parent.id = 10
        parent.patient_id = "PAT001"
        parent.study_uid = "1.2.3.4.5"
        parent.series_uid = "1.2.3.4.5.6"
        parent.user_id = None
        parent.data = {}
        parent.clarinet_storage_path = None
        parent.file_links = None
        parent.parent_record_id = None
        parent.patient = _make_patient()
        parent.study = _make_study()
        parent.series = _make_series()
        parent.record_type = _make_record_type_read(name="parent-seg")

        client = AsyncMock()
        client.get_record = AsyncMock(side_effect=lambda rid: parent if rid == 10 else record)
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5", record_id=42)

        ctx = await build_task_context(msg, client)

        assert ctx.files._fields["origin_type"] == "parent-seg"

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_origin_type_no_parent(self, mock_files_settings: MagicMock):
        """origin_type defaults to own type when no parent."""
        mock_files_settings.storage_path = "/data"
        record = MagicMock(spec=RecordRead)
        record.id = 42
        record.patient_id = "PAT001"
        record.study_uid = "1.2.3.4.5"
        record.series_uid = "1.2.3.4.5.6"
        record.user_id = None
        record.data = {}
        record.clarinet_storage_path = None
        record.file_links = None
        record.parent_record_id = None
        record.patient = _make_patient()
        record.study = _make_study()
        record.series = _make_series()
        record.record_type = _make_record_type_read(
            name="ct-segmentation", level=DicomQueryLevel.SERIES, file_registry=[]
        )

        client = AsyncMock()
        client.get_record = AsyncMock(return_value=record)
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5", record_id=42)

        ctx = await build_task_context(msg, client)

        assert ctx.files._fields["origin_type"] == "ct-segmentation"

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_empty_context(self, mock_files_settings: MagicMock):
        """When no IDs present, context is minimal but valid."""
        mock_files_settings.storage_path = "/data"
        client = AsyncMock()
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5")
        # Clear all optional fields
        msg = msg.model_copy(update={"series_uid": None, "record_id": None})
        # study_uid is present but record_id and series_uid are None
        # so fallback to study_uid branch — backend safe mode requires
        # the study to be anonymized at this point, otherwise the resolver
        # would have nowhere safe to write files for this task.
        study = MagicMock(spec=StudyRead)
        study.study_uid = "1.2.3.4.5"
        study.anon_uid = "9.8.7.6.5"
        study.patient_id = "PAT001"
        study.date = None
        study.modalities_in_study = None
        study.patient = _make_patient(anon_id="CLARINET_1")
        client.get_study = AsyncMock(return_value=study)

        ctx = await build_task_context(msg, client)

        assert isinstance(ctx, TaskContext)

    @pytest.mark.asyncio
    @patch("clarinet.files._resolver.settings")
    async def test_unanon_study_raises(self, mock_files_settings: MagicMock):
        """Building task context for a non-anonymized study must surface AnonPathError."""
        mock_files_settings.storage_path = "/data"
        client = AsyncMock()
        msg = PipelineMessage(patient_id="PAT001", study_uid="1.2.3.4.5")
        msg = msg.model_copy(update={"series_uid": None, "record_id": None})
        study = MagicMock(spec=StudyRead)
        study.study_uid = "1.2.3.4.5"
        study.anon_uid = None
        study.patient_id = "PAT001"
        study.date = None
        study.modalities_in_study = None
        study.patient = _make_patient(anon_id="CLARINET_1")
        client.get_study = AsyncMock(return_value=study)

        with pytest.raises(AnonPathError, match="Study has no anon_uid"):
            await build_task_context(msg, client)


# ── pipeline_task decorator ──────────────────────────────────────────────────


class TestPipelineTaskDecorator:
    """Tests for pipeline_task() decorator."""

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_calls_function(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        mock_settings.host = "localhost"
        mock_settings.port = 8000
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        # Mock broker
        mock_broker = MagicMock()
        mock_task_decorator = MagicMock(side_effect=lambda fn: fn)
        mock_broker.task = MagicMock(return_value=mock_task_decorator)
        mock_get_broker.return_value = mock_broker

        # Mock client
        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client

        # Mock context with files supporting checksums and accessed
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        # Import after mocking
        from clarinet.services.pipeline.task import pipeline_task

        called_with: dict = {}

        @pipeline_task()
        async def my_task(msg: MagicMock, ctx: MagicMock) -> None:
            called_with["msg"] = msg
            called_with["ctx"] = ctx

        msg_dict = {"patient_id": "PAT001", "study_uid": "1.2.3"}
        result = await my_task(msg_dict)

        assert called_with["ctx"] is mock_ctx
        assert isinstance(result, dict)
        assert result["patient_id"] == "PAT001"
        mock_client.close.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_returns_custom_message(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        mock_settings.host = "localhost"
        mock_settings.port = 8000
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_task_decorator = MagicMock(side_effect=lambda fn: fn)
        mock_broker.task = MagicMock(return_value=mock_task_decorator)
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task()
        async def my_task(msg: PipelineMessage, ctx: MagicMock) -> PipelineMessage:
            return msg.model_copy(update={"payload": {"result": "ok"}})

        msg_dict = {"patient_id": "PAT001", "study_uid": "1.2.3"}
        result = await my_task(msg_dict)

        assert result["payload"] == {"result": "ok"}

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_closes_client_on_error(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        mock_settings.host = "localhost"
        mock_settings.port = 8000
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_task_decorator = MagicMock(side_effect=lambda fn: fn)
        mock_broker.task = MagicMock(return_value=mock_task_decorator)
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task()
        async def failing_task(msg: MagicMock, ctx: MagicMock) -> None:
            raise ValueError("Something went wrong")

        msg_dict = {"patient_id": "PAT001", "study_uid": "1.2.3"}
        with pytest.raises(ValueError, match="Something went wrong"):
            await failing_task(msg_dict)

        mock_client.close.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_propagates_errors(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        mock_settings.host = "localhost"
        mock_settings.port = 8000
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_task_decorator = MagicMock(side_effect=lambda fn: fn)
        mock_broker.task = MagicMock(return_value=mock_task_decorator)
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task()
        async def error_task(msg: MagicMock, ctx: MagicMock) -> None:
            raise PipelineStepError("error_task", "boom")

        msg_dict = {"patient_id": "PAT001", "study_uid": "1.2.3"}
        with pytest.raises(PipelineStepError, match="boom"):
            await error_task(msg_dict)

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_client_base_url_includes_api_prefix(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """ClarinetClient must be created with base_url containing /api."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_task_decorator = MagicMock(side_effect=lambda fn: fn)
        mock_broker.task = MagicMock(return_value=mock_task_decorator)
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task()
        async def noop_task(msg: MagicMock, ctx: MagicMock) -> None:
            pass

        await noop_task({"patient_id": "PAT001", "study_uid": "1.2.3"})

        mock_client_cls.assert_called_once()
        call_kwargs = mock_client_cls.call_args
        base_url = call_kwargs.kwargs.get("base_url") or call_kwargs.args[0]
        assert base_url.endswith("/api"), f"base_url should end with /api, got: {base_url}"


@pytest.mark.asyncio
async def test_detect_file_changes_keys_collections_and_skips_unchanged() -> None:
    """``_detect_file_changes`` compares full pre/post checksum maps, so an
    unchanged collection (members keyed ``name:filename``) is NOT reported, while
    a changed/added/removed member — or a changed singular file — IS, by
    file-definition name. Guards the old accessed-loop's collection false-positive.
    """
    from clarinet.services.pipeline.task import _detect_file_changes

    files = MagicMock()
    files.checksums = AsyncMock(
        return_value={
            "seg": "h-new",  # singular: changed
            "frames:a.nrrd": "ha",  # collection member: unchanged
            "frames:b.nrrd": "hb-new",  # collection member: added/changed
            "masks:m.nrrd": "hm",  # unchanged collection (sole member)
        }
    )
    pre = {
        "seg": "h-old",  # changed
        "frames:a.nrrd": "ha",  # unchanged
        "frames:c.nrrd": "hc",  # removed
        "masks:m.nrrd": "hm",  # unchanged → must NOT be reported
    }

    changed = await _detect_file_changes(files, pre)

    # seg changed; frames has a member added (b) and removed (c); masks unchanged.
    assert changed == ["frames", "seg"]


class TestFileDefPassThrough:
    """Tests for FileDef (config primitive) pass-through in Files."""

    def test_resolve_filedef_bypasses_registry(self):
        """FileDef objects resolve correctly even with an empty registry."""
        from clarinet.config.primitives import FileDef

        fd = FileDef(
            pattern="master_model.seg.nii",
            level="PATIENT",
            name="master_model",
        )
        resolver = Files.empty()
        resolver._dirs = {
            DicomQueryLevel.PATIENT: Path("/data/P1"),
            DicomQueryLevel.STUDY: Path("/data/P1/S1"),
            DicomQueryLevel.SERIES: Path("/data/P1/S1/SE1"),
        }
        resolver._level = DicomQueryLevel.STUDY

        result = resolver.resolve(fd)

        assert result == Path("/data/P1/master_model.seg.nii")

    def test_exists_filedef_bypasses_registry(self, tmp_path: Path):
        """FileDef objects work with exists() even with an empty registry."""
        from clarinet.config.primitives import FileDef

        (tmp_path / "master_model.seg.nii").touch()

        fd = FileDef(
            pattern="master_model.seg.nii",
            level="PATIENT",
            name="master_model",
        )
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.PATIENT: tmp_path}
        resolver._level = DicomQueryLevel.STUDY

        assert resolver.exists(fd) is True

    def test_filedef_tracks_accessed_files(self):
        """FileDef objects are tracked in accessed by name."""
        from clarinet.config.primitives import FileDef

        fd = FileDef(
            pattern="master_model.seg.nii",
            level="PATIENT",
            name="master_model",
        )
        resolver = Files.empty()
        resolver._dirs = {DicomQueryLevel.PATIENT: Path("/data/P1")}
        resolver._level = DicomQueryLevel.STUDY

        resolver.resolve(fd)

        assert "master_model" in resolver.accessed
        assert resolver.accessed["master_model"] == Path("/data/P1/master_model.seg.nii")


class TestPipelineTaskIntegration:
    """Integration test: verify auth route is reachable with /api prefix."""

    def test_auth_login_route_accepts_post(self):
        """Verify POST /api/auth/login resolves (not 405) in the FastAPI app.

        The original bug: ``task.py`` built ``base_url`` without ``/api``,
        so ``POST /auth/login`` hit the SPA catch-all and returned 405.
        With ``settings.api_base_url`` the client posts to ``/api/auth/login``.
        """
        from starlette.routing import Match

        from clarinet.api.app import create_app

        app = create_app()

        # Check that POST /api/auth/login matches a route (not the SPA catch-all)
        scope = {"type": "http", "method": "POST", "path": "/api/auth/login"}
        matched = False
        for route in app.routes:
            match, _ = route.matches(scope)
            if match == Match.FULL:
                matched = True
                # Ensure it's the API router, not the SPA fallback.
                # fastapi >= 0.166 wraps routers included into the app in a
                # dataclass _IncludedRouter (fastapi/routing.py) that exposes
                # neither ``path`` nor ``routes`` — unwrap ``original_router``.
                router = getattr(route, "original_router", route)
                assert (
                    hasattr(router, "routes") or "auth" in str(getattr(router, "path", "")).lower()
                )
                break
        assert matched, "POST /api/auth/login should match a route in the app"


# ── Sync Wrappers ─────────────────────────────────────────────────────────


class TestCallAsync:
    """Tests for _call_async helper."""

    @pytest.mark.asyncio
    async def test_returns_result(self):
        """_call_async bridges an async coroutine from a sync thread."""

        async def coro() -> int:
            return 42

        loop = asyncio.get_running_loop()
        result = await asyncio.to_thread(_call_async, coro(), loop)
        assert result == 42

    @pytest.mark.asyncio
    async def test_propagates_exception(self):
        """_call_async re-raises exceptions from the coroutine."""

        async def failing_coro() -> None:
            raise ValueError("boom")

        loop = asyncio.get_running_loop()
        with pytest.raises(ValueError, match="boom"):
            await asyncio.to_thread(_call_async, failing_coro(), loop)


class TestSyncRecordQuery:
    """Tests for SyncRecordQuery delegation."""

    @pytest.mark.asyncio
    async def test_find_delegates(self):
        mock_query = MagicMock(spec=RecordQuery)
        mock_query.find = AsyncMock(return_value=[])
        loop = asyncio.get_running_loop()
        sync_rq = SyncRecordQuery(mock_query, loop)

        result = await asyncio.to_thread(sync_rq.find, "ct_seg", series_uid="1.2.3")

        assert result == []
        mock_query.find.assert_awaited_once_with(
            "ct_seg",
            series_uid="1.2.3",
            study_uid=None,
            patient_id=None,
            status=None,
            limit=100,
        )

    @pytest.mark.asyncio
    async def test_file_path_delegates(self):
        mock_query = MagicMock(spec=RecordQuery)
        mock_query.file_path = AsyncMock(
            return_value=Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4/seg.nrrd")
        )
        loop = asyncio.get_running_loop()
        sync_rq = SyncRecordQuery(mock_query, loop)

        result = await asyncio.to_thread(
            sync_rq.file_path, "ct_seg", file="segmentation", series_uid="1.2.3"
        )

        assert result == Path("/data/CLARINET_1/9.8.7.6.5/9.8.7.6.5.4/seg.nrrd")


class TestSyncPipelineClient:
    """Tests for SyncPipelineClient delegation."""

    @pytest.mark.asyncio
    async def test_submit_record_data_delegates(self):
        mock_client = AsyncMock()
        mock_record = MagicMock()
        mock_client.submit_record_data = AsyncMock(return_value=mock_record)
        loop = asyncio.get_running_loop()
        sync_client = SyncPipelineClient(mock_client, loop)

        result = await asyncio.to_thread(sync_client.submit_record_data, 42, {"key": "val"})

        assert result is mock_record
        mock_client.submit_record_data.assert_awaited_once_with(42, {"key": "val"})

    @pytest.mark.asyncio
    async def test_get_record_delegates(self):
        mock_client = AsyncMock()
        mock_record = MagicMock()
        mock_client.get_record = AsyncMock(return_value=mock_record)
        loop = asyncio.get_running_loop()
        sync_client = SyncPipelineClient(mock_client, loop)

        result = await asyncio.to_thread(sync_client.get_record, 42)

        assert result is mock_record
        mock_client.get_record.assert_awaited_once_with(42)

    @pytest.mark.asyncio
    async def test_find_records_advanced_delegates(self):
        mock_client = AsyncMock()
        mock_client.find_records_advanced = AsyncMock(return_value=[])
        loop = asyncio.get_running_loop()
        sync_client = SyncPipelineClient(mock_client, loop)

        result = await asyncio.to_thread(
            sync_client.find_records_advanced, record_type_name="ct_seg"
        )

        assert result == []
        mock_client.find_records_advanced.assert_awaited_once()


# ── Sync Handler Detection ────────────────────────────────────────────────


class TestSyncHandlerDetection:
    """Tests for automatic sync/async handler detection in pipeline_task."""

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_sync_handler_receives_sync_context(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """Sync function is detected and receives SyncTaskContext."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        received: dict[str, Any] = {}

        @pipeline_task()
        def sync_task(msg: MagicMock, ctx: MagicMock) -> None:
            received["ctx_type"] = type(ctx).__name__

        await sync_task({"patient_id": "PAT001", "study_uid": "1.2.3"})

        assert received["ctx_type"] == "SyncTaskContext"

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_async_handler_unchanged(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """Async function still works as before with TaskContext."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        received: dict[str, Any] = {}

        @pipeline_task()
        async def async_task(msg: MagicMock, ctx: MagicMock) -> None:
            received["ctx"] = ctx

        await async_task({"patient_id": "PAT001", "study_uid": "1.2.3"})

        # Async handler receives the original TaskContext mock, not SyncTaskContext
        assert received["ctx"] is mock_ctx


# ── auto_submit ───────────────────────────────────────────────────────────


class TestAutoSubmit:
    """Tests for the auto_submit parameter of pipeline_task."""

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_auto_submit_dict_result(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """Dict result with auto_submit=True calls submit_record_data."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task(auto_submit=True)
        async def submit_task(msg: MagicMock, ctx: MagicMock) -> dict:
            return {"result": "ok"}

        await submit_task({"patient_id": "PAT001", "study_uid": "1.2.3", "record_id": 42})

        mock_client.submit_record_data.assert_awaited_once_with(42, {"result": "ok"})

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_auto_submit_none_result(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """None result with auto_submit=True does not call submit."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task(auto_submit=True)
        async def noop_task(msg: MagicMock, ctx: MagicMock) -> None:
            pass

        await noop_task({"patient_id": "PAT001", "study_uid": "1.2.3", "record_id": 42})

        mock_client.submit_record_data.assert_not_awaited()

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_auto_submit_no_record_id_warns(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        """Dict result without record_id logs warning, no submit."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task(auto_submit=True)
        async def dict_task(msg: MagicMock, ctx: MagicMock) -> dict:
            return {"data": "value"}

        await dict_task({"patient_id": "PAT001", "study_uid": "1.2.3"})

        mock_client.submit_record_data.assert_not_awaited()

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_auto_submit_pipeline_message_skipped(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """PipelineMessage result with auto_submit=True is not submitted."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task(auto_submit=True)
        async def msg_task(msg: PipelineMessage, ctx: MagicMock) -> PipelineMessage:
            return msg.model_copy(update={"payload": {"result": "ok"}})

        result = await msg_task({"patient_id": "PAT001", "study_uid": "1.2.3", "record_id": 42})

        mock_client.submit_record_data.assert_not_awaited()
        assert result["payload"] == {"result": "ok"}

    @pytest.mark.asyncio
    @patch("clarinet.services.pipeline.task.get_broker_for")
    @patch("clarinet.services.pipeline.task.register_task")
    @patch("clarinet.services.pipeline.task.build_task_context")
    @patch("clarinet.services.pipeline.task.ClarinetClient")
    @patch("clarinet.services.pipeline.task.settings")
    async def test_auto_submit_false_by_default(
        self,
        mock_settings: MagicMock,
        mock_client_cls: MagicMock,
        mock_build_ctx: MagicMock,
        mock_register: MagicMock,
        mock_get_broker: MagicMock,
    ):
        """Dict result without auto_submit=True does not call submit."""
        mock_settings.effective_api_base_url = "http://localhost:8000/api"
        mock_settings.admin_email = "admin@test.com"
        mock_settings.admin_password = "pass"

        mock_broker = MagicMock()
        mock_broker.task = MagicMock(return_value=MagicMock(side_effect=lambda fn: fn))
        mock_get_broker.return_value = mock_broker

        mock_client = AsyncMock()
        mock_client_cls.return_value = mock_client
        mock_files = MagicMock()
        mock_files.checksums = AsyncMock(return_value={})
        mock_files.accessed = {}
        mock_ctx = MagicMock()
        mock_ctx.files = mock_files
        mock_build_ctx.return_value = mock_ctx

        from clarinet.services.pipeline.task import pipeline_task

        @pipeline_task()
        async def no_submit_task(msg: MagicMock, ctx: MagicMock) -> dict:
            return {"data": "value"}

        await no_submit_task({"patient_id": "PAT001", "study_uid": "1.2.3", "record_id": 42})

        mock_client.submit_record_data.assert_not_awaited()
