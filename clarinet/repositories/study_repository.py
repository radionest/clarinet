"""Repository for Study-specific database operations.

NOTE: selectinload() calls use ``# type: ignore`` — mypy cannot resolve
SQLAlchemy InstrumentedAttribute on SQLModel classes (known limitation).
"""

from collections.abc import Sequence

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import col, select

from clarinet.exceptions.domain import StudyNotFoundError
from clarinet.models import Patient, Record, Series, Study
from clarinet.repositories.base import BaseRepository


class StudyRepository(BaseRepository[Study]):
    """Repository for Study model operations."""

    def __init__(self, session: AsyncSession):
        """Initialize study repository with session."""
        super().__init__(session, Study)

    async def get_with_relations(self, study_id: str) -> Study:
        """Get study with all relations loaded.

        Args:
            study_id: Study ID

        Returns:
            Study with relations loaded

        Raises:
            StudyNotFoundError: If study doesn't exist.
        """
        statement = (
            select(Study)
            .where(Study.study_uid == study_id)
            .options(
                selectinload(Study.patient),  # type: ignore
                selectinload(Study.series),  # type: ignore
                selectinload(Study.records),  # type: ignore
            )
        )
        result = await self.session.execute(statement)
        study: Study | None = result.scalars().first()

        if not study:
            raise StudyNotFoundError(study_id)

        return study

    async def get_all_with_relations(self, skip: int = 0, limit: int = 100) -> Sequence[Study]:
        """Get all studies with relations loaded.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of studies with relations loaded
        """
        statement = select(Study).options(
            selectinload(Study.patient),  # type: ignore
            selectinload(Study.series),  # type: ignore
        )
        statement = self._paginate(statement, skip, limit)
        result = await self.session.execute(statement)
        return result.scalars().all()

    async def find_by_patient(
        self, patient_id: str, skip: int = 0, limit: int = 100
    ) -> Sequence[Study]:
        """Find all studies for a patient.

        Args:
            patient_id: Patient ID
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of studies for the patient
        """
        statement = select(Study).where(Study.patient_id == patient_id)
        statement = self._paginate(statement, skip, limit)
        result = await self.session.execute(statement)
        return result.scalars().all()

    async def find_by_uid(self, study_uid: str) -> Study | None:
        """Find a study by exact study_uid (None when missing)."""
        statement = select(Study).where(Study.study_uid == study_uid)
        result = await self.session.execute(statement)
        return result.scalars().first()

    async def find_by_anon_uid(self, anon_uid: str) -> Study | None:
        """Find a study by exact anonymized UID (None when missing)."""
        statement = select(Study).where(Study.anon_uid == anon_uid)
        result = await self.session.execute(statement)
        return result.scalars().first()

    async def find_with_relations_by_uids(self, study_uids: list[str]) -> list[Study]:
        """Find studies by exact UIDs with patient+series eagerly loaded.

        Returns studies in the order of ``study_uids``; missing UIDs are skipped.
        """
        if not study_uids:
            return []
        statement = (
            select(Study)
            .where(col(Study.study_uid).in_(study_uids))
            .options(
                selectinload(Study.patient),  # type: ignore
                selectinload(Study.series),  # type: ignore
            )
        )
        result = await self.session.execute(statement)
        by_uid = {s.study_uid: s for s in result.scalars().all()}
        return [by_uid[u] for u in study_uids if u in by_uid]

    async def list_uids_with_patient_ids(self) -> list[tuple[str, str]]:
        """All (study_uid, patient_id) pairs — scan source for per-study hash resolution."""
        statement = select(Study.study_uid, Study.patient_id)
        result = await self.session.execute(statement)
        return [(str(row[0]), str(row[1])) for row in result.all()]

    async def get_patient(self, study_id: str) -> Patient:
        """Get patient for a study.

        Args:
            study_id: Study ID

        Returns:
            Patient object
        """
        study = await self.get(study_id)
        await self.session.refresh(study, ["patient"])
        return study.patient

    async def get_series(self, study_id: str) -> list[Series]:
        """Get all series for a study.

        Args:
            study_id: Study ID

        Returns:
            List of series
        """
        study = await self.get(study_id)
        await self.session.refresh(study, ["series"])
        return list(study.series)

    async def has_record(self, study: Study, record_id: int) -> bool:
        """Check if record is in study.

        Args:
            study: Study to check
            record_id: Record ID to check

        Returns:
            True if record is in study
        """
        await self.session.refresh(study, ["records"])
        return any(record.id == record_id for record in study.records)

    async def get_by_uid(self, study_uid: str) -> Study:
        """Get study by UID.

        Args:
            study_uid: Study UID

        Returns:
            Study object
        """
        statement = select(Study).where(Study.study_uid == study_uid)
        result = await self.session.execute(statement)
        study: Study | None = result.scalars().first()
        if not study:
            raise StudyNotFoundError(study_uid)
        return study

    async def get_records(self, study_id: str) -> list[Record]:
        """Get all records for a study.

        Args:
            study_id: Study ID

        Returns:
            List of records
        """
        study = await self.get(study_id)
        await self.session.refresh(study, ["records"])
        return list(study.records)

    async def search(
        self,
        patient_id: str | None = None,
        study_uid: str | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> Sequence[Study]:
        """Search studies with optional filters.

        Args:
            patient_id: Filter by patient ID
            study_uid: Filter by study UID
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of matching studies
        """
        statement = select(Study)

        if patient_id:
            statement = statement.where(Study.patient_id == patient_id)

        if study_uid:
            statement = statement.where(Study.study_uid == study_uid)

        statement = self._paginate(statement, skip, limit)
        result = await self.session.execute(statement)
        return result.scalars().all()

    async def count_series(self, study_id: str) -> int:
        """Count series in a study.

        Args:
            study_id: Study ID

        Returns:
            Number of series
        """
        statement = select(func.count()).select_from(Series).where(Series.study_uid == study_id)
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def count_records(self, study_id: str) -> int:
        """Count records in a study.

        Args:
            study_id: Study ID

        Returns:
            Number of records
        """
        statement = select(func.count()).select_from(Record).where(Record.study_uid == study_id)
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def update_anon_uid(self, study: Study, anon_uid: str) -> Study:
        """Update study anonymous UID.

        Args:
            study: Study to update
            anon_uid: New anonymous UID

        Returns:
            Updated study
        """
        study.anon_uid = anon_uid
        await self.session.commit()
        await self.session.refresh(study)
        return study

    async def get_with_series(self, study_uid: str) -> Study:
        """Get study with loaded series.

        Args:
            study_uid: Study UID

        Returns:
            Study with series loaded

        Raises:
            StudyNotFoundError: If study doesn't exist.
        """
        study = await self.get_by_uid(study_uid)
        await self.session.refresh(study, ["series"])
        return study
