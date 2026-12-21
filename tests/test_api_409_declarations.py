"""OpenAPI contract: an endpoint that can answer 409 names its cause in the schema.

``.claude/rules/api-urls.md`` requires every 409-returning endpoint to declare
``responses={409: ...}``. The record and user routers put a cause-less
``409: "Conflict"`` on every operation, so "has a 409" alone proves nothing —
the assertion is that the description names a cause.
"""

from typing import Any

import pytest

from clarinet.api.app import app

_DECLARED_409: list[tuple[str, str]] = [
    ("post", "/api/records/"),
    ("patch", "/api/records/bulk/status"),
    ("patch", "/api/records/{record_id}/status"),
    ("patch", "/api/records/{record_id}/user"),
    ("post", "/api/records/{record_id}/data"),
    ("patch", "/api/records/{record_id}/data"),
    ("post", "/api/records/{record_id}/data/prefill"),
    ("put", "/api/records/{record_id}/data/prefill"),
    ("patch", "/api/records/{record_id}/data/prefill"),
    ("post", "/api/records/{record_id}/submit"),
    ("patch", "/api/records/{record_id}/submit"),
    ("post", "/api/records/{record_id}/fail"),
    ("post", "/api/records/{record_id}/invalidate"),
    ("patch", "/api/admin/records/{record_id}/assign"),
    ("patch", "/api/admin/records/{record_id}/status"),
    ("delete", "/api/admin/records/{record_id}/output-files"),
    ("get", "/api/dicom/patient/{patient_id}/studies"),
    ("post", "/api/dicom/import-study"),
    ("post", "/api/user/"),
    ("post", "/api/user/roles"),
    ("post", "/api/user/{user_id}/roles/{role_name}"),
]


def _responses(method: str, path: str) -> dict[str, Any]:
    return app.openapi()["paths"][path][method]["responses"]


@pytest.mark.parametrize(("method", "path"), _DECLARED_409)
def test_409_names_its_cause(method, path):
    responses = _responses(method, path)

    assert "409" in responses, f"{method.upper()} {path} can answer 409 but does not declare it"
    assert responses["409"]["description"] != "Conflict", (
        f"{method.upper()} {path} declares only the cause-less router-level 409"
    )


def test_anonymize_study_does_not_promise_409():
    """A PACS outage during anonymization is a 500, not an AssociationError.

    The C-GET retry loop catches it (``anonymization_service._retrieve_series``),
    so a router-level 409 on the DICOM router would wrongly land here.
    """
    assert "409" not in _responses("post", "/api/dicom/studies/{study_uid}/anonymize")
