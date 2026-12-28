"""Integration tests for custom Python validators on POST/PATCH record-data endpoints.

Verifies the end-to-end path:
  request → router → record_type_service.validate_record_data
        → run_record_validators → RecordDataValidationError
        → exception handler → 422 with structured ``errors`` payload.
"""

from datetime import UTC, datetime

import pytest
import pytest_asyncio

from clarinet.exceptions.domain import FieldError, RecordDataValidationError
from clarinet.models.record import Record, RecordStatus, RecordType
from clarinet.models.study import Study
from clarinet.services.record_data_validation import record_validator
from tests.utils.factories import make_patient
from tests.utils.urls import RECORDS_BASE


@pytest.fixture(autouse=True)
def _clean_validator_registry(isolated_validator_registry):
    """Apply ``isolated_validator_registry`` to every test in this file."""


@pytest_asyncio.fixture
async def record_with_failing_validator(test_session):
    """Patient + study + RecordType with a Python validator that always fails."""

    @record_validator("test.always_fails", run_on_partial=False)
    async def always_fails(record, data, ctx):
        raise RecordDataValidationError(
            [
                FieldError(
                    path="/mappings/0/new_id",
                    message="Duplicate value 3",
                    code="duplicate",
                    params={"value": 3, "first_seen": 0},
                )
            ]
        )

    patient = make_patient("VAL_PAT001", "Validator Patient")
    test_session.add(patient)
    await test_session.flush()

    study = Study(
        patient_id=patient.id,
        study_uid="2.16.840.1.999.1",
        date=datetime.now(UTC).date(),
    )
    test_session.add(study)
    await test_session.flush()

    rt = RecordType(
        name="validator-fail-test",
        level="STUDY",
        data_schema={"type": "object"},
        data_validators=["test.always_fails"],
    )
    test_session.add(rt)
    await test_session.flush()

    rec = Record(
        record_type_name=rt.name,
        patient_id=patient.id,
        study_uid=study.study_uid,
        status=RecordStatus.pending,
    )
    test_session.add(rec)
    await test_session.commit()
    await test_session.refresh(rec)
    return rec


@pytest_asyncio.fixture
async def record_with_passing_validator(test_session):
    """RecordType bound to a validator that always succeeds."""
    called: list[str] = []

    @record_validator("test.always_passes", run_on_partial=False)
    async def always_passes(record, data, ctx):
        called.append("ok")

    patient = make_patient("VAL_PAT002", "Validator Patient 2")
    test_session.add(patient)
    await test_session.flush()

    study = Study(
        patient_id=patient.id,
        study_uid="2.16.840.1.999.2",
        date=datetime.now(UTC).date(),
    )
    test_session.add(study)
    await test_session.flush()

    rt = RecordType(
        name="validator-pass-test",
        level="STUDY",
        data_schema={"type": "object"},
        data_validators=["test.always_passes"],
    )
    test_session.add(rt)
    await test_session.flush()

    rec = Record(
        record_type_name=rt.name,
        patient_id=patient.id,
        study_uid=study.study_uid,
        status=RecordStatus.pending,
    )
    test_session.add(rec)
    await test_session.commit()
    await test_session.refresh(rec)
    return rec, called


@pytest.mark.asyncio
async def test_submit_with_failing_validator_returns_structured_422(
    client, record_with_failing_validator
):
    """POST /data with a failing custom validator → 422 with errors[]."""
    resp = await client.post(
        f"{RECORDS_BASE}/{record_with_failing_validator.id}/data",
        json={"foo": "bar"},
    )
    assert resp.status_code == 422

    body = resp.json()
    assert body["detail"] == "Validation failed"
    assert isinstance(body["errors"], list)
    assert len(body["errors"]) == 1

    err = body["errors"][0]
    assert err["path"] == "/mappings/0/new_id"
    assert err["message"] == "Duplicate value 3"
    assert err["code"] == "duplicate"
    assert err["params"] == {"value": 3, "first_seen": 0}


@pytest.mark.asyncio
async def test_submit_passes_when_validator_succeeds(client, record_with_passing_validator):
    """POST /data with a successful validator → 200 and validator is invoked."""
    record, called = record_with_passing_validator
    resp = await client.post(
        f"{RECORDS_BASE}/{record.id}/data",
        json={"foo": "bar"},
    )
    assert resp.status_code == 200
    assert called == ["ok"]


@pytest.mark.asyncio
async def test_prefill_skips_default_non_partial_validator(client, record_with_failing_validator):
    """PUT /data/prefill should NOT invoke run_on_partial=False validators.

    The failing validator from the fixture has default ``run_on_partial=False``.
    Prefill must succeed (200) — validator is skipped, partial data accepted.
    """
    resp = await client.put(
        f"{RECORDS_BASE}/{record_with_failing_validator.id}/data/prefill",
        json={"foo": "bar"},
    )
    assert resp.status_code == 200


@pytest_asyncio.fixture
async def record_without_schema(test_session):
    """RecordType with data_schema=None — exercises non-schema validation paths."""
    patient = make_patient("NF_PAT001", "NonFinite Patient")
    test_session.add(patient)
    await test_session.flush()

    study = Study(
        patient_id=patient.id,
        study_uid="2.16.840.1.999.10",
        date=datetime.now(UTC).date(),
    )
    test_session.add(study)
    await test_session.flush()

    rt = RecordType(
        name="nonfinite-no-schema",
        level="STUDY",
        data_schema=None,
        data_validators=None,
    )
    test_session.add(rt)
    await test_session.flush()

    rec = Record(
        record_type_name=rt.name,
        patient_id=patient.id,
        study_uid=study.study_uid,
        status=RecordStatus.pending,
    )
    test_session.add(rec)
    await test_session.commit()
    await test_session.refresh(rec)
    return rec


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
async def test_post_data_rejects_non_finite_literal(client, record_without_schema, token):
    """Raw HTTP body with a NaN/Infinity token is rejected with 422 and JSON Pointer path.

    Starlette's stdlib json.loads parses these tokens into Python non-finite
    floats, so this also proves validation catches them (not just valid JSON).
    """
    resp = await client.post(
        f"{RECORDS_BASE}/{record_without_schema.id}/data",
        content=f'{{"scores": [1.5, {token}]}}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["errors"][0]["path"] == "/scores/1"
    assert body["errors"][0]["code"] == "non_finite_float"


@pytest.mark.asyncio
async def test_post_data_failed_status_still_rejects_non_finite(client, record_without_schema):
    """?status=failed skips schema validation but must never persist NaN to JSONB."""
    resp = await client.post(
        f"{RECORDS_BASE}/{record_without_schema.id}/data?status=failed",
        content='{"error": {"value": NaN}}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["errors"][0]["path"] == "/error/value"


@pytest.mark.asyncio
async def test_patch_rejects_non_finite(client, record_without_schema):
    """PATCH /data (finished record) also rejects non-finite floats."""
    rec_id = record_without_schema.id
    submit = await client.post(f"{RECORDS_BASE}/{rec_id}/data", json={"scores": [1.0]})
    assert submit.status_code == 200, submit.text

    patch_resp = await client.patch(
        f"{RECORDS_BASE}/{rec_id}/data",
        content='{"a": Infinity}',
        headers={"Content-Type": "application/json"},
    )
    assert patch_resp.status_code == 422, patch_resp.text
    assert patch_resp.json()["errors"][0]["path"] == "/a"


@pytest.mark.asyncio
async def test_prefill_rejects_non_finite(client, record_without_schema):
    """PUT /data/prefill rejects non-finite floats on a pending record."""
    rec_id = record_without_schema.id
    prefill_resp = await client.put(
        f"{RECORDS_BASE}/{rec_id}/data/prefill",
        content='{"a": [NaN]}',
        headers={"Content-Type": "application/json"},
    )
    assert prefill_resp.status_code == 422, prefill_resp.text
    assert prefill_resp.json()["errors"][0]["path"] == "/a/0"


@pytest.mark.asyncio
async def test_create_record_rejects_non_finite_data(client, record_without_schema):
    """POST /records/ (data stored directly on create) rejects non-finite floats."""
    import json

    rec = record_without_schema
    payload = {
        "patient_id": rec.patient_id,
        "study_uid": rec.study_uid,
        "record_type_name": rec.record_type_name,
        "data": {"dose": float("nan")},
    }
    # json.dumps writes the literal NaN token into the raw body.
    resp = await client.post(
        RECORDS_BASE + "/",
        content=json.dumps(payload),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["errors"][0]["path"] == "/dose"
    assert resp.json()["errors"][0]["code"] == "non_finite_float"


@pytest.mark.asyncio
async def test_finite_floats_accepted_without_schema(client, record_without_schema):
    """Ordinary finite floats remain accepted end-to-end."""
    resp = await client.post(
        f"{RECORDS_BASE}/{record_without_schema.id}/data",
        json={"scores": [0.0, -1.25, 3.5]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"scores": [0.0, -1.25, 3.5]}
