"""End-to-end integration tests for `POST /records/find` sort + cursor
pagination across more than one page of results.

The fixture seeds >100 records so `limit=100` always splits into at least
two pages, and each sort order is checked for:
  - correct in-page ordering for the column being sorted on
  - cross-page stability (cursor must not yield duplicates or skip rows)
  - no overlap between consecutive pages (strict total ordering)

Unlike `test_record_page.py` which goes through `RecordRepository.find_page`
directly, this file drives the API endpoint through the FastAPI test
client. That covers the routing layer, request validation, response
serialization, and the criteria-builder pipeline together.
"""

import base64
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import select

from clarinet.api.app import app
from clarinet.api.auth_config import current_active_user
from clarinet.models.base import DicomQueryLevel, RecordStatus
from clarinet.models.user import User, UserRole, UserRolesLink
from clarinet.repositories.patient_repository import PatientRepository
from clarinet.utils.auth import get_password_hash
from clarinet.utils.database import get_async_session
from tests.utils.factories import (
    make_patient,
    make_record_type,
    make_series,
    make_study,
    make_user,
    seed_record,
)
from tests.utils.urls import RECORDS_FIND

PAGE_LIMIT = 100
TOTAL_RECORDS = 220  # > 2x PAGE_LIMIT — third page exercises another cursor


@pytest_asyncio.fixture
async def big_dataset(test_session: AsyncSession):
    """Seed `TOTAL_RECORDS` records spread across multiple patients/studies
    /series/statuses/users so every sort order has a non-trivial ordering
    across two pages."""
    # Two extra users so user-sort has multiple non-NULL values to order.
    user_a = make_user(email="bigds_a@test.com")
    user_b = make_user(email="bigds_b@test.com")
    test_session.add_all([user_a, user_b])
    await test_session.commit()

    # 30 patients with one study each, half of the studies also get a series.
    repo_pat = PatientRepository(test_session)
    patients = []
    studies = []
    series_list = []
    for i in range(30):
        p = await repo_pat.create(make_patient(f"BIGDS_PAT_{i:03d}"))
        patients.append(p)
        study = make_study(p.id, f"1.2.3.940.{i:03d}")
        test_session.add(study)
        studies.append(study)
    await test_session.commit()

    for i, study in enumerate(studies):
        if i % 2 == 0:
            modality = "MR" if i % 4 == 0 else "CT"
            ser = make_series(study.study_uid, f"{study.study_uid}.1", num=1)
            ser.modality = modality
            test_session.add(ser)
            series_list.append(ser)
    await test_session.commit()

    # Two record types: one STUDY level (no series needed) + one SERIES
    # level (so half the rows have a series, half don't — for modality sort).
    rt_study = make_record_type("bigds-study-rt")
    rt_study.level = DicomQueryLevel.STUDY
    rt_series = make_record_type("bigds-series-rt")
    rt_series.level = DicomQueryLevel.SERIES
    test_session.add_all([rt_study, rt_series])
    await test_session.commit()

    series_by_study = {s.study_uid: s for s in series_list}
    statuses = list(RecordStatus)
    users = [user_a, user_b, None]  # None → unassigned, exercises NULLS LAST

    base_time = datetime(2025, 9, 1, 12, 0, 0, tzinfo=UTC)
    records = []
    for i in range(TOTAL_RECORDS):
        study = studies[i % len(studies)]
        if i % 2 == 0 and study.study_uid in series_by_study:
            rt_name = rt_series.name
            ser = series_by_study[study.study_uid]
            series_uid: str | None = ser.series_uid
        else:
            rt_name = rt_study.name
            series_uid = None
        rec = await seed_record(
            test_session,
            patient_id=study.patient_id,
            study_uid=study.study_uid,
            series_uid=series_uid,
            rt_name=rt_name,
            status=statuses[i % len(statuses)],
            user_id=users[i % len(users)].id if users[i % len(users)] else None,
            changed_at=base_time + timedelta(minutes=i),
        )
        records.append(rec)

    return {"records": records}


async def _fetch_all_pages(client: AsyncClient, body: dict[str, Any]) -> list[dict[str, Any]]:
    """Drain every page from /records/find with the given filter+sort body."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(20):  # safety bound
        payload = {**body, "limit": PAGE_LIMIT}
        if cursor is not None:
            payload["cursor"] = cursor
        resp = await client.post(RECORDS_FIND, json=payload)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        items.extend(data["items"])
        cursor = data.get("next_cursor")
        if cursor is None:
            break
    return items


class TestSortPaginationCrossPagesViaApi:
    """Verify that every sort order produces a stable total ordering when
    the result set spans multiple pages."""

    @pytest.mark.asyncio
    async def test_id_asc_pages_are_strictly_increasing(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "id_asc"})
        ids = [r["id"] for r in items]
        assert len(ids) == TOTAL_RECORDS
        assert ids == sorted(ids)
        assert len(set(ids)) == TOTAL_RECORDS

    @pytest.mark.asyncio
    async def test_id_desc_pages_are_strictly_decreasing(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "id_desc"})
        ids = [r["id"] for r in items]
        assert len(ids) == TOTAL_RECORDS
        assert ids == sorted(ids, reverse=True)
        assert len(set(ids)) == TOTAL_RECORDS

    @pytest.mark.asyncio
    async def test_id_asc_first_page_is_disjoint_from_second(
        self, client: AsyncClient, big_dataset
    ):
        """Explicit two-page check — the cursor must not let any row appear twice."""
        page1 = await client.post(RECORDS_FIND, json={"sort": "id_asc", "limit": PAGE_LIMIT})
        ids1 = [r["id"] for r in page1.json()["items"]]
        cursor = page1.json()["next_cursor"]
        assert cursor is not None
        page2 = await client.post(
            RECORDS_FIND,
            json={"sort": "id_asc", "limit": PAGE_LIMIT, "cursor": cursor},
        )
        ids2 = [r["id"] for r in page2.json()["items"]]
        assert max(ids1) < min(ids2)
        assert set(ids1).isdisjoint(set(ids2))

    @pytest.mark.asyncio
    async def test_changed_at_desc_pages_are_strictly_decreasing(
        self, client: AsyncClient, big_dataset
    ):
        items = await _fetch_all_pages(client, {"sort": "changed_at_desc"})
        assert len(items) == TOTAL_RECORDS
        timestamps = [r["changed_at"] for r in items]
        assert timestamps == sorted(timestamps, reverse=True)

    @pytest.mark.asyncio
    async def test_patient_asc_pages_are_non_decreasing(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "patient_asc"})
        patient_ids = [r["patient_id"] for r in items]
        assert patient_ids == sorted(patient_ids)
        assert len(items) == TOTAL_RECORDS

    @pytest.mark.asyncio
    async def test_patient_desc_pages_are_non_increasing(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "patient_desc"})
        patient_ids = [r["patient_id"] for r in items]
        assert patient_ids == sorted(patient_ids, reverse=True)

    @pytest.mark.asyncio
    async def test_record_type_asc_pages_are_non_decreasing(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "record_type_asc"})
        names = [r["record_type_name"] for r in items]
        assert names == sorted(names)

    @pytest.mark.asyncio
    async def test_user_asc_nulls_last_across_pages(self, client: AsyncClient, big_dataset):
        """Once the non-NULL user_id zone is exhausted, every remaining page
        must hold only NULL-user records — verified without a string-order
        assertion on the non-NULL prefix so the test stays PG-safe (where
        UUID columns sort by binary value, not lexicographic string)."""
        items = await _fetch_all_pages(client, {"sort": "user_asc"})
        user_ids = [r["user_id"] for r in items]
        non_null = [u for u in user_ids if u is not None]
        nulls = [u for u in user_ids if u is None]
        # NULLS LAST: the entire NULL block comes after the non-NULL block.
        assert user_ids == non_null + nulls
        # Within the non-NULL block, equal-uid runs are contiguous (the
        # tie-break is by id, but the sort key is user_id, so we only need
        # to assert that the user_ids partition into contiguous groups).
        seen: set[str] = set()
        prev: str | None = None
        for uid in non_null:
            if uid != prev:
                # Crossing into a new user_id — must not have appeared yet.
                assert uid not in seen
                seen.add(uid)
                prev = uid
        # We seeded one out of every three records as unassigned.
        assert len(nulls) > 0

    @pytest.mark.asyncio
    async def test_modality_asc_nulls_last_across_pages(self, client: AsyncClient, big_dataset):
        items = await _fetch_all_pages(client, {"sort": "modality_asc"})
        modalities = [r["series"]["modality"] if r.get("series") else None for r in items]
        non_null = [m for m in modalities if m is not None]
        nulls = [m for m in modalities if m is None]
        # NULLS LAST across pages.
        assert modalities == non_null + nulls
        # Modality is a plain VARCHAR — lexicographic order matches both
        # SQLite and PG, so the strict-sorted assertion is portable here.
        assert non_null == sorted(non_null)

    @pytest.mark.asyncio
    async def test_filter_plus_sort_cross_pages(self, client: AsyncClient, big_dataset):
        """Filter on a single record_type → ~half of TOTAL_RECORDS rows,
        which still exceeds PAGE_LIMIT, so cursor pagination must engage."""
        items = await _fetch_all_pages(
            client,
            {"sort": "id_asc", "record_type_name": "bigds-study-rt"},
        )
        ids = [r["id"] for r in items]
        # Every row must match the filter and be id-sorted.
        assert all(r["record_type_name"] == "bigds-study-rt" for r in items)
        assert ids == sorted(ids)
        assert len(ids) > PAGE_LIMIT  # would not stress cursor otherwise

    @pytest.mark.asyncio
    async def test_wo_user_filter_returns_only_unassigned(self, client: AsyncClient, big_dataset):
        """`wo_user=true` is the body-key that the frontend sends for the
        `__unassigned__` UI value — it must keep working alongside cursor
        pagination."""
        items = await _fetch_all_pages(client, {"sort": "id_asc", "wo_user": True})
        assert all(r["user_id"] is None for r in items)
        assert len(items) > 0


@pytest_asyncio.fixture
async def study_date_dataset(test_session: AsyncSession):
    """Three studies with distinct, unsorted dates + two patient-level
    records (study_uid None), so study_date sort covers date ordering,
    the id tie-break and the NULLS-LAST zone."""
    repo_pat = PatientRepository(test_session)
    patient = await repo_pat.create(make_patient("SDATE_PAT"))
    rt_patient = make_record_type("sdate-patient-rt")
    rt_patient.level = DicomQueryLevel.PATIENT
    rt_study = make_record_type("sdate-study-rt")
    rt_study.level = DicomQueryLevel.STUDY
    test_session.add_all([rt_patient, rt_study])

    studies = []
    for i, days in enumerate((10, 0, 5)):  # deliberately not sorted
        study = make_study(patient.id, f"1.2.3.950.{i}")
        study.date = date(2025, 6, 1) + timedelta(days=days)
        test_session.add(study)
        studies.append(study)
    await test_session.commit()

    for study in studies:
        await seed_record(
            test_session,
            patient_id=patient.id,
            study_uid=study.study_uid,
            series_uid=None,
            rt_name=rt_study.name,
        )
    for _ in range(2):
        await seed_record(
            test_session,
            patient_id=patient.id,
            study_uid=None,
            series_uid=None,
            rt_name=rt_patient.name,
        )


class TestStudyDateSortPagination:
    @pytest.mark.asyncio
    async def test_study_date_asc_nulls_last_ordered(self, client: AsyncClient, study_date_dataset):
        items = await _fetch_all_pages(client, {"sort": "study_date_asc"})
        dates = [r["study"]["date"] if r.get("study") else None for r in items]
        non_null = [d for d in dates if d is not None]
        nulls = [d for d in dates if d is None]
        assert dates == non_null + nulls  # NULLS LAST across pages
        assert non_null == sorted(non_null)  # ISO dates sort temporally in PG and SQLite
        assert len(items) == 5

    @pytest.mark.asyncio
    async def test_study_date_desc_nulls_last_ordered(
        self, client: AsyncClient, study_date_dataset
    ):
        items = await _fetch_all_pages(client, {"sort": "study_date_desc"})
        dates = [r["study"]["date"] if r.get("study") else None for r in items]
        non_null = [d for d in dates if d is not None]
        nulls = [d for d in dates if d is None]
        assert dates == non_null + nulls
        assert non_null == sorted(non_null, reverse=True)

    @pytest.mark.asyncio
    async def test_study_date_asc_cursor_roundtrip_crosses_null_zone(
        self, client: AsyncClient, study_date_dataset
    ):
        """limit=2 over 5 rows: page2 starts at the newest date (row 3) and
        ends in the NULL zone (row 4), page3 sits fully in the NULL zone —
        the cursor must survive both transitions, so drain every page until
        next_cursor is None."""
        page1 = await client.post(RECORDS_FIND, json={"sort": "study_date_asc", "limit": 2})
        assert page1.status_code == 200, page1.text
        cursor = page1.json()["next_cursor"]
        assert cursor is not None
        page2 = await client.post(
            RECORDS_FIND, json={"sort": "study_date_asc", "limit": 2, "cursor": cursor}
        )
        assert page2.status_code == 200, page2.text
        pages: list[list[str]] = [
            [r["id"] for r in page1.json()["items"]],
            [r["id"] for r in page2.json()["items"]],
        ]
        assert set(pages[0]).isdisjoint(set(pages[1]))

        # Drain the tail: page2's cursor is built in the NULL zone, so the
        # next request consumes the null-zone cursor branch.
        cursor = page2.json().get("next_cursor")
        for _ in range(10):  # safety bound — 5 rows at limit 2 cannot exceed 3 pages
            if cursor is None:
                break
            page = await client.post(
                RECORDS_FIND, json={"sort": "study_date_asc", "limit": 2, "cursor": cursor}
            )
            assert page.status_code == 200, page.text
            pages.append([r["id"] for r in page.json()["items"]])
            cursor = page.json().get("next_cursor")
        assert cursor is None, "pagination never terminated"

        all_ids = [rid for page_ids in pages for rid in page_ids]
        # Pages are pairwise disjoint and their union is the full dataset —
        # the fixture seeds exactly 5 records (3 dated + 2 patient-level),
        # so the cursor neither replayed nor skipped a row.
        assert len(set(all_ids)) == len(all_ids) == 5

    @pytest.mark.asyncio
    async def test_unknown_sort_value_rejected(self, client: AsyncClient):
        """Spec scenario "Unknown sort value": the `SortOrder` Literal rejects
        unknown values with 422 at request validation, before any DB access."""
        response = await client.post(RECORDS_FIND, json={"sort": "bogus"})
        assert response.status_code == 422


# --- Role/level/study/series filter combinations ---


@pytest_asyncio.fixture
async def role_level_dataset(test_session, role_sort_regular):
    """Mixed record types and DICOM contexts for exact filter combinations."""
    author_role = UserRole(name="role_filter_author")
    reader = role_sort_regular.name
    rt_patient = make_record_type(
        "filter-patient-rt", role_name=reader, level=DicomQueryLevel.PATIENT
    )
    rt_study = make_record_type("filter-study-rt", role_name=reader, level=DicomQueryLevel.STUDY)
    rt_series = make_record_type(
        "filter-series-rt", role_name=author_role.name, level=DicomQueryLevel.SERIES
    )

    repo_pat = PatientRepository(test_session)
    patient_a = await repo_pat.create(make_patient("FILTER_PAT_A"))
    patient_b = await repo_pat.create(make_patient("FILTER_PAT_B"))
    study_a1 = make_study(patient_a.id, "1.2.3.980.1")
    study_a2 = make_study(patient_a.id, "1.2.3.980.2")
    study_b = make_study(patient_b.id, "1.2.3.980.3")
    series_a = make_series(study_a1.study_uid, "1.2.3.980.1.1", num=1)
    series_b = make_series(study_a1.study_uid, "1.2.3.980.1.2", num=2)
    test_session.add_all(
        [
            author_role,
            rt_patient,
            rt_study,
            rt_series,
            study_a1,
            study_a2,
            study_b,
            series_a,
            series_b,
        ]
    )
    await test_session.commit()

    records = {
        "patient": await seed_record(
            test_session,
            patient_id=patient_a.id,
            study_uid=None,
            series_uid=None,
            rt_name=rt_patient.name,
        ),
        "study": await seed_record(
            test_session,
            patient_id=patient_a.id,
            study_uid=study_a1.study_uid,
            series_uid=None,
            rt_name=rt_study.name,
        ),
        "series_a": await seed_record(
            test_session,
            patient_id=patient_a.id,
            study_uid=study_a1.study_uid,
            series_uid=series_a.series_uid,
            rt_name=rt_series.name,
        ),
        "series_b": await seed_record(
            test_session,
            patient_id=patient_a.id,
            study_uid=study_a1.study_uid,
            series_uid=series_b.series_uid,
            rt_name=rt_series.name,
        ),
        "study_a2": await seed_record(
            test_session,
            patient_id=patient_a.id,
            study_uid=study_a2.study_uid,
            series_uid=None,
            rt_name=rt_study.name,
        ),
        "other_patient": await seed_record(
            test_session,
            patient_id=patient_b.id,
            study_uid=study_b.study_uid,
            series_uid=None,
            rt_name=rt_study.name,
        ),
    }
    return {
        "records": records,
        "patient_id": patient_a.id,
        "reader_role": reader,
        "author_role": author_role.name,
        "study_uid": study_a1.study_uid,
        "series_uid": series_a.series_uid,
    }


async def _find_ids(client: AsyncClient, body: dict[str, Any]) -> set[int]:
    response = await client.post(RECORDS_FIND, json={"sort": "id_asc", **body})
    assert response.status_code == 200, response.text
    return {record["id"] for record in response.json()["items"]}


class TestRoleLevelStudySeriesFilters:
    @pytest.mark.asyncio
    async def test_role_filter_is_exact_and_patient_scoped(self, client, role_level_dataset):
        data = role_level_dataset
        records = data["records"]
        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "role_name": data["reader_role"]},
        )
        assert ids == {records[key].id for key in ("patient", "study", "study_a2")}

        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "role_name": data["author_role"]},
        )
        assert ids == {records[key].id for key in ("series_a", "series_b")}

    @pytest.mark.asyncio
    async def test_level_filter_matches_record_type_level(self, client, role_level_dataset):
        data = role_level_dataset
        records = data["records"]
        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "level": "STUDY"},
        )
        assert ids == {records[key].id for key in ("study", "study_a2")}

        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "level": "PATIENT"},
        )
        assert ids == {records["patient"].id}

    @pytest.mark.asyncio
    async def test_study_includes_series_but_series_is_exact(self, client, role_level_dataset):
        data = role_level_dataset
        records = data["records"]
        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "study_uid": data["study_uid"]},
        )
        assert ids == {records[key].id for key in ("study", "series_a", "series_b")}

        ids = await _find_ids(
            client,
            {"patient_id": data["patient_id"], "series_uid": data["series_uid"]},
        )
        assert ids == {records["series_a"].id}

    @pytest.mark.asyncio
    async def test_all_filter_dimensions_compose_with_and(self, client, role_level_dataset):
        data = role_level_dataset
        records = data["records"]
        ids = await _find_ids(
            client,
            {
                "patient_id": data["patient_id"],
                "role_name": data["reader_role"],
                "level": "STUDY",
                "study_uid": data["study_uid"],
            },
        )
        assert ids == {records["study"].id}

        ids = await _find_ids(
            client,
            {"role_name": data["author_role"], "level": "STUDY"},
        )
        assert ids == set()

    @pytest.mark.asyncio
    async def test_selected_role_cannot_widen_rbac(self, regular_sort_client, role_level_dataset):
        data = role_level_dataset
        records = data["records"]
        ids = await _find_ids(regular_sort_client, {"role_name": data["author_role"]})
        assert ids == set()

        ids = await _find_ids(
            regular_sort_client,
            {"patient_id": data["patient_id"], "role_name": data["reader_role"]},
        )
        assert ids == {records[key].id for key in ("patient", "study", "study_a2")}


# --- Non-superuser: the study_date sort must not reveal masked dates ---


@pytest_asyncio.fixture
async def role_sort_regular(test_session):
    role = UserRole(name="role_sort_regular")
    test_session.add(role)
    await test_session.commit()
    await test_session.refresh(role)
    return role


@pytest_asyncio.fixture
async def regular_sort_client(test_session, test_settings, role_sort_regular):
    uid = uuid4()
    user = User(
        id=uid,
        email="sort_regular@test.com",
        hashed_password=get_password_hash("password"),
        is_active=True,
        is_verified=True,
        is_superuser=False,
    )
    test_session.add(user)
    await test_session.commit()
    test_session.add(UserRolesLink(user_id=uid, role_name=role_sort_regular.name))
    await test_session.commit()

    stmt = select(User).where(User.id == uid).options(selectinload(User.roles))
    regular = (await test_session.execute(stmt)).scalars().first()

    async def override_get_session():
        yield test_session

    app.dependency_overrides[get_async_session] = override_get_session
    app.dependency_overrides[current_active_user] = lambda: regular
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", cookies={}) as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def masked_study_date_dataset(test_session, role_sort_regular):
    """Six records visible to ``role_sort_regular``. A non-superuser is shown
    a different study date than the stored one on the two rows masked by
    ``mask_patient_data``; the other rows keep the stored date (specialist
    record type, study not yet anonymized, patient not anonymized, no study).

    Each row is ``{"id", "real", "shown"}`` — the stored date and the date a
    non-superuser sees — in insertion order, which is also record-id order.
    """
    rt_masked = make_record_type(
        "sdate-masked-rt", role_name=role_sort_regular.name, level=DicomQueryLevel.STUDY
    )
    rt_deanon = make_record_type(
        "sdate-deanon-rt",
        role_name=role_sort_regular.name,
        level=DicomQueryLevel.STUDY,
        mask_patient_data=False,
    )
    rt_patient = make_record_type(
        "sdate-masked-patient-rt", role_name=role_sort_regular.name, level=DicomQueryLevel.PATIENT
    )
    anon = make_patient("SDATE_ANON_PAT", "Anonymized", anon_name="ANON_SDATE")
    plain = make_patient("SDATE_PLAIN_PAT", "Not Anonymized")
    test_session.add_all([rt_masked, rt_deanon, rt_patient, anon, plain])
    await test_session.commit()

    # (patient, stored date, study anonymized, record type, date shown to a non-superuser)
    rows = [
        (anon, date(2025, 1, 5), True, rt_masked, "1976-01-01"),
        (anon, date(2025, 3, 20), True, rt_masked, "1976-01-01"),
        (anon, date(2025, 4, 15), True, rt_deanon, "2025-04-15"),
        (anon, date(2025, 2, 1), False, rt_masked, "2025-02-01"),
        (plain, date(2025, 2, 10), False, rt_masked, "2025-02-10"),
    ]
    records = []
    for i, (patient, stored, anonymized, rt, shown) in enumerate(rows):
        study = make_study(patient.id, f"1.2.3.970.{i}")
        study.date = stored
        study.anon_uid = f"ANON_SDATE_{i}" if anonymized else None
        test_session.add(study)
        await test_session.commit()
        rec = await seed_record(
            test_session,
            patient_id=patient.id,
            study_uid=study.study_uid,
            series_uid=None,
            rt_name=rt.name,
        )
        records.append({"id": rec.id, "real": stored.isoformat(), "shown": shown})
    rec = await seed_record(
        test_session,
        patient_id=plain.id,
        study_uid=None,
        series_uid=None,
        rt_name=rt_patient.name,
    )
    records.append({"id": rec.id, "real": None, "shown": None})
    return records


def _cursor_sort_key(cursor: str) -> Any:
    """Sort key carried by a keyset cursor (base64 JSON, version-1 payload)."""
    return json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))["k"]


async def _drain_one_row_per_page(
    client: AsyncClient, sort: str
) -> tuple[list[int], list[Any], list[Any]]:
    """Page through /records/find one row at a time.

    Returns the record ids, the study date each row shows, and the sort key
    of every cursor issued (one per row except the last).
    """
    ids: list[int] = []
    shown: list[Any] = []
    keys: list[Any] = []
    cursor = None
    for _ in range(20):  # safety bound
        body: dict[str, Any] = {"sort": sort, "limit": 1}
        if cursor is not None:
            body["cursor"] = cursor
        resp = await client.post(RECORDS_FIND, json=body)
        assert resp.status_code == 200, resp.text
        page = resp.json()
        if not page["items"]:
            break
        record = page["items"][0]
        ids.append(record["id"])
        shown.append(record["study"]["date"] if record["study"] else None)
        cursor = page["next_cursor"]
        if cursor is None:
            break
        keys.append(_cursor_sort_key(cursor))
    return ids, shown, keys


def _keyset_order(rows: list[dict[str, Any]], key: str, *, reverse: bool) -> list[int]:
    """Record ids in keyset order by ``rows[key]``: NULLS LAST, ties by id."""
    dated = sorted((r for r in rows if r[key] is not None), key=lambda r: r[key], reverse=reverse)
    return [r["id"] for r in dated] + [r["id"] for r in rows if r[key] is None]


class TestStudyDateSortMasking:
    """The study_date sort must not tell a non-superuser more about a masked
    study than its row already shows: the ordering and the cursor key use the
    date that viewer is shown, never the stored one."""

    @pytest.mark.asyncio
    async def test_non_superuser_sorts_and_pages_on_the_shown_date(
        self, regular_sort_client, masked_study_date_dataset
    ):
        rows = masked_study_date_dataset
        masked_real = {r["real"] for r in rows if r["shown"] != r["real"]}
        assert masked_real == {"2025-01-05", "2025-03-20"}
        for sort, reverse in (("study_date_asc", False), ("study_date_desc", True)):
            ids, shown, keys = await _drain_one_row_per_page(regular_sort_client, sort)
            assert len(set(ids)) == len(rows), sort
            assert ids == _keyset_order(rows, "shown", reverse=reverse), sort
            # Every cursor carries exactly the date its row displays.
            assert keys == shown[:-1], sort
            assert masked_real.isdisjoint(keys), sort

    @pytest.mark.asyncio
    async def test_superuser_sorts_and_pages_on_the_stored_date(
        self, client, masked_study_date_dataset
    ):
        rows = masked_study_date_dataset
        for sort, reverse in (("study_date_asc", False), ("study_date_desc", True)):
            ids, shown, keys = await _drain_one_row_per_page(client, sort)
            assert ids == _keyset_order(rows, "real", reverse=reverse), sort
            assert keys == shown[:-1], sort
