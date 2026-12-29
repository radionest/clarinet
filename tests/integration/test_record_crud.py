"""CRUD operations tests for Record."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from httpx2 import AsyncClient
from sqlmodel import select

from clarinet.models.base import DicomQueryLevel
from clarinet.models.record import Record, RecordStatus, RecordType
from clarinet.models.user import UserRole
from tests.conftest import (
    create_authenticated_client,
    create_mock_user_with_role,
)
from tests.utils.urls import RECORD_TYPES, RECORDS_BASE


@pytest.mark.asyncio
async def test_create_record_type(test_session):
    """Test creating record type."""
    record_type = RecordType(
        name="test-record-type-crud",
        description="Test record description",
        data_schema={"type": "object", "properties": {"field1": {"type": "string"}}},
    )
    test_session.add(record_type)
    await test_session.commit()
    await test_session.refresh(record_type)

    assert record_type.name == "test-record-type-crud"
    assert record_type.description == "Test record description"
    assert record_type.data_schema is not None


@pytest.mark.asyncio
async def test_create_record(test_session, test_user, test_patient, test_study):
    """Test creating record."""
    # Create record type
    record_type = RecordType(
        name="simple-record", description="Simple record", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    # Create record
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    assert record.id is not None
    assert record.user_id == test_user.id
    assert record.record_type_name == record_type.name
    assert record.status == RecordStatus.pending


@pytest.mark.asyncio
async def test_get_record_by_id(test_session, test_user, test_patient, test_study):
    """Test getting record by ID."""
    # Create record
    record_type = RecordType(
        name="get-record", description="Get record", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.inwork,
    )
    test_session.add(record)
    await test_session.commit()

    # Get record
    result = await test_session.get(Record, record.id)
    assert result is not None
    assert result.id == record.id
    assert result.status == RecordStatus.inwork


@pytest.mark.asyncio
async def test_update_record_status(test_session, test_user, test_patient, test_study):
    """Test updating record status."""
    # Create record
    record_type = RecordType(
        name="update-record", description="Update record", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()

    # Update status
    record.status = RecordStatus.finished
    record.finished_at = datetime.now(UTC)
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    # Check changes
    updated_record = await test_session.get(Record, record.id)
    assert updated_record.status == RecordStatus.finished
    assert updated_record.finished_at is not None


@pytest.mark.asyncio
async def test_delete_record(test_session, test_user, test_patient, test_study):
    """Test deleting record."""
    # Create record
    record_type = RecordType(
        name="delete-record", description="Delete record", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    record_id = record.id

    # Delete record
    await test_session.delete(record)
    await test_session.commit()

    # Check deletion
    deleted_record = await test_session.get(Record, record_id)
    assert deleted_record is None


@pytest.mark.asyncio
async def test_get_user_records(test_session, test_user, test_patient, test_study):
    """Test getting user records."""
    # Create multiple records for user
    record_type = RecordType(
        name="user-records", description="User records", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    for _ in range(3):
        record = Record(
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            user_id=test_user.id,
            record_type_name=record_type.name,
            status=RecordStatus.pending,
        )
        test_session.add(record)

    await test_session.commit()

    # Get user records
    statement = select(Record).where(Record.user_id == test_user.id)
    result = await test_session.execute(statement)
    records = result.scalars().all()

    assert len(records) >= 3
    for record in records:
        assert record.user_id == test_user.id


@pytest.mark.asyncio
async def test_filter_records_by_status(test_session, test_user, test_patient, test_study):
    """Test filtering records by status."""
    # Create records with different statuses
    record_type = RecordType(
        name="filter-records", description="Filter records", data_schema={"type": "object"}
    )
    test_session.add(record_type)
    await test_session.commit()

    statuses = [RecordStatus.pending, RecordStatus.inwork, RecordStatus.finished]
    for status in statuses:
        record = Record(
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            user_id=test_user.id,
            record_type_name=record_type.name,
            status=status,
        )
        test_session.add(record)

    await test_session.commit()

    # Filter by PENDING status
    statement = select(Record).where(
        (Record.user_id == test_user.id) & (Record.status == RecordStatus.pending)
    )
    result = await test_session.execute(statement)
    pending_records = result.scalars().all()

    assert len(pending_records) >= 1
    for record in pending_records:
        assert record.status == RecordStatus.pending


@pytest.mark.asyncio
async def test_record_type_with_multiple_records(test_session, test_user, admin_user):
    """Test creating multiple records for one type."""
    # Create record type
    record_type = RecordType(
        name="shared-record-type",
        description="Shared record",
        data_schema={
            "type": "object",
            "properties": {"difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]}},
        },
    )
    test_session.add(record_type)
    await test_session.commit()

    # Create necessary objects
    from clarinet.models.study import Study
    from tests.utils.factories import make_patient

    patient = make_patient("RECORD_PAT007", "Multiple Records Patient", anon_name="ANON_REC_007")
    test_session.add(patient)
    await test_session.commit()

    study = Study(
        patient_id=patient.id,
        study_uid="1.2.3.4.5.RECORD.7",
        date=datetime.now(UTC).date(),
        anon_uid="ANON_RECORD_STUDY_007",
    )
    test_session.add(study)
    await test_session.commit()

    # Create records for different users
    record1 = Record(
        patient_id=patient.id,
        study_uid=study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.pending,
        data={"difficulty": "easy"},
    )
    record2 = Record(
        patient_id=patient.id,
        study_uid=study.study_uid,
        user_id=admin_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.inwork,
        data={"difficulty": "hard"},
    )

    test_session.add(record1)
    test_session.add(record2)
    await test_session.commit()

    # Get all records of this type
    statement = select(Record).where(Record.record_type_name == record_type.name)
    result = await test_session.execute(statement)
    records = result.scalars().all()

    assert len(records) == 2
    user_ids = [record.user_id for record in records]
    assert test_user.id in user_ids
    assert admin_user.id in user_ids


@pytest.mark.asyncio
async def test_record_data_json_field(test_session, test_user, test_patient, test_study):
    """Test working with JSON field data in record."""
    # Create record type with JSON schema
    record_type = RecordType(
        name="json-record",
        description="JSON record",
        data_schema={
            "type": "object",
            "properties": {
                "labels": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number"},
            },
        },
    )
    test_session.add(record_type)
    await test_session.commit()

    # Create record with JSON data
    record_data = {"labels": ["cat", "dog", "bird"], "confidence": 0.95}

    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=record_type.name,
        status=RecordStatus.pending,
        data=record_data,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    # Check JSON data
    stored_data = record.data or {}
    assert stored_data["labels"] == ["cat", "dog", "bird"]
    assert stored_data["confidence"] == 0.95


@pytest.mark.asyncio
async def test_submit_auto_assigns_user_when_none(
    client, test_session, test_patient, test_study, test_record_type
):
    """Submit from admin auto-assigns user_id when record has no user."""
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=None,
        record_type_name=test_record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)
    assert record.user_id is None

    response = await client.post(
        f"/api/records/{record.id}/data",
        json={},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "finished"
    # client fixture uses a mock superuser — user_id should be auto-assigned
    assert data["user_id"] is not None


@pytest.mark.asyncio
async def test_submit_preserves_existing_user(
    client, test_session, test_user, test_patient, test_study, test_record_type
):
    """Submit does not overwrite an already-assigned user_id."""
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=test_record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    response = await client.post(
        f"/api/records/{record.id}/data",
        json={},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "finished"
    # user_id should remain the originally assigned user, not the submitting admin
    assert data["user_id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_submit_record_data_no_lazy_load(
    fresh_client, test_session, test_user, test_patient, test_study, test_record_type
):
    """Verify submit_record_data eagerly loads all needed relationships.

    Regression test: uses fresh_client (separate session) to detect
    MissingGreenlet errors from lazy-loading in async context.
    """
    # Create record in test_session (populates DB)
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=test_record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    # Login via fresh_client (separate cookie jar)
    login_resp = await fresh_client.post(
        "/api/auth/login",
        data={"username": "test@example.com", "password": "testpassword"},
    )
    assert login_resp.status_code in [200, 204]

    # fresh_client uses a DIFFERENT session (empty identity map)
    # If endpoint doesn't eagerly load study/series, this will fail with MissingGreenlet
    response = await fresh_client.post(
        f"/api/records/{record.id}/data",
        json={},
    )
    # Should not be a 500 server error (MissingGreenlet)
    assert response.status_code != 500


@pytest.mark.asyncio
async def test_validate_files_no_lazy_load(
    fresh_client, test_session, test_user, test_patient, test_study, test_record_type
):
    """Verify validate_files_endpoint eagerly loads all needed relationships.

    Regression test: uses fresh_client (separate session) to detect
    MissingGreenlet errors from lazy-loading in async context.
    """
    # Create record in test_session (populates DB)
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        user_id=test_user.id,
        record_type_name=test_record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)

    # Login via fresh_client (separate cookie jar)
    login_resp = await fresh_client.post(
        "/api/auth/login",
        data={"username": "test@example.com", "password": "testpassword"},
    )
    assert login_resp.status_code in [200, 204]

    # fresh_client uses a DIFFERENT session (empty identity map)
    response = await fresh_client.post(
        f"/api/records/{record.id}/validate-files",
    )
    # Should not be a 500 server error (MissingGreenlet)
    assert response.status_code != 500


# ---------------------------------------------------------------------------
# Prefill endpoint tests
# ---------------------------------------------------------------------------


@pytest.fixture
async def _prefill_record_type(test_session):
    """RecordType with a schema for prefill tests."""
    rt = RecordType(
        name="prefill-test-type",
        description="Type for prefill tests",
        data_schema={
            "type": "object",
            "properties": {
                "lesions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "lesion_num": {"type": "integer"},
                            "cluster": {"type": "integer"},
                        },
                    },
                },
                "notes": {"type": "string"},
            },
            "required": ["lesions"],
        },
    )
    test_session.add(rt)
    await test_session.commit()
    return rt


@pytest.fixture
async def _pending_record(test_session, test_patient, test_study, _prefill_record_type):
    """Pending record without data for prefill tests."""
    record = Record(
        patient_id=test_patient.id,
        study_uid=test_study.study_uid,
        record_type_name=_prefill_record_type.name,
        status=RecordStatus.pending,
    )
    test_session.add(record)
    await test_session.commit()
    await test_session.refresh(record)
    return record


@pytest.mark.asyncio
async def test_prefill_post_success(client, _pending_record):
    """POST prefill sets data on a pending record without changing status."""
    prefill = {"lesions": [{"lesion_num": 1, "cluster": 2}]}
    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json=prefill,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "pending"
    assert data["data"]["lesions"][0]["lesion_num"] == 1


@pytest.mark.asyncio
async def test_prefill_post_conflict_if_data_exists(client, test_session, _pending_record):
    """POST prefill returns 409 when record already has data."""
    _pending_record.data = {"lesions": []}
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"lesions": [{"lesion_num": 1}]},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_prefill_put_replaces_data(client, test_session, _pending_record):
    """PUT prefill replaces existing data entirely."""
    _pending_record.data = {"lesions": [{"lesion_num": 99}]}
    test_session.add(_pending_record)
    await test_session.commit()

    new_data = {"lesions": [{"lesion_num": 1}]}
    response = await client.put(
        f"/api/records/{_pending_record.id}/data/prefill",
        json=new_data,
    )
    assert response.status_code == 200
    assert response.json()["data"]["lesions"] == [{"lesion_num": 1}]


@pytest.mark.asyncio
async def test_prefill_patch_merges_data(client, test_session, _pending_record):
    """PATCH prefill merges new data into existing."""
    _pending_record.data = {"lesions": [{"lesion_num": 1}]}
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.patch(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"notes": "extra info"},
    )
    assert response.status_code == 200
    result = response.json()["data"]
    assert result["lesions"] == [{"lesion_num": 1}]
    assert result["notes"] == "extra info"


@pytest.mark.asyncio
async def test_prefill_rejects_finished_record(client, test_session, _pending_record):
    """Prefill returns 409 for a finished record."""
    _pending_record.status = RecordStatus.finished
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"lesions": []},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_prefill_rejects_inwork_record(client, test_session, _pending_record):
    """Prefill returns 409 for an inwork record."""
    _pending_record.status = RecordStatus.inwork
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"lesions": []},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_prefill_put_rejects_finished_record(client, test_session, _pending_record):
    """PUT prefill returns 409 for a finished record."""
    _pending_record.status = RecordStatus.finished
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.put(
        f"{RECORDS_BASE}/{_pending_record.id}/data/prefill",
        json={"lesions": []},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_prefill_patch_rejects_finished_record(client, test_session, _pending_record):
    """PATCH prefill returns 409 for a finished record."""
    _pending_record.status = RecordStatus.finished
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.patch(
        f"{RECORDS_BASE}/{_pending_record.id}/data/prefill",
        json={"lesions": []},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_prefill_allows_blocked_record(client, test_session, _pending_record):
    """Prefill works on blocked records."""
    _pending_record.status = RecordStatus.blocked
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"lesions": [{"lesion_num": 1}]},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "blocked"


@pytest.mark.asyncio
async def test_prefill_partial_validation_allows_missing_required(client, _pending_record):
    """Prefill skips 'required' validation — empty object passes for schema with required fields."""
    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={},
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_prefill_partial_validation_rejects_type_errors(client, _pending_record):
    """Prefill still validates types — string where integer expected fails."""
    response = await client.post(
        f"/api/records/{_pending_record.id}/data/prefill",
        json={"lesions": "not-an-array"},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Preparing status tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_prefill_allows_preparing_record(client, test_session, _pending_record):
    """Prefill works on preparing records without changing status."""
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"{RECORDS_BASE}/{_pending_record.id}/data/prefill",
        json={"lesions": [{"lesion_num": 1}]},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "preparing"


@pytest.mark.asyncio
async def test_submit_rejects_preparing_record(client, test_session, _pending_record):
    """Submit returns 409 for a preparing record."""
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(
        f"{RECORDS_BASE}/{_pending_record.id}/data",
        json={"lesions": []},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_create_record_with_preparing_status(
    client, test_patient, test_study, test_series, _prefill_record_type
):
    """POST /records with status=preparing creates the record in preparing status."""
    response = await client.post(
        f"{RECORDS_BASE}/",
        json={
            "patient_id": test_patient.id,
            "study_uid": test_study.study_uid,
            "series_uid": test_series.series_uid,
            "record_type_name": _prefill_record_type.name,
            "status": "preparing",
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "preparing"


@pytest.mark.asyncio
async def test_status_update_preparing_to_pending(client, test_session, _pending_record):
    """PATCH /status preparing → pending succeeds when the type has no file registry."""
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.patch(
        f"{RECORDS_BASE}/{_pending_record.id}/status",
        params={"record_status": "pending"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "pending"


@pytest.mark.asyncio
async def test_check_files_does_not_touch_preparing_record(client, test_session, _pending_record):
    """check-files is a no-op for preparing records: no status change, no checksum scan.

    The record deliberately has no series_uid while its type is SERIES-level —
    if check-files ever resolved working dirs before the preparing early-return,
    this would 500 (KeyError on the level lookup).
    """
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.post(f"{RECORDS_BASE}/{_pending_record.id}/check-files")
    assert response.status_code == 200
    assert response.json() == {"changed_files": [], "checksums": {}}

    await test_session.refresh(_pending_record)
    assert _pending_record.status == RecordStatus.preparing


@pytest.mark.asyncio
async def test_status_update_preparing_to_inwork_conflict(client, test_session, _pending_record):
    """PATCH /status preparing → inwork returns 409 — must exit via pending."""
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.patch(
        f"{RECORDS_BASE}/{_pending_record.id}/status",
        params={"record_status": "inwork"},
    )
    assert response.status_code == 409

    await test_session.refresh(_pending_record)
    assert _pending_record.status == RecordStatus.preparing


@pytest.mark.asyncio
async def test_assign_user_rejects_preparing_record(
    client, test_session, test_user, _pending_record
):
    """Assigning a user to a preparing record fails with 422 (ValidationError)."""
    _pending_record.status = RecordStatus.preparing
    test_session.add(_pending_record)
    await test_session.commit()

    response = await client.patch(
        f"{RECORDS_BASE}/{_pending_record.id}/user",
        params={"user_id": str(test_user.id)},
    )
    assert response.status_code == 422


# ── clarinet_storage_path — admin-only (Task 12 Part B, half 2) ────────────


STORAGE_PATH_ROLE = "storage-path-role"


@pytest_asyncio.fixture
async def regular_user_client(test_session, test_settings) -> AsyncGenerator[AsyncClient, None]:
    """A client authenticated as a regular (non-admin) user.

    Holds the role of ``storage_path_perm_type``: creating a record requires the
    type's role, and these tests are about the storage-path guard, which must be
    the only thing standing between this user and a 201.
    """
    user = await create_mock_user_with_role(
        test_session, STORAGE_PATH_ROLE, email="storage-path-regular@test.com"
    )
    async for ac in create_authenticated_client(user, test_session, test_settings):
        yield ac


@pytest_asyncio.fixture
async def admin_role_client(test_session, test_settings) -> AsyncGenerator[AsyncClient, None]:
    """A client authenticated as a non-superuser holding the built-in 'admin' role.

    The gate admits two distinct kinds of caller and only the superuser one was
    covered. Without this the whole ``"admin" in get_user_role_names(user)``
    branch could be deleted and every test would stay green.
    """
    user = await create_mock_user_with_role(
        test_session, "admin", email="storage-path-admin-role@test.com"
    )
    async for ac in create_authenticated_client(user, test_session, test_settings):
        yield ac


@pytest_asyncio.fixture
async def storage_path_perm_type(test_session):
    """PATIENT-level RecordType for the clarinet_storage_path permission tests."""
    # role_name is an FK: the role must exist whichever fixture runs first.
    if await test_session.get(UserRole, STORAGE_PATH_ROLE) is None:
        test_session.add(UserRole(name=STORAGE_PATH_ROLE))
        await test_session.commit()
    rt = RecordType(
        name="storage-path-perm-type",
        description="For clarinet_storage_path admin-only tests",
        level=DicomQueryLevel.PATIENT,
        role_name=STORAGE_PATH_ROLE,
    )
    test_session.add(rt)
    await test_session.commit()
    await test_session.refresh(rt)
    return rt


class TestCreateRecordStoragePathPermission:
    """POST /api/records/ — clarinet_storage_path may only be set by an admin."""

    @pytest.mark.asyncio
    async def test_non_admin_setting_storage_path_is_rejected(
        self, regular_user_client, test_patient, storage_path_perm_type
    ):
        resp = await regular_user_client.post(
            f"{RECORDS_BASE}/",
            json={
                "patient_id": test_patient.id,
                "record_type_name": storage_path_perm_type.name,
                "status": "pending",
                "clarinet_storage_path": "/custom/storage/root",
            },
        )
        assert resp.status_code == 403
        # The storage-path guard, not the record-type role check, must be what refuses.
        assert "clarinet_storage_path" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_admin_setting_storage_path_succeeds(
        self, client, test_patient, storage_path_perm_type
    ):
        resp = await client.post(
            f"{RECORDS_BASE}/",
            json={
                "patient_id": test_patient.id,
                "record_type_name": storage_path_perm_type.name,
                "status": "pending",
                "clarinet_storage_path": "/custom/storage/root",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["clarinet_storage_path"] == "/custom/storage/root"

    @pytest.mark.asyncio
    async def test_admin_role_without_superuser_may_set_storage_path(
        self, admin_role_client, test_patient, storage_path_perm_type
    ):
        """The 'admin' role is the gate's second admitted caller, not just superuser."""
        resp = await admin_role_client.post(
            f"{RECORDS_BASE}/",
            json={
                "patient_id": test_patient.id,
                "record_type_name": storage_path_perm_type.name,
                "status": "pending",
                "clarinet_storage_path": "/custom/storage/root",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["clarinet_storage_path"] == "/custom/storage/root"

    @pytest.mark.asyncio
    async def test_non_admin_without_storage_path_is_unaffected(
        self, regular_user_client, test_patient, storage_path_perm_type
    ):
        """Guards against over-rejecting the common case: a non-admin who
        never touches the field must be able to create records normally."""
        resp = await regular_user_client.post(
            f"{RECORDS_BASE}/",
            json={
                "patient_id": test_patient.id,
                "record_type_name": storage_path_perm_type.name,
                "status": "pending",
            },
        )
        assert resp.status_code == 201


# ── {data.*} file-pattern ban — the API path ──────────────────────────────


@pytest.mark.asyncio
async def test_create_record_type_rejects_data_placeholder_pattern(client):
    """POST /api/records/types — a ``{data.*}`` file pattern is a 422 naming the placeholder.

    The ban lives in ``FileDefinitionRead``'s validator; this pins that the
    request-body path reaches it (``RecordTypeCreate.file_registry`` is a list
    of that model) and that the response carries the offending name, which is
    what an operator needs to find the definition to change.
    """
    resp = await client.post(
        RECORD_TYPES,
        json={
            "name": "banned-pattern-type",
            "description": "file pattern interpolating record data",
            "level": "SERIES",
            "file_registry": [
                {
                    "name": "report",
                    "pattern": "report_{data.timepoint}.pdf",
                    "role": "output",
                    "required": False,
                    "multiple": False,
                }
            ],
        },
    )
    assert resp.status_code == 422, resp.text
    assert "data.timepoint" in resp.text
