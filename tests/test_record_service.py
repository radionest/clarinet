"""Unit tests for RecordService and StudyService RecordFlow triggers."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from clarinet.exceptions.domain import BusinessRuleViolationError, UnsafePathError
from clarinet.files import Files
from clarinet.models import RecordStatus
from clarinet.models.base import DicomQueryLevel
from clarinet.models.file_schema import FileDefinitionRead, FileRole, RecordFileLinkRead
from clarinet.services.record_service import (
    RecordService,
    _missing_output_links,
    _stored_checksums,
)
from clarinet.services.study_service import StudyService
from clarinet.utils.logger import logger


class TestRecordServiceTriggers:
    """Test RecordService mutation methods fire correct RecordFlow triggers."""

    @pytest.mark.asyncio
    async def test_update_status_fires_status_change_trigger(self) -> None:
        """Test update_status fires status-change trigger when status changes."""
        record_mock = MagicMock()
        record_mock.status = RecordStatus.inwork
        old_status = RecordStatus.pending
        record_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.update_status.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()

        service = RecordService(repo_mock, engine_mock)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = record_read_mock
            result, result_old_status = await service.update_status(1, RecordStatus.inwork)

            repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.inwork)
            patched.model_validate.assert_called_once_with(record_mock)
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                record_read_mock, old_status
            )
            assert result == record_mock
            assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_prefill_data_rejects_non_finite_before_repo_write(self) -> None:
        """In-process prefill_data guard runs before touching the repository."""
        from clarinet.exceptions.domain import RecordDataValidationError

        repo_mock = AsyncMock()
        service = RecordService(repo_mock)

        with pytest.raises(RecordDataValidationError):
            await service.prefill_data(1, {"x": float("inf")})
        repo_mock.update_data.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_update_status_no_trigger_when_status_unchanged(self) -> None:
        """Test update_status does not fire trigger when status unchanged."""
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending
        old_status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.update_status.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        result, result_old_status = await service.update_status(1, RecordStatus.pending)

        repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.pending)
        engine_mock.handle_record_status_change.assert_not_awaited()
        assert result == record_mock
        assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_update_status_no_trigger_when_engine_none(self) -> None:
        """Test update_status does not fire trigger when engine is None."""
        record_mock = MagicMock()
        record_mock.status = RecordStatus.inwork
        old_status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.update_status.return_value = (record_mock, old_status)

        service = RecordService(repo_mock, engine=None)

        result, result_old_status = await service.update_status(1, RecordStatus.inwork)

        repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.inwork)
        assert result == record_mock
        assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_assign_user_fires_status_change_trigger(self) -> None:
        """Test assign_user fires status-change trigger when status changes."""
        user_id = uuid4()
        record_mock = MagicMock()
        record_mock.status = RecordStatus.inwork
        old_status = RecordStatus.pending
        record_read_mock = MagicMock()

        prefetch_mock = MagicMock()
        prefetch_mock.record_type.unique_per_user = False

        repo_mock = AsyncMock()
        repo_mock.get_with_record_type.return_value = prefetch_mock
        repo_mock.assign_user.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()

        service = RecordService(repo_mock, engine_mock)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = record_read_mock
            result, result_old_status = await service.assign_user(1, user_id)

            repo_mock.get_with_record_type.assert_awaited_once_with(1)
            repo_mock.assign_user.assert_awaited_once_with(1, user_id)
            patched.model_validate.assert_called_once_with(record_mock)
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                record_read_mock, old_status
            )
            assert result == record_mock
            assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_assign_user_no_trigger_when_status_unchanged(self) -> None:
        """Test assign_user does not fire trigger when status unchanged."""
        user_id = uuid4()
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending
        old_status = RecordStatus.pending

        prefetch_mock = MagicMock()
        prefetch_mock.record_type.unique_per_user = False

        repo_mock = AsyncMock()
        repo_mock.get_with_record_type.return_value = prefetch_mock
        repo_mock.assign_user.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        result, result_old_status = await service.assign_user(1, user_id)

        repo_mock.assign_user.assert_awaited_once_with(1, user_id)
        engine_mock.handle_record_status_change.assert_not_awaited()
        assert result == record_mock
        assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_submit_data_fires_status_change_trigger(self) -> None:
        """Test submit_data fires status-change trigger."""
        data = {"field": "value"}
        record_mock = MagicMock()
        record_mock.status = RecordStatus.finished
        old_status = RecordStatus.inwork
        record_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.update_data.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()

        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock) as sync_mock,
        ):
            patched.model_validate.return_value = record_read_mock
            result, result_old_status = await service.submit_data(1, data, RecordStatus.finished)

            repo_mock.update_data.assert_awaited_once_with(
                1, data, new_status=RecordStatus.finished, reassign_to=None
            )
            patched.model_validate.assert_called_once_with(record_mock)
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                record_read_mock, old_status
            )
            sync_mock.assert_awaited_once_with(record_mock)
            assert result == record_mock
            assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_submit_data_with_unsafe_output_pattern_returns_422_before_persisting(
        self,
    ) -> None:
        """The real caller: submit_data must reject a poisoned OUTPUT pattern
        with 422 BEFORE update_data persists anything, not silently swallow the
        violation into a 200 after the data is already committed."""
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{patient_id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=7,
            patient_id="SECRET_MRN_VALUE/../escape",
            status=RecordStatus.pending,
        )

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = record
        repo_mock.update_data.return_value = (record, RecordStatus.pending)
        service = RecordService(repo_mock)

        reader_stub = MagicMock()
        reader_stub.dirs.return_value = {DicomQueryLevel.SERIES: Path("/data")}

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock) as sync_mock,
            patch("clarinet.services.record_service.Files.for_reader", return_value=reader_stub),
        ):
            patched.model_validate.side_effect = lambda r: r
            with pytest.raises(HTTPException) as exc_info:
                await service.submit_data(7, {"field": "value"}, RecordStatus.finished)

        assert exc_info.value.status_code == 422
        # Nothing was persisted, and we never even reached the post-commit sync.
        repo_mock.update_data.assert_not_awaited()
        sync_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_submit_data_allows_collection_output_pattern_with_unsafe_identity_value(
        self,
    ) -> None:
        """Regression for the pre-check over-catching relative to the guard it
        fronts: Files.checksums() globs a multiple=True definition (wildcards
        replace placeholders -- the ``fd.multiple`` branch of Files.checksums
        in files/facade.py) -- it never renders the
        pattern's values at all, so a stored identity value that would fail
        the value guard IF rendered (patient_id="..", legal per
        PATIENT_ID_REGEX but rejected by assert_path_safe_value) must not
        block a submission whose real downstream checksum scan would have
        succeeded. A sibling non-collection, placeholder-bearing OUTPUT def
        is included and is proven -- via the render_for call log, not just
        the absence of a 422 -- to still be rendered: this is not a blanket
        skip of validation, only the collection def is exempted."""
        safe_fd = FileDefinitionRead(name="report", pattern="report_{id}.pdf", role=FileRole.OUTPUT)
        collection_fd = FileDefinitionRead(
            name="masks", pattern="mask_{patient_id}.nrrd", role=FileRole.OUTPUT, multiple=True
        )
        record = _record_read_stub(
            [safe_fd, collection_fd],
            [],
            id=7,
            patient_id="..",
            status=RecordStatus.pending,
        )

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = record
        repo_mock.update_data.return_value = (record, RecordStatus.pending)
        service = RecordService(repo_mock)

        reader_stub = MagicMock()
        reader_stub.dirs.return_value = {DicomQueryLevel.SERIES: Path("/data")}

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock) as sync_mock,
            patch("clarinet.services.record_service.Files.for_reader", return_value=reader_stub),
            patch(
                "clarinet.services.record_service.Files.render_for", wraps=Files.render_for
            ) as render_for_spy,
        ):
            patched.model_validate.side_effect = lambda r: r
            await service.submit_data(7, {"field": "value"}, RecordStatus.finished)

        repo_mock.update_data.assert_awaited_once()
        sync_mock.assert_awaited_once()
        # Proof, not inference: the sibling was genuinely rendered (call
        # recorded, with {id} actually substituted), and the collection
        # def's pattern never reached render_for at all.
        rendered_patterns = [call.args[1] for call in render_for_spy.call_args_list]
        assert rendered_patterns == [safe_fd.pattern]
        render_for_spy.assert_called_once_with(record, safe_fd.pattern, parent=None)

    @pytest.mark.asyncio
    async def test_sync_output_files_does_not_swallow_unsafe_path(self) -> None:
        """sync_output_files's checksums() scan is the backstop for a violation
        the pre-submit render-only check cannot see (e.g. a literal pattern that
        only the join/containment check catches). It must surface as 422, not
        get caught by the broad `except Exception` meant for routine I/O
        failures -- that broad except is exactly what let a rejected submission
        through as a silent 200 before this fix."""
        record_mock = MagicMock()
        record_mock.id = 7
        record_mock.parent_record_id = None
        record_mock.record_type.file_registry = [
            FileDefinitionRead(name="seg", pattern="seg.nrrd", role=FileRole.OUTPUT)
        ]

        reader_mock = MagicMock()
        reader_mock.checksums = AsyncMock(side_effect=UnsafePathError("boom", value="../../etc"))

        repo_mock = AsyncMock()
        service = RecordService(repo_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch("clarinet.services.record_service.Files") as files_patched,
        ):
            patched.model_validate.return_value = record_mock
            files_patched.for_reader.return_value = reader_mock
            with pytest.raises(HTTPException) as exc_info:
                await service.sync_output_files(record_mock)

        assert exc_info.value.status_code == 422
        assert "boom" in exc_info.value.detail  # str(exc): the reason, not the value
        assert "../../etc" not in exc_info.value.detail  # exc.value is never echoed
        repo_mock.update_checksums.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_sync_output_files_warning_omits_the_value(self, captured_records) -> None:
        """The backstop's WARNING (sync_output_files's new except clause) must
        log only str(exc), never exc.value -- the same PHI contract pinned for
        _render_output_path's WARNING by test_unsafe_placeholder_value_warning_
        omits_the_value. Without this pin, a future edit turning `{exc}` into
        `{exc.value}` at that log line would pass the rest of the suite."""
        record_mock = MagicMock()
        record_mock.id = 7
        record_mock.parent_record_id = None
        record_mock.record_type.file_registry = [
            FileDefinitionRead(name="seg", pattern="seg.nrrd", role=FileRole.OUTPUT)
        ]

        reader_mock = MagicMock()
        reader_mock.checksums = AsyncMock(
            side_effect=UnsafePathError(
                "placeholder {patient_id} resolved to a bare directory reference ('.' or '..')",
                value="SECRET_MRN_VALUE_2",
            )
        )

        repo_mock = AsyncMock()
        service = RecordService(repo_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch("clarinet.services.record_service.Files") as files_patched,
        ):
            patched.model_validate.return_value = record_mock
            files_patched.for_reader.return_value = reader_mock
            with pytest.raises(HTTPException):
                await service.sync_output_files(record_mock)

        warnings = [r for r in captured_records if r["level"].name == "WARNING"]
        assert len(warnings) == 1
        message = warnings[0]["message"]
        assert "SECRET_MRN_VALUE_2" not in message
        assert "record 7" in message

    @pytest.mark.asyncio
    async def test_submit_data_degrades_when_working_dirs_raise_anon_path_error(
        self,
    ) -> None:
        """Files.for_reader's own fallback retry can itself raise AnonPathError
        (facade.py:99-101 -- the retry is outside any try, so a second failure
        propagates): a not-yet-anonymized patient whose raw id is ".." fails
        the STRICT attempt for missing anon_id, then fails the FALLBACK
        attempt too, because _storage._safe_render (_storage.py:320-321)
        rejects a rendered ".." segment regardless of the fallback flag. This
        drives the REAL Files.for_reader / _resolver / _storage chain -- no
        stub -- so it is the only test that can see this failure mode.

        The pre-check must degrade to round 1's conservative "validate
        everything" rather than let AnonPathError escape as a 500, and the
        422 must still be reachable for the placeholder-bearing pattern this
        record's OUTPUT definition carries.
        """
        from clarinet.models.record import RecordRead as RealRecordRead

        output_fd = FileDefinitionRead(
            name="seg", pattern="seg_{patient_id}.nrrd", role=FileRole.OUTPUT
        )
        record = MagicMock()
        record.__class__ = RealRecordRead
        record.id = 7
        record.parent_record_id = None
        record.clarinet_storage_path = None
        record.patient_id = ".."
        # Not yet anonymized (anon_id=None) -- the STRICT attempt inside
        # Files.for_reader fails here first, triggering the fallback retry.
        record.patient = MagicMock(id="..", anon_id=None, auto_id=1)
        # Study/series ARE already anonymized, so they resolve cleanly on
        # both attempts -- isolates the failure to the patient segment.
        record.study = MagicMock(study_uid="1.2.3", anon_uid="1.2.3.9")
        record.study_uid = "1.2.3"
        record.series = MagicMock(
            series_uid="1.2.3.4", anon_uid="1.2.3.4.9", modality="CT", series_number=1
        )
        record.series_uid = "1.2.3.4"
        record.record_type = SimpleNamespace(
            name="test_type", level="SERIES", file_registry=[output_fd]
        )
        record.data = {}
        record.file_links = []
        record.status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = record
        repo_mock.update_data.return_value = (record, RecordStatus.pending)
        service = RecordService(repo_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock) as sync_mock,
        ):
            patched.model_validate.side_effect = lambda r: r
            with pytest.raises(HTTPException) as exc_info:
                await service.submit_data(7, {"field": "value"}, RecordStatus.finished)

        # The spec-mandated status for a placeholder-bearing pattern rejected
        # by the value guard -- not the 500 an escaped AnonPathError would
        # produce via the ConfigurationError handler.
        assert exc_info.value.status_code == 422
        repo_mock.update_data.assert_not_awaited()
        sync_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_update_data_fires_data_update_trigger(self) -> None:
        """Test update_data fires data-update trigger."""
        data = {"field": "value"}
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending
        old_status = RecordStatus.pending
        record_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.update_data.return_value = (record_mock, old_status)

        engine_mock = AsyncMock()

        service = RecordService(repo_mock, engine_mock)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = record_read_mock
            result, result_old_status = await service.update_data(1, data)

            repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=None)
            patched.model_validate.assert_called_once_with(record_mock)
            engine_mock.handle_record_data_update.assert_awaited_once_with(record_read_mock)
            assert result == record_mock
            assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_update_data_no_trigger_when_engine_none(self) -> None:
        """Test update_data does not fire trigger when engine is None."""
        data = {"field": "value"}
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending
        old_status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.update_data.return_value = (record_mock, old_status)

        service = RecordService(repo_mock, engine=None)

        result, result_old_status = await service.update_data(1, data)

        repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=None)
        assert result == record_mock
        assert result_old_status == old_status

    @pytest.mark.asyncio
    async def test_update_data_transfers_ownership_for_shared_type(self) -> None:
        """Editing a shared record owned by another user threads reassign_to."""
        actor = uuid4()
        data = {"field": "value"}
        fetched = MagicMock()
        fetched.record_type.shared_editing = True
        fetched.user_id = uuid4()  # owned by someone else
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = fetched
        repo_mock.update_data.return_value = (record_mock, RecordStatus.pending)
        service = RecordService(repo_mock, AsyncMock())
        # Superuser acting_user skips ensure_record_editable; the transfer branch
        # is independent of superuser status.
        acting_user = SimpleNamespace(is_superuser=True, id=actor)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = MagicMock()
            await service.update_data(1, data, acting_user=acting_user, actor_id=actor)

        repo_mock.get_with_relations.assert_awaited_once_with(1)
        repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=actor)

    @pytest.mark.asyncio
    async def test_update_data_no_transfer_for_system_call(self) -> None:
        """acting_user=None (system/worker) never fetches or transfers."""
        data = {"field": "value"}
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.update_data.return_value = (record_mock, RecordStatus.pending)
        service = RecordService(repo_mock, AsyncMock())

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = MagicMock()
            await service.update_data(1, data)

        repo_mock.get_with_relations.assert_not_awaited()
        repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=None)

    @pytest.mark.asyncio
    async def test_update_data_no_transfer_when_already_owner(self) -> None:
        """No transfer (or reassign) when the editor already owns the record."""
        actor = uuid4()
        data = {"field": "value"}
        fetched = MagicMock()
        fetched.record_type.shared_editing = True
        fetched.user_id = actor  # already the owner
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = fetched
        repo_mock.update_data.return_value = (record_mock, RecordStatus.pending)
        service = RecordService(repo_mock, AsyncMock())
        acting_user = SimpleNamespace(is_superuser=True, id=actor)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = MagicMock()
            await service.update_data(1, data, acting_user=acting_user, actor_id=actor)

        repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=None)

    @pytest.mark.asyncio
    async def test_submit_data_transfers_ownership_for_shared_type(self) -> None:
        """Re-submitting a shared record owned by another user threads reassign_to."""
        actor = uuid4()
        data = {"field": "value"}
        check = MagicMock()
        check.user_id = uuid4()  # owned by someone else
        check.record_type.shared_editing = True
        record_mock = MagicMock()
        record_mock.status = RecordStatus.finished

        repo_mock = AsyncMock()
        repo_mock.get_with_record_type.return_value = check
        repo_mock.update_data.return_value = (record_mock, RecordStatus.inwork)
        service = RecordService(repo_mock, AsyncMock())

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock),
        ):
            patched.model_validate.return_value = MagicMock()
            await service.submit_data(1, data, RecordStatus.finished, user_id=actor, actor_id=actor)

        # Transfer branch must NOT go through ensure_user_assigned
        repo_mock.ensure_user_assigned.assert_not_awaited()
        repo_mock.update_data.assert_awaited_once_with(
            1, data, new_status=RecordStatus.finished, reassign_to=actor
        )

    @pytest.mark.asyncio
    async def test_update_data_no_transfer_for_service_token(self) -> None:
        """Service-token writes (acting_user present, actor_id=None) must not transfer ownership."""
        admin_id = uuid4()
        other_owner = uuid4()
        data = {"field": "value"}
        fetched = MagicMock()
        fetched.record_type.shared_editing = True
        fetched.user_id = other_owner  # owned by someone else
        record_mock = MagicMock()
        record_mock.status = RecordStatus.pending

        repo_mock = AsyncMock()
        repo_mock.get_with_relations.return_value = fetched
        repo_mock.update_data.return_value = (record_mock, RecordStatus.pending)
        service = RecordService(repo_mock, AsyncMock())
        acting_user = SimpleNamespace(is_superuser=True, id=admin_id)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = MagicMock()
            await service.update_data(1, data, acting_user=acting_user, actor_id=None)

        repo_mock.update_data.assert_awaited_once_with(1, data, reassign_to=None)

    @pytest.mark.asyncio
    async def test_submit_data_no_transfer_for_service_token(self) -> None:
        """Service-token submits (user_id present, actor_id=None) must not transfer ownership."""
        admin_id = uuid4()
        other_owner = uuid4()
        data = {"field": "value"}
        check = MagicMock()
        check.user_id = other_owner  # owned by someone else
        check.record_type.shared_editing = True
        record_mock = MagicMock()
        record_mock.status = RecordStatus.finished

        repo_mock = AsyncMock()
        repo_mock.get_with_record_type.return_value = check
        repo_mock.update_data.return_value = (record_mock, RecordStatus.inwork)
        service = RecordService(repo_mock, AsyncMock())

        with (
            patch("clarinet.services.record_service.RecordRead") as patched,
            patch.object(service, "sync_output_files", new_callable=AsyncMock),
        ):
            patched.model_validate.return_value = MagicMock()
            await service.submit_data(
                1, data, RecordStatus.finished, user_id=admin_id, actor_id=None
            )

        repo_mock.update_data.assert_awaited_once_with(
            1, data, new_status=RecordStatus.finished, reassign_to=None
        )

    @pytest.mark.asyncio
    async def test_notify_file_change_fires_file_change_trigger(self) -> None:
        """Test notify_file_change fires file-change trigger."""
        record_mock = MagicMock()
        record_read_mock = MagicMock()

        engine_mock = AsyncMock()
        repo_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.return_value = record_read_mock
            await service.notify_file_change(record_mock)

            patched.model_validate.assert_called_once_with(record_mock)
            engine_mock.handle_record_file_change.assert_awaited_once_with(record_read_mock)

    @pytest.mark.asyncio
    async def test_notify_file_change_no_trigger_when_engine_none(self) -> None:
        """Test notify_file_change does not fire trigger when engine is None."""
        record_mock = MagicMock()
        repo_mock = AsyncMock()
        service = RecordService(repo_mock, engine=None)

        await service.notify_file_change(record_mock)

    @pytest.mark.asyncio
    async def test_bulk_update_status_fires_per_record_triggers(self) -> None:
        """Test bulk_update_status fires triggers only for changed records."""
        record1_mock = MagicMock()
        record1_mock.id = 1
        record1_mock.status = RecordStatus.pending

        record2_mock = MagicMock()
        record2_mock.id = 2
        record2_mock.status = RecordStatus.pending

        record3_mock = MagicMock()
        record3_mock.id = 3
        record3_mock.status = RecordStatus.inwork  # Already in target status

        updated_record1 = MagicMock()
        updated_record1.status = RecordStatus.inwork

        updated_record2 = MagicMock()
        updated_record2.status = RecordStatus.inwork

        record_read1_mock = MagicMock()
        record_read2_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.get_optional.side_effect = [record1_mock, record2_mock, record3_mock]
        repo_mock.get_with_relations.side_effect = [updated_record1, updated_record2]

        engine_mock = AsyncMock()

        service = RecordService(repo_mock, engine_mock)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            patched.model_validate.side_effect = [record_read1_mock, record_read2_mock]
            await service.bulk_update_status([1, 2, 3], RecordStatus.inwork)

            repo_mock.bulk_update_status.assert_awaited_once_with([1, 2, 3], RecordStatus.inwork)
            assert repo_mock.get_with_relations.await_count == 2
            repo_mock.get_with_relations.assert_any_await(1)
            repo_mock.get_with_relations.assert_any_await(2)
            assert engine_mock.handle_record_status_change.await_count == 2
            engine_mock.handle_record_status_change.assert_any_await(
                record_read1_mock, RecordStatus.pending
            )
            engine_mock.handle_record_status_change.assert_any_await(
                record_read2_mock, RecordStatus.pending
            )

    @pytest.mark.asyncio
    async def test_bulk_update_status_no_trigger_when_engine_none(self) -> None:
        """Test bulk_update_status does not fire triggers when engine is None."""
        record1_mock = MagicMock()
        record1_mock.id = 1
        record1_mock.status = RecordStatus.pending

        updated_record1 = MagicMock()
        updated_record1.status = RecordStatus.inwork

        repo_mock = AsyncMock()
        repo_mock.get_optional.return_value = record1_mock
        repo_mock.get_with_relations.return_value = updated_record1

        service = RecordService(repo_mock, engine=None)

        with patch("clarinet.services.record_service.RecordRead") as patched:
            await service.bulk_update_status([1], RecordStatus.inwork)

            repo_mock.bulk_update_status.assert_awaited_once_with([1], RecordStatus.inwork)
            repo_mock.get_optional.assert_awaited_once_with(1)
            repo_mock.get_with_relations.assert_awaited_once_with(1)
            patched.model_validate.assert_not_called()

    @pytest.mark.asyncio
    async def test_notify_file_updates_fires_per_file_triggers(self) -> None:
        """Test notify_file_updates fires per-file triggers."""
        patient_id = "PAT_001"
        changed_files = ["file1.txt", "file2.txt", "file3.txt"]

        engine_mock = AsyncMock()
        repo_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        await service.notify_file_updates(patient_id, changed_files)

        assert engine_mock.handle_file_update.await_count == 3
        engine_mock.handle_file_update.assert_any_await("file1.txt", patient_id, source_record=None)
        engine_mock.handle_file_update.assert_any_await("file2.txt", patient_id, source_record=None)
        engine_mock.handle_file_update.assert_any_await("file3.txt", patient_id, source_record=None)

    @pytest.mark.asyncio
    async def test_notify_file_updates_no_trigger_when_engine_none(self) -> None:
        """Test notify_file_updates does not fire triggers when engine is None."""
        patient_id = "PAT_001"
        changed_files = ["file1.txt", "file2.txt"]

        repo_mock = AsyncMock()
        service = RecordService(repo_mock, engine=None)

        await service.notify_file_updates(patient_id, changed_files)


class TestCreateRecord:
    """Test RecordService.create_record fires RecordFlow triggers."""

    @pytest.mark.asyncio
    async def test_create_record_no_files_fires_trigger(self) -> None:
        """create_record fires status-change trigger with old_status=None."""
        record_mock = MagicMock()
        record_mock.id = 1
        record_mock.parent_record_id = None
        record_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.create_with_relations.return_value = record_mock

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.return_value = record_read_mock
            patched_vrf.return_value = None  # no input files defined

            result = await service.create_record(record_mock)

            repo_mock.create_with_relations.assert_awaited_once_with(record_mock)
            patched_vrf.assert_awaited_once_with(record_read_mock, parent=None)
            engine_mock.handle_record_status_change.assert_awaited_once_with(record_read_mock, None)
            assert result == record_mock

    @pytest.mark.asyncio
    async def test_create_record_valid_files_sets_files(self) -> None:
        """create_record sets matched files when validation passes."""
        record_mock = MagicMock()
        record_mock.id = 1
        record_mock.parent_record_id = None
        refreshed_mock = MagicMock()
        record_read_mock = MagicMock()
        refreshed_read_mock = MagicMock()

        file_result_mock = MagicMock()
        file_result_mock.valid = True
        file_result_mock.matched_files = {"input": "file.nii.gz"}

        repo_mock = AsyncMock()
        repo_mock.create_with_relations.return_value = record_mock
        repo_mock.get_with_relations.return_value = refreshed_mock

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.side_effect = [record_read_mock, refreshed_read_mock]
            patched_vrf.return_value = file_result_mock

            result = await service.create_record(record_mock)

            repo_mock.set_files.assert_awaited_once_with(record_mock, {"input": "file.nii.gz"})
            repo_mock.get_with_relations.assert_awaited_once()
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                refreshed_read_mock, None
            )
            assert result == refreshed_mock

    @pytest.mark.asyncio
    async def test_create_record_missing_files_blocks(self) -> None:
        """create_record sets blocked status when required files are missing."""
        record_mock = MagicMock()
        record_mock.id = 1
        record_mock.parent_record_id = None
        blocked_mock = MagicMock()
        blocked_mock.status = RecordStatus.blocked
        record_read_mock = MagicMock()
        blocked_read_mock = MagicMock()

        file_result_mock = MagicMock()
        file_result_mock.valid = False
        file_result_mock.matched_files = {}

        repo_mock = AsyncMock()
        repo_mock.create_with_relations.return_value = record_mock
        repo_mock.update_status.return_value = (blocked_mock, RecordStatus.pending)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.side_effect = [record_read_mock, blocked_read_mock]
            patched_vrf.return_value = file_result_mock

            result = await service.create_record(record_mock)

            repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.blocked)
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                blocked_read_mock, None
            )
            assert result == blocked_mock

    @pytest.mark.asyncio
    async def test_create_record_preparing_skips_auto_block(self) -> None:
        """create_record keeps preparing status even when required files are missing."""
        record_mock = MagicMock()
        record_mock.id = 1
        record_mock.parent_record_id = None
        record_mock.status = RecordStatus.preparing
        record_read_mock = MagicMock()

        file_result_mock = MagicMock()
        file_result_mock.valid = False
        file_result_mock.matched_files = {}

        repo_mock = AsyncMock()
        repo_mock.create_with_relations.return_value = record_mock

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.return_value = record_read_mock
            patched_vrf.return_value = file_result_mock

            result = await service.create_record(record_mock)

            repo_mock.update_status.assert_not_awaited()
            engine_mock.handle_record_status_change.assert_awaited_once_with(record_read_mock, None)
            assert result == record_mock

    @pytest.mark.asyncio
    async def test_create_record_no_trigger_when_engine_none(self) -> None:
        """create_record does not fire trigger when engine is None."""
        record_mock = MagicMock()
        record_mock.id = 1
        record_mock.parent_record_id = None

        repo_mock = AsyncMock()
        repo_mock.create_with_relations.return_value = record_mock

        service = RecordService(repo_mock, engine=None)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.return_value = MagicMock()
            patched_vrf.return_value = None

            result = await service.create_record(record_mock)

            repo_mock.create_with_relations.assert_awaited_once_with(record_mock)
            assert result == record_mock


class TestPreparingExit:
    """Test exit rules for ``preparing``: pre-write re-validation, rejected targets."""

    @staticmethod
    def _preparing_mock() -> MagicMock:
        prep_mock = MagicMock()
        prep_mock.id = 1
        prep_mock.parent_record_id = None
        prep_mock.status = RecordStatus.preparing
        return prep_mock

    @pytest.mark.asyncio
    async def test_valid_files_sets_files_and_stays_pending(self) -> None:
        """preparing → pending with valid matched files registers links, stays pending."""
        prep_mock = self._preparing_mock()
        pending_mock = MagicMock()
        pending_mock.status = RecordStatus.pending
        refreshed_mock = MagicMock()
        refreshed_mock.status = RecordStatus.pending
        prep_read_mock = MagicMock()
        refreshed_read_mock = MagicMock()

        file_result_mock = MagicMock()
        file_result_mock.valid = True
        file_result_mock.matched_files = {"input": "file.nii.gz"}

        repo_mock = AsyncMock()
        repo_mock.get.return_value = prep_mock
        repo_mock.get_with_relations.side_effect = [prep_mock, refreshed_mock]
        repo_mock.update_status.return_value = (pending_mock, RecordStatus.preparing)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.side_effect = [prep_read_mock, refreshed_read_mock]
            patched_vrf.return_value = file_result_mock

            result, old_status = await service.update_status(1, RecordStatus.pending)

            repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.pending)
            patched_vrf.assert_awaited_once_with(prep_read_mock, parent=None)
            repo_mock.set_files.assert_awaited_once_with(pending_mock, {"input": "file.nii.gz"})
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                refreshed_read_mock, RecordStatus.preparing
            )
            assert result == refreshed_mock
            assert old_status == RecordStatus.preparing

    @pytest.mark.asyncio
    async def test_invalid_files_lands_in_blocked(self) -> None:
        """preparing → pending with invalid files writes blocked once; trigger fires once."""
        prep_mock = self._preparing_mock()
        blocked_mock = MagicMock()
        blocked_mock.status = RecordStatus.blocked
        prep_read_mock = MagicMock()
        blocked_read_mock = MagicMock()

        file_result_mock = MagicMock()
        file_result_mock.valid = False
        file_result_mock.matched_files = {}

        repo_mock = AsyncMock()
        repo_mock.get.return_value = prep_mock
        repo_mock.get_with_relations.return_value = prep_mock
        repo_mock.update_status.return_value = (blocked_mock, RecordStatus.preparing)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.side_effect = [prep_read_mock, blocked_read_mock]
            patched_vrf.return_value = file_result_mock

            result, old_status = await service.update_status(1, RecordStatus.pending)

            # Single status write — the record is never observable as pending
            repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.blocked)
            repo_mock.set_files.assert_not_awaited()
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                blocked_read_mock, RecordStatus.preparing
            )
            assert result == blocked_mock
            assert old_status == RecordStatus.preparing

    @pytest.mark.asyncio
    async def test_no_file_registry_stays_pending(self) -> None:
        """preparing → pending without a file registry stays pending."""
        prep_mock = self._preparing_mock()
        pending_mock = MagicMock()
        pending_mock.status = RecordStatus.pending
        prep_read_mock = MagicMock()
        pending_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.get.return_value = prep_mock
        repo_mock.get_with_relations.return_value = prep_mock
        repo_mock.update_status.return_value = (pending_mock, RecordStatus.preparing)

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch("clarinet.services.record_service.validate_record_files") as patched_vrf,
        ):
            patched_read.model_validate.side_effect = [prep_read_mock, pending_read_mock]
            patched_vrf.return_value = None  # no input files defined

            result, old_status = await service.update_status(1, RecordStatus.pending)

            repo_mock.update_status.assert_awaited_once_with(1, RecordStatus.pending)
            repo_mock.set_files.assert_not_awaited()
            engine_mock.handle_record_status_change.assert_awaited_once_with(
                pending_read_mock, RecordStatus.preparing
            )
            assert result == pending_mock
            assert old_status == RecordStatus.preparing

    @pytest.mark.asyncio
    async def test_preparing_to_inwork_rejected(self) -> None:
        """Direct preparing → inwork is rejected before any status write."""
        prep_mock = self._preparing_mock()

        repo_mock = AsyncMock()
        repo_mock.get.return_value = prep_mock

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with pytest.raises(BusinessRuleViolationError):
            await service.update_status(1, RecordStatus.inwork)

        repo_mock.update_status.assert_not_awaited()
        engine_mock.handle_record_status_change.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_bulk_update_routes_preparing_through_single_path(self) -> None:
        """bulk_update_status sends preparing records through update_status."""
        plain_mock = MagicMock()
        plain_mock.status = RecordStatus.pause
        prep_mock = self._preparing_mock()
        updated_read_mock = MagicMock()

        repo_mock = AsyncMock()
        repo_mock.get_optional.side_effect = [plain_mock, prep_mock]

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with (
            patch("clarinet.services.record_service.RecordRead") as patched_read,
            patch.object(service, "update_status", new_callable=AsyncMock) as single_mock,
        ):
            patched_read.model_validate.return_value = updated_read_mock

            await service.bulk_update_status([1, 2], RecordStatus.pending)

            repo_mock.bulk_update_status.assert_awaited_once_with([1], RecordStatus.pending)
            single_mock.assert_awaited_once_with(2, RecordStatus.pending, acting_user=None)

    @pytest.mark.asyncio
    async def test_bulk_update_preparing_to_inwork_rejected_before_mutation(self) -> None:
        """bulk preparing → inwork raises before any status is mutated."""
        plain_mock = MagicMock()
        plain_mock.status = RecordStatus.pending
        prep_mock = self._preparing_mock()

        repo_mock = AsyncMock()
        repo_mock.get_optional.side_effect = [plain_mock, prep_mock]

        engine_mock = AsyncMock()
        service = RecordService(repo_mock, engine_mock)

        with pytest.raises(BusinessRuleViolationError):
            await service.bulk_update_status([1, 2], RecordStatus.inwork)

        repo_mock.bulk_update_status.assert_not_awaited()
        engine_mock.handle_record_status_change.assert_not_awaited()


class TestStudyServiceEntityTriggers:
    """Test StudyService entity creation fires RecordFlow triggers."""

    @pytest.mark.asyncio
    async def test_create_patient_fires_entity_created_trigger(self) -> None:
        """Test create_patient commits and fires entity-created trigger."""
        patient_data = {"id": "PAT_001", "name": "Test Patient"}
        patient_mock = MagicMock()
        patient_mock.id = "PAT_001"

        patient_repo_mock = AsyncMock()
        patient_repo_mock.find_by_id.return_value = None
        patient_repo_mock.create.return_value = patient_mock

        study_repo_mock = AsyncMock()
        series_repo_mock = AsyncMock()

        engine_mock = MagicMock()
        engine_mock.handle_entity_created = MagicMock()
        engine_mock.fire = MagicMock()

        service = StudyService(
            study_repo_mock, patient_repo_mock, series_repo_mock, engine=engine_mock
        )

        result = await service.create_patient(patient_data)

        patient_repo_mock.find_by_id.assert_awaited_once_with("PAT_001")
        patient_repo_mock.create.assert_awaited_once()
        study_repo_mock.session.commit.assert_awaited_once()
        engine_mock.handle_entity_created.assert_called_once_with("patient", "PAT_001")
        engine_mock.fire.assert_called_once()
        assert result == patient_mock

    @pytest.mark.asyncio
    async def test_create_patient_no_trigger_when_engine_none(self) -> None:
        """Test create_patient does not fire trigger when engine is None."""
        patient_data = {"id": "PAT_001", "name": "Test Patient"}
        patient_mock = MagicMock()
        patient_mock.id = "PAT_001"

        patient_repo_mock = AsyncMock()
        patient_repo_mock.find_by_id.return_value = None
        patient_repo_mock.create.return_value = patient_mock

        study_repo_mock = AsyncMock()
        series_repo_mock = AsyncMock()

        service = StudyService(study_repo_mock, patient_repo_mock, series_repo_mock, engine=None)

        result = await service.create_patient(patient_data)

        patient_repo_mock.find_by_id.assert_awaited_once_with("PAT_001")
        patient_repo_mock.create.assert_awaited_once()
        assert result == patient_mock

    @pytest.mark.asyncio
    async def test_create_study_fires_entity_created_trigger(self) -> None:
        """Test create_study commits and fires entity-created trigger."""
        study_data = {
            "study_uid": "1.2.3.4",
            "patient_id": "PAT_001",
            "study_date": "20240101",
        }
        patient_mock = MagicMock()
        patient_mock.id = "PAT_001"

        study_mock = MagicMock()
        study_mock.study_uid = "1.2.3.4"
        study_mock.patient_id = "PAT_001"

        patient_repo_mock = AsyncMock()
        patient_repo_mock.get.return_value = patient_mock

        study_repo_mock = AsyncMock()
        study_repo_mock.exists.return_value = False
        study_repo_mock.create.return_value = study_mock

        series_repo_mock = AsyncMock()

        engine_mock = MagicMock()
        engine_mock.handle_entity_created = MagicMock()
        engine_mock.fire = MagicMock()

        service = StudyService(
            study_repo_mock, patient_repo_mock, series_repo_mock, engine=engine_mock
        )

        result = await service.create_study(study_data)

        patient_repo_mock.get.assert_awaited_once_with("PAT_001")
        study_repo_mock.exists.assert_awaited_once_with(study_uid="1.2.3.4")
        study_repo_mock.create.assert_awaited_once()
        study_repo_mock.session.commit.assert_awaited_once()
        engine_mock.handle_entity_created.assert_called_once_with("study", "PAT_001", "1.2.3.4")
        engine_mock.fire.assert_called_once()
        assert result == study_mock

    @pytest.mark.asyncio
    async def test_create_study_no_trigger_when_engine_none(self) -> None:
        """Test create_study does not fire trigger when engine is None."""
        study_data = {
            "study_uid": "1.2.3.4",
            "patient_id": "PAT_001",
            "study_date": "20240101",
        }
        patient_mock = MagicMock()
        patient_mock.id = "PAT_001"

        study_mock = MagicMock()
        study_mock.study_uid = "1.2.3.4"
        study_mock.patient_id = "PAT_001"

        patient_repo_mock = AsyncMock()
        patient_repo_mock.get.return_value = patient_mock

        study_repo_mock = AsyncMock()
        study_repo_mock.exists.return_value = False
        study_repo_mock.create.return_value = study_mock

        series_repo_mock = AsyncMock()

        service = StudyService(study_repo_mock, patient_repo_mock, series_repo_mock, engine=None)

        result = await service.create_study(study_data)

        patient_repo_mock.get.assert_awaited_once_with("PAT_001")
        study_repo_mock.exists.assert_awaited_once_with(study_uid="1.2.3.4")
        study_repo_mock.create.assert_awaited_once()
        assert result == study_mock

    @pytest.mark.asyncio
    async def test_create_series_fires_entity_created_trigger(self) -> None:
        """Test create_series commits and fires entity-created trigger."""
        series_data = {
            "series_uid": "1.2.3.4.5",
            "study_uid": "1.2.3.4",
            "series_number": 1,
        }
        study_mock = MagicMock()
        study_mock.study_uid = "1.2.3.4"
        study_mock.patient_id = "PAT_001"

        series_mock = MagicMock()
        series_mock.series_uid = "1.2.3.4.5"
        series_mock.study_uid = "1.2.3.4"

        patient_repo_mock = AsyncMock()

        study_repo_mock = AsyncMock()
        study_repo_mock.get.return_value = study_mock

        series_repo_mock = AsyncMock()
        series_repo_mock.exists.return_value = False
        series_repo_mock.create_with_relations.return_value = series_mock

        engine_mock = MagicMock()
        engine_mock.handle_entity_created = MagicMock()
        engine_mock.fire = MagicMock()

        service = StudyService(
            study_repo_mock, patient_repo_mock, series_repo_mock, engine=engine_mock
        )

        result = await service.create_series(series_data)

        study_repo_mock.get.assert_awaited_once_with("1.2.3.4")
        series_repo_mock.exists.assert_awaited_once_with(series_uid="1.2.3.4.5")
        series_repo_mock.create_with_relations.assert_awaited_once()
        study_repo_mock.session.commit.assert_awaited_once()
        engine_mock.handle_entity_created.assert_called_once_with(
            "series", "PAT_001", "1.2.3.4", "1.2.3.4.5"
        )
        engine_mock.fire.assert_called_once()
        assert result == series_mock

    @pytest.mark.asyncio
    async def test_entity_trigger_commits_before_fire(self) -> None:
        """Entity triggers must commit session before firing background task.

        Regression: engine.fire() ran before commit, causing FK violation
        when the background task tried to create a record referencing
        an uncommitted entity.
        """
        study_data = {
            "study_uid": "1.2.3.4",
            "patient_id": "PAT_001",
            "study_date": "20240101",
        }
        patient_mock = MagicMock()
        patient_mock.id = "PAT_001"

        study_mock = MagicMock()
        study_mock.study_uid = "1.2.3.4"
        study_mock.patient_id = "PAT_001"

        patient_repo_mock = AsyncMock()
        patient_repo_mock.get.return_value = patient_mock

        study_repo_mock = AsyncMock()
        study_repo_mock.exists.return_value = False
        study_repo_mock.create.return_value = study_mock

        series_repo_mock = AsyncMock()

        engine_mock = MagicMock()
        engine_mock.handle_entity_created = MagicMock()

        call_order: list[str] = []
        original_commit = study_repo_mock.session.commit

        async def tracking_commit() -> None:
            call_order.append("commit")
            await original_commit()

        engine_mock.fire = lambda coro: call_order.append("fire")
        study_repo_mock.session.commit = tracking_commit

        service = StudyService(
            study_repo_mock, patient_repo_mock, series_repo_mock, engine=engine_mock
        )

        await service.create_study(study_data)

        assert call_order == ["commit", "fire"]

    @pytest.mark.asyncio
    async def test_create_series_no_trigger_when_engine_none(self) -> None:
        """Test create_series does not fire trigger when engine is None."""
        series_data = {
            "series_uid": "1.2.3.4.5",
            "study_uid": "1.2.3.4",
            "series_number": 1,
        }
        study_mock = MagicMock()
        study_mock.study_uid = "1.2.3.4"
        study_mock.patient_id = "PAT_001"

        series_mock = MagicMock()
        series_mock.series_uid = "1.2.3.4.5"
        series_mock.study_uid = "1.2.3.4"

        patient_repo_mock = AsyncMock()

        study_repo_mock = AsyncMock()
        study_repo_mock.get.return_value = study_mock

        series_repo_mock = AsyncMock()
        series_repo_mock.exists.return_value = False
        series_repo_mock.create_with_relations.return_value = series_mock

        service = StudyService(study_repo_mock, patient_repo_mock, series_repo_mock, engine=None)

        result = await service.create_series(series_data)

        study_repo_mock.get.assert_awaited_once_with("1.2.3.4")
        series_repo_mock.exists.assert_awaited_once_with(series_uid="1.2.3.4.5")
        series_repo_mock.create_with_relations.assert_awaited_once()
        assert result == series_mock


def _record_read_stub(
    file_registry: list[FileDefinitionRead],
    file_links: list[RecordFileLinkRead],
    *,
    level: str = "SERIES",
    **fields: object,
) -> SimpleNamespace:
    """Duck-typed RecordRead stub for _missing_output_links / _stored_checksums tests.

    Provides the minimal duck-typed interface that ``Files.render_for`` (and the
    underlying ``_patterns.fields_from``) requires: ``record_type.name``,
    ``record_type.file_registry``, and all scalar pattern fields.
    ``record_type.level`` (default ``"SERIES"``) is read by
    ``RecordService._validate_output_paths`` to resolve a definition's default
    working-dir level; unused by ``_missing_output_links``/``_stored_checksums``.
    """
    return SimpleNamespace(
        record_type=SimpleNamespace(name="test_type", file_registry=file_registry, level=level),
        file_links=file_links,
        # fields_from accesses record.id / record.parent_record_id directly; callers override
        **{"id": None, "parent_record_id": None, **fields},
    )


@pytest.fixture
def captured_records():
    """Capture every loguru record emitted during the test as raw dicts.

    Loguru records never reach pytest's `caplog` (that captures the stdlib
    `logging` module only) — mirrors the idiom in tests/test_auth_logging.py.
    """
    records: list[dict] = []
    sink_id = logger.add(lambda msg: records.append(msg.record), level="DEBUG")
    yield records
    logger.remove(sink_id)


class TestMissingOutputLinks:
    """Derivation of missing OUTPUT file links from computed checksums."""

    def test_creates_link_for_unlinked_output(self) -> None:
        record = _record_read_stub(
            [FileDefinitionRead(name="output_mask", pattern="mask.nii.gz", role=FileRole.OUTPUT)],
            [],
        )

        result = _missing_output_links(record, {"output_mask": "abc123"})

        assert result == {"output_mask": "mask.nii.gz"}

    def test_resolves_pattern_placeholders(self) -> None:
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=7,
        )

        result = _missing_output_links(record, {"seg": "abc123"})

        assert result == {"seg": "seg_7.nrrd"}

    def test_resolves_placeholder_from_parent_fallback(self) -> None:
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{user_id}.nrrd", role=FileRole.OUTPUT)],
            [],
        )
        parent = _record_read_stub([], [], user_id="u42")

        result = _missing_output_links(record, {"seg": "abc123"}, parent)

        assert result == {"seg": "seg_u42.nrrd"}

    def test_unresolved_placeholder_stays_empty(self) -> None:
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{user_id}.nrrd", role=FileRole.OUTPUT)],
            [],
        )

        result = _missing_output_links(record, {"seg": "abc123"})

        assert result == {"seg": "seg_.nrrd"}

    def test_no_anon_uid_does_not_raise(self) -> None:
        """Files.render_for must not raise AnonPathError on a pre-anon record.

        Regression: _missing_output_links used Files(record, parent=parent).render()
        which eagerly built working_dirs and raised AnonPathError when the record
        had no anon_uid. render_for bypasses dir-building entirely.
        """
        from clarinet.files import Files

        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=42,
        )
        # No anon_uid / anon_patient_id on the stub — simulates pre-anon record.
        result = Files.render_for(record, "seg_{id}.nrrd")
        assert result == "seg_42.nrrd"

        # Also confirm _missing_output_links doesn't raise with the same stub.
        missing = _missing_output_links(record, {"seg": "abc123"})
        assert missing == {"seg": "seg_42.nrrd"}

    def test_collection_takes_first_sorted_file(self) -> None:
        record = _record_read_stub(
            [
                FileDefinitionRead(
                    name="masks", pattern="mask_{id}.nii", role=FileRole.OUTPUT, multiple=True
                )
            ],
            [],
        )

        # Collection keys ("masks:b.nii") make collection_file truthy — render is never called.
        result = _missing_output_links(record, {"masks:b.nii": "1", "masks:a.nii": "2"})

        assert result == {"masks": "a.nii"}

    def test_skips_linked_and_non_output_definitions(self) -> None:
        record = _record_read_stub(
            [
                FileDefinitionRead(name="output_mask", pattern="mask.nii.gz", role=FileRole.OUTPUT),
                FileDefinitionRead(name="input_nifti", pattern="scan.nii.gz", role=FileRole.INPUT),
            ],
            [RecordFileLinkRead(name="output_mask", filename="mask.nii.gz", checksum="old")],
        )

        # Both entries are skipped before render is called: output_mask is already linked,
        # input_nifti has INPUT role — render is never invoked.
        result = _missing_output_links(record, {"output_mask": "abc123", "input_nifti": "def456"})

        assert result == {}

    def test_empty_checksums(self) -> None:
        record = _record_read_stub(
            [FileDefinitionRead(name="output_mask", pattern="mask.nii.gz", role=FileRole.OUTPUT)],
            [],
        )

        assert _missing_output_links(record, {}) == {}

    def test_unsafe_placeholder_value_returns_422(self) -> None:
        """An unsafely-rendering OUTPUT pattern yields a 422, not a 500 — the one
        place an UnsafePathError becomes an HTTPException is the record-submit path.
        {patient_id} is used (not {data.*}) because FileDefinitionRead's own
        pattern validator now rejects {data.*} patterns at construction time;
        the duck-typed stub still lets patient_id carry an unsafe value the
        real Patient regex would never allow, which is exactly the runtime
        case the guard exists for.
        """
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{patient_id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=7,
            patient_id="SECRET_MRN_VALUE/../escape",
        )

        with pytest.raises(HTTPException) as exc_info:
            _missing_output_links(record, {"seg": "abc123"})

        assert exc_info.value.status_code == 422
        assert "seg" in exc_info.value.detail  # the file definition is named

    def test_unsafe_placeholder_value_422_omits_the_value(self) -> None:
        """The 422 body must not echo the offending value back to the caller.

        The echo was justified on the grounds that the submitter produced the
        value. With {data.*} banned from *patterns* they did not: fields_from
        still exposes a `data` key, but no pattern may reference it, so every
        name a pattern can interpolate is a stored record attribute. Three of
        those — patient_id, study_uid, series_uid — are what api/masking.py may
        withhold from a non-superuser once the patient is anonymized, while the
        render runs against the raw value. This helper also serves check-files,
        where nothing was submitted at all.
        """
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{patient_id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=7,
            patient_id="SECRET_MRN_VALUE/../escape",
        )

        with pytest.raises(HTTPException) as exc_info:
            _missing_output_links(record, {"seg": "abc123"})

        assert "SECRET_MRN_VALUE" not in exc_info.value.detail

    def test_unsafe_placeholder_value_warning_omits_the_value(self, captured_records) -> None:
        """record.data may carry PHI — the WARNING must name the record and the
        file definition without ever repeating the offending value."""
        record = _record_read_stub(
            [FileDefinitionRead(name="seg", pattern="seg_{patient_id}.nrrd", role=FileRole.OUTPUT)],
            [],
            id=7,
            patient_id="SECRET_MRN_VALUE/../escape",
        )

        with pytest.raises(HTTPException):
            _missing_output_links(record, {"seg": "abc123"})

        warnings = [r for r in captured_records if r["level"].name == "WARNING"]
        assert len(warnings) == 1
        message = warnings[0]["message"]
        assert "SECRET_MRN_VALUE" not in message
        assert "record 7" in message
        assert "'seg'" in message
        assert "patient_id" in message


class TestStoredChecksums:
    """Stored link checksums are keyed to match compute_checksums output."""

    def test_emits_both_singular_and_collection_keys(self) -> None:
        record = _record_read_stub(
            [],
            [RecordFileLinkRead(name="masks", filename="a.nii", checksum="X")],
        )

        assert _stored_checksums(record) == {"masks": "X", "masks:a.nii": "X"}

    def test_skips_links_without_checksum(self) -> None:
        record = _record_read_stub(
            [],
            [RecordFileLinkRead(name="masks", filename="a.nii")],
        )

        assert _stored_checksums(record) == {}
