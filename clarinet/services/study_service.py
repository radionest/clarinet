"""Service layer for study-related business logic."""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any, cast

from clarinet.exceptions.domain import (
    AlreadyAnonymizedError,
    AnonymizationFailedError,
    PatientAlreadyExistsError,
    SeriesAlreadyExistsError,
    StudyAlreadyExistsError,
)
from clarinet.models import Patient, Series, Study
from clarinet.models.patient import PATIENT_ID_PATTERN, validate_patient_id
from clarinet.models.search import GlobalSearchResults
from clarinet.models.study import SeriesFind
from clarinet.repositories.patient_repository import PatientRepository
from clarinet.repositories.series_repository import SeriesRepository
from clarinet.repositories.study_repository import StudyRepository
from clarinet.services.providers import AnonymousNameProvider
from clarinet.settings import settings

if TYPE_CHECKING:
    from clarinet.models.patient import PatientRead
    from clarinet.models.study import StudyRead
    from clarinet.services.recordflow.engine import RecordFlowEngine

_AUTO_ID_RE = re.compile(r"\d+")
_DOTTED_UID_RE = re.compile(r"\d+(?:\.\d+)+")


class StudyService:
    """Service for study-related business logic."""

    def __init__(
        self,
        study_repo: StudyRepository,
        patient_repo: PatientRepository,
        series_repo: SeriesRepository,
        name_provider: AnonymousNameProvider | None = None,
        engine: RecordFlowEngine | None = None,
    ):
        """Initialize study service with repositories.

        Args:
            study_repo: Study repository instance
            patient_repo: Patient repository instance
            series_repo: Series repository instance
            name_provider: Optional anonymous name provider
            engine: Optional RecordFlow engine (None when RecordFlow is disabled)
        """
        self.study_repo = study_repo
        self.patient_repo = patient_repo
        self.series_repo = series_repo
        self.name_provider = name_provider or AnonymousNameProvider(settings.anon_names_list)
        self.engine = engine

    async def _commit_and_fire_entity(self, entity_type: str, *args: Any) -> None:
        """Commit current transaction and fire entity trigger in background.

        Entity triggers create records via HTTP (new DB session), so the
        entity must be committed before the trigger fires.

        Only called when ``self.engine`` is not None (guarded by callers).
        """
        assert self.engine is not None
        await self.study_repo.session.commit()
        self.engine.fire(self.engine.handle_entity_created(entity_type, *args))

    # Patient operations

    async def get_all_patients(self, skip: int = 0, limit: int = 100) -> list[Patient]:
        """Get all patients with pagination.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of patients with studies loaded
        """
        patients = await self.patient_repo.get_all_with_studies(skip=skip, limit=limit)
        return list(patients)

    # Global search

    async def global_search(self, query: str, limit: int = 25) -> GlobalSearchResults:
        """Resolve any project identifier to patients/studies (route-by-shape).

        Exact identifier lookups run first, in this order: auto_id (bare
        digits or ``f"{anon_id_prefix}_{auto_id}"``), dotted UIDs — the
        anonymized ``2.25.*`` convention first, then raw DICOM UIDs (each
        study-then-series; a series hit resolves to its parent study; a PACS
        may issue raw UIDs under the ``2.25`` root too), per-study
        anonymization hashes (only when ``settings.anon_per_study_patient_id``
        is on; see :meth:`_find_by_per_study_hash`), and DICOM LO PatientIDs.
        When no exact match hit anything, falls back to an ilike search over
        patient id/name/anon_name.
        """
        q = query.strip()
        if not q:
            return GlobalSearchResults()
        patients: list[Patient] = []
        study_uids: list[str] = []
        prefix = settings.anon_id_prefix

        auto_id: int | None = None
        if _AUTO_ID_RE.fullmatch(q):
            auto_id = int(q)
        elif (m := re.fullmatch(rf"{re.escape(prefix)}_(\d+)", q)) is not None:
            auto_id = int(m.group(1))

        if auto_id is not None and not (1 <= auto_id <= 2**31 - 1):
            # Patient.auto_id is an int4 — an out-of-range value cannot match
            auto_id = None

        if auto_id is not None:
            found = await self.patient_repo.find_by_auto_id(auto_id)
            if found is not None:
                patients.append(found)
        elif _DOTTED_UID_RE.fullmatch(q):
            uid = await self._resolve_uid_query(q)
            if uid is not None:
                study_uids.append(uid)
        elif settings.anon_per_study_patient_id and (
            re.fullmatch(rf"{re.escape(prefix)}_[0-9a-fA-F]+", q) is not None
        ):
            study_uids.extend(await self._find_by_per_study_hash(q.lower()))
        elif PATIENT_ID_PATTERN.fullmatch(q):
            found = await self.patient_repo.find_by_id(q)
            if found is not None:
                patients.append(found)

        if not patients and not study_uids:
            patients = list(await self.patient_repo.search(query=q, skip=0, limit=limit))

        loaded_patients = await self.patient_repo.find_with_studies_by_ids([p.id for p in patients])
        loaded_studies = await self.study_repo.find_with_relations_by_uids(study_uids)
        return GlobalSearchResults(
            patients=cast("list[PatientRead]", loaded_patients),
            studies=cast("list[StudyRead]", loaded_studies),
        )

    async def _resolve_uid_query(self, q: str) -> str | None:
        """Study UID for a UID-shaped query: anonymized lookups first (the
        project's 2.25.* convention), then raw study/series UIDs (a PACS may
        issue raw UIDs under the 2.25 root too). None when nothing matches.
        """
        for study_lookup, series_lookup in (
            (self.study_repo.find_by_anon_uid, self.series_repo.find_by_anon_uid),
            (self.study_repo.find_by_uid, self.series_repo.find_by_series_uid),
        ):
            study = await study_lookup(q)
            if study is not None:
                return study.study_uid
            series = await series_lookup(q)
            if series is not None:
                return series.study_uid
        return None

    async def _find_by_per_study_hash(self, hashed_id: str) -> list[str]:
        """Study UIDs whose per-study anonymization PatientID equals ``hashed_id``.

        The hash is not stored anywhere, so every study UID is re-derived via
        ``Files.per_study_patient_id`` (the shared salt/length/prefix source)
        and compared — a table scan bounded by the study count.
        """
        from clarinet.files import Files

        pairs = await self.study_repo.list_uids_with_patient_ids()
        return [
            study_uid
            for study_uid, _patient_id in pairs
            if Files.per_study_patient_id(study_uid).lower() == hashed_id
        ]

    async def get_patient(self, patient_id: str) -> Patient:
        """Get patient by ID.

        Args:
            patient_id: Patient ID

        Returns:
            Patient object with studies loaded

        Raises:
            InvalidPatientIdentifierError: If the ID violates DICOM format.
            NOT_FOUND: If patient doesn't exist
        """
        patient_id = validate_patient_id(patient_id)
        return await self.patient_repo.get_with_studies(patient_id)

    async def create_patient(self, patient_data: dict[str, Any]) -> Patient:
        """Create new patient.

        Args:
            patient_data: Patient data dictionary

        Returns:
            Created patient

        Raises:
            InvalidPatientIdentifierError: If the ID violates DICOM format.
            CONFLICT: If patient already exists
        """
        raw_id = patient_data.get("id")
        if raw_id is None:
            from clarinet.exceptions.domain import InvalidPatientIdentifierError

            raise InvalidPatientIdentifierError("", "missing 'id' in payload")
        patient_data["id"] = validate_patient_id(raw_id)
        # Load existing patient (if any) to surface its name in the conflict
        # error metadata — frontend renders it in the localized message.
        existing = await self.patient_repo.find_by_id(patient_data["id"])
        if existing is not None:
            raise PatientAlreadyExistsError(
                patient_id=existing.id,
                patient_name=existing.name,
            )

        patient = Patient(**patient_data)
        result = await self.patient_repo.create(patient)

        if self.engine:
            await self._commit_and_fire_entity("patient", result.id)

        return result

    async def anonymize_patient(self, patient_id: str) -> Patient:
        """Anonymize patient by assigning anonymous name.

        Args:
            patient_id: Patient ID

        Returns:
            Anonymized patient

        Raises:
            InvalidPatientIdentifierError: If the ID violates DICOM format.
            NOT_FOUND: If patient doesn't exist
            CONFLICT: If patient already has anonymous name
        """
        patient_id = validate_patient_id(patient_id)
        patient = await self.patient_repo.get(patient_id)

        # Check if already anonymized
        if patient.anon_name is not None:
            raise AlreadyAnonymizedError("Patient")

        # Generate anonymous name
        anon_name = await self._generate_anonymous_name(patient)

        if anon_name is None:
            raise AnonymizationFailedError("Cannot find available name")

        # Update patient with anonymous name
        return await self.patient_repo.update_anon_name(patient, anon_name)

    async def _generate_anonymous_name(self, patient: Patient) -> str | None:
        """Generate unique anonymous name for patient.

        Args:
            patient: Patient to anonymize

        Returns:
            Generated anonymous name or None if failed
        """
        anon_names_list = await self.name_provider.get_available_names()

        if anon_names_list:
            available_names = []
            for name in anon_names_list:
                name = name.strip()
                if name and not await self.patient_repo.exists_anon_name(name):
                    available_names.append(name)

            if available_names:
                return random.choice(available_names)

        return f"{settings.anon_id_prefix}_{patient.auto_id}"

    # Study operations

    async def get_all_studies(self, skip: int = 0, limit: int = 100) -> list[Study]:
        """Get all studies with pagination.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of studies with relations loaded
        """
        studies = await self.study_repo.get_all_with_relations(skip=skip, limit=limit)
        return list(studies)

    async def get_study(self, study_uid: str) -> Study:
        """Get study by UID.

        Args:
            study_uid: Study UID

        Returns:
            Study object with relations loaded

        Raises:
            NOT_FOUND: If study doesn't exist
        """
        return await self.study_repo.get_with_relations(study_uid)

    async def get_study_series(self, study_uid: str) -> list[Series]:
        """Get all series for a study.

        Args:
            study_uid: Study UID

        Returns:
            List of series

        Raises:
            NOT_FOUND: If study doesn't exist
        """
        study = await self.study_repo.get_with_series(study_uid)
        return list(study.series)

    async def create_study(self, study_data: dict[str, Any]) -> Study:
        """Create new study.

        Args:
            study_data: Study data dictionary

        Returns:
            Created study

        Raises:
            InvalidPatientIdentifierError: If patient_id violates DICOM format.
            NOT_FOUND: If patient doesn't exist
            CONFLICT: If study already exists
        """
        raw_patient_id = study_data.get("patient_id")
        if raw_patient_id is None:
            from clarinet.exceptions.domain import InvalidPatientIdentifierError

            raise InvalidPatientIdentifierError("", "missing 'patient_id' in payload")
        study_data["patient_id"] = validate_patient_id(raw_patient_id)
        # Check if patient exists
        patient = await self.patient_repo.get(study_data["patient_id"])

        # Check if study already exists
        if await self.study_repo.exists(study_uid=study_data["study_uid"]):
            raise StudyAlreadyExistsError(study_data["study_uid"])

        study = Study(**study_data)
        study.patient = patient
        result = await self.study_repo.create(study)

        if self.engine:
            await self._commit_and_fire_entity("study", result.patient_id, result.study_uid)

        return result

    async def add_anonymized_study_uid(self, study_uid: str, anon_uid: str) -> Study:
        """Add anonymized UID to study.

        Args:
            study_uid: Original study UID
            anon_uid: Anonymized UID

        Returns:
            Updated study

        Raises:
            NOT_FOUND: If study doesn't exist
        """
        study = await self.study_repo.get(study_uid)
        return await self.study_repo.update(study, {"anon_uid": anon_uid})

    # Series operations

    async def get_all_series(self, skip: int = 0, limit: int = 100) -> list[Series]:
        """Get all series with pagination.

        Args:
            skip: Number of records to skip
            limit: Maximum number of records

        Returns:
            List of series
        """
        series = await self.series_repo.get_all(skip=skip, limit=limit)
        return list(series)

    async def get_series(self, series_uid: str) -> Series:
        """Get series by UID.

        Args:
            series_uid: Series UID

        Returns:
            Series object with relations loaded

        Raises:
            NOT_FOUND: If series doesn't exist
        """
        return await self.series_repo.get_with_relations(series_uid)

    async def get_random_series(self) -> Series:
        """Get a random series.

        Returns:
            Random series

        Raises:
            NOT_FOUND: If no series exist
        """
        return await self.series_repo.get_random()

    async def create_series(self, series_data: dict[str, Any]) -> Series:
        """Create new series.

        Args:
            series_data: Series data dictionary

        Returns:
            Created series

        Raises:
            NOT_FOUND: If study doesn't exist
            CONFLICT: If series already exists
        """
        # Check if study exists
        study = await self.study_repo.get(series_data["study_uid"])

        # Check if series already exists
        if await self.series_repo.exists(series_uid=series_data["series_uid"]):
            raise SeriesAlreadyExistsError(series_data["series_uid"])

        series = Series(**series_data)
        series.study = study
        result = await self.series_repo.create_with_relations(series)

        if self.engine:
            await self._commit_and_fire_entity(
                "series", study.patient_id, result.study_uid, result.series_uid
            )

        return result

    async def find_series(self, find_query: SeriesFind) -> list[Series]:
        """Find series by criteria.

        Args:
            find_query: Search criteria

        Returns:
            List of matching series
        """
        return await self.series_repo.find_by_criteria(find_query)

    async def add_anonymized_series_uid(self, series_uid: str, anon_uid: str) -> Series:
        """Add anonymized UID to series.

        Args:
            series_uid: Original series UID
            anon_uid: Anonymized UID

        Returns:
            Updated series

        Raises:
            NOT_FOUND: If series doesn't exist
        """
        series = await self.series_repo.get(series_uid)
        return await self.series_repo.update(series, {"anon_uid": anon_uid})

    # Delete operations

    async def delete_patient(self, patient_id: str) -> None:
        """Delete a patient and all related studies, series, and records.

        Uses SQLModel cascade_delete — the ORM handles child deletion automatically.

        Args:
            patient_id: Patient ID

        Raises:
            InvalidPatientIdentifierError: If the ID violates DICOM format.
            EntityNotFoundError: If patient doesn't exist
        """
        patient_id = validate_patient_id(patient_id)
        patient = await self.patient_repo.get(patient_id)
        await self.patient_repo.delete(patient)

    async def delete_study(self, study_uid: str) -> None:
        """Delete a study and all related series and records.

        Uses SQLModel cascade_delete — the ORM handles child deletion automatically.

        Args:
            study_uid: Study UID

        Raises:
            EntityNotFoundError: If study doesn't exist
        """
        study = await self.study_repo.get(study_uid)
        await self.study_repo.delete(study)
