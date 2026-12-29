"""Viewer plugin endpoints — generate URIs for external DICOM viewers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter

from clarinet.api.dependencies import AuthorizedRecordDep, CurrentUserDep, ViewerRegistryDep
from clarinet.api.masking import mask_record_patient_data
from clarinet.exceptions.http import NOT_FOUND
from clarinet.models.record import RecordRead

if TYPE_CHECKING:
    from clarinet.models.record import Record
    from clarinet.models.user import User

router = APIRouter()


def _resolve_series_uid(record: Record | RecordRead) -> str | None:
    """Return series_uid respecting viewer_mode of the record type."""
    if record.record_type and record.record_type.viewer_mode == "all_series":
        return None
    return record.series_uid


def _viewer_target(record: Record | RecordRead, user: User) -> tuple[str, str, str | None]:
    """Identifiers for a viewer URI — the ones ``user`` sees in GET /records/{id}."""
    masked = mask_record_patient_data(RecordRead.model_validate(record), user)
    assert masked.study is not None  # callers return early for study-less records
    return masked.patient_id, masked.study.study_uid, _resolve_series_uid(masked)


@router.get("/{record_id}/viewers", responses={404: {"description": "Record not found"}})
async def list_viewer_urls(
    record: AuthorizedRecordDep,
    user: CurrentUserDep,
    registry: ViewerRegistryDep,
) -> dict[str, str]:
    """Get URIs for all enabled viewers for a record.

    Returns an empty dict for records without a study (e.g. PATIENT-level).
    """
    if record.study is None:
        return {}
    patient_id, study_uid, series_uid = _viewer_target(record, user)
    return registry.build_all_uris(
        patient_id=patient_id,
        study_uid=study_uid,
        series_uid=series_uid,
    )


@router.get(
    "/{record_id}/viewers/{viewer_name}",
    responses={404: {"description": "Record or viewer not found"}},
)
async def get_viewer_url(
    record: AuthorizedRecordDep,
    user: CurrentUserDep,
    registry: ViewerRegistryDep,
    viewer_name: str,
) -> dict[str, str]:
    """Get URI for a specific viewer for a record.

    Returns an empty URI for records without a study (e.g. PATIENT-level).
    """
    adapter = registry.get(viewer_name)
    if adapter is None:
        raise NOT_FOUND.with_context(f"Viewer '{viewer_name}' is not configured")
    if record.study is None:
        return {"viewer": viewer_name, "uri": ""}
    patient_id, study_uid, series_uid = _viewer_target(record, user)
    uri = adapter.build_uri(
        patient_id=patient_id,
        study_uid=study_uid,
        series_uid=series_uid,
    )
    return {"viewer": viewer_name, "uri": uri}
