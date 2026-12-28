"""Tests for viewer plugin system — registry, adapters, and API endpoint."""

from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio

from clarinet.services.viewer import ViewerRegistry, build_viewer_registry
from clarinet.services.viewer.adapters import (
    OHIFAdapter,
    RadiantAdapter,
    TemplateAdapter,
    WeasisAdapter,
)
from clarinet.services.viewer.registry import ViewerConfig
from clarinet.settings import settings
from tests.utils.urls import RECORDS_BASE

# --- Unit tests: adapters ---


class TestRadiantAdapter:
    def test_build_uri_default_pacs(self):
        adapter = RadiantAdapter()
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3.4")
        assert uri.startswith("radiant://")
        assert "n=paet" in uri
        assert "v=ORTHANC" in uri
        assert "v=1.2.3.4" in uri

    def test_build_uri_custom_pacs(self):
        adapter = RadiantAdapter(pacs_name="MY_PACS")
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3.4")
        assert "v=MY_PACS" in uri
        assert "v=1.2.3.4" in uri

    def test_from_config(self):
        config = ViewerConfig(enabled=True, pacs_name="CUSTOM")
        adapter = RadiantAdapter.from_config(config)
        assert adapter.pacs_name == "CUSTOM"

    def test_from_config_default(self):
        config = ViewerConfig(enabled=True)
        adapter = RadiantAdapter.from_config(config)
        assert adapter.pacs_name == "ORTHANC"


class TestWeasisAdapter:
    def test_build_uri_study_only(self):
        adapter = WeasisAdapter(base_url="http://pacs:8080/connector")
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3")
        assert uri.startswith("http://pacs:8080/connector/weasis?")
        assert "studyUID=1.2.3" in uri
        assert "patientID=P001" in uri

    def test_build_uri_with_series(self):
        adapter = WeasisAdapter(base_url="http://pacs:8080/connector/")
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3", series_uid="4.5.6")
        assert "seriesUID=4.5.6" in uri
        assert "studyUID=1.2.3" in uri

    def test_trailing_slash_stripped(self):
        adapter = WeasisAdapter(base_url="http://host/")
        assert adapter.base_url == "http://host"

    def test_from_config_missing_base_url(self):
        config = ViewerConfig(enabled=True)
        with pytest.raises(ValueError, match="base_url"):
            WeasisAdapter.from_config(config)


class TestTemplateAdapter:
    def test_build_uri(self):
        adapter = TemplateAdapter(
            name="dcm4chee",
            template="https://dcm4chee.local/studies/{study_uid}/series/{series_uid}",
        )
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3", series_uid="4.5.6")
        assert uri == "https://dcm4chee.local/studies/1.2.3/series/4.5.6"

    def test_build_uri_no_series(self):
        adapter = TemplateAdapter(name="simple", template="viewer://{study_uid}")
        uri = adapter.build_uri(patient_id="P001", study_uid="1.2.3")
        assert uri == "viewer://1.2.3"

    def test_patient_id_in_template(self):
        adapter = TemplateAdapter(name="x", template="x://{patient_id}/{study_uid}")
        uri = adapter.build_uri(patient_id="PAT_1", study_uid="1.2.3")
        assert uri == "x://PAT_1/1.2.3"


# --- Unit tests: registry ---


class TestViewerRegistry:
    def test_register_and_get(self):
        registry = ViewerRegistry()
        adapter = RadiantAdapter(pacs_name="TEST")
        registry.register(adapter)
        assert registry.get("radiant") is adapter
        assert registry.get("nonexistent") is None

    def test_available(self):
        registry = ViewerRegistry()
        registry.register(RadiantAdapter())
        registry.register(WeasisAdapter(base_url="http://x"))
        assert set(registry.available) == {"radiant", "weasis"}

    def test_build_all_uris(self):
        registry = ViewerRegistry()
        registry.register(RadiantAdapter(pacs_name="P"))
        registry.register(WeasisAdapter(base_url="http://w"))
        uris = registry.build_all_uris(patient_id="P001", study_uid="1.2.3")
        assert "radiant" in uris
        assert "weasis" in uris
        assert "1.2.3" in uris["radiant"]
        assert "1.2.3" in uris["weasis"]

    def test_empty_registry(self):
        registry = ViewerRegistry()
        assert registry.build_all_uris(patient_id="P", study_uid="S") == {}
        assert registry.available == []

    def test_build_all_uris_skips_failing_adapter(self):
        """A broken adapter should not prevent others from returning URIs."""
        registry = ViewerRegistry()
        registry.register(RadiantAdapter(pacs_name="OK"))
        # Inject a broken adapter
        bad = TemplateAdapter(name="broken", template="{missing_key}")
        registry.register(bad)
        uris = registry.build_all_uris(patient_id="P", study_uid="1.2")
        assert "radiant" in uris
        assert "broken" not in uris


class TestBuildViewerRegistry:
    def test_build_with_builtin(self):
        configs = {"radiant": ViewerConfig(enabled=True, pacs_name="MY_PACS")}
        registry = build_viewer_registry(configs)
        assert "radiant" in registry.available

    def test_disabled_skipped(self):
        configs = {"radiant": ViewerConfig(enabled=False)}
        registry = build_viewer_registry(configs)
        assert registry.available == []

    def test_template_adapter(self):
        configs = {"custom": ViewerConfig(enabled=True, uri_template="x://{study_uid}")}
        registry = build_viewer_registry(configs)
        assert "custom" in registry.available
        adapter = registry.get("custom")
        assert adapter is not None
        uri = adapter.build_uri(patient_id="P", study_uid="1.2")
        assert uri == "x://1.2"

    def test_unknown_without_template_skipped(self):
        configs = {"unknown_viewer": ViewerConfig(enabled=True)}
        registry = build_viewer_registry(configs)
        assert registry.available == []

    def test_invalid_config_skipped(self):
        """Weasis without base_url should be skipped, not crash."""
        configs = {
            "weasis": ViewerConfig(enabled=True),
            "radiant": ViewerConfig(enabled=True, pacs_name="OK"),
        }
        registry = build_viewer_registry(configs)
        assert "weasis" not in registry.available
        assert "radiant" in registry.available


# --- Integration tests: API endpoints ---


def _test_registry() -> ViewerRegistry:
    """Registry with all four adapter kinds the URI tests observe."""
    registry = ViewerRegistry()
    registry.register(RadiantAdapter(pacs_name="TEST_PACS"))
    registry.register(WeasisAdapter(base_url="http://weasis.test"))
    registry.register(OHIFAdapter())
    registry.register(
        TemplateAdapter(name="tmpl", template="viewer://{patient_id}/{study_uid}/{series_uid}")
    )
    return registry


@pytest.fixture
def _inject_viewer_registry(client):
    """Inject a test viewer registry into the app state."""
    client._transport.app.state.viewer_registry = _test_registry()  # type: ignore[union-attr]


@pytest_asyncio.fixture
async def role_client(test_session, test_settings):
    """Authenticated non-superuser holding the record type's role."""
    from tests.conftest import create_authenticated_client, create_mock_user_with_role

    user = await create_mock_user_with_role(
        test_session, role_name="vwm-role", email="vwm-role@test.com"
    )
    async for ac in create_authenticated_client(user, test_session, test_settings):
        ac._transport.app.state.viewer_registry = _test_registry()  # type: ignore[union-attr]
        yield ac


async def _seed_anon_record(test_session, pid, raw_study, raw_series, anon_study, anon_series):
    """Seed a record of an anonymized patient; study and series carry anon UIDs."""
    from tests.utils.factories import (
        make_patient,
        make_record_type,
        make_series,
        make_study,
        seed_record,
    )

    rt = make_record_type("vwm-rt", role_name="vwm-role")
    patient = make_patient(pid, "Real Name", auto_id=42, anon_name="Anon Name")
    study = make_study(pid, uid=raw_study)
    study.anon_uid = anon_study
    series = make_series(raw_study, uid=raw_series)
    series.anon_uid = anon_series

    for obj in (rt, patient, study, series):
        test_session.add(obj)
    await test_session.commit()

    return await seed_record(test_session, pid, raw_study, raw_series, "vwm-rt")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_inject_viewer_registry")
async def test_list_viewer_urls(client, test_session):
    """GET /api/records/{id}/viewers returns URIs for all enabled viewers."""
    from tests.utils.factories import make_patient, make_record_type, make_series, make_study

    rt = make_record_type("vwr-test-rt", level="SERIES")
    patient = make_patient("VWR_P1")
    study = make_study("VWR_P1", uid="1.2.3.4.5")
    series = make_series("1.2.3.4.5", uid="1.2.3.4.5.1")

    for obj in (rt, patient, study, series):
        test_session.add(obj)
    await test_session.commit()

    from tests.utils.factories import seed_record

    record = await seed_record(
        test_session,
        "VWR_P1",
        "1.2.3.4.5",
        "1.2.3.4.5.1",
        "vwr-test-rt",
    )

    resp = await client.get(f"{RECORDS_BASE}/{record.id}/viewers")
    assert resp.status_code == 200
    data = resp.json()
    assert "radiant" in data
    assert "1.2.3.4.5" in data["radiant"]
    assert "TEST_PACS" in data["radiant"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_inject_viewer_registry")
async def test_get_specific_viewer_url(client, test_session):
    """GET /api/records/{id}/viewers/radiant returns URI for that viewer."""
    from tests.utils.factories import make_patient, make_record_type, make_series, make_study

    rt = make_record_type("vwr-rt-2", level="SERIES")
    patient = make_patient("VWR_P2")
    study = make_study("VWR_P2", uid="9.8.7.6")
    series = make_series("9.8.7.6", uid="9.8.7.6.1")

    for obj in (rt, patient, study, series):
        test_session.add(obj)
    await test_session.commit()

    from tests.utils.factories import seed_record

    record = await seed_record(
        test_session,
        "VWR_P2",
        "9.8.7.6",
        "9.8.7.6.1",
        "vwr-rt-2",
    )

    resp = await client.get(f"{RECORDS_BASE}/{record.id}/viewers/radiant")
    assert resp.status_code == 200
    data = resp.json()
    assert data["viewer"] == "radiant"
    assert "9.8.7.6" in data["uri"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("_inject_viewer_registry")
async def test_viewer_not_found(client, test_session):
    """GET /api/records/{id}/viewers/nonexistent returns 404."""
    from tests.utils.factories import make_patient, make_record_type, make_series, make_study

    rt = make_record_type("vwr-rt-3", level="SERIES")
    patient = make_patient("VWR_P3")
    study = make_study("VWR_P3", uid="5.5.5")
    series = make_series("5.5.5", uid="5.5.5.1")

    for obj in (rt, patient, study, series):
        test_session.add(obj)
    await test_session.commit()

    from tests.utils.factories import seed_record

    record = await seed_record(
        test_session,
        "VWR_P3",
        "5.5.5",
        "5.5.5.1",
        "vwr-rt-3",
    )

    resp = await client.get(f"{RECORDS_BASE}/{record.id}/viewers/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_viewer_uris_carry_masked_identifiers(role_client, test_session):
    """GET /viewers builds every URI from the masked record identifiers."""
    record = await _seed_anon_record(
        test_session,
        pid="VWM_RAW_PID",
        raw_study="1.2.840.999.1",
        raw_series="1.2.840.999.1.1",
        anon_study="2.25.900.1",
        anon_series="2.25.900.2",
    )
    masked_pid = f"{settings.anon_id_prefix}_42"

    resp = await role_client.get(f"{RECORDS_BASE}/{record.id}/viewers")
    assert resp.status_code == 200
    data = resp.json()

    assert parse_qs(urlsplit(data["weasis"]).query) == {
        "studyUID": ["2.25.900.1"],
        "patientID": [masked_pid],
        "seriesUID": ["2.25.900.2"],
    }
    assert parse_qs(urlsplit(data["ohif"]).query) == {
        "StudyInstanceUIDs": ["2.25.900.1"],
        "SeriesInstanceUIDs": ["2.25.900.2"],
    }
    assert data["tmpl"] == f"viewer://{masked_pid}/2.25.900.1/2.25.900.2"
    assert "2.25.900.1" in data["radiant"]

    for raw in ("VWM_RAW_PID", "1.2.840.999.1", "1.2.840.999.1.1"):
        assert raw not in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("viewer_name", "pid", "raw_study", "raw_series", "anon_study", "anon_series"),
    [
        ("weasis", "VWM_RAW_W", "1.2.840.911.1", "1.2.840.911.1.1", "2.25.911.1", "2.25.911.2"),
        ("ohif", "VWM_RAW_O", "1.2.840.912.1", "1.2.840.912.1.1", "2.25.912.1", "2.25.912.2"),
        ("tmpl", "VWM_RAW_T", "1.2.840.913.1", "1.2.840.913.1.1", "2.25.913.1", "2.25.913.2"),
    ],
)
async def test_viewer_uri_carries_masked_identifiers(
    viewer_name, pid, raw_study, raw_series, anon_study, anon_series, role_client, test_session
):
    """GET /viewers/{name} builds the URI from the masked record identifiers."""
    record = await _seed_anon_record(
        test_session, pid, raw_study, raw_series, anon_study, anon_series
    )
    masked_pid = f"{settings.anon_id_prefix}_42"

    resp = await role_client.get(f"{RECORDS_BASE}/{record.id}/viewers/{viewer_name}")
    assert resp.status_code == 200
    uri = resp.json()["uri"]

    if viewer_name == "weasis":
        assert parse_qs(urlsplit(uri).query) == {
            "studyUID": [anon_study],
            "patientID": [masked_pid],
            "seriesUID": [anon_series],
        }
    elif viewer_name == "ohif":
        assert parse_qs(urlsplit(uri).query) == {
            "StudyInstanceUIDs": [anon_study],
            "SeriesInstanceUIDs": [anon_series],
        }
    else:
        assert uri == f"viewer://{masked_pid}/{anon_study}/{anon_series}"
    for raw in (pid, raw_study, raw_series):
        assert raw not in resp.text
