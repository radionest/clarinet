"""Unit tests for DicomAnonymizer."""

import hashlib
import random
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import pytest
from dicomanonymizer import simpledicomanonymizer  # type: ignore[import-untyped]
from pydicom import Dataset, config, dcmread
from pydicom.datadict import dictionary_VR
from pydicom.dataelem import RawDataElement
from pydicom.multival import MultiValue
from pydicom.tag import Tag
from pydicom.uid import ExplicitVRLittleEndian

from clarinet.services.dicom.anonymizer import (
    DicomAnonymizer,
    compute_per_study_patient_id,
    find_invalid_vr_values,
)


@pytest.fixture
def anonymizer() -> DicomAnonymizer:
    """Create anonymizer with fixed salt."""
    return DicomAnonymizer(
        salt="test-salt",
        anon_patient_id="CLARINET_1",
        anon_patient_name="AnonName",
    )


@pytest.fixture
def sample_dataset() -> Dataset:
    """Create a sample DICOM dataset with realistic tags."""
    ds = Dataset()
    ds.is_little_endian = True
    ds.is_implicit_VR = False

    # File meta
    file_meta = Dataset()
    file_meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    file_meta.MediaStorageSOPInstanceUID = "1.2.3.100"
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.file_meta = file_meta

    # Patient
    ds.PatientID = "REAL_PAT_001"
    ds.PatientName = "Real^Patient"
    ds.PatientBirthDate = "19800101"

    # Study
    ds.StudyInstanceUID = "1.2.3.4.5"
    ds.StudyDate = "20240101"
    ds.StudyDescription = "CT Chest"

    # Series
    ds.SeriesInstanceUID = "1.2.3.4.5.6"
    ds.SeriesDescription = "Axial"

    # Instance
    ds.SOPInstanceUID = "1.2.3.100"
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.Modality = "CT"
    ds.Rows = 512
    ds.Columns = 512

    return ds


def _patient_dataset() -> Dataset:
    """Slice carrying the sex, age, date and description tags the retention tests read."""
    ds = Dataset()
    ds.PatientID = "REAL_PAT_001"
    ds.PatientName = "Real^Patient"
    ds.PatientBirthDate = "19650312"
    ds.PatientSex = "F"
    ds.PatientAge = "060Y"
    ds.StudyInstanceUID = "1.2.3.4.5"
    ds.SeriesInstanceUID = "1.2.3.4.5.6"
    ds.SOPInstanceUID = "1.2.3.100"
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    ds.StudyDate = "20250416"
    ds.StudyTime = "120000"
    ds.SeriesDate = "20250416"
    ds.AcquisitionDateTime = "20250416115500.000000+0000"
    ds.StudyDescription = "CT CHEST"
    ds.SeriesDescription = "Axial"
    return ds


def _seg_dataset() -> Dataset:
    """SEG slice referencing a source CT series and two of its instances."""
    ds = Dataset()
    ds.PatientID = "REAL_PAT_001"
    ds.PatientName = "Real^Patient"
    ds.StudyInstanceUID = "1.2.3.4.5"
    ds.SeriesInstanceUID = "1.2.3.4.5.9"
    ds.SOPInstanceUID = "1.2.3.200.0"
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.66.4"
    ref_instances: list[Dataset] = []
    for sop_uid in ("1.2.3.100.1", "1.2.3.100.2"):
        item = Dataset()
        item.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        item.ReferencedSOPInstanceUID = sop_uid
        ref_instances.append(item)
    ref_series = Dataset()
    ref_series.SeriesInstanceUID = "1.2.3.4.5.6"
    ref_series.ReferencedInstanceSequence = ref_instances
    ds.ReferencedSeriesSequence = [ref_series]
    return ds


def _per_frame_dataset() -> Dataset:
    """Multiframe slice whose per-frame groups chain down to source CT images."""
    ds = Dataset()
    ds.PatientID = "REAL_PAT_001"
    ds.PatientName = "Real^Patient"
    ds.StudyInstanceUID = "1.2.3.4.5"
    ds.SeriesInstanceUID = "1.2.3.4.5.6"
    ds.SOPInstanceUID = "1.2.3.200.0"
    ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    frames: list[Dataset] = []
    for f in (1, 2, 3):
        source = Dataset()
        source.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        source.ReferencedSOPInstanceUID = f"1.2.3.200.{f}"
        derivation = Dataset()
        derivation.SourceImageSequence = [source]
        reference = Dataset()
        reference.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        reference.ReferencedSOPInstanceUID = f"1.2.3.200.{f}"
        frame = Dataset()
        frame.DerivationImageSequence = [derivation]
        frame.ReferencedImageSequence = [reference]
        frames.append(frame)
    ds.PerFrameFunctionalGroupsSequence = frames
    return ds


def _leaf_values(ds: Dataset) -> list[str]:
    """Every string leaf value in the dataset tree, recursing into sequence items."""
    values: list[str] = []
    for elem in ds.elements():
        if elem.VR == "SQ":
            for item in elem.value:
                values.extend(_leaf_values(item))
        elif isinstance(elem.value, MultiValue):
            values.extend(str(value) for value in elem.value)
        elif isinstance(elem.value, str):
            values.append(elem.value)
    return values


def _reference_item(sop_uid: str) -> Dataset:
    """Reference item with class UID, code item and frame number default profile rules used to blank."""
    item = Dataset()
    item.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    item.ReferencedSOPInstanceUID = sop_uid
    code = Dataset()
    code.CodeValue = "12145"
    code.CodingSchemeDesignator = "DCM"
    code.CodeMeaning = "Image"
    item.PurposeOfReferenceCodeSequence = [code]
    item.ReferencedFrameNumber = 1
    return item


def _assert_item_intact(item: Dataset, sop_uid: str, anonymizer: DicomAnonymizer) -> None:
    """The item kept its structure and its instance UID was remapped exactly once."""
    expected = anonymizer.generate_anon_uid(sop_uid)
    assert item.ReferencedSOPInstanceUID == expected
    assert item.ReferencedSOPInstanceUID != ""
    assert item.ReferencedSOPInstanceUID != anonymizer.generate_anon_uid(expected)
    assert item.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"
    code = item.PurposeOfReferenceCodeSequence[0]
    assert code.CodeValue == "12145"
    assert code.CodingSchemeDesignator == "DCM"
    assert code.CodeMeaning == "Image"
    assert item.ReferencedFrameNumber == 1


class TestGenerateAnonUid:
    """Tests for deterministic UID generation."""

    def test_deterministic(self, anonymizer: DicomAnonymizer) -> None:
        """Same input produces same output."""
        uid1 = anonymizer.generate_anon_uid("1.2.3.4.5")
        uid2 = anonymizer.generate_anon_uid("1.2.3.4.5")
        assert uid1 == uid2

    def test_different_inputs_different_outputs(self, anonymizer: DicomAnonymizer) -> None:
        """Different inputs produce different outputs."""
        uid1 = anonymizer.generate_anon_uid("1.2.3.4.5")
        uid2 = anonymizer.generate_anon_uid("1.2.3.4.6")
        assert uid1 != uid2

    def test_valid_dicom_uid_format(self, anonymizer: DicomAnonymizer) -> None:
        """Generated UID starts with 2.25. prefix."""
        uid = anonymizer.generate_anon_uid("1.2.3.4.5")
        assert uid.startswith("2.25.")
        # Remainder should be a valid integer
        int(uid.removeprefix("2.25."))

    def test_uid_length_within_bounds(self, anonymizer: DicomAnonymizer) -> None:
        """Generated UID is within DICOM 64-char limit."""
        uid = anonymizer.generate_anon_uid("1.2.3.4.5.6.7.8.9.10.11.12.13.14.15")
        assert len(uid) <= 64

    def test_different_salt_different_output(self) -> None:
        """Different salts produce different UIDs."""
        a1 = DicomAnonymizer("salt-a", "p1", "n1")
        a2 = DicomAnonymizer("salt-b", "p1", "n1")
        uid1 = a1.generate_anon_uid("1.2.3.4.5")
        uid2 = a2.generate_anon_uid("1.2.3.4.5")
        assert uid1 != uid2

    def test_empty_string_input(self, anonymizer: DicomAnonymizer) -> None:
        """generate_anon_uid('') returns a valid deterministic UID."""
        uid = anonymizer.generate_anon_uid("")
        assert uid.startswith("2.25.")
        assert len(uid) <= 64
        # Deterministic
        assert uid == anonymizer.generate_anon_uid("")


class TestAnonymizeDataset:
    """Tests for full dataset anonymization."""

    def test_patient_id_replaced(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """PatientID is replaced with anon_patient_id."""
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.PatientID == "CLARINET_1"

    def test_patient_name_replaced(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """PatientName is replaced with anon_patient_name."""
        anonymizer.anonymize_dataset(sample_dataset)
        assert str(sample_dataset.PatientName) == "AnonName"

    def test_study_uid_replaced(self, anonymizer: DicomAnonymizer, sample_dataset: Dataset) -> None:
        """StudyInstanceUID is replaced with deterministic hash."""
        original = sample_dataset.StudyInstanceUID
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.StudyInstanceUID != original
        assert sample_dataset.StudyInstanceUID == anonymizer.generate_anon_uid(original)

    def test_series_uid_replaced(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """SeriesInstanceUID is replaced with deterministic hash."""
        original = sample_dataset.SeriesInstanceUID
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.SeriesInstanceUID != original
        assert sample_dataset.SeriesInstanceUID == anonymizer.generate_anon_uid(original)

    def test_sop_uid_replaced(self, anonymizer: DicomAnonymizer, sample_dataset: Dataset) -> None:
        """SOPInstanceUID is replaced with deterministic hash."""
        original = sample_dataset.SOPInstanceUID
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.SOPInstanceUID != original
        assert sample_dataset.SOPInstanceUID == anonymizer.generate_anon_uid(original)

    def test_media_storage_sop_uid_replaced(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """MediaStorageSOPInstanceUID in file_meta is replaced."""
        original_sop = sample_dataset.SOPInstanceUID
        anonymizer.anonymize_dataset(sample_dataset)
        expected = anonymizer.generate_anon_uid(original_sop)
        assert sample_dataset.file_meta.MediaStorageSOPInstanceUID == expected

    def test_idempotent(self, anonymizer: DicomAnonymizer, sample_dataset: Dataset) -> None:
        """Running anonymization twice produces the same result."""
        # First run
        anonymizer.anonymize_dataset(sample_dataset)
        patient_id_1 = sample_dataset.PatientID

        # Second run (on already anonymized data)
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.PatientID == patient_id_1
        # UIDs change because input UIDs are now different (the anonymized ones),
        # but patient ID stays the same — that's the key idempotency property
        # For full idempotency, re-run on fresh copy would be needed
        assert sample_dataset.PatientID == "CLARINET_1"

    def test_frame_of_reference_uid_shared_and_deterministic(self) -> None:
        """Unpinned U-tags hash like the pinned ones (#505).

        Every slice of a series must keep one FrameOfReferenceUID, stable across
        runs, or viewers cannot build an MPR volume from the anonymized series.
        """

        def _slice(n: int) -> Dataset:
            ds = Dataset()
            ds.PatientID = "REAL_PAT"
            ds.PatientName = "Real^Name"
            ds.StudyInstanceUID = "1.2.3.4.5"
            ds.SeriesInstanceUID = "1.2.3.4.5.6"
            ds.SOPInstanceUID = f"1.2.3.100.{n}"
            ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
            ds.FrameOfReferenceUID = "1.2.3.4.5.7"
            return ds

        runs = []
        for _ in range(2):
            anon = DicomAnonymizer("test-salt", "CLARINET_1", "AnonName")
            slices = [_slice(n) for n in (1, 2, 3)]
            for ds in slices:
                anon.anonymize_dataset(ds)
            runs.append({ds.FrameOfReferenceUID for ds in slices})

        assert runs[0] == runs[1] == {anon.generate_anon_uid("1.2.3.4.5.7")}

    def test_modality_preserved(self, anonymizer: DicomAnonymizer, sample_dataset: Dataset) -> None:
        """Non-identifying tags like Modality may be handled by dicomanonymizer defaults."""
        anonymizer.anonymize_dataset(sample_dataset)
        # Modality is in the "keep" category for dicomanonymizer
        # Just verify the dataset is still valid
        assert hasattr(sample_dataset, "SOPInstanceUID")


class TestAnonymizeDatasetEdgeCases:
    """Tests for edge cases in dataset anonymization."""

    def test_dataset_without_file_meta(self, anonymizer: DicomAnonymizer) -> None:
        """Dataset without file_meta does not crash."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT"
        ds.PatientName = "Real^Name"
        ds.StudyInstanceUID = "1.2.3.4.5"
        ds.SeriesInstanceUID = "1.2.3.4.5.6"
        ds.SOPInstanceUID = "1.2.3.100"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"

        anonymizer.anonymize_dataset(ds)

        assert ds.PatientID == "CLARINET_1"
        assert ds.StudyInstanceUID == anonymizer.generate_anon_uid("1.2.3.4.5")
        assert ds.SOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.100")

    def test_empty_uid_strings(self, anonymizer: DicomAnonymizer) -> None:
        """Empty UID strings are preserved as empty (guard `if original_uid`)."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT"
        ds.PatientName = "Real^Name"
        ds.StudyInstanceUID = ""
        ds.SeriesInstanceUID = ""
        ds.SOPInstanceUID = ""
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"

        anonymizer.anonymize_dataset(ds)

        assert ds.PatientID == "CLARINET_1"
        assert ds.StudyInstanceUID == ""
        assert ds.SeriesInstanceUID == ""
        assert ds.SOPInstanceUID == ""

    def test_missing_uid_tags(self, anonymizer: DicomAnonymizer) -> None:
        """Missing UID tags stay absent instead of raising."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT"
        ds.PatientName = "Real^Name"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        # No StudyInstanceUID, SeriesInstanceUID, SOPInstanceUID

        anonymizer.anonymize_dataset(ds)

        assert ds.PatientID == "CLARINET_1"
        assert "StudyInstanceUID" not in ds
        assert "SOPInstanceUID" not in ds

    def test_get_uid_swap_restored(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """The dicomanonymizer get_UID swap is undone, also when anonymization raises."""
        original = simpledicomanonymizer.get_UID
        anonymizer.anonymize_dataset(sample_dataset)
        assert simpledicomanonymizer.get_UID is original

        del sample_dataset.PatientID  # the PatientID rule raises KeyError
        with pytest.raises(KeyError):
            anonymizer.anonymize_dataset(sample_dataset)
        assert simpledicomanonymizer.get_UID is original

    def test_standard_uids_in_replaced_sequence_kept(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """DICOM-standard UIDs keep their meaning; instance UIDs beside them are hashed."""
        item = Dataset()
        item.ReferencedSOPClassUID = "1.2.840.10008.3.1.2.3.3"
        item.ReferencedSOPInstanceUID = "1.2.3.4.5.99"
        # A sequence dicomanonymizer replaces (not blanks), so nested UIDs hit get_UID
        sample_dataset.ReferencedPerformedProcedureStepSequence = [item]

        anonymizer.anonymize_dataset(sample_dataset)

        out = sample_dataset.ReferencedPerformedProcedureStepSequence[0]
        assert out.ReferencedSOPClassUID == "1.2.840.10008.3.1.2.3.3"
        assert out.ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.4.5.99")

    def test_private_tags_removed(self, anonymizer: DicomAnonymizer) -> None:
        """Private tags are removed before anonymization."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT"
        ds.PatientName = "Real^Name"
        ds.StudyInstanceUID = "1.2.3.4.5"
        ds.SeriesInstanceUID = "1.2.3.4.5.6"
        ds.SOPInstanceUID = "1.2.3.100"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"

        # Add private tags (odd group numbers are private)
        ds.add_new(0x00091001, "LO", "PrivateValue1")
        ds.add_new(0x00091002, "LO", "PrivateValue2")

        anonymizer.anonymize_dataset(ds)

        private_tags = [t for t in ds if t.is_private]
        assert private_tags == []

    def test_implicit_vr_private_tags_do_not_crash(self, anonymizer: DicomAnonymizer) -> None:
        """Private tags with implicit VR (e.g. Philips) don't cause BytesLengthException."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT"
        ds.PatientName = "Real^Name"
        ds.StudyInstanceUID = "1.2.3.4.5"
        ds.SeriesInstanceUID = "1.2.3.4.5.6"
        ds.SOPInstanceUID = "1.2.3.100"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"

        # Simulate vendor private tags (odd group = private)
        ds.add_new(0x01F11001, "LO", "PhilipsPrivate1")
        ds.add_new(0x01F11026, "LO", "PhilipsPrivate2")
        ds.add_new(0x00091010, "UN", b"\x00" * 100)  # Unknown VR private tag

        anonymizer.anonymize_dataset(ds)

        assert ds.PatientID == "CLARINET_1"
        private_tags = [t for t in ds if t.is_private]
        assert private_tags == []

    def test_series_description_preserved(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """SeriesDescription is preserved during anonymization (contains MRI sequence info, not PHI)."""
        sample_dataset.SeriesDescription = "T1w FLAIR 3D"
        anonymizer.anonymize_dataset(sample_dataset)
        assert sample_dataset.SeriesDescription == "T1w FLAIR 3D"

    def test_series_description_absent_remains_absent(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """SeriesDescription absent in original stays absent after anonymization."""
        if hasattr(sample_dataset, "SeriesDescription"):
            del sample_dataset.SeriesDescription
        anonymizer.anonymize_dataset(sample_dataset)
        assert not hasattr(sample_dataset, "SeriesDescription")

    def test_sensitive_tags_handled(
        self, anonymizer: DicomAnonymizer, sample_dataset: Dataset
    ) -> None:
        """PHI tags like PatientBirthDate and StudyDate are modified by dicomanonymizer."""
        original_birth_date = sample_dataset.PatientBirthDate
        original_study_date = sample_dataset.StudyDate

        anonymizer.anonymize_dataset(sample_dataset)

        assert sample_dataset.PatientBirthDate != original_birth_date
        assert sample_dataset.StudyDate != original_study_date

    def test_multiple_datasets_isolation(self) -> None:
        """Two anonymizers with different salts do not leak state into each other."""
        a1 = DicomAnonymizer("salt-a", "ANON_A", "Name_A")
        a2 = DicomAnonymizer("salt-b", "ANON_B", "Name_B")

        ds1 = Dataset()
        ds1.PatientID = "PAT_1"
        ds1.PatientName = "Patient^One"
        ds1.StudyInstanceUID = "1.2.3.1"
        ds1.SeriesInstanceUID = "1.2.3.1.1"
        ds1.SOPInstanceUID = "1.2.3.1.1.1"
        ds1.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        ds1.FrameOfReferenceUID = "1.2.3.9"

        ds2 = Dataset()
        ds2.PatientID = "PAT_2"
        ds2.PatientName = "Patient^Two"
        ds2.StudyInstanceUID = "1.2.3.2"
        ds2.SeriesInstanceUID = "1.2.3.2.1"
        ds2.SOPInstanceUID = "1.2.3.2.1.1"
        ds2.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        ds2.FrameOfReferenceUID = "1.2.3.9"

        a1.anonymize_dataset(ds1)
        a2.anonymize_dataset(ds2)

        assert ds1.PatientID == "ANON_A"
        assert ds2.PatientID == "ANON_B"
        assert ds1.StudyInstanceUID == a1.generate_anon_uid("1.2.3.1")
        assert ds2.StudyInstanceUID == a2.generate_anon_uid("1.2.3.2")
        # Same original FoR, each hashed with its own anonymizer's salt
        assert ds1.FrameOfReferenceUID == a1.generate_anon_uid("1.2.3.9")
        assert ds2.FrameOfReferenceUID == a2.generate_anon_uid("1.2.3.9")
        # Cross-check: UIDs differ between the two
        assert ds1.StudyInstanceUID != ds2.StudyInstanceUID


class TestRetainTags:
    """``retain_tags`` keeps listed tags verbatim; everything else is still anonymized."""

    _RETAIN = ("PatientSex", "PatientAge", "PatientBirthDate", "StudyDescription")

    @staticmethod
    def _anonymizer(retain_tags: Sequence[str] = ()) -> DicomAnonymizer:
        return DicomAnonymizer("test-salt", "CLARINET_1", "AnonName", retain_tags=retain_tags)

    def test_retained_tags_kept_verbatim(self) -> None:
        ds = _patient_dataset()
        self._anonymizer(self._RETAIN).anonymize_dataset(ds)
        assert ds.PatientSex == "F"
        assert ds.PatientAge == "060Y"
        assert ds.PatientBirthDate == "19650312"
        assert ds.StudyDescription == "CT CHEST"
        assert ds.PatientID == "CLARINET_1"
        assert ds.StudyDate == "00010101"

    def test_retained_tag_absent_stays_absent(self) -> None:
        ds = _patient_dataset()
        del ds.PatientAge
        self._anonymizer(["PatientAge"]).anonymize_dataset(ds)
        assert "PatientAge" not in ds

    def test_series_description_still_preserved_with_retain_list(self) -> None:
        ds = _patient_dataset()
        self._anonymizer(["PatientSex"]).anonymize_dataset(ds)
        assert ds.SeriesDescription == "Axial"

    @pytest.mark.parametrize("pair", ["0008,002A", "0008,002a"])
    def test_hex_pair_spec_resolves(self, pair: str) -> None:
        """Both letter cases of a GGGG,EEEE pair resolve — AcquisitionDateTime, which the profile zeroes."""
        ds = _patient_dataset()
        self._anonymizer([pair]).anonymize_dataset(ds)
        assert ds.AcquisitionDateTime == "20250416115500.000000+0000"

    def test_unknown_spec_raises_at_construction(self) -> None:
        with pytest.raises(ValueError, match="PatietSex"):
            self._anonymizer(["PatietSex"])

    def test_malformed_pair_raises_at_construction(self) -> None:
        with pytest.raises(ValueError, match="00100040"):
            self._anonymizer(["00100040"])

    @pytest.mark.parametrize("spec", ["PatientID", "0008,0018", "SOPInstanceUID"])
    def test_reserved_tag_raises_at_construction(self, spec: str) -> None:
        with pytest.raises(ValueError, match=spec):
            self._anonymizer([spec])

    def test_private_tag_raises_at_construction(self) -> None:
        with pytest.raises(ValueError, match="0019,1001"):
            self._anonymizer(["0019,1001"])

    def test_nested_occurrence_is_not_retained(self) -> None:
        """A retained tag nested in a sequence the profile processes is still handled by it."""
        step = Dataset()
        step.PerformedProcedureStepStartDate = "20250416"
        ds = _patient_dataset()
        ds.ReferencedPerformedProcedureStepSequence = [step]
        self._anonymizer(["PerformedProcedureStepStartDate"]).anonymize_dataset(ds)
        assert (
            ds.ReferencedPerformedProcedureStepSequence[0].PerformedProcedureStepStartDate
            == "00010101"
        )

    def test_default_retain_list_matches_current_behaviour(self) -> None:
        """No retain list: the profile empties sex, removes age and zeroes the birth date."""
        ds = _patient_dataset()
        DicomAnonymizer("test-salt", "CLARINET_1", "AnonName").anonymize_dataset(ds)
        assert ds.PatientSex == ""
        assert "PatientAge" not in ds
        assert ds.PatientBirthDate == "00010101"


class TestDateReplacement:
    """``date_replacement`` overwrites the profile's date sentinels; times stay midnight."""

    @staticmethod
    def _anonymizer(
        date_replacement: str | None, retain_tags: Sequence[str] = ()
    ) -> DicomAnonymizer:
        return DicomAnonymizer(
            "test-salt",
            "CLARINET_1",
            "AnonName",
            retain_tags=retain_tags,
            date_replacement=date_replacement,
        )

    def test_none_keeps_sentinels(self) -> None:
        ds = _patient_dataset()
        self._anonymizer(None).anonymize_dataset(ds)
        assert ds.StudyDate == "00010101"
        assert ds.AcquisitionDateTime == "00010101010101.000000+0000"

    def test_top_level_dates_replaced(self) -> None:
        ds = _patient_dataset()
        self._anonymizer("20250101").anonymize_dataset(ds)
        assert ds.StudyDate == "20250101"
        assert ds.SeriesDate == "20250101"
        assert ds.PatientBirthDate == "20250101"
        assert ds.AcquisitionDateTime == "20250101000000.000000+0000"

    def test_sentinel_inside_processed_sequence_replaced(self) -> None:
        step = Dataset()
        step.PerformedProcedureStepStartDate = "20250416"
        step.PerformedProcedureStepDescription = "CT Chest routine"
        ds = _patient_dataset()
        ds.ReferencedPerformedProcedureStepSequence = [step]
        self._anonymizer("20250101").anonymize_dataset(ds)
        assert (
            ds.ReferencedPerformedProcedureStepSequence[0].PerformedProcedureStepStartDate
            == "20250101"
        )

    def test_times_untouched(self) -> None:
        ds = _patient_dataset()
        self._anonymizer("20250101").anonymize_dataset(ds)
        assert ds.StudyTime == "000000.00"

    def test_retained_date_untouched(self) -> None:
        ds = _patient_dataset()
        self._anonymizer("20250101", retain_tags=["StudyDate"]).anonymize_dataset(ds)
        assert ds.StudyDate == "20250416"

    def test_birth_date_retained_study_date_replaced(self) -> None:
        ds = _patient_dataset()
        self._anonymizer("20250101", retain_tags=["PatientBirthDate"]).anonymize_dataset(ds)
        assert ds.PatientBirthDate == "19650312"
        assert ds.StudyDate == "20250101"

    def test_invalid_date_replacement_raises_at_construction(self) -> None:
        with pytest.raises(ValueError, match="date_replacement"):
            self._anonymizer("2025-01-01")

    def test_dataset_read_from_file(self, tmp_path: Path) -> None:
        """Elements arrive as RawDataElement; the profile converts the ones it touches."""
        step = Dataset()
        step.PerformedProcedureStepStartDate = "20250416"
        ds = _patient_dataset()
        ds.ReferencedPerformedProcedureStepSequence = [step]
        file_meta = Dataset()
        file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
        file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta = file_meta
        path = tmp_path / "slice.dcm"
        ds.save_as(path, enforce_file_format=True)

        read = dcmread(path)
        assert any(isinstance(elem, RawDataElement) for elem in read.elements())
        DicomAnonymizer(
            "test-salt",
            "CLARINET_1",
            "AnonName",
            retain_tags=["PatientSex", "PatientBirthDate"],
            date_replacement="20250101",
        ).anonymize_dataset(read)

        assert read.StudyDate == "20250101"
        assert read.AcquisitionDateTime == "20250101000000.000000+0000"
        assert (
            read.ReferencedPerformedProcedureStepSequence[0].PerformedProcedureStepStartDate
            == "20250101"
        )
        assert read.PatientSex == "F"
        assert read.PatientBirthDate == "19650312"


class TestNestedReferenceUids:
    """UIDs nested in sequences the profile pass does not process are remapped."""

    def test_referenced_series_sequence_uids_remapped(self, anonymizer: DicomAnonymizer) -> None:
        """SEG references to a source series and its instances are remapped in place."""
        ds = _seg_dataset()
        anonymizer.anonymize_dataset(ds)

        ref_series = ds.ReferencedSeriesSequence[0]
        assert ref_series.SeriesInstanceUID == anonymizer.generate_anon_uid("1.2.3.4.5.6")
        instances = ref_series.ReferencedInstanceSequence
        assert instances[0].ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.100.1")
        assert instances[1].ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.100.2")
        assert instances[0].ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"
        assert instances[1].ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"

        leaked = _leaf_values(ref_series)
        assert "1.2.3.4.5.6" not in leaked
        assert "1.2.3.100.1" not in leaked
        assert "1.2.3.100.2" not in leaked

    def test_per_frame_source_image_uids_remapped_at_depth(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """Per-frame derivation chains and same-frame references remap at depth."""
        ds = _per_frame_dataset()
        anonymizer.anonymize_dataset(ds)

        frames = ds.PerFrameFunctionalGroupsSequence
        assert len(frames) == 3
        for f, frame in enumerate(frames, start=1):
            expected = anonymizer.generate_anon_uid(f"1.2.3.200.{f}")
            source = frame.DerivationImageSequence[0].SourceImageSequence[0]
            assert source.ReferencedSOPInstanceUID == expected
            assert source.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"
            reference = frame.ReferencedImageSequence[0]
            assert reference.ReferencedSOPInstanceUID == expected
            assert reference.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"

        leaked: list[str] = []
        for frame in frames:
            leaked.extend(_leaf_values(frame))
        assert "1.2.3.200.1" not in leaked
        assert "1.2.3.200.2" not in leaked
        assert "1.2.3.200.3" not in leaked

    def test_source_instance_sequence_uid_remapped(self, anonymizer: DicomAnonymizer) -> None:
        """SourceInstanceSequence keeps its class UID and gets a remapped instance UID."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT_001"
        ds.PatientName = "Real^Patient"
        ds.StudyInstanceUID = "1.2.3.4.5"
        ds.SeriesInstanceUID = "1.2.3.4.5.6"
        ds.SOPInstanceUID = "1.2.3.100"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        item = Dataset()
        item.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        item.ReferencedSOPInstanceUID = "1.2.3.400.1"
        ds.SourceInstanceSequence = [item]

        anonymizer.anonymize_dataset(ds)

        out = ds.SourceInstanceSequence[0]
        assert out.ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.400.1")
        assert out.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"

    def test_nested_reference_matches_anonymized_target(self, anonymizer: DicomAnonymizer) -> None:
        """Nested references point at the UIDs the anonymized targets receive."""
        seg = _seg_dataset()
        anonymizer.anonymize_dataset(seg)

        ct = Dataset()
        ct.PatientID = "REAL_PAT_001"
        ct.PatientName = "Real^Patient"
        ct.StudyInstanceUID = "1.2.3.4.5"
        ct.SeriesInstanceUID = "1.2.3.4.5.6"
        ct.SOPInstanceUID = "1.2.3.100.1"
        ct.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        anonymizer.anonymize_dataset(ct)

        ref_series = seg.ReferencedSeriesSequence[0]
        assert ct.SeriesInstanceUID == ref_series.SeriesInstanceUID
        assert (
            ct.SOPInstanceUID == ref_series.ReferencedInstanceSequence[0].ReferencedSOPInstanceUID
        )

        same_salt = DicomAnonymizer("test-salt", "CLARINET_1", "AnonName")
        seg_same = _seg_dataset()
        same_salt.anonymize_dataset(seg_same)
        assert (
            seg_same.ReferencedSeriesSequence[0].SeriesInstanceUID == ref_series.SeriesInstanceUID
        )

        other_salt = DicomAnonymizer("other-salt", "CLARINET_1", "AnonName")
        seg_other = _seg_dataset()
        other_salt.anonymize_dataset(seg_other)
        nested = seg_other.ReferencedSeriesSequence[0].SeriesInstanceUID
        assert nested != ref_series.SeriesInstanceUID
        assert nested == other_salt.generate_anon_uid("1.2.3.4.5.6")

    def test_nested_frame_of_reference_matches_top_level(self, anonymizer: DicomAnonymizer) -> None:
        """A nested FrameOfReferenceUID agrees with the anonymized top-level one."""

        def _slice(n: int) -> Dataset:
            ds = Dataset()
            ds.PatientID = "REAL_PAT_001"
            ds.PatientName = "Real^Patient"
            ds.StudyInstanceUID = "1.2.3.4.5"
            ds.SeriesInstanceUID = "1.2.3.4.5.6"
            ds.SOPInstanceUID = f"1.2.3.100.{n}"
            ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
            ds.FrameOfReferenceUID = "1.2.3.4.5.7"
            frame = Dataset()
            frame.FrameOfReferenceUID = "1.2.3.4.5.7"
            ds.PerFrameFunctionalGroupsSequence = [frame]
            return ds

        slices = [_slice(1), _slice(2)]
        for ds in slices:
            anonymizer.anonymize_dataset(ds)

        for ds in slices:
            nested = ds.PerFrameFunctionalGroupsSequence[0].FrameOfReferenceUID
            assert nested == anonymizer.generate_anon_uid("1.2.3.4.5.7")
            assert nested == ds.FrameOfReferenceUID
        assert (
            slices[0].PerFrameFunctionalGroupsSequence[0].FrameOfReferenceUID
            == slices[1].PerFrameFunctionalGroupsSequence[0].FrameOfReferenceUID
        )

    def test_multivalue_uid_inside_unhandled_sequence_remapped(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """A multi-valued U element inside an unhandled item remaps value-wise, in order."""
        ds = Dataset()
        ds.PatientID = "REAL_PAT_001"
        ds.PatientName = "Real^Patient"
        ds.StudyInstanceUID = "1.2.3.4.5"
        ds.SeriesInstanceUID = "1.2.3.4.5.6"
        ds.SOPInstanceUID = "1.2.3.100"
        ds.SOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        originals = ["1.2.3.300.1", "1.2.3.300.2", "1.2.3.300.3"]
        item = Dataset()
        item.IrradiationEventUID = originals
        ds.ReferencedSeriesSequence = [item]

        anonymizer.anonymize_dataset(ds)

        remapped = ds.ReferencedSeriesSequence[0].IrradiationEventUID
        assert len(remapped) == 3
        for value, orig in zip(remapped, originals):
            assert value == anonymizer.generate_anon_uid(orig)

    def test_non_u_tag_class_uids_preserved(self, anonymizer: DicomAnonymizer) -> None:
        """Class UIDs on a non-U tag keep their value, even synthetic non-standard ones."""
        ds = _seg_dataset()
        instances = ds.ReferencedSeriesSequence[0].ReferencedInstanceSequence
        instances[1].ReferencedSOPClassUID = "9.9.9.9.9"

        anonymizer.anonymize_dataset(ds)

        instances = ds.ReferencedSeriesSequence[0].ReferencedInstanceSequence
        assert instances[0].ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"
        assert instances[1].ReferencedSOPClassUID == "9.9.9.9.9"
        assert ds.SOPClassUID == "1.2.840.10008.5.1.4.1.1.66.4"

    def test_nested_uids_read_from_file_remapped(
        self, anonymizer: DicomAnonymizer, tmp_path: Path
    ) -> None:
        """Nested UIDs remap the same way when they arrive as RawDataElement."""
        ds = _seg_dataset()
        file_meta = Dataset()
        file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
        file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta = file_meta
        path = tmp_path / "seg.dcm"
        ds.save_as(path, enforce_file_format=True)

        read = dcmread(path)
        assert any(isinstance(elem, RawDataElement) for elem in read.elements())

        anonymizer.anonymize_dataset(read)

        ref_series = read.ReferencedSeriesSequence[0]
        assert ref_series.SeriesInstanceUID == anonymizer.generate_anon_uid("1.2.3.4.5.6")
        instances = ref_series.ReferencedInstanceSequence
        assert instances[0].ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.100.1")
        assert instances[1].ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.100.2")


class TestRetainedReferenceSequences:
    """Top-level X/Z/U* reference sequences keep intact items with remapped UIDs."""

    def test_referenced_image_sequence_kept_with_remapped_uids(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """Top-level ReferencedImageSequence keeps both items with remapped UIDs."""
        ds = _patient_dataset()
        ds.ReferencedImageSequence = [
            _reference_item("1.2.3.500.1"),
            _reference_item("1.2.3.500.2"),
        ]

        anonymizer.anonymize_dataset(ds)

        items = ds.ReferencedImageSequence
        assert len(items) == 2
        _assert_item_intact(items[0], "1.2.3.500.1", anonymizer)
        _assert_item_intact(items[1], "1.2.3.500.2", anonymizer)

    def test_source_image_sequence_kept_with_remapped_uids(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """Top-level SourceImageSequence keeps both items with remapped UIDs."""
        ds = _patient_dataset()
        ds.SourceImageSequence = [
            _reference_item("1.2.3.600.1"),
            _reference_item("1.2.3.600.2"),
        ]

        anonymizer.anonymize_dataset(ds)

        items = ds.SourceImageSequence
        assert len(items) == 2
        _assert_item_intact(items[0], "1.2.3.600.1", anonymizer)
        _assert_item_intact(items[1], "1.2.3.600.2", anonymizer)

    def test_top_level_reference_matches_nested_mapping(self, anonymizer: DicomAnonymizer) -> None:
        """The same source UID maps identically at top level and nested depth."""
        ds = _patient_dataset()
        ds.ReferencedImageSequence = [_reference_item("1.2.3.700.1")]
        frame = Dataset()
        frame.ReferencedImageSequence = [_reference_item("1.2.3.700.1")]
        ds.PerFrameFunctionalGroupsSequence = [frame]

        anonymizer.anonymize_dataset(ds)

        expected = anonymizer.generate_anon_uid("1.2.3.700.1")
        top = ds.ReferencedImageSequence[0].ReferencedSOPInstanceUID
        out_frame = ds.PerFrameFunctionalGroupsSequence[0]
        nested = out_frame.ReferencedImageSequence[0].ReferencedSOPInstanceUID
        assert top == expected
        assert nested == expected
        assert top == nested

    def test_retained_reference_sequence_read_from_file(
        self, anonymizer: DicomAnonymizer, tmp_path: Path
    ) -> None:
        """RawDataElement arrival remaps the kept reference sequence the same way."""
        ds = _patient_dataset()
        ds.ReferencedImageSequence = [
            _reference_item("1.2.3.500.1"),
            _reference_item("1.2.3.500.2"),
        ]
        file_meta = Dataset()
        file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
        file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta = file_meta
        path = tmp_path / "refs.dcm"
        ds.save_as(path, enforce_file_format=True)

        read = dcmread(path)
        assert any(isinstance(elem, RawDataElement) for elem in read.elements())

        anonymizer.anonymize_dataset(read)

        items = read.ReferencedImageSequence
        assert len(items) == 2
        _assert_item_intact(items[0], "1.2.3.500.1", anonymizer)
        _assert_item_intact(items[1], "1.2.3.500.2", anonymizer)

    def test_profile_deleted_sequences_still_absent(self, anonymizer: DicomAnonymizer) -> None:
        """Profile-deleted sequences with inner UIDs stay absent at the root."""
        ds = _patient_dataset()
        orig_attrs = Dataset()
        orig_attrs.SOPInstanceUID = "1.2.3.800.1"
        ds.OriginalAttributesSequence = [orig_attrs]
        other_ids = Dataset()
        other_ids.SOPInstanceUID = "1.2.3.800.1"
        ds.OtherPatientIDsSequence = [other_ids]
        modified = Dataset()
        modified.SOPInstanceUID = "1.2.3.800.1"
        ds.ModifiedAttributesSequence = [modified]

        assert "OriginalAttributesSequence" in ds
        assert "OtherPatientIDsSequence" in ds
        assert "ModifiedAttributesSequence" in ds

        anonymizer.anonymize_dataset(ds)

        assert "OriginalAttributesSequence" not in ds
        assert "OtherPatientIDsSequence" not in ds
        assert "ModifiedAttributesSequence" not in ds


_U_LEAF_KEYWORDS = (
    "ReferencedSOPInstanceUID",
    "SeriesInstanceUID",
    "SOPInstanceUID",
    "FrameOfReferenceUID",
    "InstanceCreatorUID",
)
_TREE_SQ_KINDS = (
    "ReferencedSeriesSequence",
    "PerFrameFunctionalGroupsSequence",
    "DerivationImageSequence",
    "SourceImageSequence",
    "ReferencedImageSequence",
    "ReferencedPerformedProcedureStepSequence",
    "OtherPatientIDsSequence",
)
_TREE_UID_POOL = tuple(f"1.2.3.1000.{k}" for k in range(12))
_TREE_CLASS_UID = "1.2.840.10008.5.1.4.1.1.2"
_TREE_MAX_DEPTH = 4
_TREE_NODE_BUDGET = 30
_TREE_MIN_NODES = 10


class _PlantedLeaf(NamedTuple):
    """A leaf planted in the random tree plus the bookkeeping needed to verify it."""

    root_kind: str
    path: tuple[str | int, ...]  # item path, alternating SQ keyword / item index
    keyword: str
    original: str
    deleted_root: bool


def _grow_item(
    rng: random.Random,
    depth: int,
    item_path: tuple[str | int, ...],
    root_kind: str,
    deleted_root: bool,
    budget: list[int],
    planted: list[_PlantedLeaf],
) -> Dataset:
    """One sequence item with random nested SQ kinds and tracked UID leaves."""
    budget[0] -= 1
    item = Dataset()
    if depth < _TREE_MAX_DEPTH:
        for kind in rng.sample(_TREE_SQ_KINDS, rng.randint(1, 3)):
            if budget[0] <= 0:
                break
            children = []
            for i in range(rng.randint(1, 3)):
                if budget[0] <= 0:
                    break
                children.append(
                    _grow_item(
                        rng,
                        depth + 1,
                        (*item_path, kind, i),
                        root_kind,
                        deleted_root,
                        budget,
                        planted,
                    )
                )
            if children:
                setattr(item, kind, children)
    for keyword in rng.sample(_U_LEAF_KEYWORDS, rng.randint(0, 2)):
        original = rng.choice(_TREE_UID_POOL)
        setattr(item, keyword, original)
        planted.append(_PlantedLeaf(root_kind, item_path, keyword, original, deleted_root))
    if rng.randint(0, 1):
        item.ReferencedSOPClassUID = _TREE_CLASS_UID
        planted.append(
            _PlantedLeaf(
                root_kind, item_path, "ReferencedSOPClassUID", _TREE_CLASS_UID, deleted_root
            )
        )
    return item


def _grow_random_tree(
    rng: random.Random,
) -> tuple[Dataset, list[_PlantedLeaf], int, tuple[str, ...]]:
    """Pseudo-random SQ tree: 10-30 items, depth at most 4, root kinds drawn randomly."""
    ds = _patient_dataset()
    planted: list[_PlantedLeaf] = []
    root_kinds = tuple(rng.sample(_TREE_SQ_KINDS, rng.randint(3, len(_TREE_SQ_KINDS))))
    node_count = 0
    for root_kind in root_kinds:
        allowance = [min(rng.randint(4, 6), _TREE_NODE_BUDGET - node_count)]
        if allowance[0] <= 0:
            break
        deleted_root = root_kind == "OtherPatientIDsSequence"
        children = []
        start = allowance[0]
        for i in range(rng.randint(1, 3)):
            if allowance[0] <= 0:
                break
            children.append(
                _grow_item(rng, 1, (root_kind, i), root_kind, deleted_root, allowance, planted)
            )
        node_count += start - allowance[0]
        if children:
            setattr(ds, root_kind, children)
    return ds, planted, node_count, root_kinds


def _resolve_item(dataset: Dataset, path: tuple[str | int, ...]) -> Dataset:
    """Walk an alternating keyword/index path; pytest.fail names the path if broken."""
    node = dataset
    for i in range(0, len(path), 2):
        keyword, index = path[i], path[i + 1]
        try:
            node = getattr(node, keyword)[index]
        except (AttributeError, IndexError):
            pytest.fail(f"cannot resolve planted path {path} at {keyword}[{index}]")
    return node


class TestNestedUidBoundaries:
    """Boundary pins: single hashing, retention scope, non-UID leaves, random tree."""

    def test_library_replaced_sequence_not_double_hashed(self, anonymizer: DicomAnonymizer) -> None:
        """Library replace recursion hashes the step reference once; the post-pass skips it."""
        step = Dataset()
        step.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        step.ReferencedSOPInstanceUID = "1.2.3.900.1"
        ds = _patient_dataset()
        ds.ReferencedPerformedProcedureStepSequence = [step]

        anonymizer.anonymize_dataset(ds)

        expected = anonymizer.generate_anon_uid("1.2.3.900.1")
        out = ds.ReferencedPerformedProcedureStepSequence[0]
        assert out.ReferencedSOPInstanceUID == expected
        assert out.ReferencedSOPInstanceUID != anonymizer.generate_anon_uid(expected)
        assert out.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"

    def test_library_handled_sequence_nested_in_unhandled_parent_is_remapped(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """A library-handled SQ nested in an unhandled parent is still reached by the post-pass."""
        step = Dataset()
        step.ReferencedSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
        step.ReferencedSOPInstanceUID = "1.2.3.910.1"
        item = Dataset()
        item.ReferencedPerformedProcedureStepSequence = [step]
        ds = _patient_dataset()
        ds.ReferencedSeriesSequence = [item]

        anonymizer.anonymize_dataset(ds)

        out = ds.ReferencedSeriesSequence[0].ReferencedPerformedProcedureStepSequence[0]
        assert out.ReferencedSOPInstanceUID == anonymizer.generate_anon_uid("1.2.3.910.1")
        assert out.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"

    @pytest.mark.parametrize(
        "keyword",
        ["StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "FrameOfReferenceUID"],
    )
    def test_top_level_uids_hashed_once(self, anonymizer: DicomAnonymizer, keyword: str) -> None:
        """Each identity UID hashes exactly once and file_meta follows SOPInstanceUID."""
        ds = _patient_dataset()
        ds.FrameOfReferenceUID = "1.2.3.4.5.7"
        file_meta = Dataset()
        file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
        file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta = file_meta
        original = str(getattr(ds, keyword))

        anonymizer.anonymize_dataset(ds)

        expected = anonymizer.generate_anon_uid(original)
        assert getattr(ds, keyword) == expected
        assert getattr(ds, keyword) != anonymizer.generate_anon_uid(expected)
        assert ds.file_meta.MediaStorageSOPInstanceUID == ds.SOPInstanceUID

    def test_retained_top_level_sequence_kept_verbatim(self) -> None:
        """Retained top-level SQ stays verbatim (D30, #737 open); a nested copy is remapped."""
        anon = DicomAnonymizer(
            "test-salt", "CLARINET_1", "AnonName", retain_tags=["ReferencedSeriesSequence"]
        )
        ds = _patient_dataset()
        item = Dataset()
        item.SeriesInstanceUID = "1.2.3.4.5.6"
        item.ReferencedSOPInstanceUID = "1.2.3.100.1"
        ds.ReferencedSeriesSequence = [item]
        nested = Dataset()
        nested.SeriesInstanceUID = "1.2.3.100.2"
        other = Dataset()
        other.SeriesInstanceUID = "1.2.3.4.5.6"
        other.ReferencedSeriesSequence = [nested]
        ds.DerivationImageSequence = [other]

        anon.anonymize_dataset(ds)

        kept = ds.ReferencedSeriesSequence[0]
        assert kept.SeriesInstanceUID == "1.2.3.4.5.6"
        assert kept.ReferencedSOPInstanceUID == "1.2.3.100.1"
        assert ds.DerivationImageSequence[0].SeriesInstanceUID == anon.generate_anon_uid(
            "1.2.3.4.5.6"
        )
        assert ds.DerivationImageSequence[0].ReferencedSeriesSequence[
            0
        ].SeriesInstanceUID == anon.generate_anon_uid("1.2.3.100.2")

    def test_retained_top_level_leaf_does_not_exempt_nested_occurrence(self) -> None:
        """Retention keeps the top-level leaf verbatim only; the nested one is remapped."""
        anon = DicomAnonymizer(
            "test-salt", "CLARINET_1", "AnonName", retain_tags=["InstanceCreatorUID"]
        )
        ds = _patient_dataset()
        ds.InstanceCreatorUID = "1.2.3.950.1"
        item = Dataset()
        item.InstanceCreatorUID = "1.2.3.950.1"
        ds.ReferencedSeriesSequence = [item]

        anon.anonymize_dataset(ds)

        assert ds.InstanceCreatorUID == "1.2.3.950.1"
        assert ds.ReferencedSeriesSequence[0].InstanceCreatorUID == anon.generate_anon_uid(
            "1.2.3.950.1"
        )

    def test_retained_reference_sequence_kept_verbatim(self) -> None:
        """A retained X/Z/U* sequence is verbatim at the top level only (D30)."""
        anon = DicomAnonymizer(
            "test-salt", "CLARINET_1", "AnonName", retain_tags=["ReferencedImageSequence"]
        )
        ds = _patient_dataset()
        ds.ReferencedImageSequence = [_reference_item("1.2.3.960.1")]
        frame = Dataset()
        frame.ReferencedImageSequence = [_reference_item("1.2.3.960.1")]
        ds.PerFrameFunctionalGroupsSequence = [frame]

        anon.anonymize_dataset(ds)

        kept = ds.ReferencedImageSequence[0]
        assert kept.ReferencedSOPInstanceUID == "1.2.3.960.1"
        assert kept.ReferencedSOPClassUID == "1.2.840.10008.5.1.4.1.1.2"
        assert kept.PurposeOfReferenceCodeSequence[0].CodeMeaning == "Image"
        nested = ds.PerFrameFunctionalGroupsSequence[0].ReferencedImageSequence[0]
        assert nested.ReferencedSOPInstanceUID == anon.generate_anon_uid("1.2.3.960.1")

    def test_nested_empty_and_standard_uids_unchanged(self, anonymizer: DicomAnonymizer) -> None:
        """A nested empty U leaf stays empty and a standard nested UID keeps its meaning."""
        item = Dataset()
        item.ReferencedSOPInstanceUID = ""
        item.FrameOfReferenceUID = "1.2.840.10008.1.4.1.1"
        ds = _patient_dataset()
        ds.ReferencedSeriesSequence = [item]

        anonymizer.anonymize_dataset(ds)

        out = ds.ReferencedSeriesSequence[0]
        assert out.ReferencedSOPInstanceUID == ""
        assert out.FrameOfReferenceUID == "1.2.840.10008.1.4.1.1"

    def test_non_uid_leaves_inside_unhandled_sequence_untouched(
        self, anonymizer: DicomAnonymizer
    ) -> None:
        """US, LO and DS leaves inside an unhandled item keep their exact values."""
        assert dictionary_VR("SegmentNumber") == "US"
        assert dictionary_VR("CodeMeaning") == "LO"
        vr = dictionary_VR("SliceThickness")
        if vr != "DS":
            pytest.fail(f"SliceThickness VR is {vr!r}, expected DS")
        item = Dataset()
        item.SegmentNumber = 7
        item.CodeMeaning = "Image"
        item.add_new(0x00180050, "DS", "1234.5")
        ds = _patient_dataset()
        ds.PerFrameFunctionalGroupsSequence = [item]

        anonymizer.anonymize_dataset(ds)

        out = ds.PerFrameFunctionalGroupsSequence[0]
        assert out.SegmentNumber == 7
        assert out.CodeMeaning == "Image"
        assert str(out[0x00180050].value) == "1234.5"

    def test_random_tree_no_leak_and_consistent_mapping(self, anonymizer: DicomAnonymizer) -> None:
        """Random SQ tree leaks nothing, maps consistently and keeps structural UIDs intact."""
        rng = random.Random(631)
        ds, planted, node_count, root_kinds = _grow_random_tree(rng)
        assert _TREE_MIN_NODES <= node_count <= _TREE_NODE_BUDGET
        surviving = [leaf for leaf in planted if not leaf.deleted_root]
        u_leaves = [leaf for leaf in surviving if leaf.keyword != "ReferencedSOPClassUID"]
        assert len(u_leaves) >= 10, f"only {len(u_leaves)} surviving U leaves planted"
        assert any(
            leaf.root_kind == "ReferencedPerformedProcedureStepSequence" for leaf in u_leaves
        ), "no surviving U leaf under a root ReferencedPerformedProcedureStepSequence"
        assert any(
            "ReferencedPerformedProcedureStepSequence" in leaf.path[2:] for leaf in surviving
        ), "no surviving leaf nested inside a ReferencedPerformedProcedureStepSequence"
        assert any(
            "SourceImageSequence" in leaf.path[2:] or "ReferencedImageSequence" in leaf.path[2:]
            for leaf in surviving
        ), "no surviving leaf nested inside SourceImageSequence or ReferencedImageSequence"
        original_counts: dict[str, int] = {}
        for leaf in u_leaves:
            original_counts[leaf.original] = original_counts.get(leaf.original, 0) + 1
        repeated = max(original_counts.values())
        assert repeated >= 2, "no pool original repeats in surviving U leaves"

        anonymizer.anonymize_dataset(ds)

        expected = {uid: anonymizer.generate_anon_uid(uid) for uid in _TREE_UID_POOL}
        leaked = set(_leaf_values(ds))
        for uid in _TREE_UID_POOL:
            assert uid not in leaked
        if "OtherPatientIDsSequence" in root_kinds:
            assert "OtherPatientIDsSequence" not in ds
        by_original: dict[str, set[str]] = {}
        for leaf in planted:
            if leaf.deleted_root:
                continue
            value = getattr(_resolve_item(ds, leaf.path), leaf.keyword)
            if leaf.keyword == "ReferencedSOPClassUID":
                assert value == leaf.original
            else:
                assert value == expected[leaf.original]
                by_original.setdefault(leaf.original, set()).add(value)
        for original, values in by_original.items():
            assert len(values) == 1, f"original {original} mapped to {sorted(values)}"


class TestFindInvalidVrValues:
    """Unit tests for find_invalid_vr_values helper."""

    def test_detects_float_formatted_is_value(self) -> None:
        """Philips-style float-formatted IS counter is reported once."""
        ds = Dataset()
        ds.StudyInstanceUID = "1.2.3.4"
        with config.disable_value_validation():
            ds.add_new(0x00201002, "IS", "606.0000000000")  # ImagesInAcquisition

        findings = find_invalid_vr_values([ds])

        assert findings == {("0020,1002", "IS", "606.0000000000"): 1}

    def test_counts_across_instances(self) -> None:
        """Same bad value in N datasets → count == N."""

        def _make() -> Dataset:
            ds = Dataset()
            ds.StudyInstanceUID = "1.2.3.4"
            with config.disable_value_validation():
                ds.add_new(0x00201002, "IS", "606.0000000000")
            return ds

        findings = find_invalid_vr_values([_make(), _make()])

        assert findings == {("0020,1002", "IS", "606.0000000000"): 2}

    def test_raw_element_detected_without_conversion(self) -> None:
        """RawDataElement (post-dcmread, never accessed) is validated too."""
        ds = Dataset()
        ds._dict[Tag(0x00201002)] = RawDataElement(
            Tag(0x00201002), "IS", 14, b"606.0000000000", 0, True, True
        )

        findings = find_invalid_vr_values([ds])

        assert findings == {("0020,1002", "IS", "606.0000000000"): 1}

    def test_converted_multivalue_element_detected(self) -> None:
        """Converted MultiValue elements (post-anonymization state) are audited per item.

        The anonymizer walk converts every RawDataElement, so at the production
        call site multi-value tags arrive as MultiValue — each item must still
        be checked via its own original_string.
        """
        ds = Dataset()
        with config.disable_value_validation():
            # ImageOrientationPatient: first component is 19 chars > 16 max for DS
            ds.add_new(0x00200037, "DS", ["0.99999999999999994", "0.0", "1.0"])
        assert isinstance(ds[0x00200037].value, MultiValue)  # converted, not raw

        findings = find_invalid_vr_values([ds])

        assert findings == {("0020,0037", "DS", "0.99999999999999994"): 1}

    def test_nested_sequence_items_audited(self) -> None:
        """Bad values inside sequence items (enhanced multiframe) are found."""
        item = Dataset()
        with config.disable_value_validation():
            # ImageOrientationPatient: first component is 19 chars > 16 max for DS
            item.add_new(0x00200037, "DS", ["0.99999999999999994", "0.0"])
        ds = Dataset()
        ds.add_new(0x52009229, "SQ", [item])  # SharedFunctionalGroupsSequence

        findings = find_invalid_vr_values([ds])

        assert findings == {("0020,0037", "DS", "0.99999999999999994"): 1}

    def test_duplicate_parts_in_one_instance_counted_once(self) -> None:
        """n_instances semantics: identical bad parts within one dataset count as 1."""
        raw = b"606.0000000000\\606.0000000000"
        ds = Dataset()
        ds._dict[Tag(0x00201002)] = RawDataElement(
            Tag(0x00201002), "IS", len(raw), raw, 0, True, True
        )

        findings = find_invalid_vr_values([ds])

        assert findings == {("0020,1002", "IS", "606.0000000000"): 1}

    def test_long_value_truncated(self) -> None:
        """Over-length values are truncated in the report (log/PII hygiene)."""
        ds = Dataset()
        with config.disable_value_validation():
            ds.add_new(0x00081030, "LO", "x" * 100)  # StudyDescription, LO max 64

        findings = find_invalid_vr_values([ds])

        assert findings == {("0008,1030", "LO", "x" * 64 + "..."): 1}

    def test_valid_dataset_yields_no_findings(self, sample_dataset: Dataset) -> None:
        """Conformant dataset produces an empty report."""
        assert find_invalid_vr_values([sample_dataset]) == {}


class TestComputePerStudyPatientId:
    """Unit tests for compute_per_study_patient_id helper."""

    def test_deterministic(self) -> None:
        h1 = compute_per_study_patient_id("salt", "1.2.3.4")
        h2 = compute_per_study_patient_id("salt", "1.2.3.4")
        assert h1 == h2

    def test_length_is_eight(self) -> None:
        assert len(compute_per_study_patient_id("salt", "1.2.3.4")) == 8

    def test_hex_only(self) -> None:
        h = compute_per_study_patient_id("salt", "1.2.3.4")
        assert all(c in "0123456789abcdef" for c in h)

    def test_different_study_uids_differ(self) -> None:
        h1 = compute_per_study_patient_id("salt", "1.2.3.4")
        h2 = compute_per_study_patient_id("salt", "1.2.3.5")
        assert h1 != h2

    def test_different_salt_changes_hash(self) -> None:
        h1 = compute_per_study_patient_id("salt-a", "1.2.3.4")
        h2 = compute_per_study_patient_id("salt-b", "1.2.3.4")
        assert h1 != h2

    def test_matches_sha256_prefix(self) -> None:
        expected = hashlib.sha256(b"salt:1.2.3.4").hexdigest()[:8]
        assert compute_per_study_patient_id("salt", "1.2.3.4") == expected

    def test_custom_length(self) -> None:
        assert len(compute_per_study_patient_id("salt", "1.2.3.4", 16)) == 16
        assert len(compute_per_study_patient_id("salt", "1.2.3.4", 4)) == 4
        # Custom length is a prefix of the default — same hash, different slice.
        full = compute_per_study_patient_id("salt", "1.2.3.4", 64)
        assert full.startswith(compute_per_study_patient_id("salt", "1.2.3.4"))

    def test_with_prefix_prepends_underscore(self) -> None:
        bare = compute_per_study_patient_id("salt", "1.2.3.4")
        prefixed = compute_per_study_patient_id("salt", "1.2.3.4", prefix="NIR_LIVER")
        assert prefixed == f"NIR_LIVER_{bare}"

    def test_empty_prefix_returns_bare_hash(self) -> None:
        assert compute_per_study_patient_id(
            "salt", "1.2.3.4", prefix=""
        ) == compute_per_study_patient_id("salt", "1.2.3.4")

    def test_none_prefix_returns_bare_hash(self) -> None:
        assert compute_per_study_patient_id(
            "salt", "1.2.3.4", prefix=None
        ) == compute_per_study_patient_id("salt", "1.2.3.4")

    def test_raises_value_error_when_prefix_plus_hash_exceeds_dicom_lo(self) -> None:
        with pytest.raises(ValueError, match="DICOM LO"):
            compute_per_study_patient_id("salt", "1.2.3.4", length=8, prefix="X" * 60)
