"""Unit tests for PipelineTaskRunRepository and audit client serialization."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from clarinet.models.pipeline_task_run import (
    PipelineTaskRunCreate,
    PipelineTaskRunFind,
    PipelineTaskRunUpdate,
)
from clarinet.repositories.pipeline_task_run_repository import PipelineTaskRunRepository
from tests.utils.factories import make_patient, next_auto_id


def _make_create(
    task_id: str = "abc-123",
    task_name: str = "test_task",
    record_id: int | None = None,
) -> PipelineTaskRunCreate:
    return PipelineTaskRunCreate(
        id=task_id,
        task_name=task_name,
        queue="clarinet.default",
        record_id=record_id,
        started_at=datetime.now(UTC),
    )


class TestPipelineTaskRunRepository:
    @pytest.mark.asyncio
    async def test_upsert_start_creates_run(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        run = await repo.upsert_start(_make_create("tid-1"))
        assert run.id == "tid-1"
        assert run.status == "running"
        assert run.finished_at is None
        assert run.created_at is not None

    @pytest.mark.asyncio
    async def test_upsert_start_idempotent(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        first = await repo.upsert_start(_make_create("tid-dup"))
        second = await repo.upsert_start(_make_create("tid-dup", task_name="different_name"))
        assert first.id == second.id
        assert second.task_name == "test_task"  # original preserved

    @pytest.mark.asyncio
    async def test_finish_updates_status(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-2"))
        update = PipelineTaskRunUpdate(
            status="succeeded",
            finished_at=datetime.now(UTC),
            execution_time=1.5,
            result={"score": 0.9},
        )
        run = await repo.finish("tid-2", update)
        assert run is not None
        assert run.status == "succeeded"
        assert run.execution_time == pytest.approx(1.5)
        assert run.result == {"score": 0.9}
        assert run.finished_at is not None

    @pytest.mark.asyncio
    async def test_finish_unknown_id_returns_none(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        result = await repo.finish(
            "no-such-id",
            PipelineTaskRunUpdate(status="failed", finished_at=datetime.now(UTC)),
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_find_filters_by_status(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-3"))
        await repo.finish(
            "tid-3",
            PipelineTaskRunUpdate(status="succeeded", finished_at=datetime.now(UTC)),
        )
        await repo.upsert_start(_make_create("tid-4"))
        results = await repo.find(PipelineTaskRunFind(status="running"))
        ids = {r.id for r in results}
        assert "tid-4" in ids
        assert "tid-3" not in ids

    @pytest.mark.asyncio
    async def test_find_filters_by_task_name(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-5", task_name="convert"))
        await repo.upsert_start(_make_create("tid-6", task_name="segment"))
        results = await repo.find(PipelineTaskRunFind(task_name="segment"))
        assert {r.id for r in results} == {"tid-6"}

    @pytest.mark.asyncio
    async def test_find_filters_by_since(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-recent"))
        results = await repo.find(PipelineTaskRunFind(since=datetime.now(UTC) - timedelta(hours=1)))
        assert any(r.id == "tid-recent" for r in results)

    @pytest.mark.asyncio
    async def test_find_filters_by_patient_id(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        # patient_id carries a SET NULL FK, so the patients must exist first.
        test_session.add(make_patient("PAT_A", "A", auto_id=next_auto_id()))
        test_session.add(make_patient("PAT_B", "B", auto_id=next_auto_id()))
        await test_session.commit()
        await repo.upsert_start(
            PipelineTaskRunCreate(
                id="tid-pa",
                task_name="t",
                queue="q",
                patient_id="PAT_A",
                started_at=datetime.now(UTC),
            )
        )
        await repo.upsert_start(
            PipelineTaskRunCreate(
                id="tid-pb",
                task_name="t",
                queue="q",
                patient_id="PAT_B",
                started_at=datetime.now(UTC),
            )
        )
        results = await repo.find(PipelineTaskRunFind(patient_id="PAT_A"))
        assert {r.id for r in results} == {"tid-pa"}

    @pytest.mark.asyncio
    async def test_find_by_record_empty(self, test_session):
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-norec"))
        results = await repo.find_by_record(999_999)
        assert len(results) == 0

    @pytest.mark.asyncio
    async def test_finish_ignores_late_retrying_after_terminal(self, test_session):
        """A stale 'retrying' PATCH must not downgrade a terminal status."""
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-late"))
        await repo.finish(
            "tid-late",
            PipelineTaskRunUpdate(
                status="succeeded", finished_at=datetime.now(UTC), execution_time=1.0
            ),
        )
        run = await repo.finish(
            "tid-late",
            PipelineTaskRunUpdate(status="retrying", finished_at=datetime.now(UTC)),
        )
        assert run is not None
        assert run.status == "succeeded"
        assert run.execution_time == pytest.approx(1.0)

    @pytest.mark.asyncio
    async def test_finish_ignores_explicit_nulls(self, test_session):
        """JSON nulls (e.g. retry_count) must not be applied to NOT NULL columns."""
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-nulls"))
        update = PipelineTaskRunUpdate.model_validate(
            {
                "status": "succeeded",
                "finished_at": datetime.now(UTC),
                "retry_count": None,
                "error_type": None,
                "result": None,
            }
        )
        run = await repo.finish("tid-nulls", update)
        assert run is not None
        assert run.status == "succeeded"
        assert run.retry_count == 0

    @pytest.mark.asyncio
    async def test_upsert_start_returns_existing_on_insert_race(self, test_session):
        """Losing a concurrent same-id insert race falls back to the winner's row."""
        repo = PipelineTaskRunRepository(test_session)
        await repo.upsert_start(_make_create("tid-race"))
        await test_session.commit()

        real_get = repo.get_optional
        calls = {"n": 0}

        async def miss_once(id):
            calls["n"] += 1
            if calls["n"] == 1:
                return None  # simulate the pre-insert check missing the row
            return await real_get(id)

        with patch.object(repo, "get_optional", side_effect=miss_once):
            run = await repo.upsert_start(_make_create("tid-race", task_name="loser"))
        assert run.id == "tid-race"
        assert run.task_name == "test_task"  # winner's row preserved


class TestAuditClientSerialization:
    """The audit client must not send JSON nulls for unset optional fields."""

    def _client(self):
        from clarinet.client import ClarinetClient

        return ClarinetClient(base_url="http://test/api", auto_login=False)

    @pytest.mark.asyncio
    async def test_finish_pipeline_run_omits_none_fields(self):
        client = self._client()
        with patch.object(client, "_request", new_callable=AsyncMock) as request_mock:
            await client.finish_pipeline_run(
                task_id="tid-ser",
                status="succeeded",
                finished_at=datetime.now(UTC),
                execution_time=1.5,
            )
        sent = request_mock.call_args.kwargs["json"]
        assert sent["status"] == "succeeded"
        assert "retry_count" not in sent
        assert "error_type" not in sent
        assert "result" not in sent

    @pytest.mark.asyncio
    async def test_create_pipeline_run_omits_none_fields(self):
        client = self._client()
        with patch.object(client, "_request", new_callable=AsyncMock) as request_mock:
            await client.create_pipeline_run(
                task_id="tid-ser2",
                task_name="test_task",
                queue="clarinet.default",
                started_at=datetime.now(UTC),
            )
        sent = request_mock.call_args.kwargs["json"]
        assert sent["id"] == "tid-ser2"
        assert "record_id" not in sent
        assert "pipeline_id" not in sent


class TestCreateSchemaEmptyIdentifiers:
    """'' entity ids (PipelineMessage required-str sentinel) must become NULL, not FK values."""

    def test_create_schema_maps_empty_identifiers_to_none(self):
        create = PipelineTaskRunCreate(
            id="tid-schema-empty",
            task_name="render_report",
            queue="clarinet.quarto",
            patient_id="",
            study_uid="",
            series_uid="",
            started_at=datetime.now(UTC),
        )
        assert create.patient_id is None
        assert create.study_uid is None
        assert create.series_uid is None

    def test_create_schema_keeps_real_identifiers(self):
        create = PipelineTaskRunCreate(
            id="tid-schema-real",
            task_name="t",
            queue="q",
            patient_id="P1",
            study_uid="1.2.3",
            series_uid="1.2.3.4",
            started_at=datetime.now(UTC),
        )
        assert create.patient_id == "P1"
        assert create.study_uid == "1.2.3"
        assert create.series_uid == "1.2.3.4"

    def test_create_schema_keeps_empty_queue(self):
        """queue is deliberately NOT normalized — workers legitimately send ""."""
        create = PipelineTaskRunCreate(
            id="tid-schema-queue",
            task_name="t",
            queue="",
            started_at=datetime.now(UTC),
        )
        assert create.queue == ""

    def test_find_schema_maps_empty_patient_filter_to_none(self):
        assert PipelineTaskRunFind(patient_id="").patient_id is None

    @pytest.mark.parametrize("value", [None, 1, 2**31 - 1])
    def test_find_accepts_positive_int32_record_id(self, value: int | None):
        assert PipelineTaskRunFind(record_id=value).record_id == value

    @pytest.mark.parametrize("value", [0, -1, 2**31])
    def test_find_rejects_out_of_range_record_id(self, value: int):
        with pytest.raises(ValidationError):
            PipelineTaskRunFind(record_id=value)

    @pytest.mark.asyncio
    async def test_create_run_api_normalizes_empty_identifiers(self, client):
        """DB-agnostic proof the '' sentinel cannot reach the patient FK."""
        from tests.utils.urls import PIPELINE_RUNS

        resp = await client.post(
            PIPELINE_RUNS,
            json={
                "id": "tid-empty-ids",
                "task_name": "render_report",
                "queue": "clarinet.quarto",
                "patient_id": "",
                "study_uid": "",
                "series_uid": "",
                "started_at": datetime.now(UTC).isoformat(),
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["patient_id"] is None
        assert data["study_uid"] is None
        assert data["series_uid"] is None


@pytest.mark.asyncio
async def test_fingerprint_endpoint(client) -> None:
    from clarinet.services.pipeline.fingerprint import (
        compute_fingerprint,
        reset_fingerprint_cache,
    )
    from tests.utils.urls import PIPELINE_FINGERPRINT

    reset_fingerprint_cache()
    resp = await client.get(PIPELINE_FINGERPRINT)
    assert resp.status_code == 200
    assert resp.json()["fingerprint"] == compute_fingerprint()
