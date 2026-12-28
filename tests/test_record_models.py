"""Unit tests for RecordCreate Pydantic validation."""

import pytest
from pydantic import ValidationError

from clarinet.models.record import RecordCreate, RecordRead


class TestRecordCreatePatientLevel:
    """RecordCreate must accept PATIENT-level records without study_uid/series_uid.

    Regression: study_uid was declared `DicomUID | None` without a default,
    making it required in Pydantic v2 and breaking PATIENT-level record
    creation through ClarinetClient (e.g. mdk-conclusion pipeline task).
    """

    def test_patient_level_without_uids(self):
        """RecordCreate(record_type_name, patient_id) — no study_uid/series_uid."""
        record = RecordCreate(
            record_type_name="mdk-conclusion",
            patient_id="patient-001",
        )
        assert record.study_uid is None
        assert record.series_uid is None
        assert record.patient_id == "patient-001"


class TestParentRecordIdBounds:
    @pytest.mark.parametrize("value", [None, 1, 2**31 - 1])
    def test_accepts_positive_int32_parent_record_id(self, value: int | None):
        record = RecordCreate(
            record_type_name="abcde",
            patient_id="patient-001",
            parent_record_id=value,
        )
        assert record.parent_record_id == value

    @pytest.mark.parametrize("value", [0, -1, 2**31])
    def test_rejects_out_of_range_parent_record_id(self, value: int):
        with pytest.raises(ValidationError):
            RecordCreate(
                record_type_name="abcde",
                patient_id="patient-001",
                parent_record_id=value,
            )

    def test_read_schema_bounds_parent_record_id(self):
        schema = RecordRead.model_json_schema()["properties"]["parent_record_id"]
        integer = next(s for s in schema["anyOf"] if s.get("type") == "integer")
        assert integer["exclusiveMinimum"] == 0
        assert integer["maximum"] == 2**31 - 1
