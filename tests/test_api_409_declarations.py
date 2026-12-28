"""OpenAPI contract: an endpoint that can answer 409 names its cause in the schema.

``.claude/rules/api-urls.md`` requires every 409-returning endpoint to declare
``responses={409: ...}``. The record and user routers put a cause-less
``409: "Conflict"`` on every operation, so "has a 409" alone proves nothing —
the assertion is that the description names a cause.
"""

from typing import Any

import pytest

from clarinet.api.app import app
from tests.utils.urls import (
    ADMIN_RECORD_OUTPUT_FILES,
    ADMIN_RECORD_STATUS,
    ADMIN_RECORDS,
    DICOM_BASE,
    DICOM_IMPORT_STUDY,
    RECORDS_BASE,
    RECORDS_BULK_STATUS,
    USERS_BASE,
    USERS_ROLES,
)

# OpenAPI operations are keyed by path *template*, so a dynamic segment keeps
# its placeholder name instead of a concrete id.
_DECLARED_409: list[tuple[str, str]] = [
    ("post", f"{RECORDS_BASE}/"),
    ("patch", RECORDS_BULK_STATUS),
    ("patch", f"{RECORDS_BASE}/{{record_id}}/status"),
    ("patch", f"{RECORDS_BASE}/{{record_id}}/user"),
    ("post", f"{RECORDS_BASE}/{{record_id}}/data"),
    ("patch", f"{RECORDS_BASE}/{{record_id}}/data"),
    ("post", f"{RECORDS_BASE}/{{record_id}}/data/prefill"),
    ("put", f"{RECORDS_BASE}/{{record_id}}/data/prefill"),
    ("patch", f"{RECORDS_BASE}/{{record_id}}/data/prefill"),
    ("post", f"{RECORDS_BASE}/{{record_id}}/submit"),
    ("patch", f"{RECORDS_BASE}/{{record_id}}/submit"),
    ("post", f"{RECORDS_BASE}/{{record_id}}/fail"),
    ("post", f"{RECORDS_BASE}/{{record_id}}/invalidate"),
    ("patch", f"{ADMIN_RECORDS}/{{record_id}}/assign"),
    ("patch", f"{ADMIN_RECORD_STATUS}/{{record_id}}/status"),
    ("delete", f"{ADMIN_RECORD_OUTPUT_FILES}/{{record_id}}/output-files"),
    ("get", f"{DICOM_BASE}/patient/{{patient_id}}/studies"),
    ("post", DICOM_IMPORT_STUDY),
    ("post", f"{USERS_BASE}/"),
    ("post", USERS_ROLES),
    ("post", f"{USERS_BASE}/{{user_id}}/roles/{{role_name}}"),
]

_ANONYMIZE_STUDY = f"{DICOM_BASE}/studies/{{study_uid}}/anonymize"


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
    assert "409" not in _responses("post", _ANONYMIZE_STUDY)
