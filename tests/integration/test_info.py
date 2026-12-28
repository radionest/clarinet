"""Branding on /api/info: the human-readable project title reaches the frontend.

The footer shows ``project_title`` (``settings.browser_title``); the technical
``project_name`` drives URL paths and anon-id prefixes and must not be used as
the display title.
"""

import pytest

from clarinet.settings import settings
from tests.utils.urls import INFO


@pytest.mark.asyncio
async def test_info_project_title_falls_back_to_project_name(unauthenticated_client, monkeypatch):
    # routers/info.py reads the global settings object, not test_settings.
    monkeypatch.setattr(settings, "project_title", None)
    monkeypatch.setattr(settings, "project_name", "tech_project")

    response = await unauthenticated_client.get(INFO)

    assert response.json()["project_title"] == "tech_project"


@pytest.mark.asyncio
async def test_info_project_title_prefers_custom_title(unauthenticated_client, monkeypatch):
    monkeypatch.setattr(settings, "project_title", "Liver MRI Study")

    response = await unauthenticated_client.get(INFO)

    assert response.json()["project_title"] == "Liver MRI Study"
