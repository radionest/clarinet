"""Public project info endpoint."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from clarinet.api.dependencies import ViewerRegistryDep
from clarinet.settings import settings

router = APIRouter(tags=["Info"])


@router.get("/info")
async def get_project_info(registry: ViewerRegistryDep) -> dict[str, Any]:
    """Return project branding and viewer configuration (public, no auth required)."""
    return {
        "project_name": settings.project_name,
        # Human-readable title (browser tab <title>); the footer uses it because
        # project_name is the technical identifier behind URL paths and anon ids.
        "project_title": settings.browser_title,
        "project_description": settings.project_description,
        "viewers": registry.viewer_info(),
        "sse_enabled": settings.sse_enabled,
        "anon_per_study_patient_id": settings.anon_per_study_patient_id,
        "dicomweb_backend": settings.dicomweb_backend,
        "registration_enabled": settings.registration_enabled,
    }
