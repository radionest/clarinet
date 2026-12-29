"""
Tests for Clarinet API Client with real server.

This module provides integration tests for the ClarinetClient,
using real FastAPI server and database.
"""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from clarinet.client import ClarinetAPIError, ClarinetAuthError, ClarinetClient
from clarinet.models import RecordPage, RecordType
from clarinet.models.patient import Patient
from clarinet.models.record import Record
from clarinet.models.study import Series, Study
from clarinet.models.user import User
from clarinet.utils.serialization import json_dumps_bytes
from tests.utils.factories import make_patient, seed_record


class TestAuthentication:
    """Test authentication methods with real server."""

    @pytest.mark.asyncio
    async def test_login_success(
        self, clarinet_client: ClarinetClient, admin_user: User, test_session: AsyncSession
    ) -> None:
        """Test successful login with real server."""
        user = await clarinet_client.login(username=admin_user.email, password="adminpassword")

        assert clarinet_client._authenticated is True
        assert user.email == admin_user.email

    @pytest.mark.asyncio
    async def test_login_failure(self, clarinet_client: ClarinetClient, admin_user: User) -> None:
        """Test login failure with wrong password."""
        with pytest.raises(ClarinetAuthError):
            await clarinet_client.login(username=admin_user.email, password="wrongpassword")

    @pytest.mark.asyncio
    async def test_logout(
        self, clarinet_client: ClarinetClient, admin_user: User, test_session: AsyncSession
    ) -> None:
        """Test logout clears session."""
        # Login first
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        assert clarinet_client._authenticated is True

        # Logout
        await clarinet_client.logout()
        assert clarinet_client._authenticated is False

    @pytest.mark.asyncio
    async def test_get_me(
        self, clarinet_client: ClarinetClient, admin_user: User, test_session: AsyncSession
    ) -> None:
        """Test get current user."""
        # Login first
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Get current user
        user = await clarinet_client.get_me()

        assert user.email == admin_user.email
        assert str(user.id) == str(admin_user.id)


class TestPatientManagement:
    """Test patient management methods with real server."""

    @pytest.mark.asyncio
    async def test_get_patients(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test getting all patients."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Get patients
        patients = await clarinet_client.get_patients()

        assert len(patients) >= 1
        patient_ids = [p.id for p in patients]
        assert test_patient.id in patient_ids

    @pytest.mark.asyncio
    async def test_get_patient(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test getting patient by ID."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Get patient
        patient = await clarinet_client.get_patient(test_patient.id)

        assert patient.id == test_patient.id
        assert patient.name == test_patient.name

    @pytest.mark.asyncio
    async def test_create_patient(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test creating a patient."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create patient
        patient_data = {"patient_id": "P_TEST_999", "patient_name": "Test Patient Created"}
        patient = await clarinet_client.create_patient(patient_data)

        assert patient.id == "P_TEST_999"
        assert patient.name == "Test Patient Created"

        # Verify in database
        db_patient = await test_session.get(Patient, "P_TEST_999")
        assert db_patient is not None
        assert db_patient.name == "Test Patient Created"

    @pytest.mark.asyncio
    async def test_anonymize_patient(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test anonymizing a patient."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create patient without anon_name
        new_patient = make_patient("TEST_PAT_ANON", "Patient To Anonymize")
        test_session.add(new_patient)
        await test_session.commit()

        # Anonymize patient
        patient = await clarinet_client.anonymize_patient(new_patient.id)

        # Should have anonymous name assigned
        assert patient.anon_name is not None


class TestStudyManagement:
    """Test study management methods with real server."""

    @pytest.mark.asyncio
    async def test_get_studies(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test getting all studies."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Get studies
        studies = await clarinet_client.get_studies()

        assert len(studies) >= 1
        study_uids = [s.study_uid for s in studies]
        assert test_study.study_uid in study_uids

    @pytest.mark.asyncio
    async def test_get_study(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test getting study by UID."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Get study
        study = await clarinet_client.get_study(test_study.study_uid)

        assert study.study_uid == test_study.study_uid
        assert study.patient_id == test_study.patient_id

    @pytest.mark.asyncio
    async def test_create_study(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test creating a study."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create study
        study_data = {
            "study_uid": "1.2.3.4.5.999",
            "date": datetime.now(UTC).date().isoformat(),
            "patient_id": test_patient.id,
        }
        study = await clarinet_client.create_study(study_data)

        assert study.study_uid == "1.2.3.4.5.999"
        assert study.patient_id == test_patient.id

        # Verify in database
        db_study = await test_session.get(Study, "1.2.3.4.5.999")
        assert db_study is not None
        assert db_study.patient_id == test_patient.id

    @pytest.mark.asyncio
    async def test_get_study_series(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test getting series for a study."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create a series for the test study
        series = Series(
            study_uid=test_study.study_uid,
            series_uid=f"{test_study.study_uid}.1",
            series_number=1,
            series_description="Test Series",
        )
        test_session.add(series)
        await test_session.commit()

        # Get study series
        series_list = await clarinet_client.get_study_series(test_study.study_uid)

        assert len(series_list) >= 1
        series_uids = [s.series_uid for s in series_list]
        assert f"{test_study.study_uid}.1" in series_uids


class TestSeriesManagement:
    """Test series management methods with real server."""

    @pytest.mark.asyncio
    async def test_create_series(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test creating a series."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create series
        series_data = {
            "series_uid": f"{test_study.study_uid}.999",
            "series_number": 999,
            "study_uid": test_study.study_uid,
            "series_description": "Created Test Series",
        }
        series = await clarinet_client.create_series(series_data)

        assert series.series_uid == f"{test_study.study_uid}.999"
        assert series.series_number == 999

        # Verify in database
        db_series = await test_session.get(Series, f"{test_study.study_uid}.999")
        assert db_series is not None
        assert db_series.series_description == "Created Test Series"


class TestRecordManagement:
    """Test record management methods with real server."""

    @pytest.mark.asyncio
    async def test_get_record_types(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test getting all record types."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create a test record type
        record_type = RecordType(name="test-type", level="SERIES")
        test_session.add(record_type)
        await test_session.commit()

        # Get record types
        types = await clarinet_client.get_record_types()

        assert len(types) >= 1
        type_names = [t.name for t in types]
        assert "test-type" in type_names

    @pytest.mark.asyncio
    async def test_create_record_type(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test creating a record type."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create record type
        type_data = {
            "name": "new-test-type",
            "level": "STUDY",
            "description": "Test type created via client",
        }
        record_type = await clarinet_client.create_record_type(
            type_data, constrain_unique_names=True
        )

        assert record_type.name == "new-test-type"
        assert record_type.level == "STUDY"

        # Verify in database
        db_type = await test_session.get(RecordType, "new-test-type")
        assert db_type is not None
        assert db_type.description == "Test type created via client"

    @pytest.mark.asyncio
    async def test_get_my_records(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test getting records assigned to current user."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create record type if not exists
        record_type = await test_session.get(RecordType, "test-record")
        if not record_type:
            record_type = RecordType(name="test-record", level="STUDY")
            test_session.add(record_type)
            await test_session.commit()

        # Create a record assigned to admin_user
        record = Record(
            status="pending",
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            record_type_name=record_type.name,
            user_id=admin_user.id,
        )
        test_session.add(record)
        await test_session.commit()

        # Get user's records via find_records with user_id filter
        records = await clarinet_client.find_records(user_id=str(admin_user.id))

        assert len(records) >= 1
        # Check that at least one record belongs to admin_user
        user_record_ids = [r.user_id for r in records if r.user_id]
        assert str(admin_user.id) in [str(uid) for uid in user_record_ids]


class TestFindRecordsTruncation:
    """Truncation tripwire: find_records warns on truncated wide-scope calls."""

    async def _seed_three_records(
        self, session: AsyncSession, patient: Patient, study: Study
    ) -> None:
        record_type = RecordType(name="trunc-test", level="STUDY")
        session.add(record_type)
        await session.commit()
        for _ in range(3):
            await seed_record(session, patient.id, study.study_uid, None, "trunc-test")

    @pytest.mark.asyncio
    async def test_find_records_warns_on_truncated_wide_scope(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Patient-scope call with more matches than limit logs a warning."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records(patient_id=test_patient.id, limit=2)

        assert len(records) == 2
        assert "find_records truncated at first page" in caplog.text

    @pytest.mark.asyncio
    async def test_find_records_no_warning_when_scoped(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """study_uid-scoped call is a deliberate first-N — silent even when truncated."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records(study_uid=test_study.study_uid, limit=2)

        assert len(records) == 2
        assert "find_records truncated at first page" not in caplog.text

    @pytest.mark.asyncio
    async def test_find_records_no_warning_limit_one(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """limit=1 means 'give me one' (RecordQuery.file_path) — never warn."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records(patient_id=test_patient.id, limit=1)

        assert len(records) == 1
        assert "find_records truncated at first page" not in caplog.text

    @pytest.mark.asyncio
    async def test_find_records_no_warning_not_truncated(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Wide scope but everything fits on one page — silent."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records(patient_id=test_patient.id, limit=100)

        assert len(records) == 3
        assert "find_records truncated at first page" not in caplog.text

    @pytest.mark.asyncio
    async def test_find_records_warning_omits_none_filters(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Warning lists only filters actually set — no None noise from find_records_advanced."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records_advanced(patient_id=test_patient.id, limit=2)

        assert len(records) == 2
        warning = next(m for m in caplog.messages if "find_records truncated at first page" in m)
        assert "patient_id" in warning
        assert "None" not in warning

    @pytest.mark.asyncio
    async def test_find_records_warning_omits_filter_values(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_study: Study,
        test_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Warning logs filter keys only — never values, which can carry PII (#458)."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")
        await self._seed_three_records(test_session, test_patient, test_study)

        records = await clarinet_client.find_records(patient_id=test_patient.id, limit=2)

        assert len(records) == 2
        warning = next(m for m in caplog.messages if "find_records truncated at first page" in m)
        assert "patient_id" in warning  # key stays, so truncation is still observable
        assert str(test_patient.id) not in warning  # but the value (PII) must not be logged


class TestHighLevelMethods:
    """Test high-level convenience methods with real server."""

    @pytest.mark.asyncio
    async def test_create_studies_batch(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test creating multiple studies."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create studies batch
        studies_data = [
            {
                "study_uid": "1.2.3.888.1",
                "date": datetime.now(UTC).date().isoformat(),
                "patient_id": test_patient.id,
            },
            {
                "study_uid": "1.2.3.888.2",
                "date": datetime.now(UTC).date().isoformat(),
                "patient_id": test_patient.id,
            },
        ]

        studies = await clarinet_client.create_studies_batch(studies_data)

        assert len(studies) == 2
        assert studies[0].study_uid == "1.2.3.888.1"
        assert studies[1].study_uid == "1.2.3.888.2"

        # Verify in database
        db_study1 = await test_session.get(Study, "1.2.3.888.1")
        db_study2 = await test_session.get(Study, "1.2.3.888.2")
        assert db_study1 is not None
        assert db_study2 is not None

    @pytest.mark.asyncio
    async def test_create_patient_with_studies(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test creating patient with studies."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create patient with studies
        patient_data = {"patient_id": "P_BATCH", "patient_name": "Patient with Studies"}
        studies_data = [
            {"study_uid": "1.2.3.777.1", "date": datetime.now(UTC).date().isoformat()},
            {"study_uid": "1.2.3.777.2", "date": datetime.now(UTC).date().isoformat()},
        ]

        patient, studies = await clarinet_client.create_patient_with_studies(
            patient_data, studies_data
        )

        assert patient.id == "P_BATCH"
        assert len(studies) == 2
        assert all(s.patient_id == "P_BATCH" for s in studies)

        # Verify in database
        db_patient = await test_session.get(Patient, "P_BATCH")
        assert db_patient is not None

        db_study1 = await test_session.get(Study, "1.2.3.777.1")
        db_study2 = await test_session.get(Study, "1.2.3.777.2")
        assert db_study1 is not None
        assert db_study2 is not None
        assert db_study1.patient_id == "P_BATCH"
        assert db_study2.patient_id == "P_BATCH"

    @pytest.mark.asyncio
    async def test_get_study_hierarchy(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test getting complete study hierarchy."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create a series for the study
        series = Series(
            study_uid=test_study.study_uid,
            series_uid=f"{test_study.study_uid}.555",
            series_number=100,
            series_description="Hierarchy Test",
        )
        test_session.add(series)
        await test_session.commit()

        # Get hierarchy
        hierarchy = await clarinet_client.get_study_hierarchy(test_study.study_uid)

        assert "study" in hierarchy
        assert "patient" in hierarchy
        assert "series" in hierarchy
        assert "records" in hierarchy

        assert hierarchy["study"]["study_uid"] == test_study.study_uid
        assert hierarchy["patient"]["id"] == test_patient.id
        assert len(hierarchy["series"]) >= 1

    @pytest.mark.asyncio
    async def test_get_study_hierarchy_aggregates_all_pages(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """hierarchy['records'] must include records past the first cursor page."""
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        record_type = RecordType(name="hier-page-test", level="STUDY")
        test_session.add(record_type)
        await test_session.commit()
        rec1 = await seed_record(
            test_session, test_patient.id, test_study.study_uid, None, "hier-page-test"
        )
        rec2 = await seed_record(
            test_session, test_patient.id, test_study.study_uid, None, "hier-page-test"
        )

        # Fetch real RecordRead payloads, then replay them as two cursor pages.
        fetched = await clarinet_client.find_records(study_uid=test_study.study_uid, limit=100)
        by_id = {r.id: r for r in fetched}
        page1 = RecordPage(
            items=[by_id[rec1.id]], next_cursor="cursor-2", limit=1, sort="changed_at_desc"
        )
        page2 = RecordPage(
            items=[by_id[rec2.id]], next_cursor=None, limit=1, sort="changed_at_desc"
        )

        with patch.object(
            clarinet_client, "find_records_page", AsyncMock(side_effect=[page1, page2])
        ) as page_mock:
            hierarchy = await clarinet_client.get_study_hierarchy(test_study.study_uid)

        assert [r["id"] for r in hierarchy["records"]] == [rec1.id, rec2.id]
        assert page_mock.await_count == 2
        assert page_mock.await_args_list[1].kwargs["cursor"] == "cursor-2"

    @pytest.mark.asyncio
    async def test_create_series_batch(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_study: Study,
        test_session: AsyncSession,
    ) -> None:
        """Test creating multiple series."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Create series batch
        series_data = [
            {
                "series_uid": f"{test_study.study_uid}.666.1",
                "series_number": 201,
                "study_uid": test_study.study_uid,
            },
            {
                "series_uid": f"{test_study.study_uid}.666.2",
                "series_number": 202,
                "study_uid": test_study.study_uid,
            },
        ]

        series_list = await clarinet_client.create_series_batch(series_data)

        assert len(series_list) == 2
        assert series_list[0].series_number == 201
        assert series_list[1].series_number == 202

        # Verify in database
        db_series1 = await test_session.get(Series, f"{test_study.study_uid}.666.1")
        db_series2 = await test_session.get(Series, f"{test_study.study_uid}.666.2")
        assert db_series1 is not None
        assert db_series2 is not None


class TestErrorHandling:
    """Test error handling with real server."""

    @pytest.mark.asyncio
    async def test_api_error_on_duplicate(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_patient: Patient,
        test_session: AsyncSession,
    ) -> None:
        """Test API error handling on duplicate patient."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Try to create duplicate patient
        patient_data = {"patient_id": test_patient.id, "patient_name": "Duplicate"}

        with pytest.raises(ClarinetAPIError) as exc_info:
            await clarinet_client.create_patient(patient_data)

        assert exc_info.value.status_code >= 400

    @pytest.mark.asyncio
    async def test_auth_error_without_login(
        self, clarinet_client: ClarinetClient, test_session: AsyncSession
    ) -> None:
        """Test authentication error when not logged in."""
        # Try to access protected endpoint without login
        with pytest.raises(ClarinetAuthError):
            await clarinet_client.get_me()

    @pytest.mark.asyncio
    async def test_not_found_error(
        self,
        clarinet_client: ClarinetClient,
        admin_user: User,
        test_session: AsyncSession,
    ) -> None:
        """Test not found error."""
        # Login
        await clarinet_client.login(username=admin_user.email, password="adminpassword")

        # Try to get non-existent patient
        with pytest.raises(ClarinetAPIError) as exc_info:
            await clarinet_client.get_patient("NONEXISTENT_PATIENT_ID")

        assert exc_info.value.status_code == 404


class TestRetryOn401:
    """Test auto-retry on 401 with re-login."""

    @pytest.mark.asyncio
    async def test_retry_on_401_re_authenticates(self) -> None:
        """First request returns 401, login succeeds, retry returns 200."""
        call_count = 0

        async def mock_request(method, url, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return httpx2.Response(401, text="Unauthorized")
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient(
            "http://test", username="admin@test.com", password="secret", auto_login=False
        )
        client.client = AsyncMock()
        client.client.request = mock_request

        with patch.object(client, "login", new_callable=AsyncMock) as mock_login:
            mock_login.return_value = None
            response = await client._request("GET", "/patients")

        assert response.status_code == 200
        mock_login.assert_called_once()
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_no_retry_for_auth_endpoints(self) -> None:
        """401 on /auth/ endpoints raises immediately without retry."""

        async def mock_request(method, url, **kwargs):
            return httpx2.Response(401, text="Unauthorized")

        client = ClarinetClient(
            "http://test", username="admin@test.com", password="secret", auto_login=False
        )
        client.client = AsyncMock()
        client.client.request = mock_request

        with (
            patch.object(client, "login", new_callable=AsyncMock) as mock_login,
            pytest.raises(ClarinetAuthError) as exc_info,
        ):
            await client._request("GET", "/auth/me")

        assert exc_info.value.status_code == 401
        mock_login.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_retry_without_credentials(self) -> None:
        """401 without credentials raises immediately without retry."""

        async def mock_request(method, url, **kwargs):
            return httpx2.Response(401, text="Unauthorized")

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        with pytest.raises(ClarinetAuthError) as exc_info:
            await client._request("GET", "/patients")

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_no_infinite_retry_loop(self) -> None:
        """If re-login succeeds but second request also returns 401, raises."""

        async def mock_request(method, url, **kwargs):
            return httpx2.Response(401, text="Unauthorized")

        client = ClarinetClient(
            "http://test", username="admin@test.com", password="secret", auto_login=False
        )
        client.client = AsyncMock()
        client.client.request = mock_request

        with (
            patch.object(client, "login", new_callable=AsyncMock) as mock_login,
            pytest.raises(ClarinetAuthError),
        ):
            await client._request("GET", "/patients")

        mock_login.assert_called_once()


class TestJSONSerialization:
    """Regression: caller dicts with UUID/datetime must serialize without TypeError."""

    @pytest.mark.asyncio
    async def test_request_json_with_uuid_and_datetime(self) -> None:
        """submit_record_data-shaped payloads with UUID / datetime / nested lists go through."""
        captured: dict[str, bytes] = {}

        async def mock_request(method, url, **kwargs):
            captured["content"] = kwargs.get("content", b"")
            captured["content_type"] = kwargs.get("headers", {}).get("Content-Type", "")
            assert "json" not in kwargs, "client should not pass json= after the content rewrite"
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        source_id = uuid4()
        nested_id = uuid4()
        when = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

        await client._request(
            "POST",
            "/records/42/data",
            json={"source_id": source_id, "items": [nested_id], "at": when},
        )

        assert captured["content_type"] == "application/json"
        # jiter writes an aware UTC datetime with a Z suffix (orjson wrote +00:00)
        assert b'"at":"2026-01-01T12:00:00Z"' in captured["content"]
        body = json.loads(captured["content"])
        assert body == {
            "source_id": str(source_id),
            "items": [str(nested_id)],
            "at": "2026-01-01T12:00:00Z",
        }

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (datetime(2026, 1, 1, 12, tzinfo=UTC), b'"2026-01-01T12:00:00Z"'),
            (datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC), b'"2026-01-01T12:00:00.123456Z"'),
            (
                datetime(2026, 1, 1, 12, tzinfo=timezone(timedelta(hours=3))),
                b'"2026-01-01T12:00:00+03:00"',
            ),
            (datetime.fromisoformat("2026-01-01T12:00:00"), b'"2026-01-01T12:00:00"'),
            (date(2026, 1, 1), b'"2026-01-01"'),
        ],
    )
    def test_json_dumps_bytes_datetime_wire_format(self, value: object, expected: bytes) -> None:
        """jiter's datetime output is the wire format of client bodies and DLQ payloads."""
        assert json_dumps_bytes(value) == expected

    def test_json_dumps_bytes_default_keeps_non_finite_tokens(self) -> None:
        """Default (HTTP client) output still emits NaN/Infinity for API-side 422 rejection."""
        from clarinet.utils.serialization import json_dumps_bytes as dumps

        assert dumps({"v": float("nan")}) == b'{"v":NaN}'

    def test_json_dumps_bytes_null_non_finite_replaces_and_warns(self) -> None:
        """With null_non_finite=True non-finite floats become null and paths are warned."""
        from clarinet.utils.logger import logger
        from clarinet.utils.serialization import json_dumps_bytes as dumps

        payload = {
            "a": float("nan"),
            "items": [1.5, float("inf"), float("-inf"), 3],
            "nested": {"ok": True},
        }
        with patch.object(logger, "warning") as warn:
            raw = dumps(payload, null_non_finite=True)

        def _reject(c: str) -> object:
            raise AssertionError(f"Non-standard JSON constant in output: {c}")

        parsed = json.loads(raw, parse_constant=_reject)
        assert parsed == {"a": None, "items": [1.5, None, None, 3], "nested": {"ok": True}}
        warn.assert_called_once()
        message = warn.call_args[0][0]
        assert "/a" in message and "/items/1" in message and "/items/2" in message

    def test_json_dumps_bytes_null_non_finite_handles_decimal_and_keys(self) -> None:
        """Decimal NaN/Infinity and non-finite dict keys also become JSON-safe."""
        from decimal import Decimal

        from clarinet.utils.logger import logger

        with patch.object(logger, "warning") as warn:
            raw = json_dumps_bytes(
                {"d": Decimal("NaN"), "e": Decimal("Infinity"), float("nan"): 7},
                null_non_finite=True,
            )
        assert json.loads(raw) == {"d": None, "e": None, "null": 7}
        warn.assert_called_once()

    def test_json_dumps_bytes_decimal_fineness_not_via_float_cast(self) -> None:
        """Huge finite Decimals stay numbers, sNaN becomes null without raising."""
        from decimal import Decimal

        from clarinet.utils.logger import logger

        with patch.object(logger, "warning") as warn:
            raw = json_dumps_bytes(
                {"big": Decimal("1E+400"), "sn": Decimal("sNaN")},
                null_non_finite=True,
            )
        from decimal import Decimal as D

        assert json.loads(raw, parse_float=D) == {"big": D("1E+400"), "sn": None}
        warn.assert_called_once()
        assert "/sn" in warn.call_args[0][0]

    def test_json_dumps_bytes_warning_escapes_control_chars(self) -> None:
        """Newlines in record keys cannot forge extra lines in the warning."""
        from clarinet.utils.logger import logger

        with patch.object(logger, "warning") as warn:
            raw = json_dumps_bytes({"a\nforged": float("nan")}, null_non_finite=True)
        assert json.loads(raw) == {"a\nforged": None}
        message = warn.call_args[0][0]
        assert "\n" not in message and "\\n" in message

    def test_json_dumps_bytes_null_non_finite_quiet_when_all_finite(self) -> None:
        """Finite payloads take the fast path without a warning."""
        from clarinet.utils.logger import logger

        with patch.object(logger, "warning") as warn:
            assert json_dumps_bytes({"v": 1.25}) == b'{"v":1.25}'
            assert json_dumps_bytes({"v": 1.25}, null_non_finite=True) == b'{"v":1.25}'
        warn.assert_not_called()

    @pytest.mark.asyncio
    async def test_request_without_json_kwarg_untouched(self) -> None:
        """When caller doesn't pass json=, the request goes through unchanged (e.g. form data)."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request("POST", "/auth/login", data={"username": "u", "password": "p"})

        assert "content" not in captured
        assert captured["data"] == {"username": "u", "password": "p"}

    @pytest.mark.asyncio
    async def test_request_preserves_caller_headers(self) -> None:
        """Caller-supplied headers (Authorization, custom Content-Type) must survive."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request(
            "POST",
            "/records/42/data",
            json={"k": "v"},
            headers={"Authorization": "Bearer xxx", "Content-Type": "application/vnd.api+json"},
        )

        headers = captured["headers"]
        assert headers["Authorization"] == "Bearer xxx"
        assert headers["Content-Type"] == "application/vnd.api+json"

    @pytest.mark.asyncio
    async def test_request_adds_content_type_when_headers_lack_it(self) -> None:
        """If caller passes headers without Content-Type, the client fills it in."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request(
            "POST",
            "/records/42/data",
            json={"k": "v"},
            headers={"Authorization": "Bearer xxx"},
        )

        headers = captured["headers"]
        assert headers["Authorization"] == "Bearer xxx"
        assert headers["Content-Type"] == "application/json"

    @pytest.mark.asyncio
    async def test_request_headers_as_list_of_tuples(self) -> None:
        """httpx2 accepts headers= as a list of tuples — _request must handle it."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request(
            "POST",
            "/records/42/data",
            json={"k": "v"},
            headers=[("X-Trace", "abc")],
        )

        headers = captured["headers"]
        assert headers["X-Trace"] == "abc"
        assert headers["Content-Type"] == "application/json"

    @pytest.mark.asyncio
    async def test_request_headers_as_httpx2_headers_instance(self) -> None:
        """httpx2.Headers instance from caller must be respected as-is."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request(
            "POST",
            "/records/42/data",
            json={"k": "v"},
            headers=httpx2.Headers({"X-Trace": "abc"}),
        )

        headers = captured["headers"]
        assert headers["X-Trace"] == "abc"
        assert headers["Content-Type"] == "application/json"

    @pytest.mark.asyncio
    async def test_request_rejects_simultaneous_json_and_content(self) -> None:
        """httpx2 forbids json= + content= together; client must fail loudly, not overwrite."""
        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = AsyncMock(return_value=httpx2.Response(200, json={"ok": True}))

        with pytest.raises(TypeError, match="either json= or content="):
            await client._request(
                "POST",
                "/records/42/data",
                json={"a": 1},
                content=b"raw-binary",
            )

        client.client.request.assert_not_called()

    @pytest.mark.asyncio
    async def test_request_caller_content_type_case_insensitive(self) -> None:
        """A lowercase content-type from the caller must win over our default."""
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured.update(kwargs)
            return httpx2.Response(200, json={"ok": True})

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        await client._request(
            "POST",
            "/records/42/data",
            json={"k": "v"},
            headers={"content-type": "application/xml"},
        )

        headers = captured["headers"]
        # httpx2.Headers normalizes to a single case-insensitive entry.
        assert headers["Content-Type"] == "application/xml"
        assert headers["content-type"] == "application/xml"


@pytest.mark.asyncio
async def test_get_worker_fingerprint(monkeypatch) -> None:
    client = ClarinetClient("http://x/api", service_token="t", auto_login=False)

    async def fake_request(method, endpoint, **kwargs):
        assert (method, endpoint) == ("GET", "/pipelines/fingerprint")
        return httpx2.Response(200, json={"fingerprint": "1.0:abc"})

    monkeypatch.setattr(client, "_request", fake_request)
    try:
        assert await client.get_worker_fingerprint() == "1.0:abc"
    finally:
        await client.close()


async def test_get_worker_fingerprint_missing_field(monkeypatch) -> None:
    # A malformed 200 (no "fingerprint" key) surfaces as ClarinetAPIError,
    # not a raw KeyError, per the method's documented contract.
    client = ClarinetClient("http://x/api", service_token="t", auto_login=False)

    async def fake_request(method, endpoint, **kwargs):
        return httpx2.Response(200, json={"unexpected": "shape"})

    monkeypatch.setattr(client, "_request", fake_request)
    try:
        with pytest.raises(ClarinetAPIError):
            await client.get_worker_fingerprint()
    finally:
        await client.close()


class TestDownloadReport:
    """download_report fetches server-rendered SQL report bytes."""

    @pytest.mark.asyncio
    async def test_download_report_returns_bytes(self) -> None:
        captured: dict[str, object] = {}

        async def mock_request(method, url, **kwargs):
            captured["method"] = method
            captured["url"] = url
            captured.update(kwargs)
            return httpx2.Response(200, content=b"\xef\xbb\xbfa,b\r\n1,2\r\n")

        client = ClarinetClient("http://test/api", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        data = await client.download_report("monthly_summary", request_timeout=330)

        assert data == b"\xef\xbb\xbfa,b\r\n1,2\r\n"
        assert captured["method"] == "GET"
        assert str(captured["url"]).endswith("/admin/reports/monthly_summary/download")
        assert captured["params"] == {"format": "csv"}
        # The explicit per-request timeout must reach httpx2 (report SQL may
        # run for minutes — far beyond the client default).
        assert captured["timeout"] == 330


class TestClientTimeout:
    """The client owns an explicit httpx2 timeout instead of httpx2's 5 s default (#586)."""

    @pytest.mark.asyncio
    async def test_default_timeout_is_explicit(self) -> None:
        client = ClarinetClient("http://test", auto_login=False)
        try:
            assert client.client.timeout == httpx2.Timeout(60.0, connect=5.0)
        finally:
            await client.close()

    @pytest.mark.asyncio
    async def test_timeout_override_reaches_httpx2(self) -> None:
        client = ClarinetClient("http://test", auto_login=False, timeout=300)
        try:
            assert client.client.timeout == httpx2.Timeout(300)
        finally:
            await client.close()

    @pytest.mark.asyncio
    async def test_transport_error_names_exception_class(self) -> None:
        """``str(httpx2.ReadTimeout(""))`` is empty — the wrapped error must still say what happened."""

        async def mock_request(method, url, **kwargs):
            raise httpx2.ReadTimeout("")

        client = ClarinetClient("http://test", auto_login=False)
        client.client = AsyncMock()
        client.client.request = mock_request

        with pytest.raises(ClarinetAPIError) as exc_info:
            await client._request("POST", "/records/find", json={"limit": 500})

        assert "ReadTimeout" in str(exc_info.value)


MRN = "MRN-482"
PATIENT_NAME = "Ivan Probe-Patient"
PASSWORD = "correct-horse-482"


def _offline_client(
    handler: Callable[[httpx2.Request], httpx2.Response], *, log_requests: bool = True
) -> ClarinetClient:
    """A client whose transport answers from ``handler`` — no server, no network."""
    client = ClarinetClient("http://test", auto_login=False, log_requests=log_requests)
    client.client = httpx2.AsyncClient(
        base_url="http://test", transport=httpx2.MockTransport(handler)
    )
    return client


def _client_log_text(records: list[dict]) -> list[str]:
    """Message and ``extra`` of every record the client itself emitted."""
    return [
        f"{record['message']} {record['extra']}"
        for record in records
        if record["name"] == "clarinet.client"
    ]


class TestLogRequests:
    """``log_requests`` logs metadata only — never payloads or identifiers (#482)."""

    @pytest.mark.asyncio
    async def test_request_and_response_logs_carry_no_payload(
        self, captured_records: list[dict]
    ) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200, json={"items": [{"id": 1, "patient_id": MRN, "patient_name": PATIENT_NAME}]}
            )

        async with _offline_client(handler) as client:
            await client._request("GET", f"/patients/{MRN}")
            await client._request(
                "POST",
                "/records/find",
                json={"filters": [{"field": "patient_id", "value": MRN}], "limit": 1},
            )
            await client._request("GET", "/records", params={"record_status": MRN})

        messages = [record["message"] for record in captured_records]
        assert [m for m in messages if m.startswith("API Request:")] == [
            "API Request: GET /patients/{id}",
            "API Request: POST /records/find keys=[filters, limit]",
            "API Request: GET /records params=[record_status]",
        ]
        responses = [m for m in messages if m.startswith("API Response:")]
        assert len(responses) == 3
        assert all(m.startswith("API Response: 200 bytes=") for m in responses)
        assert not any(
            MRN in line or PATIENT_NAME in line for line in _client_log_text(captured_records)
        )

    @pytest.mark.asyncio
    async def test_login_password_never_reaches_log_records(
        self, captured_records: list[dict], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async with _offline_client(lambda request: httpx2.Response(204)) as client:
            monkeypatch.setattr(client, "get_me", AsyncMock(return_value=None))
            await client.login(username="doctor@example.test", password=PASSWORD)

        assert not any(PASSWORD in line for line in _client_log_text(captured_records))
        assert "API Request: POST /auth/login" in [record["message"] for record in captured_records]

    @pytest.mark.asyncio
    async def test_no_request_logs_when_disabled(self, captured_records: list[dict]) -> None:
        async with _offline_client(
            lambda request: httpx2.Response(200), log_requests=False
        ) as client:
            await client._request("GET", f"/patients/{MRN}")

        assert not [record for record in captured_records if record["message"].startswith("API ")]

    def test_safe_path_keeps_static_route_words_only(self) -> None:
        from clarinet.client import _safe_path

        assert _safe_path("/studies/1.2.3.4/series?anon_uid=9.8") == "/studies/{id}/series"
        assert _safe_path("/records/find/random") == "/records/find/random"
        # Masking is by allowlist, not by shape: an alphabetic MRN is an identifier too.
        assert _safe_path("/patients/smith") == "/patients/{id}"
