"""Integration tests for cursor-based keyset pagination (find_page)."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import DateTime, String, bindparam, delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from clarinet.models.base import DicomQueryLevel, RecordStatus
from clarinet.models.patient import Patient
from clarinet.models.record import Record, RecordType
from clarinet.models.study import Series, Study
from clarinet.repositories.record_repository import (
    RecordRepository,
    RecordSearchCriteria,
)
from clarinet.utils.pagination import InvalidCursorError, encode_cursor
from tests.utils.factories import (
    make_patient,
    make_record_type,
    make_series,
    make_study,
    make_user,
    seed_record,
)
from tests.utils.urls import RECORDS_FIND, RECORDS_FIND_RANDOM


@pytest_asyncio.fixture
async def page_env(test_session: AsyncSession):
    """Seed 8 records with distinct changed_at timestamps."""
    pat = make_patient("PAGE_PAT")
    test_session.add(pat)
    await test_session.commit()

    study = make_study("PAGE_PAT", "1.2.3.900")
    test_session.add(study)
    await test_session.commit()

    series = make_series("1.2.3.900", "1.2.3.900.1")
    test_session.add(series)
    await test_session.commit()

    rt = make_record_type("page-test-rt")
    test_session.add(rt)
    await test_session.commit()

    base_time = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    records = []
    for i in range(8):
        rec = await seed_record(
            test_session,
            patient_id="PAGE_PAT",
            study_uid="1.2.3.900",
            series_uid="1.2.3.900.1",
            rt_name="page-test-rt",
            changed_at=base_time + timedelta(hours=i),
        )
        records.append(rec)

    repo = RecordRepository(test_session)
    return {
        "repo": repo,
        "records": records,
        "criteria": RecordSearchCriteria(patient_id="PAGE_PAT"),
    }


class TestFindPageBasic:
    @pytest.mark.asyncio
    async def test_first_page(self, page_env):
        result = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, sort="changed_at_desc"
        )
        assert len(result.records) == 3
        assert result.next_cursor is not None
        # changed_at_desc: newest first
        ids = [r.id for r in result.records]
        assert ids == sorted(ids, reverse=True)

    @pytest.mark.asyncio
    async def test_second_page_via_cursor(self, page_env):
        first = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, sort="changed_at_desc"
        )
        second = await page_env["repo"].find_page(
            page_env["criteria"], cursor=first.next_cursor, limit=3, sort="changed_at_desc"
        )
        assert len(second.records) == 3
        assert second.next_cursor is not None
        # No overlap between pages
        first_ids = {r.id for r in first.records}
        second_ids = {r.id for r in second.records}
        assert first_ids.isdisjoint(second_ids)

    @pytest.mark.asyncio
    async def test_last_page_no_cursor(self, page_env):
        # Fetch all 8 records in pages of 3: 3+3+2
        first = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, sort="changed_at_desc"
        )
        second = await page_env["repo"].find_page(
            page_env["criteria"], cursor=first.next_cursor, limit=3, sort="changed_at_desc"
        )
        third = await page_env["repo"].find_page(
            page_env["criteria"], cursor=second.next_cursor, limit=3, sort="changed_at_desc"
        )
        assert len(third.records) == 2
        assert third.next_cursor is None

    @pytest.mark.asyncio
    async def test_all_records_covered(self, page_env):
        """Iterating through all pages yields all 8 records without duplicates."""
        all_ids: list[int] = []
        cursor = None
        for _ in range(10):  # safety limit
            result = await page_env["repo"].find_page(
                page_env["criteria"], cursor=cursor, limit=3, sort="changed_at_desc"
            )
            all_ids.extend(r.id for r in result.records)
            if result.next_cursor is None:
                break
            cursor = result.next_cursor
        assert len(all_ids) == 8
        assert len(set(all_ids)) == 8


class TestFindPageTotal:
    @pytest.mark.asyncio
    async def test_total_counts_the_full_set_on_the_first_page(self, page_env):
        result = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, include_total=True
        )
        assert len(result.records) == 3
        assert result.next_cursor is not None
        assert result.total == 8

    @pytest.mark.asyncio
    async def test_total_is_independent_of_the_cursor(self, page_env):
        first = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, include_total=True
        )
        assert first.next_cursor is not None
        second = await page_env["repo"].find_page(
            page_env["criteria"], cursor=first.next_cursor, limit=3, include_total=True
        )
        assert second.total == 8

    @pytest.mark.asyncio
    async def test_total_is_none_unless_requested(self, page_env):
        result = await page_env["repo"].find_page(page_env["criteria"], cursor=None, limit=3)
        assert result.total is None

    @pytest.mark.asyncio
    async def test_total_follows_the_callers_scope(
        self, test_session, test_user, test_patient, test_study
    ):
        rt = RecordType(
            name="upu-study-rt-total",
            unique_by=frozenset({"user"}),
            level=DicomQueryLevel.STUDY,
        )
        test_session.add(rt)
        await test_session.commit()

        finished = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=test_user.id,
            status=RecordStatus.finished,
        )
        unassigned_dup = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=None,
            status=RecordStatus.pending,
        )

        repo = RecordRepository(test_session)
        criteria = RecordSearchCriteria(
            user_id=test_user.id,
            include_unassigned=True,
            exclude_unique_violations=True,
        )
        paged_ids: list[int] = []
        cursor = None
        total = None
        for _ in range(10):
            result = await repo.find_page(criteria, cursor=cursor, limit=1, include_total=True)
            total = result.total
            paged_ids.extend(record.id for record in result.records)
            if result.next_cursor is None:
                break
            cursor = result.next_cursor

        assert total == len(paged_ids)
        assert finished.id in paged_ids
        assert unassigned_dup.id not in paged_ids

    @pytest.mark.asyncio
    async def test_endpoint_returns_total_when_requested(self, client, page_env):
        resp = await client.post(
            RECORDS_FIND,
            json={"patient_id": "PAGE_PAT", "limit": 3, "include_total": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 3
        assert data["total"] == 8

    @pytest.mark.asyncio
    async def test_endpoint_omits_total_by_default(self, client, page_env):
        resp = await client.post(
            RECORDS_FIND,
            json={"patient_id": "PAGE_PAT", "limit": 3},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] is None

    @pytest.mark.asyncio
    async def test_endpoint_total_is_scoped_by_the_filters(self, client, page_env):
        resp = await client.post(
            RECORDS_FIND,
            json={"patient_id": "NONEXISTENT", "include_total": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0


class TestFindPageSortOrders:
    @pytest.mark.asyncio
    async def test_id_asc(self, page_env):
        result = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=4, sort="id_asc"
        )
        ids = [r.id for r in result.records]
        assert ids == sorted(ids)
        assert result.next_cursor is not None

    @pytest.mark.asyncio
    async def test_id_desc(self, page_env):
        result = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=4, sort="id_desc"
        )
        ids = [r.id for r in result.records]
        assert ids == sorted(ids, reverse=True)

    @pytest.mark.asyncio
    async def test_id_asc_full_iteration(self, page_env):
        all_ids: list[int] = []
        cursor = None
        for _ in range(10):
            result = await page_env["repo"].find_page(
                page_env["criteria"], cursor=cursor, limit=3, sort="id_asc"
            )
            all_ids.extend(r.id for r in result.records)
            if result.next_cursor is None:
                break
            cursor = result.next_cursor
        assert all_ids == sorted(all_ids)
        assert len(all_ids) == 8


class TestFindPageCursorErrors:
    @pytest.mark.asyncio
    async def test_invalid_cursor_raises(self, page_env):
        with pytest.raises(InvalidCursorError):
            await page_env["repo"].find_page(
                page_env["criteria"], cursor="bad-cursor", limit=3, sort="changed_at_desc"
            )

    @pytest.mark.asyncio
    async def test_sort_mismatch_raises(self, page_env):
        first = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=3, sort="changed_at_desc"
        )
        with pytest.raises(InvalidCursorError, match="does not match"):
            await page_env["repo"].find_page(
                page_env["criteria"], cursor=first.next_cursor, limit=3, sort="id_asc"
            )

    @pytest.mark.asyncio
    async def test_changed_at_desc_null_key_cursor_raises(self, page_env):
        tampered = encode_cursor("changed_at_desc", None, 1)
        with pytest.raises(InvalidCursorError, match="null key"):
            await page_env["repo"].find_page(
                page_env["criteria"], cursor=tampered, limit=3, sort="changed_at_desc"
            )


class TestFindPageEdgeCases:
    @pytest.mark.asyncio
    async def test_limit_larger_than_total(self, page_env):
        result = await page_env["repo"].find_page(
            page_env["criteria"], cursor=None, limit=100, sort="changed_at_desc"
        )
        assert len(result.records) == 8
        assert result.next_cursor is None

    @pytest.mark.asyncio
    async def test_empty_result(self, page_env):
        criteria = RecordSearchCriteria(patient_id="NONEXISTENT")
        result = await page_env["repo"].find_page(
            criteria, cursor=None, limit=10, sort="changed_at_desc"
        )
        assert len(result.records) == 0
        assert result.next_cursor is None

    @pytest.mark.asyncio
    async def test_random_one_incompatible(self, page_env):
        criteria = RecordSearchCriteria(patient_id="PAGE_PAT", random_one=True)
        with pytest.raises(Exception, match="random_one"):
            await page_env["repo"].find_page(criteria, cursor=None, limit=3, sort="changed_at_desc")


class TestFindRandomRecord:
    @pytest.mark.asyncio
    async def test_random_returns_one_record(self, page_env):
        criteria = RecordSearchCriteria(patient_id="PAGE_PAT")
        record = await page_env["repo"].find_random(criteria)
        assert record is not None
        assert record.patient_id == "PAGE_PAT"

    @pytest.mark.asyncio
    async def test_random_no_match_returns_none(self, page_env):
        criteria = RecordSearchCriteria(patient_id="NONEXISTENT")
        record = await page_env["repo"].find_random(criteria)
        assert record is None


class TestFindRandomEndpoint:
    @pytest.mark.asyncio
    async def test_returns_one_record(self, client, page_env):
        resp = await client.post(RECORDS_FIND_RANDOM, json={"patient_id": "PAGE_PAT"})
        assert resp.status_code == 200
        data = resp.json()
        assert data is not None
        assert data["patient_id"] == "PAGE_PAT"

    @pytest.mark.asyncio
    async def test_no_match_returns_null(self, client, page_env):
        resp = await client.post(RECORDS_FIND_RANDOM, json={"patient_id": "NONEXISTENT"})
        assert resp.status_code == 200
        assert resp.json() is None

    @pytest.mark.asyncio
    async def test_rejects_pagination_fields(self, client, page_env):
        resp = await client.post(
            RECORDS_FIND_RANDOM,
            json={"patient_id": "PAGE_PAT", "cursor": "abc"},
        )
        assert resp.status_code == 422


class TestFindPageUniqueViolationFilter:
    """Tests for RecordSearchCriteria.exclude_unique_violations in find_page.

    Verifies that the criteria flag wires the existing
    ``_unique_by_violation_filter`` into ``find_page`` for unassigned
    records of ``unique_by`` types, while leaving non-unique types and
    superuser-style queries (flag off) untouched.
    """

    @pytest.mark.asyncio
    async def test_flag_hides_unassigned_violating_record(
        self, test_session, test_user, test_patient, test_study
    ):
        rt = RecordType(
            name="upu-study-rt",
            unique_by=frozenset({"user"}),
            level=DicomQueryLevel.STUDY,
        )
        test_session.add(rt)
        await test_session.commit()

        finished = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=test_user.id,
            status=RecordStatus.finished,
        )
        unassigned_dup = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=None,
            status=RecordStatus.pending,
        )

        repo = RecordRepository(test_session)
        criteria = RecordSearchCriteria(
            user_id=test_user.id,
            include_unassigned=True,
            exclude_unique_violations=True,
        )
        result = await repo.find_page(criteria, cursor=None, limit=50, sort="changed_at_desc")
        ids = [r.id for r in result.records]
        assert finished.id in ids
        assert unassigned_dup.id not in ids

    @pytest.mark.asyncio
    async def test_flag_off_keeps_unassigned_violating_record(
        self, test_session, test_user, test_patient, test_study
    ):
        rt = RecordType(
            name="upu-study-rt-off",
            unique_by=frozenset({"user"}),
            level=DicomQueryLevel.STUDY,
        )
        test_session.add(rt)
        await test_session.commit()

        finished = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=test_user.id,
            status=RecordStatus.finished,
        )
        unassigned_dup = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=None,
            status=RecordStatus.pending,
        )

        repo = RecordRepository(test_session)
        criteria = RecordSearchCriteria(
            user_id=test_user.id,
            include_unassigned=True,
            exclude_unique_violations=False,
        )
        result = await repo.find_page(criteria, cursor=None, limit=50, sort="changed_at_desc")
        ids = [r.id for r in result.records]
        assert finished.id in ids
        assert unassigned_dup.id in ids

    @pytest.mark.asyncio
    async def test_flag_does_not_hide_non_unique_type(
        self, test_session, test_user, test_patient, test_study
    ):
        rt = RecordType(
            name="non-upu-rt",
            unique_by=None,
            level=DicomQueryLevel.STUDY,
        )
        test_session.add(rt)
        await test_session.commit()

        finished = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=test_user.id,
            status=RecordStatus.finished,
        )
        unassigned = await seed_record(
            test_session,
            patient_id=test_patient.id,
            study_uid=test_study.study_uid,
            series_uid=None,
            rt_name=rt.name,
            user_id=None,
            status=RecordStatus.pending,
        )

        repo = RecordRepository(test_session)
        criteria = RecordSearchCriteria(
            user_id=test_user.id,
            include_unassigned=True,
            exclude_unique_violations=True,
        )
        result = await repo.find_page(criteria, cursor=None, limit=50, sort="changed_at_desc")
        ids = [r.id for r in result.records]
        assert finished.id in ids
        assert unassigned.id in ids


@pytest_asyncio.fixture
async def sort_env(test_session: AsyncSession, fresh_session: AsyncSession):
    """Seed records with deliberately varied (record_type, status, patient,
    user, modality) so each sort order produces a distinguishable ordering.

    Seeding happens on `test_session`, but the `RecordRepository` returned
    to the test uses `fresh_session` — that keeps the identity map empty
    when `find_page()` runs, so any future regression that drops
    `selectinload(Record.series)` would surface as a `MissingGreenlet`
    in `extract_key`'s `r.series.modality` access rather than silently
    succeeding off the cached relationship."""
    user_a = make_user(email="a_user@test.com")
    user_b = make_user(email="b_user@test.com")
    test_session.add_all([user_a, user_b])
    await test_session.commit()

    pat_a = make_patient("SORT_PAT_A")
    pat_b = make_patient("SORT_PAT_B")
    pat_c = make_patient("SORT_PAT_C")
    test_session.add_all([pat_a, pat_b, pat_c])
    await test_session.commit()

    study_a = make_study("SORT_PAT_A", "1.2.3.910")
    study_b = make_study("SORT_PAT_B", "1.2.3.911")
    study_c = make_study("SORT_PAT_C", "1.2.3.912")
    test_session.add_all([study_a, study_b, study_c])
    await test_session.commit()

    series_ct = make_series("1.2.3.910", "1.2.3.910.1", num=1)
    series_ct.modality = "CT"
    series_mr = make_series("1.2.3.911", "1.2.3.911.1", num=1)
    series_mr.modality = "MR"
    test_session.add_all([series_ct, series_mr])
    await test_session.commit()

    rt_alpha = make_record_type("sort-rt-alpha")
    rt_beta = make_record_type("sort-rt-beta")
    test_session.add_all([rt_alpha, rt_beta])
    await test_session.commit()

    base_time = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    # Five records: each varies one dimension while sharing others, so any
    # asc sort by that dimension yields a predictable order.
    r1 = await seed_record(
        test_session,
        patient_id="SORT_PAT_A",
        study_uid="1.2.3.910",
        series_uid="1.2.3.910.1",
        rt_name="sort-rt-alpha",
        status=RecordStatus.failed,
        user_id=user_a.id,
        changed_at=base_time,
    )
    r2 = await seed_record(
        test_session,
        patient_id="SORT_PAT_A",
        study_uid="1.2.3.910",
        series_uid="1.2.3.910.1",
        rt_name="sort-rt-beta",
        status=RecordStatus.pending,
        user_id=user_b.id,
        changed_at=base_time + timedelta(hours=1),
    )
    r3 = await seed_record(
        test_session,
        patient_id="SORT_PAT_B",
        study_uid="1.2.3.911",
        series_uid="1.2.3.911.1",
        rt_name="sort-rt-alpha",
        status=RecordStatus.finished,
        user_id=user_a.id,
        changed_at=base_time + timedelta(hours=2),
    )
    r4 = await seed_record(
        test_session,
        patient_id="SORT_PAT_C",
        study_uid="1.2.3.912",
        series_uid=None,  # no series → modality NULL
        rt_name="sort-rt-beta",
        status=RecordStatus.inwork,
        user_id=None,  # unassigned → user_id NULL
        changed_at=base_time + timedelta(hours=3),
    )
    r5 = await seed_record(
        test_session,
        patient_id="SORT_PAT_C",
        study_uid="1.2.3.912",
        series_uid=None,
        rt_name="sort-rt-beta",
        status=RecordStatus.blocked,
        user_id=user_b.id,
        changed_at=base_time + timedelta(hours=4),
    )

    repo = RecordRepository(fresh_session)
    return {
        "repo": repo,
        "records": [r1, r2, r3, r4, r5],
        "users": {"a": user_a, "b": user_b},
    }


class TestFindPageExtendedSort:
    """Server-side sort across non-id, non-changed_at columns."""

    @pytest.mark.asyncio
    async def test_sort_by_record_type_asc(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="record_type_asc"
        )
        names = [r.record_type_name for r in result.records]
        assert names == sorted(names)
        # Within a single record_type, tie-break is Record.id ASC.
        alphas = [r.id for r in result.records if r.record_type_name == "sort-rt-alpha"]
        assert alphas == sorted(alphas)

    @pytest.mark.asyncio
    async def test_sort_by_record_type_desc(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="record_type_desc"
        )
        names = [r.record_type_name for r in result.records]
        assert names == sorted(names, reverse=True)

    @pytest.mark.asyncio
    async def test_sort_by_status_asc_desc_are_mirrored(self, sort_env):
        """Status sort is DB-dependent (PostgreSQL native enum sorts by
        definition order, SQLite TEXT sorts alphabetically), so the test
        only verifies that ASC and DESC are mirror images of each other and
        that all seeded records are returned."""
        asc = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="status_asc"
        )
        desc = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="status_desc"
        )
        asc_ids = [r.id for r in asc.records]
        desc_ids = [r.id for r in desc.records]
        seeded_ids = {r.id for r in sort_env["records"]}

        # All 5 seeded records present in both directions.
        assert set(asc_ids) == seeded_ids
        assert set(desc_ids) == seeded_ids
        # All seeded records use distinct statuses, so no tie-break
        # ambiguity — desc must be the exact reverse of asc.
        assert asc_ids == desc_ids[::-1]

    @pytest.mark.asyncio
    async def test_sort_by_patient_asc(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="patient_asc"
        )
        pats = [r.patient_id for r in result.records]
        assert pats == sorted(pats)

    @pytest.mark.asyncio
    async def test_sort_by_patient_desc(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="patient_desc"
        )
        pats = [r.patient_id for r in result.records]
        assert pats == sorted(pats, reverse=True)

    @pytest.mark.asyncio
    async def test_sort_by_user_asc_nulls_last(self, sort_env):
        """user_id sort puts NULL (unassigned) at the end in asc order.

        Does NOT assert the lexicographic order of non-NULL UUIDs against
        `sorted(_, key=str)`: PostgreSQL sorts the `UUID` column by binary
        value, which only coincides with hex-string order for canonical
        UUIDs. The NULLS-LAST partition is the load-bearing property; the
        inter-UUID order is the DB's natural one.
        """
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="user_asc"
        )
        user_ids = [r.user_id for r in result.records]
        non_null = [u for u in user_ids if u is not None]
        nulls = [u for u in user_ids if u is None]
        assert user_ids == non_null + nulls
        assert len(nulls) > 0

    @pytest.mark.asyncio
    async def test_sort_by_user_desc_nulls_last(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="user_desc"
        )
        user_ids = [r.user_id for r in result.records]
        non_null = [u for u in user_ids if u is not None]
        nulls = [u for u in user_ids if u is None]
        assert user_ids == non_null + nulls
        assert len(nulls) > 0

    @pytest.mark.asyncio
    async def test_sort_by_modality_asc_nulls_last(self, sort_env):
        """Records without a series have NULL modality — must sort last in asc."""
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="modality_asc"
        )
        modalities = [r.series.modality if r.series else None for r in result.records]
        non_null = [m for m in modalities if m is not None]
        nulls = [m for m in modalities if m is None]
        assert modalities == non_null + nulls
        assert non_null == sorted(non_null)

    @pytest.mark.asyncio
    async def test_sort_by_modality_desc_nulls_last(self, sort_env):
        result = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=10, sort="modality_desc"
        )
        modalities = [r.series.modality if r.series else None for r in result.records]
        non_null = [m for m in modalities if m is not None]
        nulls = [m for m in modalities if m is None]
        assert modalities == non_null + nulls
        assert non_null == sorted(non_null, reverse=True)

    @pytest.mark.asyncio
    async def test_cursor_stability_extended_sort(self, sort_env):
        """Paginating across two pages must yield each record exactly once."""
        first = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=2, sort="patient_asc"
        )
        second = await sort_env["repo"].find_page(
            RecordSearchCriteria(),
            cursor=first.next_cursor,
            limit=10,
            sort="patient_asc",
        )
        all_ids = [r.id for r in first.records] + [r.id for r in second.records]
        assert len(all_ids) == 5
        assert len(set(all_ids)) == 5  # no duplicates

    @pytest.mark.asyncio
    async def test_cursor_stability_descending_sort(self, sort_env):
        """Exercise the `sort_col < literal` branch of `_keyset_where` plus the
        ascending Record.id tie-break used by every non-legacy DESC sort."""
        first = await sort_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=2, sort="patient_desc"
        )
        second = await sort_env["repo"].find_page(
            RecordSearchCriteria(),
            cursor=first.next_cursor,
            limit=10,
            sort="patient_desc",
        )
        all_ids = [r.id for r in first.records] + [r.id for r in second.records]
        assert len(all_ids) == 5
        assert len(set(all_ids)) == 5  # no duplicates
        # First page must hold the largest patient_id values.
        first_patients = [r.patient_id for r in first.records]
        second_patients = [r.patient_id for r in second.records]
        assert max(second_patients) <= min(first_patients)


_KEYSET_PATIENT_ID = "KEYSET_TIE_PAT"
_KEYSET_STUDY_UID = "1.2.3.990"
_KEYSET_SERIES_UID = "1.2.3.990.1"
_KEYSET_RT_NAME = "keyset-tie-rt"


@pytest_asyncio.fixture
async def keyset_tie_env(test_session: AsyncSession):
    """Seed an isolated patient scope and clean up rows after each test.

    ``keyset_tie_env["seed"]`` accepts ``(raw_string, instant)`` pairs. When
    ``raw_string`` is given on SQLite it is written verbatim via raw SQL so
    19-char ``CURRENT_TIMESTAMP`` strings (without fractional seconds) can
    reproduce the mixed TEXT format stored by ``server_default``.
    """
    test_session.add(make_patient(_KEYSET_PATIENT_ID))
    await test_session.commit()
    test_session.add(make_study(_KEYSET_PATIENT_ID, _KEYSET_STUDY_UID))
    await test_session.commit()
    test_session.add(make_series(_KEYSET_STUDY_UID, _KEYSET_SERIES_UID, num=1))
    await test_session.commit()
    test_session.add(make_record_type(_KEYSET_RT_NAME))
    await test_session.commit()

    async def seed(specs: list[tuple[str | None, datetime]]) -> list[tuple[datetime, int]]:
        pairs: list[tuple[datetime, int]] = []
        raw_updates: list[tuple[int, str]] = []
        for raw_str, instant in specs:
            rec = await seed_record(
                test_session,
                patient_id=_KEYSET_PATIENT_ID,
                study_uid=_KEYSET_STUDY_UID,
                series_uid=_KEYSET_SERIES_UID,
                rt_name=_KEYSET_RT_NAME,
                changed_at=instant,
            )
            assert rec.id is not None
            pairs.append((instant, rec.id))
            if raw_str is not None:
                raw_updates.append((rec.id, raw_str))

        is_sqlite = test_session.get_bind().dialect.name == "sqlite"
        for rid, raw_str in raw_updates:
            if is_sqlite:
                stmt = text("UPDATE record SET changed_at = :v WHERE id = :id").bindparams(
                    bindparam("v", type_=String())
                )
                value: str | datetime = raw_str
            else:
                stmt = text("UPDATE record SET changed_at = :v WHERE id = :id").bindparams(
                    bindparam("v", type_=DateTime(timezone=True))
                )
                value = datetime.fromisoformat(raw_str).replace(tzinfo=UTC)
            await test_session.execute(stmt, {"v": value, "id": rid})
        await test_session.commit()
        test_session.expire_all()
        return pairs

    try:
        yield {"session": test_session, "seed": seed}
    finally:
        await test_session.rollback()
        await test_session.execute(delete(Record).where(Record.patient_id == _KEYSET_PATIENT_ID))
        await test_session.execute(delete(Series).where(Series.series_uid == _KEYSET_SERIES_UID))
        await test_session.execute(delete(Study).where(Study.study_uid == _KEYSET_STUDY_UID))
        await test_session.execute(delete(Patient).where(Patient.id == _KEYSET_PATIENT_ID))
        await test_session.execute(delete(RecordType).where(RecordType.name == _KEYSET_RT_NAME))
        await test_session.commit()
        test_session.expire_all()


class TestFindPageKeysetTies:
    @pytest.mark.asyncio
    async def test_whole_second_tie_pages_without_repeats(self, keyset_tie_env):
        base = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
        pairs = await keyset_tie_env["seed"]([("2026-03-01 12:00:00", base) for _ in range(150)])
        expected_ids = [rid for _, rid in sorted(pairs, key=lambda p: (p[0], p[1]), reverse=True)]
        repo = RecordRepository(keyset_tie_env["session"])
        criteria = RecordSearchCriteria(patient_id=_KEYSET_PATIENT_ID)

        page1 = await repo.find_page(
            criteria, cursor=None, limit=100, sort="changed_at_desc", include_total=True
        )
        page1_ids = [r.id for r in page1.records]
        assert len(page1_ids) == 100
        assert page1.total == 150
        assert page1.next_cursor is not None

        page2 = await repo.find_page(
            criteria, cursor=page1.next_cursor, limit=100, sort="changed_at_desc"
        )
        page2_ids = [r.id for r in page2.records]
        assert len(page2_ids) == 50
        assert page2.next_cursor is None
        assert page1_ids + page2_ids == expected_ids

    @pytest.mark.asyncio
    async def test_mixed_precision_timestamps_paginate_in_order(self, keyset_tie_env):
        base = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
        raw_variants = [
            ("2026-03-01 12:00:00", base),
            ("2026-03-01 12:00:00.000000", base),
            ("2026-03-01 12:00:00.000001", base.replace(microsecond=1)),
            ("2026-03-01 12:00:00.123456", base.replace(microsecond=123456)),
        ]
        specs: list[tuple[str | None, datetime]] = [raw_variants[i % 4] for i in range(24)]
        specs.extend(
            [
                (None, base.replace(microsecond=500000)),
                (None, base),
                (None, base.replace(microsecond=250000)),
                (None, base),
            ]
        )
        pairs = await keyset_tie_env["seed"](specs)
        expected_ids = [rid for _, rid in sorted(pairs, key=lambda p: (p[0], p[1]), reverse=True)]

        repo = RecordRepository(keyset_tie_env["session"])
        criteria = RecordSearchCriteria(patient_id=_KEYSET_PATIENT_ID)
        ids: list[int] = []
        cursor = None
        total = None
        for _ in range(20):
            page = await repo.find_page(
                criteria, cursor=cursor, limit=4, sort="changed_at_desc", include_total=True
            )
            ids.extend(r.id for r in page.records)
            if page.total is not None:
                total = page.total
            if page.next_cursor is None:
                break
            cursor = page.next_cursor

        assert len(pairs) == 28
        assert total == 28
        assert len(ids) == len(set(ids))
        assert ids == expected_ids

    @pytest.mark.asyncio
    async def test_endpoint_pages_tied_second_with_total(self, client, keyset_tie_env):
        base = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
        pairs = await keyset_tie_env["seed"]([("2026-03-01 12:00:00", base) for _ in range(150)])
        expected_ids = [rid for _, rid in sorted(pairs, key=lambda p: (p[0], p[1]), reverse=True)]

        resp1 = await client.post(
            RECORDS_FIND,
            json={
                "patient_id": _KEYSET_PATIENT_ID,
                "sort": "changed_at_desc",
                "limit": 60,
                "include_total": True,
            },
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert len(data1["items"]) == 60
        assert data1["total"] == 150
        assert data1["next_cursor"] is not None

        resp2 = await client.post(
            RECORDS_FIND,
            json={
                "patient_id": _KEYSET_PATIENT_ID,
                "sort": "changed_at_desc",
                "limit": 60,
                "cursor": data1["next_cursor"],
            },
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert len(data2["items"]) == 60
        assert data2["total"] is None
        ids1 = [item["id"] for item in data1["items"]]
        ids2 = [item["id"] for item in data2["items"]]
        assert set(ids1).isdisjoint(ids2)
        assert ids1 + ids2 == expected_ids[:120]

        resp3 = await client.post(
            RECORDS_FIND,
            json={
                "patient_id": _KEYSET_PATIENT_ID,
                "sort": "changed_at_desc",
                "limit": 60,
                "cursor": data2["next_cursor"],
            },
        )
        assert resp3.status_code == 200
        data3 = resp3.json()
        assert len(data3["items"]) == 30
        assert data3["next_cursor"] is None
        ids3 = [item["id"] for item in data3["items"]]
        all_ids = ids1 + ids2 + ids3
        assert len(set(all_ids)) == 150
        assert all_ids == expected_ids


@pytest_asyncio.fixture
async def null_user_env(test_session: AsyncSession):
    """Seed records with a mix of assigned and unassigned users so that paging
    can stop *inside* the NULL zone — exercising the `cursor_key is None`
    branch of `_keyset_where`."""
    user_a = make_user(email="null_zone_a@test.com")
    test_session.add(user_a)
    await test_session.commit()

    pat = make_patient("NULL_PAT")
    test_session.add(pat)
    await test_session.commit()

    study = make_study("NULL_PAT", "1.2.3.920")
    test_session.add(study)
    await test_session.commit()

    series = make_series("1.2.3.920", "1.2.3.920.1", num=1)
    test_session.add(series)
    await test_session.commit()

    rt = make_record_type("null-user-rt")
    test_session.add(rt)
    await test_session.commit()

    base_time = datetime(2025, 7, 1, 12, 0, 0, tzinfo=UTC)
    records = []
    # One record with a user, three without. ASC NULLS LAST → assigned record
    # first, then three NULLs ordered by id.
    records.append(
        await seed_record(
            test_session,
            patient_id="NULL_PAT",
            study_uid="1.2.3.920",
            series_uid="1.2.3.920.1",
            rt_name="null-user-rt",
            user_id=user_a.id,
            changed_at=base_time,
        )
    )
    for i in range(3):
        records.append(
            await seed_record(
                test_session,
                patient_id="NULL_PAT",
                study_uid="1.2.3.920",
                series_uid="1.2.3.920.1",
                rt_name="null-user-rt",
                user_id=None,
                changed_at=base_time + timedelta(hours=i + 1),
            )
        )

    repo = RecordRepository(test_session)
    return {"repo": repo, "records": records}


class TestFindPageNullZoneCursor:
    @pytest.mark.asyncio
    async def test_user_asc_paginates_through_null_zone(self, null_user_env):
        """First page ends on a NULL-user row, so the cursor encodes `k=None`
        and the second page reads from the NULL-only branch of `_keyset_where`.
        """
        first = await null_user_env["repo"].find_page(
            RecordSearchCriteria(), cursor=None, limit=2, sort="user_asc"
        )
        # Page 1: 1 assigned record + 1st NULL record. Cursor key is None
        # because the last record on the page has user_id=None.
        assert len(first.records) == 2
        assert first.records[0].user_id is not None
        assert first.records[1].user_id is None
        assert first.next_cursor is not None

        second = await null_user_env["repo"].find_page(
            RecordSearchCriteria(),
            cursor=first.next_cursor,
            limit=10,
            sort="user_asc",
        )
        # Page 2: the remaining two NULL-user rows, no duplicates.
        assert len(second.records) == 2
        assert all(r.user_id is None for r in second.records)
        first_ids = {r.id for r in first.records}
        second_ids = {r.id for r in second.records}
        assert first_ids.isdisjoint(second_ids)
        all_seeded = {r.id for r in null_user_env["records"]}
        assert first_ids | second_ids == all_seeded
