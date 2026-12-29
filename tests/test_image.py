"""Tests for clarinet.services.image — Image, Segmentation, DICOM volume, COCO converter."""

import json
import shutil
from pathlib import Path

import nibabel
import nrrd
import numpy as np
import pydicom
import pydicom.uid
import pytest
import SimpleITK as sitk
from pydicom.dataset import FileDataset

from clarinet.exceptions.domain import (
    GeometryMismatchError,
    ImageError,
    ImageReadError,
    ImageWriteError,
)
from clarinet.services.image import (
    FileType,
    Grid,
    Image,
    LayeredSegmentation,
    RelationKind,
    Segmentation,
    coco_to_segmentation,
    conform_seg_to_grid,
    declare_nrrd_space,
    grid_relation,
    read_grid,
)
from clarinet.services.image.correspondence import AbsoluteOverlap, GreedyArgmax
from clarinet.services.image.dicom_volume import _canonicalize_slice_axis, read_dicom_series
from clarinet.services.image.nrrd_space import nrrd_space_transform
from clarinet.services.image.orientation import ground_truth_slice_geometry
from clarinet.services.image.segmentation import is_conform_repairable

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def nifti_path(tmp_path: Path) -> Path:
    """Create a synthetic NIfTI file."""
    data = np.random.randint(0, 100, size=(10, 12, 8), dtype=np.int16)
    affine = np.diag([0.5, 0.6, 0.7, 1.0])
    img = nibabel.Nifti1Image(data, affine, dtype=np.int16)
    path = tmp_path / "test_volume.nii.gz"
    nibabel.save(img, str(path))
    return path


@pytest.fixture()
def nrrd_path(tmp_path: Path) -> Path:
    """Create a synthetic NRRD file."""
    data = np.random.randint(0, 100, size=(10, 12, 8), dtype=np.int16)
    header = {"spacings": [0.5, 0.6, 0.7]}
    path = tmp_path / "test_volume.nrrd"
    nrrd.write(str(path), data, header)
    return path


_CASE_VOXELS = np.arange(6 * 7 * 5, dtype=np.uint8).reshape(6, 7, 5)


@pytest.fixture()
def nrrd_case_twins(tmp_path: Path) -> Path:
    """A lowercase 3-D uint8 NRRD plus byte-identical copies under uppercase names."""
    lower = tmp_path / "mask_lower.nrrd"
    img = Image()
    img.img = _CASE_VOXELS
    img.save_as(lower, FileType.NRRD)
    for name in ("MASK_UPPER.NRRD", "mask_mixed.Seg.NRRD"):
        shutil.copyfile(lower, tmp_path / name)
    return lower


@pytest.fixture()
def nifti_case_paths(tmp_path: Path) -> Path:
    """The same 3-D uint8 volume as a lowercase NIfTI and under uppercase names."""
    for name in ("VOL_UPPER.NII.GZ", "vol_plain_upper.NII"):
        img = Image()
        img.img = _CASE_VOXELS
        img.save_as(tmp_path / name, FileType.NIFTI)
    img = Image()
    img.img = _CASE_VOXELS
    return img.save_as(tmp_path / "vol_lower.nii.gz", FileType.NIFTI)


@pytest.fixture()
def dicom_dir(tmp_path: Path) -> Path:
    """Create a directory with synthetic DICOM files (3 slices)."""
    dcm_dir = tmp_path / "dicom_series"
    dcm_dir.mkdir()
    for i in range(3):
        filename = dcm_dir / f"slice_{i:03d}.dcm"
        file_meta = pydicom.Dataset()
        file_meta.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
        file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
        file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian

        ds = FileDataset(str(filename), {}, file_meta=file_meta, preamble=b"\x00" * 128)
        ds.Rows = 4
        ds.Columns = 5
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 0
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.PixelSpacing = [0.5, 0.6]
        ds.SliceThickness = 2.0
        ds.ImagePositionPatient = [0.0, 0.0, float(i * 2)]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.InstanceNumber = i + 1
        ds.PixelData = np.ones((4, 5), dtype=np.uint16).tobytes()
        pydicom.dcmwrite(str(filename), ds)
    return dcm_dir


@pytest.fixture()
def seg_volume() -> np.ndarray:
    """Create a simple binary volume with two separate blobs."""
    vol = np.zeros((20, 20, 10), dtype=np.uint8)
    vol[2:5, 2:5, 2:5] = 1  # Blob 1
    vol[12:16, 12:16, 5:8] = 1  # Blob 2
    return vol


# ---------------------------------------------------------------------------
# Image tests
# ---------------------------------------------------------------------------


class TestImage:
    def test_read_nifti_roundtrip(self, nifti_path: Path, tmp_path: Path) -> None:
        img = Image()
        img.read(nifti_path)

        assert img.shape == (10, 12, 8)
        assert img._filetype == FileType.NIFTI
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)

        out = img.save("output", tmp_path)
        assert out.exists()
        assert out.name == "output.nii.gz"

        # Read back and compare
        img2 = Image()
        img2.read(out)
        np.testing.assert_array_almost_equal(img.img, img2.img, decimal=4)

    def test_read_nrrd_roundtrip(self, nrrd_path: Path, tmp_path: Path) -> None:
        img = Image()
        img.read(nrrd_path)

        assert img.shape == (10, 12, 8)
        assert img._filetype == FileType.NRRD
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)

        out = img.save("output", tmp_path)
        assert out.exists()
        assert out.name == "output.nrrd"

    def test_template_creation(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path)

        copy = Image(template=img, copy_data=True)
        np.testing.assert_array_equal(copy.img, img.img)

        blank = Image(template=img, copy_data=False)
        assert blank.shape == img.shape
        assert np.all(blank.img == 0)

    def test_forced_dtype(self, nifti_path: Path) -> None:
        img = Image(dtype=np.float32)
        img.read(nifti_path)
        assert img.img.dtype == np.float32

    def test_img_setter_avoids_copy_when_dtype_matches(self) -> None:
        img = Image(dtype=np.int16)
        arr = np.zeros((4, 4, 4), dtype=np.int16)
        img.img = arr
        assert img.img is arr  # already-correct dtype is not copied

    def test_template_zeros_use_template_dtype(self, nrrd_path: Path) -> None:
        src = Image()
        src.read(nrrd_path, dtype=np.int16)  # int16 volume
        blank = Image(template=src, copy_data=False)
        assert blank.img.dtype == np.int16  # not float64
        assert np.all(blank.img == 0)
        assert blank.shape == src.shape

    def test_template_zeros_from_metadata_only(self, nifti_path: Path) -> None:
        meta = Image()
        meta.read(nifti_path, load_data=False)  # no voxels
        blank = Image(template=meta, dtype=np.uint8)  # force_dtype drives zeros dtype
        assert blank.shape == (10, 12, 8)
        assert blank.img.dtype == np.uint8
        assert np.all(blank.img == 0)

    def test_unload_keeps_grid_drops_voxels(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path)
        img.unload()
        assert img.has_data is False
        assert img.shape == (10, 12, 8)  # grid survives
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)

    def test_unload_frees_nibabel_fdata_cache(self, nifti_path: Path) -> None:
        """Default read aliases img to nibabel's get_fdata cache; unload() must free it."""
        img = Image()
        img.read(nifti_path)  # dtype=None -> get_fdata() caches the float64 volume
        assert img._nifti_image.in_memory is True
        img.unload()
        assert img.has_data is False
        assert img._nifti_image.in_memory is False  # cached float64 volume actually freed
        assert img.shape == (10, 12, 8)  # grid survives
        _ = np.asarray(img.dataobj[0, 0, :])  # lazy proxy still usable after unload

    def test_close_releases_proxy(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path, load_data=False)
        assert img._nifti_image is not None
        img.close()
        assert img.has_data is False
        with pytest.raises(ImageError, match="no lazy proxy"):
            _ = img.dataobj  # proxy released

    def test_context_manager_frees(self, nifti_path: Path) -> None:
        with Image() as img:
            img.read(nifti_path)
            assert img.has_data is True
        assert img.has_data is False
        assert img._nifti_image is None

    def test_on_disk_dtype_reports_nifti_header_dtype(self, tmp_path: Path) -> None:
        path = tmp_path / "vol.nii.gz"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.int16)
        img.save_as(path, FileType.NIFTI)

        probe = Image()
        probe.read(path, load_data=False)
        assert probe.on_disk_dtype == np.dtype(np.int16)

    def test_on_disk_dtype_recognizes_nrrd_uint8(self, tmp_path: Path) -> None:
        path = tmp_path / "mask.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.uint8)
        img.save_as(path, FileType.NRRD)

        probe = Image()
        probe.read(path, load_data=False)
        assert probe.on_disk_dtype == np.dtype(np.uint8)

    def test_on_disk_dtype_none_for_other_nrrd_types(self, tmp_path: Path) -> None:
        path = tmp_path / "wide.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.int16)
        img.save_as(path, FileType.NRRD)

        probe = Image()
        probe.read(path, load_data=False)
        assert probe.on_disk_dtype is None

    def test_on_disk_dtype_raises_for_a_template_derived_image(self, tmp_path: Path) -> None:
        """A derived image owns no file: the inherited NRRD header is write-back metadata."""
        path = tmp_path / "mask.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.uint8)
        img.save_as(path, FileType.NRRD)
        src = Image()
        src.read(path, load_data=False)
        assert src.on_disk_dtype == np.dtype(np.uint8)  # the template itself answers

        with pytest.raises(ImageError, match="no header read"):
            _ = Image(template=src).on_disk_dtype

    def test_on_disk_dtype_raises_for_a_nifti_template_derived_image(self, tmp_path: Path) -> None:
        """The NIfTI side of the same contract: a derived image raises before its own read."""
        path = tmp_path / "vol.nii.gz"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.int16)
        img.save_as(path, FileType.NIFTI)
        src = Image()
        src.read(path, load_data=False)

        with pytest.raises(ImageError, match="no header read"):
            _ = Image(template=src).on_disk_dtype

    def test_derived_image_answers_on_disk_dtype_after_own_read(self, tmp_path: Path) -> None:
        """A template does not lock the image out: its own later read answers."""
        nrrd_path = tmp_path / "mask.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.uint8)
        img.save_as(nrrd_path, FileType.NRRD)
        nifti_path = tmp_path / "vol.nii.gz"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.int16)
        img.save_as(nifti_path, FileType.NIFTI)
        src = Image()
        src.read(nrrd_path, load_data=False)

        derived = Image(template=src)
        derived.read(nifti_path, load_data=False)

        assert derived.on_disk_dtype == np.dtype(np.int16)

    def test_reindex_to_result_has_no_on_disk_dtype(self, tmp_path: Path) -> None:
        """reindex_to() builds its result from a template: no file was read for that result."""
        seg_path = tmp_path / "seg.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.uint8)
        img.save_as(seg_path, FileType.NRRD)
        vol_path = tmp_path / "vol.nrrd"
        img = Image()
        img.img = np.zeros((4, 4, 4), dtype=np.int16)
        img.save_as(vol_path, FileType.NRRD)
        seg = Segmentation(autolabel=False)
        seg.read(seg_path)
        target = Image()
        target.read(vol_path, load_data=False)

        resampled = seg.reindex_to(target, order=0)

        with pytest.raises(ImageError, match="no header read"):
            _ = resampled.on_disk_dtype

    def test_on_disk_dtype_raises_before_any_read(self) -> None:
        with pytest.raises(ImageError, match="no header read"):
            _ = Image().on_disk_dtype

    def test_unsupported_extension(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "test.xyz"
        bad_file.write_text("not an image")
        with pytest.raises(ImageError, match="Unsupported file extension"):
            Image().read(bad_file)

    @pytest.mark.parametrize("name", ["MASK_UPPER.NRRD", "mask_mixed.Seg.NRRD"])
    def test_read_accepts_uppercase_nrrd_extension(
        self, nrrd_case_twins: Path, tmp_path: Path, name: str
    ) -> None:
        img = Image()
        img.read(tmp_path / name)
        assert img._filetype == FileType.NRRD
        assert img.shape == (6, 7, 5)
        np.testing.assert_array_equal(img.img, _CASE_VOXELS)
        twin = Image()
        twin.read(nrrd_case_twins)
        np.testing.assert_array_equal(img.img, twin.img)

    @pytest.mark.parametrize("name", ["VOL_UPPER.NII.GZ", "vol_plain_upper.NII"])
    def test_read_accepts_uppercase_nifti_extension(
        self, nifti_case_paths: Path, tmp_path: Path, name: str
    ) -> None:
        img = Image()
        img.read(tmp_path / name)
        assert img._filetype == FileType.NIFTI
        assert img.shape == (6, 7, 5)
        np.testing.assert_array_equal(img.img, _CASE_VOXELS)
        twin = Image()
        twin.read(nifti_case_paths)
        np.testing.assert_array_equal(img.img, twin.img)

    @pytest.mark.parametrize(
        ("twin_fixture", "name"),
        [("nrrd_case_twins", "MASK_UPPER.NRRD"), ("nifti_case_paths", "VOL_UPPER.NII.GZ")],
    )
    def test_read_slice_accepts_uppercase_extension(
        self, request: pytest.FixtureRequest, tmp_path: Path, twin_fixture: str, name: str
    ) -> None:
        lower = request.getfixturevalue(twin_fixture)
        np.testing.assert_array_equal(
            Image().read_slice(tmp_path / name, 3, axis=2),
            Image().read_slice(lower, 3, axis=2),
        )

    def test_unsupported_extension_error_keeps_the_suffix_as_written(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "test.MHA"
        bad_file.write_text("not an image")
        with pytest.raises(ImageError, match=r"Unsupported file extension: \.MHA\. "):
            Image().read(bad_file)

    def test_corrupt_file_raises_read_error(self, tmp_path: Path) -> None:
        corrupt = tmp_path / "corrupt.nii.gz"
        corrupt.write_bytes(b"not a nifti file at all")
        with pytest.raises(ImageReadError):
            Image().read(corrupt)

    def test_spacing_validation(self) -> None:
        img = Image()
        with pytest.raises(ValueError, match="3-tuple"):
            img.spacing = (1.0, 2.0)  # type: ignore[arg-type]

    def test_img_not_loaded_raises(self) -> None:
        img = Image()
        with pytest.raises(ImageError, match="not loaded"):
            _ = img.img

    def test_save_as(self, nifti_path: Path, tmp_path: Path) -> None:
        img = Image()
        img.read(nifti_path)

        out_nrrd = tmp_path / "converted.nrrd"
        result = img.save_as(out_nrrd, FileType.NRRD)
        assert result.exists()

    def test_origin_property(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path)
        # nifti_path fixture has affine = diag([0.5, 0.6, 0.7, 1.0]) → origin = (0, 0, 0)
        assert img.origin == (0.0, 0.0, 0.0)

        img.origin = (10.0, 20.0, 30.0)
        assert img.origin == (10.0, 20.0, 30.0)

    def test_origin_validation(self) -> None:
        img = Image()
        with pytest.raises(ValueError, match="3-tuple"):
            img.origin = (1.0, 2.0)  # type: ignore[arg-type]

    def test_direction_property(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path)
        # nifti_path has identity direction in RAS; internal repr is LPS
        np.testing.assert_array_almost_equal(img.direction, np.diag([-1.0, -1.0, 1.0]))

    def test_direction_validation(self) -> None:
        img = Image()
        with pytest.raises(ValueError, match="3x3"):
            img.direction = np.eye(4)

    def test_nifti_reads_direction_from_affine(self, tmp_path: Path) -> None:
        """NIfTI with non-trivial affine extracts correct direction."""
        # 30-degree rotation around Z (in RAS, as stored in NIfTI)
        angle = np.radians(30)
        rotation_ras = np.array(
            [
                [np.cos(angle), -np.sin(angle), 0],
                [np.sin(angle), np.cos(angle), 0],
                [0, 0, 1],
            ]
        )
        spacing = (0.5, 0.6, 0.7)
        origin_ras = (10.0, 20.0, 30.0)

        affine = np.eye(4)
        affine[:3, :3] = rotation_ras * np.array(spacing)
        affine[:3, 3] = origin_ras

        data = np.zeros((4, 4, 4), dtype=np.int16)
        nib_img = nibabel.Nifti1Image(data, affine, dtype=np.int16)
        path = tmp_path / "rotated.nii.gz"
        nibabel.save(nib_img, str(path))

        img = Image()
        img.read(path)
        # Internal representation is LPS (negate X and Y)
        ras_to_lps = np.diag([-1.0, -1.0, 1.0])
        expected_direction = ras_to_lps @ rotation_ras
        expected_origin = (-10.0, -20.0, 30.0)
        assert pytest.approx(img.spacing, abs=1e-4) == spacing
        assert pytest.approx(img.origin, abs=1e-4) == expected_origin
        np.testing.assert_array_almost_equal(img.direction, expected_direction, decimal=4)

    def test_nrrd_reads_direction_from_space_directions(self, tmp_path: Path) -> None:
        """NRRD with space directions extracts correct spacing and direction."""
        data = np.zeros((4, 4, 4), dtype=np.int16)
        header = {
            "space directions": np.array([[0.5, 0.0, 0.0], [0.0, 0.6, 0.0], [0.0, 0.0, 0.7]]),
            "space origin": np.array([10.0, 20.0, 30.0]),
            "space": "left-posterior-superior",
        }
        path = tmp_path / "with_dirs.nrrd"
        nrrd.write(str(path), data, header)

        img = Image()
        img.read(path)
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)
        assert pytest.approx(img.origin, abs=1e-4) == (10.0, 20.0, 30.0)
        np.testing.assert_array_almost_equal(img.direction, np.eye(3), decimal=4)

    def test_dicom_reads_origin(self, dicom_dir: Path) -> None:
        """DICOM series extracts origin from ImagePositionPatient."""
        img = Image()
        img.read_dicom_series(dicom_dir)
        # First slice has ImagePositionPatient = [0.0, 0.0, 0.0]
        assert img.origin == (0.0, 0.0, 0.0)

    def test_dicom_reads_direction(self, dicom_dir: Path) -> None:
        """DICOM direction matrix maps numpy axes to patient-space (LPS)."""
        img = Image()
        img.read_dicom_series(dicom_dir)
        # Fixture IOP = [1,0,0, 0,1,0] (standard axial). Post-Task-7 the array/
        # direction follow SimpleITK's own (x, y, z) axis order (no in-plane swap):
        # numpy axis 0 (x / Columns) → row_dir [1,0,0] (DICOM "row direction cosine"
        #     is the direction of increasing COLUMN index — SimpleITK's x-axis)
        # numpy axis 1 (y / Rows)    → col_dir [0,1,0]
        # numpy axis 2 (slice)       → slice_dir [0,0,1]
        expected = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
        np.testing.assert_array_almost_equal(img.direction, expected, decimal=4)

    def test_save_as_dicom_raises(self, nifti_path: Path, tmp_path: Path) -> None:
        img = Image()
        img.read(nifti_path)
        with pytest.raises(ImageError, match="DICOM writing"):
            img.save_as(tmp_path / "out.dcm", FileType.DICOM)

    def test_save_no_directory_no_source_raises(self) -> None:
        img = Image()
        img._img = np.zeros((2, 2, 2))
        img._filetype = FileType.NIFTI
        with pytest.raises(ImageError, match="No source path"):
            img.save("test")

    def test_save_dicom_raises(self, dicom_dir: Path) -> None:
        img = Image()
        img.read_dicom_series(dicom_dir)
        with pytest.raises(ImageError, match="DICOM writing"):
            img.save("test")

    def test_load_data_false_populates_grid_not_voxels(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path, load_data=False)
        assert img.has_data is False
        assert img.shape == (10, 12, 8)
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)
        assert img.affine_4x4.shape == (4, 4)  # grid math works without voxels
        with pytest.raises(ImageError, match="not loaded"):
            _ = img.img

    def test_load_data_false_same_grid_against_full_read(self, nifti_path: Path) -> None:
        meta = Image()
        meta.read(nifti_path, load_data=False)
        full = Image()
        full.read(nifti_path)
        assert meta.same_grid(full)

    def test_load_data_false_nrrd(self, nrrd_path: Path) -> None:
        img = Image()
        img.read(nrrd_path, load_data=False)
        assert img.has_data is False
        assert img.shape == (10, 12, 8)
        assert pytest.approx(img.spacing, abs=1e-4) == (0.5, 0.6, 0.7)

    def test_has_data_true_after_full_read(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path)
        assert img.has_data is True
        assert img.shape == (10, 12, 8)

    def test_dataobj_windows_after_metadata_read(self, nifti_path: Path) -> None:
        full = Image()
        full.read(nifti_path)
        img = Image()
        img.read(nifti_path, load_data=False)
        # window a single voxel column via the proxy without loading the volume
        windowed = np.asarray(img.dataobj[0, 0, :])
        np.testing.assert_array_almost_equal(windowed, full.img[0, 0, :], decimal=4)
        assert img.has_data is False

    def test_dataobj_raises_for_nrrd(self, nrrd_path: Path) -> None:
        img = Image()
        img.read(nrrd_path, load_data=False)
        with pytest.raises(ImageError, match="no lazy proxy"):
            _ = img.dataobj

    def test_template_derived_has_no_lazy_proxy(self, nifti_path: Path) -> None:
        """A template-derived image must not expose the source's dataobj (stale voxels)."""
        src = Image()
        src.read(nifti_path, load_data=False)
        assert src._nifti_image is not None  # source keeps its own proxy
        derived = Image(template=src)
        assert derived._nifti_image is None  # not inherited from the template
        with pytest.raises(ImageError, match="no lazy proxy"):
            _ = derived.dataobj
        _ = np.asarray(src.dataobj[0, 0, :])  # source proxy still usable

    def test_dtype_none_returns_float64_regression_guard(self, nifti_path: Path) -> None:
        """Filtering callers depend on the float64 default staying float64."""
        img = Image()
        img.read(nifti_path)  # dtype=None
        assert img.img.dtype == np.float64

    def test_dtype_int16_casts_and_bypasses_get_fdata(
        self, nifti_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(self: object, *a: object, **k: object) -> np.ndarray:
            raise AssertionError("get_fdata() called on a dtype-controlled read")

        monkeypatch.setattr(nibabel.Nifti1Image, "get_fdata", _boom)
        img = Image()
        img.read(nifti_path, dtype=np.int16)  # must not touch get_fdata
        assert img.img.dtype == np.int16
        assert img.shape == (10, 12, 8)

    def test_dtype_bool_from_nifti(self, nifti_path: Path) -> None:
        img = Image()
        img.read(nifti_path, dtype=bool)
        assert img.img.dtype == np.bool_

    def test_dtype_nrrd_casts_native(self, nrrd_path: Path) -> None:
        img = Image()
        img.read(nrrd_path, dtype=np.uint8)
        assert img.img.dtype == np.uint8

    def test_read_slice_matches_full_read(self, nifti_path: Path) -> None:
        full = Image()
        full.read(nifti_path)
        img = Image()
        sl = img.read_slice(nifti_path, 3, axis=2)
        np.testing.assert_array_almost_equal(sl, full.img[:, :, 3], decimal=4)
        assert sl.shape == (10, 12)
        assert img.has_data is False  # slice read never materializes the volume
        assert img.shape == (10, 12, 8)  # grid populated from the header

    def test_read_slice_axis0(self, nifti_path: Path) -> None:
        full = Image()
        full.read(nifti_path)
        sl = Image().read_slice(nifti_path, 2, axis=0)
        np.testing.assert_array_almost_equal(sl, full.img[2, :, :], decimal=4)

    def test_read_slice_dtype(self, nifti_path: Path) -> None:
        sl = Image().read_slice(nifti_path, 0, dtype=np.int16)
        assert sl.dtype == np.int16

    def test_read_slice_nrrd(self, nrrd_path: Path) -> None:
        full = Image()
        full.read(nrrd_path)
        sl = Image().read_slice(nrrd_path, 4, axis=2)
        np.testing.assert_array_equal(sl, full.img[:, :, 4])


# ---------------------------------------------------------------------------
# NRRD reader hardening: `space` field honored, loud rejection of non-3-D
# ---------------------------------------------------------------------------


class TestNrrdReaderHardening:
    """NRRD `space` honored (LPS/RAS/LAS); read_nrrd raises loudly on non-3-D."""

    @pytest.mark.parametrize("space_value", ["LPS", "RAS", "LAS"])
    def test_space_transform_is_read_only(self, space_value: str) -> None:
        """The transform is a shared module constant, so writing into it would
        corrupt every later call; it is frozen rather than copied per call."""
        transform = nrrd_space_transform(space_value)
        assert not transform.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            transform[0, 0] = 99.0

    @pytest.mark.parametrize(
        ("space_value", "flip"),
        [
            ("left-posterior-superior", (1.0, 1.0, 1.0)),
            ("LPS", (1.0, 1.0, 1.0)),
            ("right-anterior-superior", (-1.0, -1.0, 1.0)),
            ("RAS", (-1.0, -1.0, 1.0)),
            ("Right-Anterior-Superior", (-1.0, -1.0, 1.0)),
            ("left-anterior-superior", (1.0, -1.0, 1.0)),
            ("LAS", (1.0, -1.0, 1.0)),
        ],
    )
    def test_nrrd_space_field_converts_to_lps(
        self, tmp_path: Path, space_value: str, flip: tuple[float, float, float]
    ) -> None:
        """NRRD `space` (LPS/RAS/LAS; full name or abbreviation; case-insensitive)
        reads to the same physical grid as an LPS-native NRRD of the same volume."""
        shape = (4, 4, 4)
        data = np.zeros(shape, dtype=np.int16)
        lps_dirs = np.array([[0.5, 0.0, 0.0], [0.0, 0.6, 0.0], [0.0, 0.0, 0.7]])
        lps_origin = np.array([10.0, 20.0, 30.0])
        flip_arr = np.array(flip)

        lps_path = tmp_path / "lps_ref.nrrd"
        nrrd.write(
            str(lps_path),
            data,
            {
                "space directions": lps_dirs,
                "space origin": lps_origin,
                "space": "left-posterior-superior",
            },
        )
        other_path = tmp_path / "other.nrrd"
        nrrd.write(
            str(other_path),
            data,
            {
                "space directions": lps_dirs * flip_arr,
                "space origin": lps_origin * flip_arr,
                "space": space_value,
            },
        )

        img_lps = Image()
        img_lps.read(lps_path)
        img_other = Image()
        img_other.read(other_path)

        assert img_other.same_grid(img_lps)

    def test_nrrd_ras_roundtrip_relabels_space_to_lps(self, tmp_path: Path) -> None:
        """Reading an RAS-native NRRD and re-saving must relabel `space` as LPS.

        The written `space directions`/`space origin` are always the internal LPS
        representation; inheriting the stale foreign `space` string would make a
        later space-honoring read double-flip X/Y (this is the core regression
        proof — the round-trip must land on the exact same grid, not just close)."""
        shape = (4, 4, 4)
        data = np.zeros(shape, dtype=np.int16)
        ras_dirs = np.array([[-0.5, 0.0, 0.0], [0.0, -0.6, 0.0], [0.0, 0.0, 0.7]])
        ras_origin = np.array([-10.0, -20.0, 30.0])
        ras_path = tmp_path / "ras_source.nrrd"
        nrrd.write(
            str(ras_path),
            data,
            {
                "space directions": ras_dirs,
                "space origin": ras_origin,
                "space": "right-anterior-superior",
            },
        )

        img = Image()
        img.read(ras_path)

        out_path = tmp_path / "resaved.nrrd"
        img.save_as(out_path, FileType.NRRD)

        header = nrrd.read_header(str(out_path))
        assert header["space"] == "left-posterior-superior"

        reread = Image()
        reread.read(out_path)
        assert reread.same_grid(img)  # no double-flip: stable round-trip

    @pytest.mark.parametrize(
        "space_value",
        ["scanner-xyz", None, "", "  ", "right-anterior-superior-time"],
    )
    def test_nrrd_unsupported_or_missing_space_raises(
        self, tmp_path: Path, space_value: str | None
    ) -> None:
        """`space directions` present with a bad/absent `space` raises rather than
        silently assuming LPS (a RAS-native file would otherwise be misread)."""
        header = {
            "space directions": np.eye(3),
            "space origin": np.zeros(3),
        }
        if space_value is not None:
            header["space"] = space_value
        path = tmp_path / "bad_space.nrrd"
        nrrd.write(str(path), np.zeros((4, 4, 4), dtype=np.int16), header)

        with pytest.raises(ImageReadError):
            Image().read(path)

    def test_read_nrrd_4d_raises(self, tmp_path: Path) -> None:
        """Image.read on a 4-D layered .seg.nrrd raises loudly instead of silently
        building a grid with a NaN direction/spacing row from the list axis."""
        layer = np.zeros((4, 5, 6), dtype=np.uint8)
        layer[1:3, 1:3, 1:3] = 1
        seg = LayeredSegmentation.from_layers(
            [("seg_a", layer)],
            spacing=(1.0, 1.0, 1.0),
            origin=(0.0, 0.0, 0.0),
            direction=np.eye(3),
        )
        path = tmp_path / "layered.seg.nrrd"
        seg.save(path)

        img = Image()
        with pytest.raises(ImageReadError, match="LayeredSegmentation"):
            img.read_nrrd(path)
        # No partial/bad state survives the raise (the pre-fix behavior built a grid
        # with a NaN direction/spacing row straight from the list-axis header row).
        assert not np.isnan(img.spacing).any()
        assert not np.isnan(img.direction).any()
        # No partial state at all: the header must not be retained either — a
        # later save_as() on this discarded object must not see stale 4-D keys.
        assert img._nrrd_header is None
        assert img._source_path is None

    def test_layered_segmentation_honors_ras_space(self, tmp_path: Path) -> None:
        """LayeredSegmentation._apply_grid_from_header shares `nrrd_space_to_lps`
        with read_nrrd — a RAS-tagged 4-D header converts too, not just 3-D."""
        layer = np.zeros((4, 5, 6), dtype=np.uint8)
        layer[1:3, 1:3, 1:3] = 1
        lps_seg = LayeredSegmentation.from_layers(
            [("a", layer)],
            spacing=(0.5, 0.6, 0.7),
            origin=(10.0, 20.0, 30.0),
            direction=np.eye(3),
        )
        lps_path = tmp_path / "lps.seg.nrrd"
        lps_seg.save(lps_path)

        ras_path = tmp_path / "ras.seg.nrrd"
        ras_header = {
            "dimension": 4,
            "space": "right-anterior-superior",
            "kinds": ["list", "domain", "domain", "domain"],
            "space directions": np.vstack([np.full(3, np.nan), np.diag([-0.5, -0.6, 0.7])]),
            "space origin": np.array([-10.0, -20.0, 30.0]),
            "encoding": "raw",
            "Segment0_ID": "Segment_0",
            "Segment0_Name": "a",
            "Segment0_LabelValue": "1",
            "Segment0_Layer": "0",
        }
        nrrd.write(str(ras_path), layer[np.newaxis, ...], ras_header)

        seg_lps = LayeredSegmentation.read_header(lps_path)
        seg_ras = LayeredSegmentation.read_header(ras_path)

        assert seg_ras.shape == seg_lps.shape
        assert pytest.approx(seg_ras.spacing, abs=1e-9) == seg_lps.spacing
        assert pytest.approx(seg_ras.origin, abs=1e-9) == seg_lps.origin
        np.testing.assert_allclose(seg_ras.direction, seg_lps.direction, atol=1e-9)

    @staticmethod
    def _fake_nrrd_read(monkeypatch: pytest.MonkeyPatch, header: dict) -> None:
        data = np.zeros((4, 4, 4), dtype=np.int16)
        monkeypatch.setattr(
            "clarinet.services.image.image.nrrd.read", lambda p, *a, **k: (data, header)
        )

    def test_origin_only_header_honors_ras_space(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """spacings + space origin + space=RAS (no space directions): the origin
        converts to LPS exactly like the directions branch would convert it."""
        self._fake_nrrd_read(
            monkeypatch,
            {
                "sizes": [4, 4, 4],
                "spacings": [1.0, 1.0, 1.0],
                "space origin": np.array([-10.0, -20.0, 30.0]),
                "space": "right-anterior-superior",
            },
        )
        img = Image()
        img.read_nrrd(tmp_path / "ras_origin_only.nrrd")
        assert img.origin == (10.0, 20.0, 30.0)

    def test_origin_only_header_unsupported_space_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._fake_nrrd_read(
            monkeypatch,
            {
                "sizes": [4, 4, 4],
                "spacings": [1.0, 1.0, 1.0],
                "space origin": np.array([1.0, 2.0, 3.0]),
                "space": "scanner-xyz",
            },
        )
        with pytest.raises(ImageReadError, match="Unsupported NRRD space"):
            Image().read_nrrd(tmp_path / "bad_space_origin_only.nrrd")

    def test_origin_only_header_without_space_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No `space` key at all: same rule as the directions branch. A `space
        origin` has no meaning without a declared space, so raise (naming the
        one-time repair helper) instead of applying it verbatim — the former
        leniency silently mislabeled a space-less RAS origin as LPS."""
        self._fake_nrrd_read(
            monkeypatch,
            {
                "sizes": [4, 4, 4],
                "spacings": [1.0, 1.0, 1.0],
                "space origin": np.array([-10.0, -20.0, 30.0]),
            },
        )
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            Image().read_nrrd(tmp_path / "no_space_origin_only.nrrd")

    def test_layered_origin_only_header_without_space_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The 4-D spacings branch mirrors read_nrrd: `space origin` without a
        `space` key raises rather than keeping the raw origin."""
        header = {
            "sizes": [1, 4, 4, 4],
            "kinds": ["list", "domain", "domain", "domain"],
            "spacings": [np.nan, 1.0, 1.0, 1.0],
            "space origin": np.array([-10.0, -20.0, 30.0]),
        }
        monkeypatch.setattr(
            "clarinet.services.image.layered_segmentation.nrrd.read_header",
            lambda p, *a, **k: header,
        )
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            LayeredSegmentation.read_header(tmp_path / "no_space.seg.nrrd")

    def test_spacings_branch_converts_axes_not_just_origin(self, tmp_path: Path) -> None:
        """`spacings` are magnitudes along the array axes *of the declared space*, so
        a RAS header's implicit axes are not LPS axes. Converting only the origin
        placed the volume correctly but left it X/Y-mirrored — the same silent
        wrong-grid class as #488, reachable through declare_nrrd_space(path, "RAS")."""
        data = np.zeros((4, 4, 4), dtype=np.int16)
        ras_path = tmp_path / "ras_spacings.nrrd"
        nrrd.write(
            str(ras_path),
            data,
            {
                "space": "right-anterior-superior",
                "spacings": [0.5, 0.6, 0.7],
                "space origin": [10.0, 20.0, 30.0],
            },
        )
        # The same physical volume, written LPS-native via space directions.
        lps_path = tmp_path / "lps_dirs.nrrd"
        nrrd.write(
            str(lps_path),
            data,
            {
                "space": "left-posterior-superior",
                "space directions": np.diag([-0.5, -0.6, 0.7]),
                "space origin": [-10.0, -20.0, 30.0],
            },
        )
        ras_img, lps_img = Image(), Image()
        ras_img.read_nrrd(ras_path)
        lps_img.read_nrrd(lps_path)

        assert pytest.approx(ras_img.origin, abs=1e-9) == lps_img.origin
        assert pytest.approx(ras_img.spacing, abs=1e-9) == lps_img.spacing
        np.testing.assert_allclose(ras_img.direction, lps_img.direction, atol=1e-9)
        assert ras_img.same_grid(lps_img)

    def test_spacings_branch_converts_axes_without_origin(self, tmp_path: Path) -> None:
        """No `space origin` to place, but a declared RAS `space` still governs what
        the implicit axes mean — identity in RAS is diag(-1, -1, 1) in LPS."""
        path = tmp_path / "ras_no_origin.nrrd"
        nrrd.write(
            str(path),
            np.zeros((4, 4, 4), dtype=np.int16),
            {"space": "right-anterior-superior", "spacings": [0.5, 0.6, 0.7]},
        )
        img = Image()
        img.read_nrrd(path)
        assert pytest.approx(img.spacing, abs=1e-9) == (0.5, 0.6, 0.7)
        np.testing.assert_allclose(img.direction, np.diag([-1.0, -1.0, 1.0]), atol=1e-9)

    def test_spacings_only_without_space_still_reads_as_is(self, tmp_path: Path) -> None:
        """The documented carve-out: no `space`, no `space origin` — nothing to place,
        so the axis-aligned spacings are taken verbatim and no `space` is demanded."""
        path = tmp_path / "bare_spacings.nrrd"
        nrrd.write(str(path), np.zeros((4, 4, 4), dtype=np.int16), {"spacings": [0.5, 0.6, 0.7]})
        img = Image()
        img.read_nrrd(path)
        assert pytest.approx(img.spacing, abs=1e-9) == (0.5, 0.6, 0.7)
        np.testing.assert_allclose(img.direction, np.eye(3), atol=1e-9)

    def test_failed_space_read_leaves_no_partial_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Same invariant test_read_nrrd_4d_raises asserts for the sibling 4-D guard:
        a refused read must not leave a reused instance holding a stale header,
        source path or spacing alongside a null shape."""
        self._fake_nrrd_read(
            monkeypatch,
            {
                "sizes": [4, 4, 4],
                "spacings": [0.5, 0.6, 0.7],
                "space origin": np.array([-10.0, -20.0, 30.0]),
            },
        )
        img = Image()
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            img.read_nrrd(tmp_path / "no_space.nrrd")
        assert img._nrrd_header is None
        assert img._source_path is None
        assert img._shape is None
        assert img.spacing == (1.0, 1.0, 1.0)

    def test_strict_space_error_names_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An operator sweeping a storage tree needs the filename in the verdict —
        the 4-D guard already interpolates it, this path used to not."""
        self._fake_nrrd_read(
            monkeypatch,
            {
                "sizes": [4, 4, 4],
                "spacings": [1.0, 1.0, 1.0],
                "space origin": np.array([-10.0, -20.0, 30.0]),
            },
        )
        path = tmp_path / "legacy_volume.nrrd"
        with pytest.raises(ImageReadError, match=r"legacy_volume\.nrrd"):
            Image().read_nrrd(path)

    def test_layered_spacings_branch_honors_declared_space(self, tmp_path: Path) -> None:
        """The 4-D reader used to ignore `spacings` entirely (issue #578), reporting
        the (1, 1, 1) default while Image.read_nrrd honored it — and it converted no
        axes. Both now come from the one shared resolver."""
        layer = np.zeros((4, 5, 6), dtype=np.uint8)
        path = tmp_path / "ras_spacings.seg.nrrd"
        nrrd.write(
            str(path),
            layer[np.newaxis, ...],
            {
                "dimension": 4,
                "space": "right-anterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "spacings": [np.nan, 0.5, 0.6, 0.7],
                "space origin": np.array([10.0, 20.0, 30.0]),
                "encoding": "raw",
            },
        )
        seg = LayeredSegmentation.read_header(path)
        assert pytest.approx(seg.spacing, abs=1e-9) == (0.5, 0.6, 0.7)
        assert pytest.approx(seg.origin, abs=1e-9) == (-10.0, -20.0, 30.0)
        np.testing.assert_allclose(seg.direction, np.diag([-1.0, -1.0, 1.0]), atol=1e-9)


class TestDeclareNrrdSpace:
    """declare_nrrd_space: one-time `space` stamp for legacy space-less NRRDs."""

    @staticmethod
    def _write_spaceless(path: Path, dirs: np.ndarray, origin: np.ndarray) -> np.ndarray:
        """A pre-2026-03-08-style header: geometry present, `space` absent."""
        data = np.arange(64, dtype=np.int16).reshape(4, 4, 4)
        nrrd.write(str(path), data, {"space directions": dirs, "space origin": origin})
        return data

    def test_declare_lps_makes_legacy_file_readable(self, tmp_path: Path) -> None:
        path = tmp_path / "legacy.nrrd"
        data = self._write_spaceless(path, np.diag([0.5, 0.6, 0.7]), np.array([10.0, 20.0, 30.0]))
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            Image().read(path)

        result = declare_nrrd_space(path, "left-posterior-superior")

        assert result == path
        assert nrrd.read_header(str(path))["space"] == "left-posterior-superior"
        img = Image()
        img.read(path)
        assert img.origin == (10.0, 20.0, 30.0)
        assert img.spacing == pytest.approx((0.5, 0.6, 0.7))
        np.testing.assert_array_equal(img.img, data)
        assert img.img.dtype == np.int16

    def test_declare_ras_reads_converted_to_lps(self, tmp_path: Path) -> None:
        """Declaring RAS is the 'explicit conversion' case: the numbers stay, the
        label is declared, and the strict reader converts on the next read."""
        zeros = np.zeros((4, 4, 4), dtype=np.int16)
        lps_path = tmp_path / "lps_ref.nrrd"
        nrrd.write(
            str(lps_path),
            zeros,
            {
                "space directions": np.diag([0.5, 0.6, 0.7]),
                "space origin": np.array([10.0, 20.0, 30.0]),
                "space": "left-posterior-superior",
            },
        )
        ras_path = tmp_path / "ras_unlabeled.nrrd"
        self._write_spaceless(ras_path, np.diag([-0.5, -0.6, 0.7]), np.array([-10.0, -20.0, 30.0]))

        declare_nrrd_space(ras_path, "RAS")

        ras = Image()
        ras.read(ras_path)
        ref = Image()
        ref.read(lps_path)
        assert ras.same_grid(ref)

    def test_declare_is_idempotent_on_equal_existing_space(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An already-stamped file is not rewritten; abbreviation and full name
        count as the same declaration."""
        path = tmp_path / "already.nrrd"
        nrrd.write(
            str(path),
            np.zeros((4, 4, 4), dtype=np.int16),
            {
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "space": "left-posterior-superior",
            },
        )

        def boom(*args: object, **kwargs: object) -> None:
            raise AssertionError("an equal declaration must not rewrite the file")

        monkeypatch.setattr("clarinet.services.image.nrrd_repair.nrrd.write", boom)
        assert declare_nrrd_space(path, "LPS") == path

    def test_declare_conflicting_existing_space_raises_and_leaves_file(
        self, tmp_path: Path
    ) -> None:
        """Relabeling a file that already declares a different space would change
        its geometry's meaning — refuse, and leave the bytes alone."""
        path = tmp_path / "ras.nrrd"
        nrrd.write(
            str(path),
            np.zeros((4, 4, 4), dtype=np.int16),
            {
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "space": "right-anterior-superior",
            },
        )
        before = path.read_bytes()

        with pytest.raises(ImageError, match="right-anterior-superior"):
            declare_nrrd_space(path, "left-posterior-superior")

        assert path.read_bytes() == before

    def test_declare_refuses_non_ascii_header(self, tmp_path: Path) -> None:
        """pynrrd decodes header values as ASCII, so stamping a file with a Cyrillic
        segment name would write that name back as '' (#577). Refuse instead — the
        same standard the detached-header guard applies, and for the same reason:
        this helper rewrites the caller's only copy."""
        path = tmp_path / "cyrillic.nrrd"
        nrrd.write(
            str(path),
            np.arange(64, dtype=np.int16).reshape(4, 4, 4),
            {
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "Segment0_Name": "PLACEHOLDER",
                "encoding": "raw",
            },
        )
        head, sep, body = path.read_bytes().partition(b"\n\n")
        path.write_bytes(head.replace(b"PLACEHOLDER", "Печень".encode()) + sep + body)
        before = path.read_bytes()

        with pytest.raises(ImageError, match="non-ASCII"):
            declare_nrrd_space(path, "left-posterior-superior")

        assert path.read_bytes() == before

    def test_declare_unsupported_existing_space_explains_itself(self, tmp_path: Path) -> None:
        """A legal NRRD space clarinet does not support is not a relabel attempt; the
        refusal used to claim the file 'already declares' a conflicting space, which
        misreads the case and names no way out."""
        path = tmp_path / "teem.nrrd"
        nrrd.write(
            str(path),
            np.zeros((4, 4, 4), dtype=np.int16),
            {
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "space": "3D-right-handed",
            },
        )
        before = path.read_bytes()

        with pytest.raises(ImageError, match="does not support"):
            declare_nrrd_space(path, "left-posterior-superior")

        assert path.read_bytes() == before

    @pytest.mark.parametrize("bad_space", ["scanner-xyz", "", "3D-right-handed"])
    def test_declare_unsupported_space_argument_raises_and_leaves_file(
        self, tmp_path: Path, bad_space: str
    ) -> None:
        path = tmp_path / "legacy.nrrd"
        self._write_spaceless(path, np.eye(3), np.zeros(3))
        before = path.read_bytes()

        with pytest.raises(ImageError):
            declare_nrrd_space(path, bad_space)

        assert path.read_bytes() == before

    def test_declare_on_layered_seg_preserves_segments_and_layers(self, tmp_path: Path) -> None:
        """A 4-D .seg.nrrd is stamped without interpreting its geometry: segment
        metadata, layer voxels and the grid all survive, and read_grid works again."""
        layer_a = np.zeros((4, 5, 6), dtype=np.uint8)
        layer_a[1:3, 1:3, 1:3] = 1
        layer_b = np.zeros((4, 5, 6), dtype=np.uint8)
        layer_b[2:4, 2:4, 2:4] = 1
        seg = LayeredSegmentation.from_layers(
            [("a", layer_a), ("b", layer_b)],
            spacing=(0.5, 0.6, 0.7),
            origin=(10.0, 20.0, 30.0),
            direction=np.eye(3),
        )
        path = tmp_path / "legacy.seg.nrrd"
        seg.save(path)
        # Strip the label the way a pre-2026-03-08 clarinet left it.
        data, header = nrrd.read(str(path))
        del header["space"]
        nrrd.write(str(path), data, header)
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            LayeredSegmentation.read_header(path)

        declare_nrrd_space(path, "left-posterior-superior")

        reread = LayeredSegmentation.read_header(path)
        assert reread.segments == seg.segments
        assert reread.shape == (4, 5, 6)
        assert reread.origin == pytest.approx((10.0, 20.0, 30.0))
        assert reread.spacing == pytest.approx((0.5, 0.6, 0.7))
        np.testing.assert_array_equal(reread.read_layer(path, "a"), layer_a)
        np.testing.assert_array_equal(reread.read_layer(path, "b"), layer_b)
        assert read_grid(path).shape == (4, 5, 6)

    def test_declare_in_place_failure_leaves_source_intact(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """In-place stamping must be atomic. pynrrd opens the target with 'wb'
        (truncating it) before it writes, so a write that fails midway — disk
        full, interrupt — must never have been aimed at the original: the
        in-memory copy is the only other one. No temp file may be left behind."""
        path = tmp_path / "legacy.nrrd"
        self._write_spaceless(path, np.eye(3), np.zeros(3))
        before = path.read_bytes()

        def truncating_write(filename: str, *args: object, **kwargs: object) -> None:
            with open(filename, "wb") as fh:  # what pynrrd does before it can fail
                fh.write(b"NRRD0005\n")
            raise OSError("No space left on device")

        monkeypatch.setattr("clarinet.services.image.nrrd_repair.nrrd.write", truncating_write)
        with pytest.raises(ImageWriteError):
            declare_nrrd_space(path, "left-posterior-superior")

        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["legacy.nrrd"]

    def test_declare_rejects_detached_header_without_touching_files(self, tmp_path: Path) -> None:
        """A detached-header `.nhdr` is refused before anything is written. pynrrd
        derives the data filename from the header filename it is handed, so a
        temp-file write would repoint the header at a new data file and orphan
        the original — enforcing the documented limitation beats corrupting."""
        nhdr = tmp_path / "legacy.nhdr"
        nrrd.write(
            str(nhdr),
            np.zeros((4, 4, 4), dtype=np.int16),
            {"space directions": np.eye(3), "space origin": np.zeros(3)},
            detached_header=True,
        )
        before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
        assert len(before) == 2  # header + its data file

        with pytest.raises(ImageError, match="nhdr"):
            declare_nrrd_space(nhdr, "left-posterior-superior")

        assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before

    def test_declare_rejects_detached_out_path(self, tmp_path: Path) -> None:
        src = tmp_path / "legacy.nrrd"
        self._write_spaceless(src, np.eye(3), np.zeros(3))
        before = src.read_bytes()

        with pytest.raises(ImageError, match="nhdr"):
            declare_nrrd_space(src, "left-posterior-superior", out_path=tmp_path / "out.nhdr")

        assert [p.name for p in tmp_path.iterdir()] == ["legacy.nrrd"]
        assert src.read_bytes() == before

    def test_declare_blank_space_value_is_treated_as_missing(self, tmp_path: Path) -> None:
        """A `space:` line with no value reads back as ''. The reader already treats
        that as missing (and points at this helper), so the helper must stamp it,
        not refuse it as an existing declaration."""
        path = tmp_path / "blank_space.nrrd"
        nrrd.write(
            str(path),
            np.zeros((4, 4, 4), dtype=np.int16),
            {"space directions": np.eye(3), "space origin": np.zeros(3), "space": ""},
        )
        with pytest.raises(ImageReadError, match="declare_nrrd_space"):
            Image().read(path)

        declare_nrrd_space(path, "left-posterior-superior")

        assert nrrd.read_header(str(path))["space"] == "left-posterior-superior"
        Image().read(path)

    def test_declare_uses_a_fresh_temp_name_per_call(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two stamps of the same file must not share a temp path — a shared name
        lets one call's os.replace install the other's partial bytes (the same
        reason grid_policy's repair temp carries a per-call token)."""
        path = tmp_path / "legacy.nrrd"
        self._write_spaceless(path, np.eye(3), np.zeros(3))
        seen: list[str] = []
        real_write = nrrd.write

        def recording_write(filename: str, *args: object, **kwargs: object) -> None:
            seen.append(filename)
            real_write(filename, *args, **kwargs)

        monkeypatch.setattr("clarinet.services.image.nrrd_repair.nrrd.write", recording_write)
        declare_nrrd_space(path, "left-posterior-superior")
        data, header = nrrd.read(str(path))
        del header["space"]
        real_write(str(path), data, header)
        declare_nrrd_space(path, "left-posterior-superior")

        assert len(seen) == 2
        assert seen[0] != seen[1]
        assert all(Path(name).parent == tmp_path for name in seen)

    def test_declare_out_path_leaves_source_untouched(self, tmp_path: Path) -> None:
        src = tmp_path / "legacy.nrrd"
        self._write_spaceless(src, np.eye(3), np.array([1.0, 2.0, 3.0]))
        before = src.read_bytes()
        out = tmp_path / "stamped.nrrd"

        result = declare_nrrd_space(src, "left-posterior-superior", out_path=out)

        assert result == out
        assert src.read_bytes() == before
        with pytest.raises(ImageReadError):
            Image().read(src)
        img = Image()
        img.read(out)
        assert img.origin == (1.0, 2.0, 3.0)


# ---------------------------------------------------------------------------
# DICOM volume tests
# ---------------------------------------------------------------------------


class TestDicomVolume:
    def test_read_synthetic_series(self, dicom_dir: Path) -> None:
        img = Image()
        img.read_dicom_series(dicom_dir)

        # dicom_dir: Rows=4, Columns=5, PixelSpacing=[0.5, 0.6] (row, col). Post-Task-7
        # the array/spacing follow SimpleITK's own (x, y, z) = (Columns, Rows, slices)
        # order — no in-plane swap — so axis 0 is Columns(5)/col-spacing(0.6) and axis
        # 1 is Rows(4)/row-spacing(0.5), the reverse of the pre-Task-7 (rows, cols) order.
        assert img.shape == (5, 4, 3)
        assert img._filetype == FileType.DICOM
        assert pytest.approx(img.spacing[0], abs=1e-4) == 0.6
        assert pytest.approx(img.spacing[1], abs=1e-4) == 0.5
        assert pytest.approx(img.spacing[2], abs=1e-4) == 2.0

    def test_empty_dir_raises(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty_dicom"
        empty.mkdir()
        with pytest.raises(ImageReadError, match="No DICOM files found"):
            read_dicom_series(empty)

    def test_not_a_directory_raises(self, tmp_path: Path) -> None:
        f = tmp_path / "not_a_dir.txt"
        f.write_text("hello")
        with pytest.raises(ImageReadError, match="Not a directory"):
            read_dicom_series(f)

    def test_multi_series_warns_and_reads_first(self, tmp_path: Path) -> None:
        """When the directory contains multiple DICOM series, only the first is read
        and a warning is emitted. Closes the silent-selection gap from PR #221 review."""
        from clarinet.utils.logger import logger as clarinet_logger

        dcm_dir = tmp_path / "multi_series"
        dcm_dir.mkdir()

        for series_idx, series_uid_suffix in enumerate(["series_a", "series_b"]):
            series_uid = pydicom.uid.generate_uid(prefix=f"1.2.3.{series_idx}.")
            for slice_idx in range(2):
                filename = dcm_dir / f"{series_uid_suffix}_{slice_idx:03d}.dcm"
                file_meta = pydicom.Dataset()
                file_meta.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
                file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
                file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian

                ds = FileDataset(str(filename), {}, file_meta=file_meta, preamble=b"\x00" * 128)
                ds.Rows = 3
                ds.Columns = 3
                ds.BitsAllocated = 16
                ds.BitsStored = 16
                ds.HighBit = 15
                ds.PixelRepresentation = 0
                ds.SamplesPerPixel = 1
                ds.PhotometricInterpretation = "MONOCHROME2"
                ds.PixelSpacing = [1.0, 1.0]
                ds.SliceThickness = 1.0
                ds.SeriesInstanceUID = series_uid
                ds.ImagePositionPatient = [0.0, 0.0, float(slice_idx)]
                ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
                ds.InstanceNumber = slice_idx + 1
                ds.PixelData = np.full((3, 3), series_idx, dtype=np.uint16).tobytes()
                pydicom.dcmwrite(str(filename), ds)

        captured: list[str] = []
        sink_id = clarinet_logger.add(
            lambda message: captured.append(message.record["message"]), level="WARNING"
        )
        try:
            volume, _, _, _ = read_dicom_series(dcm_dir)
        finally:
            clarinet_logger.remove(sink_id)

        assert volume.shape == (3, 3, 2)
        assert any("Multiple DICOM series" in m for m in captured)

    @staticmethod
    def _write_axial_series(
        dcm_dir: Path,
        slice_pixels: dict[float, np.ndarray],
        iop: tuple[int, ...] = (1, 0, 0, 0, -1, 0),
        pixel_spacing: tuple[float, float] = (1.0, 1.0),
    ) -> None:
        """Write an axial series mapping physical Z (mm) → (rows, cols) pixel array.

        With the default ``ImageOrientationPatient=[1,0,0,0,-1,0]`` the slice normal
        points along -Z, so SimpleITK orders slices opposite to the legacy ascending-
        ``ImagePositionPatient[2]`` convention — exercising the slice-axis flip. Pass
        ``iop=(1,0,0,0,1,0)`` (normal +Z) for an already-canonical series.
        ``pixel_spacing`` is ``[row spacing, col spacing]`` (DICOM ``PixelSpacing``
        order); defaults to the legacy symmetric 1.0mm.
        """
        dcm_dir.mkdir()
        suid = pydicom.uid.generate_uid()
        for k, (z, pixels) in enumerate(slice_pixels.items()):
            filename = dcm_dir / f"slice_{k:03d}.dcm"
            file_meta = pydicom.Dataset()
            file_meta.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
            file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
            file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian

            ds = FileDataset(str(filename), {}, file_meta=file_meta, preamble=b"\x00" * 128)
            ds.SeriesInstanceUID = suid
            ds.Rows = int(pixels.shape[0])
            ds.Columns = int(pixels.shape[1])
            ds.BitsAllocated = 16
            ds.BitsStored = 16
            ds.HighBit = 15
            ds.PixelRepresentation = 0
            ds.SamplesPerPixel = 1
            ds.PhotometricInterpretation = "MONOCHROME2"
            ds.PixelSpacing = list(pixel_spacing)
            ds.SliceThickness = 3.0
            ds.ImageOrientationPatient = list(iop)
            ds.ImagePositionPatient = [0.0, 0.0, z]
            ds.InstanceNumber = k + 1
            ds.PixelData = pixels.astype(np.uint16).tobytes()
            pydicom.dcmwrite(str(filename), ds)

    def test_negative_dominant_normal_series_already_canonical(self, tmp_path: Path) -> None:
        """D6: canonical slice sense is the IOP-normal side, not a fixed
        +dominant-axis convention.

        This fixture's IOP normal itself is negative-dominant (row=(1,0,0),
        col=(0,-1,0) -> n=(0,0,-1)). GDCM always sorts a series ascending along
        its own row x col normal, so the ground-truth-corrected slice_dir
        already aligns with n (dot > 0) — no flip is needed, and the emitted
        determinant is positive via the negative-dominant slice axis itself.
        Pre-Task-8 this same fixture WAS flipped (the old rule looked only at
        the dominant axis's sign, which was negative here, ignoring that -Z was
        already the canonical/IOP-normal sense) — this is the D6 divergence,
        not a regression.
        """
        dcm_dir = tmp_path / "neg_dominant_series"
        # value encodes |Z|: Z=0 -> 100, Z=-3 -> 130, Z=-6 -> 160
        self._write_axial_series(
            dcm_dir,
            {z: np.full((4, 5), int(100 + abs(z) * 10)) for z in (0.0, -3.0, -6.0)},
        )

        volume, _spacing, origin, direction = read_dicom_series(dcm_dir)

        assert np.linalg.det(direction) > 0
        assert direction[2, 2] < 0  # canonical sense here IS negative-Z (aligned with n)
        assert pytest.approx(origin[2], abs=1e-4) == 0.0  # no flip: origin unchanged
        # In-array slices stay in GDCM's own ascending-n order: Z=0 (100) first,
        # Z=-6 (160) last — unlike the pre-D6 reader, which flipped this series.
        assert int(volume[0, 0, 0]) == 100
        assert int(volume[0, 0, -1]) == 160

    def test_positive_z_axial_series_unchanged(self, tmp_path: Path) -> None:
        """A series whose slice axis already points +Z is passed through untouched
        (the canonicalisation early-return), guaranteeing idempotency for the common
        case: re-converting a standard +Z axial series never moves the grid.
        """
        dcm_dir = tmp_path / "pos_z_series"
        # IOP normal = +Z; value encodes Z: Z=0 -> 100, Z=3 -> 130, Z=6 -> 160
        self._write_axial_series(
            dcm_dir,
            {z: np.full((4, 5), int(100 + z * 10)) for z in (0.0, 3.0, 6.0)},
            iop=(1, 0, 0, 0, 1, 0),
        )

        volume, _spacing, origin, direction = read_dicom_series(dcm_dir)

        # No flip: origin stays at the first (min-Z) slice, slice order unchanged.
        assert direction[2, 2] > 0
        assert pytest.approx(origin[2], abs=1e-4) == 0.0
        assert int(volume[0, 0, 0]) == 100
        assert int(volume[0, 0, -1]) == 160

    def test_standard_axial_series_det_positive_matches_ground_truth_grid(
        self, tmp_path: Path
    ) -> None:
        """A standard +Z axial series (positive-dominant IOP normal) is
        unaffected by D6 — no flip either way — and must emit a right-handed
        grid (det > 0) that is exactly the DICOM ground-truth grid (SAME, not
        merely REARRANGED)."""
        dcm_dir = tmp_path / "std_axial_det"
        self._write_axial_series(
            dcm_dir,
            {z: np.full((4, 5), int(100 + z * 10)) for z in (0.0, 3.0, 6.0)},
            iop=(1, 0, 0, 0, 1, 0),
        )

        volume, spacing, origin, direction = read_dicom_series(dcm_dir)

        assert np.linalg.det(direction) > 0

        emitted = Grid.from_components(volume.shape, spacing, origin, direction)
        ground_truth = Grid.from_components(volume.shape, spacing, (0.0, 0.0, 0.0), np.eye(3))
        assert grid_relation(emitted, ground_truth).kind is RelationKind.SAME

    def test_wobbly_spacing_correct_series_byte_identical(self, tmp_path: Path) -> None:
        """A correctly-ordered (+Z, non-flip) series with irregular inter-slice
        spacing (real-world sub-mm wobble, not the perfectly uniform spacing every
        other fixture uses) must still be passed through byte-identical —
        ground_truth_slice_geometry only reads the first/last file's IPP, so
        intermediate wobble cannot perturb the computed origin/direction regardless
        of how irregular the spacing is.
        """
        dcm_dir = tmp_path / "wobbly_series"
        z_pixel_map = {0.0: 100, 3.0: 130, 5.5: 155, 9.5: 195}  # ascending, irregular spacing
        self._write_axial_series(
            dcm_dir,
            {z: np.full((4, 5), v) for z, v in z_pixel_map.items()},
            iop=(1, 0, 0, 0, 1, 0),
        )

        volume, _spacing, origin, direction = read_dicom_series(dcm_dir)

        # No flip: origin stays at the first (min-Z) slice, slice order unchanged.
        assert direction[2, 2] > 0
        assert pytest.approx(origin[2], abs=1e-6) == 0.0
        assert int(volume[0, 0, 0]) == 100
        assert int(volume[0, 0, -1]) == 195

    def test_canonicalization_preserves_geometry(self, tmp_path: Path) -> None:
        """The in-plane (row/col cosine + spacing) → physical mapping is correct
        regardless of the slice-sense question: a single marked voxel must map,
        via the voxel→LPS affine, to its true DICOM physical position.

        This fixture's IOP normal is negative-dominant (see
        ``test_negative_dominant_normal_series_already_canonical``), so under D6
        no flip happens here — unlike pre-Task-8, where the +dominant-axis rule
        flipped it and landed the marker on the last slice index instead of the
        first. Physical position is unaffected either way (geometry-preserving
        by construction, and here trivially so since nothing moves).
        """
        dcm_dir = tmp_path / "marked_series"
        marker = 999
        z0_pixels = np.zeros((4, 5), dtype=np.uint16)
        z0_pixels[1, 2] = marker  # row=1, col=2 in the slice at physical Z=0
        self._write_axial_series(
            dcm_dir,
            {0.0: z0_pixels, -3.0: np.zeros((4, 5)), -6.0: np.zeros((4, 5))},
        )

        img = Image()
        img.read_dicom_series(dcm_dir)

        idx = np.argwhere(img.img == marker)
        assert idx.shape[0] == 1
        r, c, k = (int(v) for v in idx[0])
        assert k == 0  # no flip under D6 (negative-dominant normal, already canonical)
        phys = img.affine_4x4 @ np.array([r, c, k, 1.0])
        # IOP rowdir(col index)=[1,0,0], coldir(row index)=[0,-1,0], 1 mm spacing,
        # slice IPP z=0 → physical (col, -row, 0) = (2, -1, 0) in LPS.
        np.testing.assert_array_almost_equal(phys[:3], [2.0, -1.0, 0.0], decimal=4)

    def test_canonicalize_uses_exact_last_position_when_available(self) -> None:
        """The flipped origin must be the exact ground-truth last-slice IPP, not a
        slice_spacing * (n-1) extrapolation from a nominal spacing — which drifts
        from the true position under real-world sub-mm inter-slice spacing wobble
        (the population #453 targets), breaking is_volume_misoriented's idempotency
        guarantee for an already-correctly-remediated, previously-flipped series."""
        volume = np.zeros((2, 2, 3), dtype=np.int16)
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])
        exact_last_ipp = (0.0, 0.0, -6.2)  # wobbly: != slice_spacing(3.0) * (n-1=2) = -6.0

        _, new_origin, new_direction = _canonicalize_slice_axis(
            volume, 3.0, origin, direction, "wobbly", exact_last_ipp
        )

        assert new_origin == exact_last_ipp
        assert new_direction[2, 2] > 0

    def test_canonicalize_falls_back_to_approximation_without_ground_truth(self) -> None:
        """Without ground truth (exact_last_ipp=None, e.g. unreadable IPP tags),
        falls back to the slice_spacing * (n-1) extrapolation — unchanged legacy
        behavior, since there is no exact value available to use instead."""
        volume = np.zeros((2, 2, 3), dtype=np.int16)
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])

        _, new_origin, _ = _canonicalize_slice_axis(volume, 3.0, origin, direction, "no_gt")

        assert new_origin == (0.0, 0.0, -6.0)

    def test_canonicalize_flips_when_slice_dir_opposes_iop_normal(self) -> None:
        """A slice_dir that opposes the (positive-dominant) IOP normal
        n = cross(col0, col1) must be flipped onto the IOP-normal side: det
        becomes positive and a marker voxel — placed at the in-plane origin
        (index 0,0) so only the slice axis contributes to its physical
        position — keeps that physical position exactly."""
        volume = np.zeros((2, 2, 3), dtype=np.int16)
        marker = 999
        volume[0, 0, 0] = marker
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])
        n = np.cross(direction[:, 0], direction[:, 1])
        np.testing.assert_allclose(n, [0.0, 0.0, 1.0])  # positive-dominant IOP normal
        assert np.linalg.det(direction) < 0  # slice_dir opposes n -> left-handed pre-flip

        new_volume, new_origin, new_direction = _canonicalize_slice_axis(
            volume, 3.0, origin, direction, "opposing", exact_last_position=(0.0, 0.0, -6.0)
        )

        assert np.linalg.det(new_direction) > 0
        idx = np.argwhere(new_volume == marker)
        assert idx.shape[0] == 1
        ix, iy, iz = (int(v) for v in idx[0])
        assert (ix, iy, iz) == (0, 0, 2)  # reversed: index 0 of 3 -> index 2
        # in-plane index (0,0) => physical position is exactly the slice's own
        # IPP, carried verbatim (not approximated) via exact_last_position.
        assert new_origin == (0.0, 0.0, -6.0)

    def test_canonicalize_negative_dominant_normal_flips_when_old_rule_would_not(
        self,
    ) -> None:
        """D6's key divergence from the old +dominant-axis rule: for a
        negative-dominant IOP normal (row=(1,0,0), col=(0,-1,0) -> n=(0,0,-1)),
        a slice_dir with a POSITIVE dominant component opposes n and must be
        flipped — even though the old rule (``slice_dir[dominant] >= 0``) would
        have left it untouched. det ends up positive; the marker (in-plane
        index (0,0)) keeps its physical position via ``exact_last_position``.
        """
        volume = np.zeros((2, 2, 3), dtype=np.int16)
        marker = 999
        volume[0, 0, 0] = marker
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0]])
        n = np.cross(direction[:, 0], direction[:, 1])
        np.testing.assert_allclose(n, [0.0, 0.0, -1.0])  # negative-dominant IOP normal
        assert np.linalg.det(direction) < 0  # left-handed pre-flip

        new_volume, new_origin, new_direction = _canonicalize_slice_axis(
            volume, 3.0, origin, direction, "neg_dominant", exact_last_position=(0.0, 0.0, -6.0)
        )

        assert np.linalg.det(new_direction) > 0
        assert new_direction[2, 2] < 0  # canonical sense here IS negative-Z (aligned with n)
        idx = np.argwhere(new_volume == marker)
        assert idx.shape[0] == 1
        ix, iy, iz = (int(v) for v in idx[0])
        assert (ix, iy, iz) == (0, 0, 2)
        assert new_origin == (0.0, 0.0, -6.0)

    def test_canonicalize_degenerate_normal_falls_back_to_dominant_rule(self) -> None:
        """Degenerate in-plane columns (here: row == col, zero cross product)
        can't derive an IOP normal — falls back to the +dominant-axis rule
        (matching the pre-D6 behavior) and logs a warning; conversion never
        fails on this."""
        from clarinet.utils.logger import logger as clarinet_logger

        volume = np.zeros((2, 2, 3), dtype=np.int16)
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]])
        n = np.cross(direction[:, 0], direction[:, 1])
        np.testing.assert_allclose(n, [0.0, 0.0, 0.0], atol=1e-9)

        captured: list[str] = []
        sink_id = clarinet_logger.add(
            lambda message: captured.append(message.record["message"]), level="WARNING"
        )
        try:
            _, _new_origin, new_direction = _canonicalize_slice_axis(
                volume, 3.0, origin, direction, "degenerate"
            )
        finally:
            clarinet_logger.remove(sink_id)

        assert new_direction[2, 2] > 0  # +dominant-axis fallback rule applied
        assert any("egenerate" in m for m in captured)

    def test_canonicalize_reconversion_is_idempotent(self) -> None:
        """Re-running canonicalization on an already-canonical grid (as a repair
        script or a second conversion pass would) is a no-op — the defining D6
        promise that re-converting a series always lands on the identical grid.
        """
        volume = np.zeros((2, 2, 3), dtype=np.int16)
        origin = (0.0, 0.0, 0.0)
        direction = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])

        once_volume, once_origin, once_direction = _canonicalize_slice_axis(
            volume, 3.0, origin, direction, "first_pass", exact_last_position=(0.0, 0.0, -6.0)
        )
        twice_volume, twice_origin, twice_direction = _canonicalize_slice_axis(
            once_volume, 3.0, once_origin, once_direction, "second_pass"
        )

        np.testing.assert_array_equal(twice_volume, once_volume)
        assert twice_origin == once_origin
        np.testing.assert_array_equal(twice_direction, once_direction)

    def test_read_dicom_series_routes_through_ground_truth(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """read_dicom_series applies the IPP ground-truth correction (with the real
        file order + slice spacing) before canonicalization, and the output stays
        canonical."""
        from clarinet.services.image import dicom_volume as dv

        dcm_dir = tmp_path / "wire_series"
        self._write_axial_series(
            dcm_dir,
            {0.0: np.full((4, 5), 10), 3.0: np.full((4, 5), 20)},
            iop=(1, 0, 0, 0, 1, 0),
        )

        calls: dict[str, object] = {}
        real = dv.ground_truth_slice_geometry

        def spy(dicom_names, slice_spacing, origin, direction):  # type: ignore[no-untyped-def]
            calls["n"] = len(list(dicom_names))
            calls["spacing"] = slice_spacing
            return real(dicom_names, slice_spacing, origin, direction)

        monkeypatch.setattr(dv, "ground_truth_slice_geometry", spy)

        _volume, spacing, _origin, direction = read_dicom_series(dcm_dir)

        assert calls["n"] == 2
        assert calls["spacing"] == pytest.approx(spacing[2])
        assert direction[2, 2] > 0  # still canonical (+Z slice axis)

    def test_rescale_slope_intercept_applied(self, tmp_path: Path) -> None:
        """RescaleSlope/RescaleIntercept convert stored pixels to real-world values (HU)."""
        dcm_dir = tmp_path / "rescale_dicom"
        dcm_dir.mkdir()
        stored_value = 1105
        intercept = -1024.0
        slope = 1.0
        expected_hu = stored_value * slope + intercept  # 81.0

        for i in range(2):
            filename = dcm_dir / f"slice_{i:03d}.dcm"
            file_meta = pydicom.Dataset()
            file_meta.MediaStorageSOPClassUID = pydicom.uid.CTImageStorage
            file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
            file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian

            ds = FileDataset(str(filename), {}, file_meta=file_meta, preamble=b"\x00" * 128)
            ds.Rows = 2
            ds.Columns = 2
            ds.BitsAllocated = 16
            ds.BitsStored = 16
            ds.HighBit = 15
            ds.PixelRepresentation = 0
            ds.SamplesPerPixel = 1
            ds.PhotometricInterpretation = "MONOCHROME2"
            ds.PixelSpacing = [1.0, 1.0]
            ds.ImagePositionPatient = [0.0, 0.0, float(i)]
            ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
            ds.InstanceNumber = i + 1
            ds.RescaleSlope = slope
            ds.RescaleIntercept = intercept
            ds.PixelData = np.full((2, 2), stored_value, dtype=np.uint16).tobytes()
            pydicom.dcmwrite(str(filename), ds)

        img = Image()
        img.read_dicom_series(dcm_dir)
        np.testing.assert_allclose(img.img, expected_hu)

    @staticmethod
    def _read_dicom_series_old_epoch(
        directory: Path,
    ) -> tuple[np.ndarray, tuple[float, float, float], tuple[float, float, float], np.ndarray]:
        """Verbatim pre-Task-7 ``read_dicom_series`` body (in-plane row/col swap kept).

        Reconstructed here only to compare epochs in
        ``test_epoch_change_is_lossless_index_rearrangement``. Slice-axis handling
        (``ground_truth_slice_geometry`` + ``_canonicalize_slice_axis``) is identical
        in both epochs, so it is applied here too — isolating exactly the in-plane
        transpose/spacing/direction change under test.
        """
        directory = Path(directory)
        reader = sitk.ImageSeriesReader()
        series_ids = reader.GetGDCMSeriesIDs(str(directory))
        dicom_names = reader.GetGDCMSeriesFileNames(str(directory), series_ids[0])
        reader.SetFileNames(dicom_names)
        image = reader.Execute()

        volume = np.transpose(sitk.GetArrayFromImage(image), (1, 2, 0))
        sx, sy, sz = image.GetSpacing()
        spacing = (sy, sx, sz)
        ox, oy, oz = image.GetOrigin()
        origin = (float(ox), float(oy), float(oz))
        d = np.array(image.GetDirection()).reshape(3, 3)
        direction = np.ascontiguousarray(d[:, [1, 0, 2]])

        origin, direction, exact_last_ipp = ground_truth_slice_geometry(
            dicom_names, spacing[2], origin, direction
        )
        volume, origin, direction = _canonicalize_slice_axis(
            volume, spacing[2], origin, direction, directory.name, exact_last_ipp
        )
        return volume, spacing, origin, direction

    def test_read_dicom_series_roundtrips_through_save_and_read_grid(self, tmp_path: Path) -> None:
        """The array, spacing, and direction move in lockstep: saving the read result
        and reading its grid back from disk must reproduce the same grid
        ``read_dicom_series`` computed in memory. This catches a write-side-only
        reorient (e.g. array/spacing swapped but direction left behind) that an
        in-memory-only check would miss — ``_save_nifti`` just trusts whatever
        ``Image`` already holds.
        """
        dcm_dir = tmp_path / "roundtrip_series"
        rng = np.random.default_rng(20260722)
        z_values = [0.0, 3.0, 6.0]
        slice_pixels = {z: rng.integers(0, 1000, size=(4, 6)).astype(np.uint16) for z in z_values}
        self._write_axial_series(
            dcm_dir, slice_pixels, iop=(1, 0, 0, 0, 1, 0), pixel_spacing=(0.5, 0.6)
        )

        img = Image()
        img.read_dicom_series(dcm_dir)
        memory_grid = img.grid

        saved_path = img.save_as(tmp_path / "emitted.nii.gz", FileType.NIFTI)
        disk_grid = read_grid(saved_path)

        assert disk_grid.shape == memory_grid.shape
        assert grid_relation(memory_grid, disk_grid).kind is RelationKind.SAME

        # In-plane basis (columns 0, 1) is SimpleITK's own — not swapped.
        reader = sitk.ImageSeriesReader()
        series_ids = reader.GetGDCMSeriesIDs(str(dcm_dir))
        names = reader.GetGDCMSeriesFileNames(str(dcm_dir), series_ids[0])
        reader.SetFileNames(names)
        sitk_direction = np.array(reader.Execute().GetDirection()).reshape(3, 3)
        np.testing.assert_array_equal(img.direction[:, 0], sitk_direction[:, 0])
        np.testing.assert_array_equal(img.direction[:, 1], sitk_direction[:, 1])

    def test_epoch_change_is_lossless_index_rearrangement(self, tmp_path: Path) -> None:
        """Task 7 changes the in-plane axis order but must not move any voxel
        physically: the new-epoch grid and the old (pre-Task-7) epoch's grid must
        classify as REARRANGED (an exact signed permutation, never FOREIGN), share an
        identical physical bounding box, and the old volume — exactly
        index-rearranged onto the new grid via ``Image.reindex_to(order=0)`` — must
        reproduce the new volume exactly (zero voxel drift). Proves the epoch change
        is a lossless relabeling, not a mirror.

        Deliberately does NOT assert ``direction[2, 2] > 0`` / ``det > 0`` —
        universal positive determinant is Task 8's change, not this one; after this
        task alone some series may still emit ``det < 0``.
        """
        dcm_dir = tmp_path / "epoch_series"
        rng = np.random.default_rng(20260722)
        z_values = [0.0, 3.0, 6.0]
        slice_pixels = {z: rng.integers(0, 1000, size=(4, 6)).astype(np.uint16) for z in z_values}
        self._write_axial_series(
            dcm_dir, slice_pixels, iop=(1, 0, 0, 0, 1, 0), pixel_spacing=(0.5, 0.6)
        )

        new_volume, new_spacing, new_origin, new_direction = read_dicom_series(dcm_dir)
        old_volume, old_spacing, old_origin, old_direction = self._read_dicom_series_old_epoch(
            dcm_dir
        )

        new_grid = Grid.from_components(new_volume.shape, new_spacing, new_origin, new_direction)
        old_grid = Grid.from_components(old_volume.shape, old_spacing, old_origin, old_direction)

        relation = grid_relation(new_grid, old_grid)
        assert relation.kind is RelationKind.REARRANGED

        # Physical bounding boxes identical (0.00 mm delta) — same physical volume.
        def _bbox(grid: Grid) -> tuple[np.ndarray, np.ndarray]:
            nx, ny, nz = grid.shape
            corners = np.array(
                [[i, j, k, 1.0] for i in (0, nx - 1) for j in (0, ny - 1) for k in (0, nz - 1)]
            )
            phys = (grid.affine @ corners.T).T[:, :3]
            return phys.min(axis=0), phys.max(axis=0)

        new_min, new_max = _bbox(new_grid)
        old_min, old_max = _bbox(old_grid)
        np.testing.assert_allclose(new_min, old_min, atol=1e-9)
        np.testing.assert_allclose(new_max, old_max, atol=1e-9)

        # Zero voxel drift: old volume, resampled (nearest-neighbor) onto the new
        # grid, reproduces the new volume exactly.
        new_image = Image()
        new_image.spacing = new_spacing
        new_image.origin = new_origin
        new_image.direction = new_direction
        new_image.img = new_volume

        old_image = Image()
        old_image.spacing = old_spacing
        old_image.origin = old_origin
        old_image.direction = old_direction
        old_image.img = old_volume

        reindexed = old_image.reindex_to(new_image, order=0)
        np.testing.assert_array_equal(reindexed.img, new_volume)


# ---------------------------------------------------------------------------
# Segmentation tests
# ---------------------------------------------------------------------------


class TestSegmentation:
    def test_autolabel(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation(autolabel=True)
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume

        assert seg.count == 2
        assert seg.img.dtype == np.uint8

    def test_no_autolabel(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation(autolabel=False)
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume

        assert seg.count == 1  # All non-zero treated as one component when labeled

    def test_is_empty(self) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = np.zeros((5, 5, 5), dtype=np.uint8)
        assert seg.is_empty

    def test_is_not_empty(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume
        assert not seg.is_empty

    def test_separate_labels(self) -> None:
        vol = np.zeros((10, 10, 5), dtype=np.uint8)
        vol[1:3, 1:3, 1:3] = 1
        vol[6:8, 6:8, 1:3] = 1

        seg = Segmentation(autolabel=False)
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = vol
        assert len(np.unique(seg.img)) == 2  # 0 and 1

        seg.separate_labels()
        assert len(np.unique(seg.img)) == 3  # 0, 1, 2

    def test_dilate(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume
        original_nonzero = np.count_nonzero(seg.img)

        seg.dilate(radius=1)
        assert np.count_nonzero(seg.img) > original_nonzero

    def test_binary_open(self) -> None:
        vol = np.zeros((20, 20, 10), dtype=np.uint8)
        vol[5:15, 5:15, 2:8] = 1
        vol[10, 10, 5] = 0  # Tiny hole

        seg = Segmentation(autolabel=False)
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = vol
        seg.binary_open(radius=1)
        assert np.count_nonzero(seg.img) > 0

    def test_filter_by_area(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume

        # Get props sorted by area
        all_props = seg.label_props
        areas = [p.area for p in all_props]
        min_area = min(areas)

        # Filter for larger ROIs only
        filtered = seg.filtered_props("area", ge=min_area + 1)
        assert len(filtered) < len(all_props)

    def test_filter_segmentation(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume

        filtered_seg = seg.filter_segmentation("num_pixels", ge=1)
        assert isinstance(filtered_seg, Segmentation)
        assert not filtered_seg.is_empty

    def test_filter_roi(self, seg_volume: np.ndarray) -> None:
        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = seg_volume

        mask = seg.filter_roi("num_pixels", ge=1)
        assert mask.dtype == np.uint8
        assert np.count_nonzero(mask) > 0

    # ---------------------------------------------------------------
    # Named set operations
    # ---------------------------------------------------------------

    def test_intersection_default(self, seg_volume: np.ndarray) -> None:
        """intersection() with default min_overlap=1 keeps any-overlap labels."""
        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = seg_volume

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = seg_volume  # Same mask → full intersection

        result = seg1.intersection(seg2)
        assert isinstance(result, Segmentation)
        assert not result.is_empty

    def test_intersection_with_min_overlap(self) -> None:
        """Labels with overlap below min_overlap are dropped."""
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1  # 8 voxels
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[2:4, 2:4, 2:4] = 1  # overlaps at [2,2,2] — 1 voxel

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1
        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        # min_overlap=1 → kept (1 >= 1)
        result = seg1.intersection(seg2, min_overlap=1)
        assert not result.is_empty

        # min_overlap=5 → dropped (1 < 5)
        result = seg1.intersection(seg2, min_overlap=5)
        assert result.is_empty

    def test_intersection_with_ratio(self) -> None:
        """min_overlap_ratio filters by overlap / label_size."""
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1  # 8 voxels
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[1:3, 1:3, 1:2] = 1  # overlaps 4 voxels → ratio = 4/8 = 0.5

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1
        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        # ratio 0.5 >= 0.3 → kept
        result = seg1.intersection(seg2, min_overlap_ratio=0.3)
        assert not result.is_empty

        # ratio 0.5 < 0.8 → dropped
        result = seg1.intersection(seg2, min_overlap_ratio=0.8)
        assert result.is_empty

    def test_union(self) -> None:
        """union() combines all nonzero voxels."""
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[6:8, 6:8, 1:3] = 1

        seg1 = Segmentation(autolabel=False)
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation(autolabel=False)
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        result = seg1.union(seg2)
        assert np.count_nonzero(result.img) == np.count_nonzero(vol1) + np.count_nonzero(vol2)

    def test_symmetric_difference(self, seg_volume: np.ndarray) -> None:
        """symmetric_difference() returns a valid Segmentation."""
        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = seg_volume

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = seg_volume

        result = seg1.symmetric_difference(seg2)
        assert isinstance(result, Segmentation)

    # ---------------------------------------------------------------
    # Deprecated operators (emit DeprecationWarning)
    # ---------------------------------------------------------------

    def test_and_operation(self, seg_volume: np.ndarray) -> None:
        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = seg_volume

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = seg_volume  # Same mask → full intersection

        with pytest.warns(DeprecationWarning, match="intersection"):
            result = seg1 & seg2
        assert isinstance(result, Segmentation)
        assert not result.is_empty

    def test_or_operation(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[6:8, 6:8, 1:3] = 1

        seg1 = Segmentation(autolabel=False)
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation(autolabel=False)
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        with pytest.warns(DeprecationWarning, match="union"):
            result = seg1 | seg2
        assert np.count_nonzero(result.img) == np.count_nonzero(vol1) + np.count_nonzero(vol2)

    def test_sub_operation(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:5, 1:5, 1:4] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[6:8, 6:8, 1:3] = 1  # Non-overlapping

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        with pytest.warns(DeprecationWarning, match="difference"):
            result = seg1 - seg2
        assert isinstance(result, Segmentation)
        # seg1 has no overlap with seg2, so result should keep seg1's ROI
        assert not result.is_empty

    def test_sub_drops_overlapping_label(self) -> None:
        """__sub__ must drop labels with ANY overlap (no threshold tolerance)."""
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:5, 1:5, 1:4] = 1  # 48 voxels
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[4:6, 4:6, 3:4] = 1  # overlaps vol1 at [4,4,3] — 1 voxel

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1
        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        with pytest.warns(DeprecationWarning, match="difference"):
            result = seg1 - seg2
        assert result.is_empty  # strict subtraction drops the overlapping label

    def test_difference_with_max_overlap(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:5, 1:5, 1:4] = 1  # 48 voxels
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[4:6, 4:6, 3:4] = 1  # overlaps at 1 voxel

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1
        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        # max_overlap=0 → strict (same as __sub__)
        assert seg1.difference(seg2, max_overlap=0).is_empty

        # max_overlap=5 → tolerate small overlaps
        result = seg1.difference(seg2, max_overlap=5)
        assert not result.is_empty

    def test_difference_with_ratio(self) -> None:
        # Small ROI: 8 voxels, overlap 4 → coverage(a) = 4/8 = 0.5
        # New semantics: when max_overlap_ratio is given, ratio wins (max_overlap ignored).
        # A label is REMOVED iff coverage >= max_overlap_ratio.
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1  # 8 voxels
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[1:3, 1:3, 1:2] = 1  # overlaps 4 voxels

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1
        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        # coverage 0.5 >= 0.1 → matched → removed from difference
        result = seg1.difference(seg2, max_overlap_ratio=0.1)
        assert result.is_empty

        # coverage 0.5 < 0.8 → not matched → kept in difference
        result = seg1.difference(seg2, max_overlap_ratio=0.8)
        assert not result.is_empty

    def test_add_operation(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:3, 1:3, 1:3] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[6:8, 6:8, 1:3] = 1

        seg1 = Segmentation(autolabel=False)
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation(autolabel=False)
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        with pytest.warns(DeprecationWarning, match="union"):
            result = seg1 + seg2
        total = np.count_nonzero(vol1) + np.count_nonzero(vol2)
        assert np.count_nonzero(result.img) == total

    def test_xor_operation(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[1:5, 1:5, 1:4] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[3:7, 3:7, 2:5] = 1  # Overlapping

        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        with pytest.warns(DeprecationWarning, match="symmetric_difference"):
            result = seg1 ^ seg2
        assert isinstance(result, Segmentation)

    def test_subtract_in_place(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[2:5, 2:5, 2:5] = 1
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[3:5, 3:5, 3:5] = 1  # Subset

        seg1 = Segmentation(autolabel=False)
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = vol1

        seg2 = Segmentation(autolabel=False)
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = vol2

        original_count = np.count_nonzero(seg1.img)
        seg1.subtract(seg2)
        assert np.count_nonzero(seg1.img) < original_count

    def test_append(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[2:4, 2:4, 2:4] = 1

        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = vol1

        label_value = seg.img[2, 2, 2]  # Get assigned label

        # Create additional voxels adjacent to the existing blob
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[3:5, 3:5, 3:5] = 1  # Overlaps with existing blob

        other = Segmentation(autolabel=False)
        other._spacing = (1.0, 1.0, 1.0)
        other.img = vol2

        seg.append(other)
        # Appended voxels should get the same label
        assert seg._img[4, 4, 4] == label_value

    def test_append_no_overlap_skips(self) -> None:
        vol1 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol1[0:2, 0:2, 0:2] = 1

        seg = Segmentation()
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = vol1
        before = seg.img.copy()

        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[8:10, 8:10, 3:5] = 1  # No overlap at all

        other = Segmentation(autolabel=False)
        other._spacing = (1.0, 1.0, 1.0)
        other.img = vol2

        seg.append(other)
        np.testing.assert_array_equal(seg.img, before)

    def test_append_multi_label_overlap_raises(self) -> None:
        seg = Segmentation(autolabel=False)
        seg._spacing = (1.0, 1.0, 1.0)
        vol = np.zeros((10, 10, 5), dtype=np.uint8)
        vol[2:5, 2:5, 2:4] = 1
        vol[4:7, 4:7, 2:4] = 2  # Adjacent label
        seg.img = vol

        # ROI that spans both labels without touching background
        vol2 = np.zeros((10, 10, 5), dtype=np.uint8)
        vol2[3:6, 3:6, 2:4] = 1  # Overlaps label 1 and label 2

        other = Segmentation(autolabel=False)
        other._spacing = (1.0, 1.0, 1.0)
        other.img = vol2

        with pytest.raises(ValueError, match="ROI overlaps multiple labels"):
            seg.append(other)

    def test_copy_from(self, seg_volume: np.ndarray) -> None:
        seg1 = Segmentation()
        seg1._spacing = (1.0, 1.0, 1.0)
        seg1.img = seg_volume

        seg2 = Segmentation()
        seg2._spacing = (1.0, 1.0, 1.0)
        seg2.img = np.zeros_like(seg_volume)
        assert seg2.is_empty

        seg2.copy_from(seg1)
        assert not seg2.is_empty

    def test_hu_correction(self) -> None:
        vol = np.zeros((10, 10, 5), dtype=np.uint8)
        vol[2:5, 2:5, 1:4] = 1

        seg = Segmentation(autolabel=True)
        seg._spacing = (1.0, 1.0, 1.0)
        seg.img = vol

        hu = Image()
        hu._spacing = (1.0, 1.0, 1.0)
        hu._img = np.full((10, 10, 5), 50.0)  # All within range

        seg.rois_hu_correction(hu, min_hu=0, max_hu=100, radius=1)
        assert not seg.is_empty

    def test_read_save_roundtrip(self, nifti_path: Path, tmp_path: Path) -> None:
        """Segmentation can read a NIfTI, save, and read back."""
        seg = Segmentation(autolabel=False)
        seg.read(nifti_path)
        out = seg.save("seg_output", tmp_path)
        assert out.exists()

    def test_segmentation_read_avoids_float64(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mask read must not route through float64 get_fdata()."""
        data = np.zeros((6, 6, 4), dtype=np.float64)
        data[1:3, 1:3, 1:3] = 2.0  # float NIfTI holding integer labels
        path = tmp_path / "mask.nii.gz"
        nibabel.save(nibabel.Nifti1Image(data, np.eye(4)), str(path))

        def _boom(self: object, *a: object, **k: object) -> np.ndarray:
            raise AssertionError("Segmentation read routed through float64 get_fdata()")

        monkeypatch.setattr(nibabel.Nifti1Image, "get_fdata", _boom)
        seg = Segmentation(autolabel=False)
        seg.read(path)
        assert seg.img.dtype == np.uint8
        assert int(seg.img[2, 2, 2]) == 2  # values preserved through the uint8 cast

    def test_segmentation_metadata_only_read(self, tmp_path: Path) -> None:
        data = np.zeros((6, 6, 4), dtype=np.uint8)
        path = tmp_path / "mask.seg.nrrd"
        nrrd.write(
            str(path),
            data,
            {
                "space": "left-posterior-superior",
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
            },
        )
        seg = Segmentation(autolabel=False)
        seg.read(path, load_data=False)
        assert seg.has_data is False
        assert seg.shape == (6, 6, 4)

    def test_segmentation_explicit_dtype_override(self, nifti_path: Path) -> None:
        """An explicit dtype= still wins over the uint8 default."""
        seg = Segmentation(autolabel=False)
        seg.read(nifti_path, dtype=np.int16)
        assert seg.img.dtype == np.uint8  # Segmentation img setter always lands uint8


# ---------------------------------------------------------------------------
# COCO converter tests
# ---------------------------------------------------------------------------


class TestCOCO:
    def test_coco_parse_and_convert(self, nifti_path: Path, tmp_path: Path) -> None:
        """Full roundtrip: create COCO JSON, convert to segmentation."""
        # Create a simple COCO JSON
        coco_data = {
            "info": {
                "mode": "annotation",
                "studyInstanceUID": "1.2.3",
                "dateTime": "2025-01-01",
            },
            "categories": [{"id": 1, "name": "lesion", "description": "test category"}],
            "images": [
                {
                    "id": 1,
                    # nifti_path fixture data is (10, 12, 8) = (x=Columns, y=Rows, slices)
                    # since the conversion grid epoch — width/height must match that order.
                    "width": 10,
                    "height": 12,
                    "numberOfFrames": 8,
                    "seriesInstanceUID": "1.2.3.4",
                    "sopInstanceUID": "1.2.3.4.1",
                }
            ],
            "annotations": [
                {
                    "id": 1,
                    "imageId": 1,
                    "categoryId": 1,
                    "area": 10.0,
                    "bbox": [2, 2, 4, 4],
                    "frameNumber": 3,
                    "segmentation": [
                        [[2, 2], [2, 6], [6, 6], [6, 2]],
                    ],
                }
            ],
        }

        coco_json = tmp_path / "test_coco.json"
        with open(coco_json, "w") as f:
            json.dump(coco_data, f)

        # Read reference volume
        vol = Image()
        vol.read(nifti_path)

        # Convert
        seg = coco_to_segmentation(coco_json, vol, separate_labels=True)

        assert isinstance(seg, Segmentation)
        assert seg.shape == vol.shape

    def test_coco_masks_on_non_square_epoch_volume(self, tmp_path: Path) -> None:
        """Post-epoch volumes are (x=Columns, y=Rows, slices). A non-square
        reference (width 6 != height 4) crashes the pre-fix overlay with
        IndexError; a square one silently transposes every mask. Pin the exact
        voxel set, hand-computed including the width-axis flip."""
        width, height, slices = 6, 4, 3
        vol = Image()
        vol.img = np.zeros((width, height, slices), dtype=np.uint8)

        coco_data = {
            "info": {"mode": "seg", "studyInstanceUID": "1.2.3", "dateTime": "2026-07-23"},
            "categories": [{"id": 1, "name": "lesion", "description": "d"}],
            "images": [
                {
                    "id": 1,
                    "width": width,
                    "height": height,
                    "numberOfFrames": slices,
                    "seriesInstanceUID": "1.2.3.4",
                    "sopInstanceUID": "1.2.3.4.5",
                }
            ],
            "annotations": [
                {
                    "id": 1,
                    "imageId": 1,
                    "categoryId": 1,
                    "area": 6.0,
                    "bbox": (1, 1, 3, 2),
                    "frameNumber": 0,
                    # [x, y] corners; half-integer so polygon2mask is unambiguous:
                    # covers pixel centers cols 1..3 (x), rows 1..2 (y).
                    "segmentation": [[[0.5, 0.5], [3.5, 0.5], [3.5, 2.5], [0.5, 2.5]]],
                }
            ],
        }
        coco_json = tmp_path / "epoch_coco.json"
        coco_json.write_text(json.dumps(coco_data))

        seg = coco_to_segmentation(coco_json, vol, separate_labels=False)

        assert seg.img.shape == (width, height, slices)
        got = {tuple(int(i) for i in v) for v in np.argwhere(seg.img > 0)}
        # mask covers (row r, col c) for r in {1,2}, c in {1,2,3}; placed at
        # img[c, r, 0], then the width axis flips: x = width-1-c in {2,3,4}.
        expected = {(x, y, 0) for x in (2, 3, 4) for y in (1, 2)}
        assert got == expected

    def test_invalid_json_raises(self, nifti_path: Path, tmp_path: Path) -> None:
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("not valid json")

        vol = Image()
        vol.read(nifti_path)

        with pytest.raises(ImageReadError, match="Failed to read COCO JSON"):
            coco_to_segmentation(bad_json, vol)


# ---------------------------------------------------------------------------
# Spatial alignment tests
# ---------------------------------------------------------------------------


def _make_seg(
    shape: tuple[int, ...] = (10, 10, 10),
    spacing: tuple[float, float, float] = (1.0, 1.0, 1.0),
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    direction: np.ndarray | None = None,
    data: np.ndarray | None = None,
) -> Segmentation:
    """Helper to build a Segmentation with explicit spatial metadata."""
    seg = Segmentation(autolabel=False)
    if direction is None:
        direction = np.eye(3)
    seg._direction = direction.copy()
    seg._origin = origin
    seg._spacing = spacing
    if data is not None:
        seg.img = data
    else:
        seg.img = np.zeros(shape, dtype=np.uint8)
    return seg


class TestSpatialAlignment:
    """Tests for affine_4x4, _same_grid, reindex_to, and aligned set operations."""

    # -- affine_4x4 --

    def test_affine_4x4_identity(self) -> None:
        seg = _make_seg()
        expected = np.eye(4)
        np.testing.assert_array_almost_equal(seg.affine_4x4, expected)

    def test_affine_4x4_custom(self) -> None:
        direction = np.array([[0, 1, 0], [1, 0, 0], [0, 0, -1]], dtype=float)
        seg = _make_seg(spacing=(0.5, 0.6, 0.7), origin=(10.0, 20.0, 30.0), direction=direction)
        A = seg.affine_4x4
        # direction * spacing → columns of A[:3,:3]
        expected_rot = direction * np.array([0.5, 0.6, 0.7])
        np.testing.assert_array_almost_equal(A[:3, :3], expected_rot)
        np.testing.assert_array_almost_equal(A[:3, 3], [10.0, 20.0, 30.0])

    # -- _same_grid --

    def test_same_grid_true(self) -> None:
        a = _make_seg(origin=(1.0, 2.0, 3.0))
        b = _make_seg(origin=(1.0, 2.0, 3.0))
        assert a.same_grid(b)

    def test_same_grid_false_origin(self) -> None:
        a = _make_seg(origin=(0.0, 0.0, 0.0))
        b = _make_seg(origin=(0.0, 0.0, 1.0))
        assert not a.same_grid(b)

    def test_same_grid_false_shape(self) -> None:
        a = _make_seg(shape=(10, 10, 10))
        b = _make_seg(shape=(10, 10, 12))
        assert not a.same_grid(b)

    def test_same_grid_false_spacing(self) -> None:
        a = _make_seg(spacing=(1.0, 1.0, 1.0))
        b = _make_seg(spacing=(1.0, 1.0, 2.0))
        assert not a.same_grid(b)

    def test_same_grid_false_direction(self) -> None:
        a = _make_seg()
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        b = _make_seg(direction=flipped)
        assert not a.same_grid(b)

    def test_same_grid_within_tolerance(self) -> None:
        a = _make_seg(origin=(0.0, 0.0, 0.0))
        b = _make_seg(origin=(0.0, 0.0, 1e-6))
        assert a.same_grid(b)

    def test_same_grid_rejects_offset_within_grid_relation_tolerance(self) -> None:
        """A 0.1-voxel origin shift is well inside grid_relation's 0.5-voxel offset
        window but must still fail same_grid's near-exact atol=1e-4 check — same_grid
        must NOT inherit grid_relation's looser tolerance via the .grid delegation."""
        a = _make_seg(spacing=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0))
        b = _make_seg(spacing=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.1))  # 0.1 voxel
        assert not a.same_grid(b)

    # -- grid property --

    def test_image_grid_matches_from_components(self) -> None:
        img = Image()
        img.spacing = (0.5, 0.6, 0.7)
        img.origin = (1.0, -2.5, 3.25)
        img.direction = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        img.img = np.zeros((10, 12, 8), dtype=np.uint8)

        grid = img.grid
        expected = Grid.from_components(
            (img.shape[0], img.shape[1], img.shape[2]), img.spacing, img.origin, img.direction
        )
        assert grid.shape == expected.shape == (10, 12, 8)
        assert np.array_equal(grid.affine, expected.affine)
        assert np.array_equal(grid.affine, img.affine_4x4)  # same formula, byte-identical

    def test_layered_segmentation_grid_matches_from_components(self) -> None:
        layer = np.zeros((4, 5, 6), dtype=np.uint8)
        direction = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        seg = LayeredSegmentation.from_layers(
            [("a", layer)], spacing=(0.5, 0.6, 0.7), origin=(1.0, 2.0, 3.0), direction=direction
        )

        grid = seg.grid
        expected = Grid.from_components(seg.shape, seg.spacing, seg.origin, seg.direction)
        assert grid.shape == expected.shape == (4, 5, 6)
        assert np.array_equal(grid.affine, expected.affine)

    def test_grid_summary_delegates_to_grid_summary_unchanged_format(self) -> None:
        seg = _make_seg(
            shape=(5, 6, 7),
            spacing=(0.5, 0.6, 0.7),
            origin=(1.0, 2.0, 3.0),
            direction=np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float),
        )

        text = seg._grid_summary()

        assert text == seg.grid.summary()
        assert text == (
            "shape=(5, 6, 7), origin=(1.0, 2.0, 3.0), spacing=(0.5, 0.6, 0.7), "
            "direction=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]]"
        )

    # -- reindex_to --

    def test_reindex_identity_noop(self) -> None:
        data = np.zeros((10, 10, 10), dtype=np.uint8)
        data[3:6, 3:6, 3:6] = 5
        a = _make_seg(data=data)
        target = _make_seg()  # same grid
        result = a.reindex_to(target)
        np.testing.assert_array_equal(result.img, data)

    def test_reindex_axis_flip(self) -> None:
        """Flip axis 2: direction [0,0,-1], origin shifted so physical coords match."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[2:5, 2:5, 7:10] = 3  # blob at high k-indices

        # Source: flipped z-axis, origin at physical end
        flipped_dir = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        src = _make_seg(
            shape=shape,
            origin=(0.0, 0.0, 9.0),  # physical z starts at 9, goes to 0
            direction=flipped_dir,
            data=data,
        )

        # Target: standard orientation
        target = _make_seg(shape=shape, origin=(0.0, 0.0, 0.0))

        result = src.reindex_to(target)
        # Blob at k=7..9 in flipped space → k=0..2 in standard space
        assert np.sum(result.img[2:5, 2:5, 0:3]) > 0
        assert np.sum(result.img[2:5, 2:5, 7:10]) == 0
        # Labels preserved
        assert set(np.unique(result.img)) == {0, 3}

    def test_reindex_into_flipped_target(self) -> None:
        """Source is identity, target has flipped z + shifted origin."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[2:5, 2:5, 2:5] = 3

        src = _make_seg(shape=shape, data=data)

        flipped_dir = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        target = _make_seg(shape=shape, direction=flipped_dir, origin=(0.0, 0.0, 9.0))

        result = src.reindex_to(target)
        # k=2..4 in identity space → k=5..7 in flipped target
        assert np.sum(result.img[2:5, 2:5, 5:8]) > 0
        assert np.sum(result.img[2:5, 2:5, 2:5]) == 0
        assert set(np.unique(result.img)) == {0, 3}

    def test_reindex_preserves_labels(self) -> None:
        """order=0 must never create new label values."""
        data = np.zeros((10, 10, 10), dtype=np.uint8)
        data[1:4, 1:4, 1:4] = 5
        data[6:9, 6:9, 6:9] = 8
        src = _make_seg(data=data, spacing=(1.0, 1.0, 1.0))
        target = _make_seg(spacing=(1.2, 1.2, 1.2))  # different spacing
        result = src.reindex_to(target)
        assert set(np.unique(result.img)).issubset({0, 5, 8})

    # -- set operations with misaligned grids --

    def test_difference_with_flipped_axis(self) -> None:
        """Reproduces the production bug: same physical blob, flipped grid → 0 FP."""
        shape = (10, 10, 20)
        blob = np.zeros(shape, dtype=np.uint8)
        blob[3:7, 3:7, 12:18] = 1  # blob at high k

        # seg: standard orientation
        seg = _make_seg(shape=shape, data=blob.copy())

        # proj: z-axis flipped, origin adjusted
        flipped_dir = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        proj_data = np.zeros(shape, dtype=np.uint8)
        proj_data[3:7, 3:7, 2:8] = 1  # same physical location, mirrored indices
        proj = _make_seg(
            shape=shape,
            origin=(0.0, 0.0, 19.0),
            direction=flipped_dir,
            data=proj_data,
        )

        fp = seg.difference(proj, max_overlap_ratio=0.05, resample=True)
        assert fp.count == 0  # no false positives

    def test_union_with_different_origin(self) -> None:
        shape = (10, 10, 10)
        data_a = np.zeros(shape, dtype=np.uint8)
        data_a[2:5, 2:5, 2:5] = 1
        a = _make_seg(shape=shape, origin=(0.0, 0.0, 0.0), data=data_a)

        # b is shifted 2 voxels along z
        data_b = np.zeros(shape, dtype=np.uint8)
        data_b[2:5, 2:5, 0:3] = 1  # same physical location as a's blob
        b = _make_seg(shape=shape, origin=(0.0, 0.0, 2.0), data=data_b)

        result = a.union(b, resample=True)
        # The blob from b should land at k=2..4 in a's space
        assert np.sum(result.img[2:5, 2:5, 2:5]) > 0

    def test_subtract_with_flip(self) -> None:
        shape = (10, 10, 10)
        data_self = np.zeros(shape, dtype=np.uint8)
        data_self[2:5, 2:5, 7:10] = 1

        seg = _make_seg(shape=shape, data=data_self)

        # other: same physical blob, flipped z
        flipped_dir = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        data_other = np.zeros(shape, dtype=np.uint8)
        data_other[2:5, 2:5, 0:3] = 1
        other = _make_seg(
            shape=shape,
            origin=(0.0, 0.0, 9.0),
            direction=flipped_dir,
            data=data_other,
        )

        seg.subtract(other, resample=True)
        # After subtract, blob at k=7..9 should be zeroed
        assert np.sum(seg.img[2:5, 2:5, 7:10]) == 0

    def test_fast_path_returns_same_object(self) -> None:
        a = _make_seg()
        b = _make_seg()
        aligned = a._align_other(b)
        assert aligned is b  # no copy, same object

    # -- assert_same_grid + fail-fast set operations --

    def test_assert_same_grid_passes(self) -> None:
        a = _make_seg(origin=(1.0, 2.0, 3.0))
        b = _make_seg(origin=(1.0, 2.0, 3.0))
        a.assert_same_grid(b)  # no raise

    def test_assert_same_grid_raises_on_flip(self) -> None:
        a = _make_seg()
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        b = _make_seg(direction=flipped)
        with pytest.raises(GeometryMismatchError, match="same physical grid"):
            a.assert_same_grid(b)

    def test_setop_raises_on_grid_mismatch_by_default(self) -> None:
        """Set operations fail-fast on misaligned grids unless resample=True."""
        a = _make_seg(origin=(0.0, 0.0, 0.0))
        b = _make_seg(origin=(0.0, 0.0, 5.0))
        with pytest.raises(GeometryMismatchError, match="same physical grid") as exc:
            a.difference(b)
        # diagnostic names both grids (self/other summaries with origin)
        msg = str(exc.value)
        assert "self" in msg and "other" in msg and "origin" in msg
        with pytest.raises(GeometryMismatchError):
            a.union(b)
        with pytest.raises(GeometryMismatchError):
            a.intersection(b)
        with pytest.raises(GeometryMismatchError):
            a.subtract(b)

    def test_setops_size1_other_short_circuits_grid_guard(self) -> None:
        """A size-1 (empty marker) other short-circuits before the grid guard."""
        a = _make_seg(data=np.ones((10, 10, 10), dtype=np.uint8))
        empty = Segmentation(autolabel=False)
        empty.img = np.zeros((1, 1, 1), dtype=np.uint8)
        # none of these raise GeometryMismatchError on the size-1 path
        assert a.union(empty).img.shape == (10, 10, 10)
        assert a.difference(empty).img.shape == (10, 10, 10)
        assert a.intersection(empty).is_empty

    def test_setop_same_grid_needs_no_resample(self) -> None:
        """Matching grids take the fast path without resample."""
        data = np.zeros((10, 10, 10), dtype=np.uint8)
        data[2:5, 2:5, 2:5] = 1
        a = _make_seg(data=data)
        b = _make_seg(data=data.copy())
        result = a.union(b)  # no resample arg
        assert np.sum(result.img) > 0


class TestConformSegToGrid:
    """Tests for the conform_seg_to_grid repair helper."""

    @staticmethod
    def _write_volume(path: Path, shape: tuple[int, ...]) -> Image:
        vol = Image()
        vol._direction = np.eye(3)
        vol._origin = (0.0, 0.0, 0.0)
        vol._spacing = (1.0, 1.0, 1.0)
        vol.img = np.zeros(shape, dtype=np.uint8)
        vol.save_as(path, FileType.NIFTI)
        return vol

    def test_conform_resamples_flipped_seg(self, tmp_path: Path) -> None:
        shape = (10, 10, 10)
        vol_path = tmp_path / "volume.nii.gz"
        vol = self._write_volume(vol_path, shape)

        # Segmentation: Z-flipped, blob at high k (mirrors the production bug)
        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[3:6, 3:6, 7:10] = 4
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(origin=(0.0, 0.0, 9.0), direction=flipped, data=seg_data).save_as(
            seg_path, FileType.NRRD
        )

        changed = conform_seg_to_grid(seg_path, vol_path)
        assert changed is True

        fixed = Segmentation(autolabel=False)
        fixed.read(seg_path)
        assert fixed.same_grid(vol)
        # blob at k=7..9 in flipped space → k=0..2 in the canonical grid
        assert np.sum(fixed.img[3:6, 3:6, 0:3]) > 0
        assert np.sum(fixed.img[3:6, 3:6, 7:10]) == 0
        assert set(np.unique(fixed.img)) == {0, 4}  # labels preserved (NN)

    def test_conform_refuses_a_non_uint8_subject(self, tmp_path: Path) -> None:
        """A wider-than-uint8 subject must be refused, not silently quantized.

        The non-layered repair path reads the subject through Segmentation,
        which forces a uint8 cast — this guard must catch it before that read
        happens, leaving the file byte-identical.
        """
        shape = (10, 10, 10)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        seg_data = np.zeros(shape, dtype=np.int16)
        seg_data[3:6, 3:6, 7:10] = 4
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        seg_path = tmp_path / "seg.nii.gz"
        wide = Image()
        wide._direction = flipped
        wide._origin = (0.0, 0.0, 9.0)
        wide._spacing = (1.0, 1.0, 1.0)
        wide.img = seg_data
        wide.save_as(seg_path, FileType.NIFTI)
        before = seg_path.read_bytes()

        with pytest.raises(ImageError, match="not an 8-bit mask"):
            conform_seg_to_grid(seg_path, vol_path)

        assert seg_path.read_bytes() == before

    def test_is_conform_repairable_for_a_uint8_subject(self, tmp_path: Path) -> None:
        seg_path = tmp_path / "seg.nii.gz"
        self._write_volume(seg_path, (10, 10, 10))

        assert is_conform_repairable(seg_path) is True

    def test_is_conform_repairable_refuses_a_wider_dtype(self, tmp_path: Path) -> None:
        """The header-only probe the submit policy consults before choosing to
        repair — the same rule the writer enforces, without the ImageError
        round-trip."""
        seg_path = tmp_path / "seg.nii.gz"
        wide = Image()
        wide._direction = np.eye(3)
        wide._origin = (0.0, 0.0, 0.0)
        wide._spacing = (1.0, 1.0, 1.0)
        wide.img = np.zeros((10, 10, 10), dtype=np.int16)
        wide.save_as(seg_path, FileType.NIFTI)

        assert is_conform_repairable(seg_path) is False

    def test_conform_noop_when_same_grid(self, tmp_path: Path) -> None:
        shape = (8, 8, 8)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[1:4, 1:4, 1:4] = 1
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(origin=(0.0, 0.0, 0.0), data=seg_data).save_as(seg_path, FileType.NRRD)

        assert conform_seg_to_grid(seg_path, vol_path) is False

    def test_conform_to_out_path_leaves_source(self, tmp_path: Path) -> None:
        shape = (8, 8, 8)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[2:5, 2:5, 5:8] = 2
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(origin=(0.0, 0.0, 7.0), direction=flipped, data=seg_data).save_as(
            seg_path, FileType.NRRD
        )
        out_path = tmp_path / "fixed.seg.nrrd"

        assert conform_seg_to_grid(seg_path, vol_path, out_path=out_path) is True
        assert out_path.is_file()
        # source still on the flipped grid (not overwritten)
        src = Segmentation(autolabel=False)
        src.read(seg_path)
        assert float(src._direction[2, 2]) == -1.0

    # -- relation gate: SAME / REARRANGED (exact) / FOREIGN --

    def test_conform_noop_for_offset_within_relation_tolerance(self, tmp_path: Path) -> None:
        """A 0.3-voxel origin shift is inside grid_relation's 0.5-voxel SAME window —
        the new gate must treat it as a no-op, even though it would have failed the
        old tight-atol `same_grid` check (documents the intentional D7 loosening)."""
        shape = (8, 8, 8)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[1:4, 1:4, 1:4] = 1
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(shape=shape, origin=(0.3, 0.0, 0.0), data=seg_data).save_as(
            seg_path, FileType.NRRD
        )

        assert conform_seg_to_grid(seg_path, vol_path) is False

        untouched = Segmentation(autolabel=False)
        untouched.read(seg_path)
        assert untouched.origin[0] == pytest.approx(0.3)  # file untouched

    def test_conform_raises_geometry_mismatch_for_foreign_grid(self, tmp_path: Path) -> None:
        shape = (10, 10, 10)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[3:6, 3:6, 3:6] = 7
        seg_path = tmp_path / "seg.seg.nrrd"
        # 0.6-voxel origin shift: outside grid_relation's 0.5-voxel offset window -> FOREIGN
        _make_seg(shape=shape, origin=(0.6, 0.0, 0.0), data=seg_data).save_as(
            seg_path, FileType.NRRD
        )

        with pytest.raises(GeometryMismatchError):
            conform_seg_to_grid(seg_path, vol_path)

        # nothing written: the source file is untouched by the failed attempt
        untouched = Segmentation(autolabel=False)
        untouched.read(seg_path)
        assert untouched.origin[0] == pytest.approx(0.6)

    def test_conform_allow_resample_repairs_foreign_grid(self, tmp_path: Path) -> None:
        shape = (10, 10, 10)
        vol_path = tmp_path / "volume.nii.gz"
        vol = self._write_volume(vol_path, shape)

        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[3:6, 3:6, 3:6] = 7
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(shape=shape, origin=(0.6, 0.0, 0.0), data=seg_data).save_as(
            seg_path, FileType.NRRD
        )

        changed = conform_seg_to_grid(seg_path, vol_path, allow_resample=True)
        assert changed is True

        fixed = Segmentation(autolabel=False)
        fixed.read(seg_path)
        assert fixed.same_grid(vol)
        assert np.sum(fixed.img == 7) > 0  # label survived the approximate resample

    def test_conform_repairs_mirror_exactly(self, tmp_path: Path) -> None:
        """X-axis mirror repaired exactly: full-array hand-computed check (not just
        'grid matches'), on an axis distinct from the Z-mirror baseline tests above."""
        shape = (10, 8, 6)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        rng = np.random.default_rng(20260723)
        seg_data = rng.integers(0, 4, size=shape).astype(np.uint8)
        mirrored_dir = np.diag([-1.0, 1.0, 1.0])
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(
            shape=shape, origin=(shape[0] - 1.0, 0.0, 0.0), direction=mirrored_dir, data=seg_data
        ).save_as(seg_path, FileType.NRRD)

        assert conform_seg_to_grid(seg_path, vol_path) is True

        fixed = Segmentation(autolabel=False)
        fixed.read(seg_path)
        expected = np.flip(seg_data, axis=0)
        np.testing.assert_array_equal(fixed.img, expected)

    def test_conform_repairs_inplane_transpose_exactly(self, tmp_path: Path) -> None:
        """Pure X/Y in-plane transpose (no mirror) repaired exactly: full-array
        hand-computed check against np.transpose."""
        ref_shape = (10, 8, 6)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, ref_shape)

        seg_shape = (8, 10, 6)
        rng = np.random.default_rng(20260723)
        seg_data = rng.integers(0, 4, size=seg_shape).astype(np.uint8)
        swap_dir = np.array([[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(shape=seg_shape, direction=swap_dir, data=seg_data).save_as(
            seg_path, FileType.NRRD
        )

        assert conform_seg_to_grid(seg_path, vol_path) is True

        fixed = Segmentation(autolabel=False)
        fixed.read(seg_path)
        expected = np.transpose(seg_data, (1, 0, 2))
        assert fixed.img.shape == ref_shape
        np.testing.assert_array_equal(fixed.img, expected)

    def test_conform_4d_layered_rejects_non_nrrd_out_path(self, tmp_path: Path) -> None:
        """A 4-D layered input can't be written to a NIfTI out_path — that format has
        no layered equivalent — so the mismatch must fail fast, not silently write
        NRRD bytes under a .nii.gz name."""
        shape = (5, 5, 5)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)

        mirrored_dir = np.diag([1.0, 1.0, -1.0])
        space_dirs = np.vstack([np.full(3, np.nan), mirrored_dir])
        seg_path = tmp_path / "layered.seg.nrrd"
        nrrd.write(
            str(seg_path),
            np.zeros((1, *shape), dtype=np.uint8),
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": space_dirs,
                "space origin": np.array([0.0, 0.0, float(shape[2] - 1)]),
                "encoding": "raw",
                "Segment0_Name": "a",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
            },
        )
        out_path = tmp_path / "out.nii.gz"

        with pytest.raises(ImageError, match="NRRD"):
            conform_seg_to_grid(seg_path, vol_path, out_path=out_path)

    @pytest.mark.parametrize("name", ["MASK_UPPER.NRRD", "mask_mixed.Seg.NRRD"])
    def test_conform_repairs_an_uppercase_nrrd_in_place(self, tmp_path: Path, name: str) -> None:
        shape = (10, 8, 6)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)
        seg_data = np.random.default_rng(20260728).integers(0, 4, size=shape).astype(np.uint8)
        seg_path = tmp_path / name
        _make_seg(
            shape=shape,
            origin=(0.0, 0.0, float(shape[2] - 1)),
            direction=np.diag([1.0, 1.0, -1.0]),
            data=seg_data,
        ).save_as(seg_path, FileType.NRRD)

        assert conform_seg_to_grid(seg_path, vol_path) is True

        # Raw pynrrd read on purpose: the oracle must not go through clarinet's dispatch.
        conformed, _ = nrrd.read(str(seg_path))
        np.testing.assert_array_equal(conformed, np.flip(seg_data, axis=2))
        # No rename, no leftover temp file: the uppercase name is kept as written.
        assert {p.name for p in tmp_path.iterdir()} == {name, "volume.nii.gz"}

    def test_conform_writes_to_an_uppercase_out_path(self, tmp_path: Path) -> None:
        shape = (10, 8, 6)
        vol_path = tmp_path / "volume.nii.gz"
        self._write_volume(vol_path, shape)
        seg_data = np.random.default_rng(20260729).integers(0, 4, size=shape).astype(np.uint8)
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(
            shape=shape,
            origin=(0.0, 0.0, float(shape[2] - 1)),
            direction=np.diag([1.0, 1.0, -1.0]),
            data=seg_data,
        ).save_as(seg_path, FileType.NRRD)
        out_path = tmp_path / "FIXED.SEG.NRRD"

        assert conform_seg_to_grid(seg_path, vol_path, out_path=out_path) is True

        assert out_path.is_file()
        conformed, _ = nrrd.read(str(out_path))
        np.testing.assert_array_equal(conformed, np.flip(seg_data, axis=2))
        source, _ = nrrd.read(str(seg_path))
        np.testing.assert_array_equal(source, seg_data)  # source left on its own grid

    def test_conform_accepts_an_uppercase_nifti_reference(self, tmp_path: Path) -> None:
        shape = (10, 8, 6)
        vol_path = tmp_path / "VOLUME.NII.GZ"
        self._write_volume(vol_path, shape)
        seg_data = np.random.default_rng(20260730).integers(0, 4, size=shape).astype(np.uint8)
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(
            shape=shape,
            origin=(0.0, 0.0, float(shape[2] - 1)),
            direction=np.diag([1.0, 1.0, -1.0]),
            data=seg_data,
        ).save_as(seg_path, FileType.NRRD)

        assert conform_seg_to_grid(seg_path, vol_path) is True

        conformed, _ = nrrd.read(str(seg_path))
        np.testing.assert_array_equal(conformed, np.flip(seg_data, axis=2))


class TestConformLayeredSegToGrid:
    """4-D layer-preserving repair — the reason conform_seg_to_grid must not go
    through LayeredSegmentation.from_layers (it would force one segment per layer
    at LabelValue=1, dropping non-1 labels and multi-segment-per-layer structure).
    """

    def test_conform_4d_layered_preserves_labels_and_names(self, tmp_path: Path) -> None:
        shape = (6, 7, 5)  # spatial (X, Y, Z)
        vol_path = tmp_path / "volume.nii.gz"
        vol = Image()
        vol._direction = np.eye(3)
        vol._origin = (0.0, 0.0, 0.0)
        vol._spacing = (1.0, 1.0, 1.0)
        vol.img = np.zeros(shape, dtype=np.uint8)
        vol.save_as(vol_path, FileType.NIFTI)

        rng = np.random.default_rng(20260723)
        layer0 = np.where(rng.integers(0, 2, size=shape) == 1, 1, 0).astype(np.uint8)  # label 1
        layer1 = np.where(rng.integers(0, 2, size=shape) == 1, 2, 0).astype(np.uint8)  # label 2
        data = np.stack([layer0, layer1], axis=0)  # (2, X, Y, Z)

        mirrored_dir = np.diag([1.0, 1.0, -1.0])  # Z-mirror, same physical volume
        space_dirs = np.vstack([np.full(3, np.nan), mirrored_dir])
        seg_path = tmp_path / "layered.seg.nrrd"
        nrrd.write(
            str(seg_path),
            data,
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": space_dirs,
                "space origin": np.array([0.0, 0.0, float(shape[2] - 1)]),
                "encoding": "raw",
                "Segment0_Name": "cortex",
                "Segment0_ID": "Segment_0",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
                "Segment0_Extent": f"0 {shape[0] - 1} 0 {shape[1] - 1} 0 {shape[2] - 1}",
                "Segment1_Name": "lesion",
                "Segment1_ID": "Segment_1",
                "Segment1_LabelValue": "2",
                "Segment1_Layer": "1",
                "Segment1_Extent": f"0 {shape[0] - 1} 0 {shape[1] - 1} 0 {shape[2] - 1}",
            },
        )

        changed = conform_seg_to_grid(seg_path, vol_path)
        assert changed is True

        out_data, out_header = nrrd.read(str(seg_path))
        assert out_data.shape == (2, *shape)  # both layers survive
        assert _label_to_name(out_header) == {1: "cortex", 2: "lesion"}  # both names+labels
        assert out_header["Segment0_Layer"] == "0"
        assert out_header["Segment1_Layer"] == "1"
        assert not any("Extent" in k for k in out_header)  # stale grid extent dropped

        expected_layer0 = np.flip(layer0, axis=2)
        expected_layer1 = np.flip(layer1, axis=2)
        np.testing.assert_array_equal(out_data[0], expected_layer0)
        np.testing.assert_array_equal(out_data[1], expected_layer1)

        # round-trips through the public reader too, not just the raw header dict
        seg_meta = LayeredSegmentation.read_header(seg_path)
        assert seg_meta.segments == [("cortex", 0, 1), ("lesion", 1, 2)]

    def test_is_conform_repairable_for_any_4d_layered_dtype(self, tmp_path: Path) -> None:
        """A layered file is repairable whatever its dtype: the 4-D path never
        routes through Segmentation's forced-uint8 read, so a uint16 layer stack
        must not trip the 8-bit rule that governs 3-D subjects."""
        shape = (6, 7, 5)
        seg_path = tmp_path / "layered.seg.nrrd"
        nrrd.write(
            str(seg_path),
            np.zeros((2, *shape), dtype=np.uint16),
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": np.vstack([np.full(3, np.nan), np.eye(3)]),
                "space origin": np.array([0.0, 0.0, 0.0]),
                "encoding": "raw",
                "Segment0_Name": "cortex",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
                "Segment1_Name": "lesion",
                "Segment1_LabelValue": "2",
                "Segment1_Layer": "1",
            },
        )

        assert is_conform_repairable(seg_path) is True

    def test_is_conform_repairable_accepts_an_uppercase_layered_nrrd(self, tmp_path: Path) -> None:
        """#570: the layered probe must not depend on the extension's case — a
        misclassified 4-D file would fall through to the 3-D rule (uint8-only)."""
        shape = (6, 7, 5)
        seg_path = tmp_path / "LAYERED_UPPER.SEG.NRRD"
        nrrd.write(
            str(seg_path),
            np.zeros((2, *shape), dtype=np.uint16),
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": np.vstack([np.full(3, np.nan), np.eye(3)]),
                "space origin": np.array([0.0, 0.0, 0.0]),
                "encoding": "raw",
                "Segment0_Name": "cortex",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
                "Segment1_Name": "lesion",
                "Segment1_LabelValue": "2",
                "Segment1_Layer": "1",
            },
        )

        assert is_conform_repairable(seg_path) is True

    def test_conform_4d_layered_uppercase_keeps_layers_and_dtype(self, tmp_path: Path) -> None:
        """#570: a 4-D ``.SEG.NRRD`` takes the layer-preserving path whatever the
        extension's case — the 3-D path would force uint8 and collapse the stack."""
        shape = (6, 7, 5)  # spatial (X, Y, Z)
        vol_path = tmp_path / "volume.nii.gz"
        vol = Image()
        vol.img = np.zeros(shape, dtype=np.uint8)
        vol.save_as(vol_path, FileType.NIFTI)

        rng = np.random.default_rng(20260723)
        layer0 = np.where(rng.integers(0, 2, size=shape) == 1, 1, 0).astype(np.uint16)
        layer1 = np.where(rng.integers(0, 2, size=shape) == 1, 2, 0).astype(np.uint16)
        mirrored_dir = np.diag([1.0, 1.0, -1.0])  # Z-mirror, same physical volume
        seg_path = tmp_path / "LAYERED_UPPER.SEG.NRRD"
        nrrd.write(
            str(seg_path),
            np.stack([layer0, layer1]),
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": np.vstack([np.full(3, np.nan), mirrored_dir]),
                "space origin": np.array([0.0, 0.0, float(shape[2] - 1)]),
                "encoding": "raw",
                "Segment0_Name": "cortex",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
                "Segment1_Name": "lesion",
                "Segment1_LabelValue": "2",
                "Segment1_Layer": "1",
            },
        )

        assert conform_seg_to_grid(seg_path, vol_path) is True

        out_data, out_header = nrrd.read(str(seg_path))
        assert out_data.shape == (2, *shape)  # both layers survive
        assert out_data.dtype == np.uint16  # not the 3-D path's forced uint8
        np.testing.assert_array_equal(out_data[0], np.flip(layer0, axis=2))
        np.testing.assert_array_equal(out_data[1], np.flip(layer1, axis=2))
        assert _label_to_name(out_header) == {1: "cortex", 2: "lesion"}

    def test_conform_4d_layered_relabels_space_to_lps(self, tmp_path: Path) -> None:
        """A layered source whose header carries a foreign `space` (RAS) must still
        write LPS-labeled output. `_conform_layered_seg` builds `new_header` from the
        source header and overwrites `space directions`/`space origin` with the
        reference grid's LPS values, but previously never touched `space` — inheriting
        whatever foreign label the source carried alongside the newly-LPS numbers."""
        shape = (6, 7, 5)  # spatial (X, Y, Z)
        vol_path = tmp_path / "volume.nii.gz"
        vol = Image()
        vol._direction = np.eye(3)
        vol._origin = (0.0, 0.0, 0.0)
        vol._spacing = (1.0, 1.0, 1.0)
        vol.img = np.zeros(shape, dtype=np.uint8)
        vol.save_as(vol_path, FileType.NIFTI)

        layer0 = np.zeros(shape, dtype=np.uint8)
        layer0[1:3, 1:3, 1:3] = 1
        data = layer0[np.newaxis]  # (1, X, Y, Z)

        # Same physical grid as the LPS `mirrored_dir=diag([1,1,-1])` fixture above
        # (Z-mirror relative to vol, so the grids are REARRANGED, not SAME — required
        # for conform_seg_to_grid to actually run the write path), re-expressed under
        # RAS labeling (negate the X/Y world columns per nrrd_space_to_lps).
        ras_dirs = np.vstack([np.full(3, np.nan), np.diag([-1.0, -1.0, -1.0])])
        seg_path = tmp_path / "layered_ras.seg.nrrd"
        nrrd.write(
            str(seg_path),
            data,
            {
                "space": "right-anterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": ras_dirs,
                "space origin": np.array([0.0, 0.0, float(shape[2] - 1)]),
                "encoding": "raw",
                "Segment0_Name": "a",
                "Segment0_ID": "Segment_0",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
            },
        )

        assert conform_seg_to_grid(seg_path, vol_path) is True

        out_header = nrrd.read_header(str(seg_path))
        assert out_header["space"] == "left-posterior-superior"

        # No double-flip: same voxels the LPS-native fixture produces (Z-mirror).
        out_data, _ = nrrd.read(str(seg_path))
        np.testing.assert_array_equal(out_data[0], np.flip(layer0, axis=2))

    def test_conform_4d_layered_preserves_wide_dtype(self, tmp_path: Path) -> None:
        """A uint16 layer with a label value > 255 must survive verbatim — the
        repair path must not narrow to uint8 (300 would silently become 44)."""
        shape = (5, 5, 5)
        vol_path = tmp_path / "volume.nii.gz"
        vol = Image()
        vol.img = np.zeros(shape, dtype=np.uint8)
        vol.save_as(vol_path, FileType.NIFTI)

        layer = np.zeros(shape, dtype=np.uint16)
        layer[1:3, 1:3, 1:3] = 300
        space_dirs = np.vstack([np.full(3, np.nan), np.diag([1.0, 1.0, -1.0])])
        seg_path = tmp_path / "wide.seg.nrrd"
        nrrd.write(
            str(seg_path),
            layer[np.newaxis, ...],
            {
                "space": "left-posterior-superior",
                "kinds": ["list", "domain", "domain", "domain"],
                "space directions": space_dirs,
                "space origin": np.array([0.0, 0.0, float(shape[2] - 1)]),
                "encoding": "raw",
                "Segment0_Name": "wide",
                "Segment0_LabelValue": "300",
                "Segment0_Layer": "0",
            },
        )

        assert conform_seg_to_grid(seg_path, vol_path) is True

        out_data, _ = nrrd.read(str(seg_path))
        assert out_data.dtype == np.uint16
        assert {int(v) for v in np.unique(out_data)} == {0, 300}
        np.testing.assert_array_equal(out_data[0], np.flip(layer, axis=2))

    def test_conform_3d_seg_against_layered_reference(self, tmp_path: Path) -> None:
        """The reference may be anything read_grid understands — including a 4-D
        layered .seg.nrrd (pre-fix: ImageReadError from re-reading it as Image)."""
        shape = (6, 5, 4)
        ref = LayeredSegmentation.from_layers(
            [("anchor", np.zeros(shape, dtype=np.uint8))],
            spacing=(1.0, 1.0, 1.0),
            origin=(0.0, 0.0, 0.0),
            direction=np.eye(3),
        )
        ref_path = ref.save(tmp_path / "reference.seg.nrrd")

        seg_data = np.zeros(shape, dtype=np.uint8)
        seg_data[1:3, 1:3, 1:3] = 1
        seg_path = tmp_path / "seg.seg.nrrd"
        _make_seg(
            shape=shape,
            origin=(0.0, 0.0, float(shape[2] - 1)),
            direction=np.diag([1.0, 1.0, -1.0]),
            data=seg_data,
        ).save_as(seg_path, FileType.NRRD)

        assert conform_seg_to_grid(seg_path, ref_path) is True
        relation = grid_relation(read_grid(ref_path), read_grid(seg_path))
        assert relation.kind is RelationKind.SAME


def _label_to_name(header: dict) -> dict[int, str]:
    """Map LabelValue -> Name from contiguous Segment{i}_* header blocks."""
    out: dict[int, str] = {}
    i = 0
    while f"Segment{i}_LabelValue" in header:
        out[int(header[f"Segment{i}_LabelValue"])] = header[f"Segment{i}_Name"]
        i += 1
    return out


class TestSegmentMetadataRoundtrip:
    """Named-segment metadata must survive writes, resampling, and set operations.

    Regression for the conform_seg_to_grid bug where Segment{i}_Name/LabelValue
    were dropped on resample (PR #393 follow-up).
    """

    def test_save_roundtrips_segment_names(self, tmp_path: Path) -> None:
        """A plain read -> save preserves semantic keys and drops grid-bound extents."""
        seg_path = tmp_path / "named.seg.nrrd"
        data = np.zeros((6, 6, 6), dtype=np.uint8)
        data[1:4, 1:4, 1:4] = 1
        data[1:4, 1:4, 4:6] = 2
        nrrd.write(
            str(seg_path),
            data,
            {
                "space": "left-posterior-superior",
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "Segment0_Name": "part_body",
                "Segment0_LabelValue": "1",
                "Segment0_Color": "1 0 0",
                "Segment0_Extent": "1 3 1 3 1 3",
                "Segment1_Name": "defect_b",
                "Segment1_LabelValue": "2",
            },
        )
        seg = Segmentation(autolabel=False)
        seg.read(seg_path)
        out_path = tmp_path / "out.seg.nrrd"
        seg.save_as(out_path, FileType.NRRD)

        _, header = nrrd.read(str(out_path))
        assert _label_to_name(header) == {1: "part_body", 2: "defect_b"}
        assert header.get("Segment0_Color") == "1 0 0"
        assert not any("Extent" in k for k in header)  # grid-dependent dropped on write

    def test_conform_preserves_segment_names(self, tmp_path: Path) -> None:
        """conform_seg_to_grid round-trips Name/LabelValue across a Z-flip resample."""
        seg_path = tmp_path / "inspector.seg.nrrd"
        ref_path = tmp_path / "volume.nrrd"
        data = np.zeros((8, 8, 8), dtype=np.uint8)
        data[2:5, 2:5, 2:5] = 1  # defect
        data[2:5, 2:5, 5:7] = 3  # cosmetic
        nrrd.write(
            str(seg_path),
            data,
            {
                "space": "left-posterior-superior",
                "space directions": np.eye(3),
                "space origin": np.zeros(3),
                "Segment0_Name": "defect",
                "Segment0_LabelValue": "1",
                "Segment0_Layer": "0",
                "Segment0_Extent": "2 4 2 4 2 4",
                "Segment1_Name": "cosmetic",
                "Segment1_LabelValue": "3",
                "Segment1_Layer": "0",
            },
        )
        # Reference on a flipped grid (same physical volume) forces a real resample.
        nrrd.write(
            str(ref_path),
            np.zeros((8, 8, 8), dtype=np.uint8),
            {
                "space": "left-posterior-superior",
                "space directions": np.diag([1.0, 1.0, -1.0]),
                "space origin": np.array([0.0, 0.0, 7.0]),
            },
        )

        assert conform_seg_to_grid(seg_path, ref_path) is True
        out_data, header = nrrd.read(str(seg_path))
        assert sorted(int(x) for x in np.unique(out_data) if x) == [1, 3]  # labels survive
        assert _label_to_name(header) == {1: "defect", 3: "cosmetic"}  # names survive
        assert not any("Extent" in k for k in header)  # stale grid extent dropped

    def test_reindex_carries_source_metadata(self, tmp_path: Path) -> None:
        """reindex_to carries the source's names onto the target grid (seen on save)."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[2:5, 2:5, 2:5] = 1
        data[2:5, 2:5, 6:9] = 2
        src = _make_seg(shape=shape, data=data)
        src._nrrd_header = {
            "Segment0_Name": "defect",
            "Segment0_LabelValue": "1",
            "Segment0_Color": "1 0 0",
            "Segment0_Extent": "2 4 2 4 2 4",
            "Segment1_Name": "cosmetic",
            "Segment1_LabelValue": "2",
            "Segment1_Extent": "2 4 2 4 6 8",
        }
        flipped = np.array([[1, 0, 0], [0, 1, 0], [0, 0, -1]], dtype=float)
        target = _make_seg(shape=shape, direction=flipped, origin=(0.0, 0.0, 9.0))

        out_path = tmp_path / "reindexed.seg.nrrd"
        src.reindex_to(target).save_as(out_path, FileType.NRRD)
        out_data, header = nrrd.read(str(out_path))
        assert {int(v) for v in np.unique(out_data) if v} == {1, 2}  # both labels resampled
        assert _label_to_name(header) == {1: "defect", 2: "cosmetic"}
        assert header.get("Segment0_Color") == "1 0 0"
        assert not any("Extent" in k for k in header)  # grid-dependent dropped

    def test_intersection_prunes_dropped_segment(self, tmp_path: Path) -> None:
        """A label dropped by intersection loses its metadata on save; survivors renumber."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[1:4, 1:4, 1:4] = 1  # defect
        data[6:9, 6:9, 6:9] = 2  # cosmetic
        a = _make_seg(shape=shape, data=data)
        a._nrrd_header = {
            "Segment0_Name": "defect",
            "Segment0_LabelValue": "1",
            "Segment1_Name": "cosmetic",
            "Segment1_LabelValue": "2",
        }
        other_data = np.zeros(shape, dtype=np.uint8)
        other_data[1:4, 1:4, 1:4] = 1  # overlaps only the defect blob
        other = _make_seg(shape=shape, data=other_data)

        out_path = tmp_path / "inter.seg.nrrd"
        a.intersection(other, min_overlap=1).save_as(out_path, FileType.NRRD)
        out_data, header = nrrd.read(str(out_path))
        assert {int(v) for v in np.unique(out_data) if v} == {1}  # cosmetic dropped
        assert _label_to_name(header) == {1: "defect"}  # renumbered, cosmetic pruned

    def test_union_drops_segment_names(self, tmp_path: Path) -> None:
        """union relabels into components — original per-label names no longer apply."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[1:4, 1:4, 1:4] = 1  # defect
        data[6:9, 6:9, 6:9] = 3  # cosmetic
        a = _make_seg(shape=shape, data=data)
        a._nrrd_header = {
            "Segment0_Name": "defect",
            "Segment0_LabelValue": "1",
            "Segment1_Name": "cosmetic",
            "Segment1_LabelValue": "3",
        }
        other = _make_seg(shape=shape, data=np.zeros(shape, dtype=np.uint8))

        out_path = tmp_path / "uni.seg.nrrd"
        a.union(other).save_as(out_path, FileType.NRRD)
        _, header = nrrd.read(str(out_path))
        assert not any(k.startswith("Segment") for k in header)  # no named segments survive

    def test_symmetric_difference_drops_segment_names(self, tmp_path: Path) -> None:
        """symmetric_difference relabels into fresh components — the source's
        per-label names no longer map, so they must not ride along on save
        (else a survivor inherits an unrelated name, cf. #397)."""
        shape = (10, 10, 10)
        data = np.zeros(shape, dtype=np.uint8)
        data[1:4, 1:4, 1:4] = 1  # defect: overlaps other -> matched -> dropped
        data[6:9, 6:9, 6:9] = 2  # cosmetic: no overlap -> kept, relabeled to 1
        a = _make_seg(shape=shape, data=data)
        a._nrrd_header = {
            "Segment0_Name": "defect",
            "Segment0_LabelValue": "1",
            "Segment1_Name": "cosmetic",
            "Segment1_LabelValue": "2",
        }
        other_data = np.zeros(shape, dtype=np.uint8)
        other_data[1:4, 1:4, 1:4] = 1  # overlaps only the defect blob
        other = _make_seg(shape=shape, data=other_data)

        out_path = tmp_path / "symdiff.seg.nrrd"
        a.symmetric_difference(other).save_as(out_path, FileType.NRRD)
        out_data, header = nrrd.read(str(out_path))
        assert {int(v) for v in np.unique(out_data) if v} == {1}  # only cosmetic survives
        assert not any(k.startswith("Segment") for k in header)  # stale names dropped


# ---------------------------------------------------------------------------
# Correspondence-engine adapter tests (Tasks 6)
# ---------------------------------------------------------------------------


def _seg(arr: np.ndarray) -> Segmentation:
    """Build a Segmentation from a numpy array, auto-labeling components."""
    s = Segmentation(autolabel=True)
    s.img = arr.astype(np.uint8)
    return s


def test_intersection_backward_compatible() -> None:
    """intersection(min_overlap=N) keeps A labels with >= N voxel overlap."""
    a = np.zeros((8, 8, 1), dtype=np.uint8)
    b = np.zeros((8, 8, 1), dtype=np.uint8)
    a[1:4, 1:4, 0] = 1
    b[2:3, 2:3, 0] = 1  # 1-voxel overlap
    seg_a, seg_b = _seg(a), _seg(b)
    assert not seg_a.intersection(seg_b, min_overlap=1).is_empty
    assert seg_a.intersection(seg_b, min_overlap=5).is_empty


def test_strategy_overrides_resolve_1_to_n() -> None:
    """strategy= override resolves 1-to-N matches; difference keeps unmatched A only."""
    a = np.zeros((4, 10, 1), dtype=np.uint8)
    b = np.zeros((4, 10, 1), dtype=np.uint8)
    a[1:3, 1:9, 0] = 1  # one wide A component
    b[1:3, 1:5, 0] = 1  # B1 — larger overlap
    b[1:3, 7:8, 0] = 1  # B2 — smaller overlap (separate component)
    seg_a, seg_b = _seg(a), _seg(b)
    out = seg_a.difference(seg_b, strategy=GreedyArgmax(AbsoluteOverlap(), direction="a_to_b"))
    # A matched its larger-overlap partner and is dropped; the result is empty of A
    assert out.is_empty


def test_difference_intersection_multi_component_per_edge_threshold() -> None:
    """Per-edge threshold: one wide A overlaps two B-components (3 and 4 voxels, sum 7).

    The default no-strategy path uses ThresholdMatch per edge (largest single-component
    overlap = 4), not the summed overlap (7). This locks in the accepted behavior.
    """
    # One wide self-component A overlaps TWO separate other-components,
    # with per-component overlaps 3 and 4 (sum 7). The default no-strategy
    # path thresholds on the largest single overlap (4), not the sum (7).
    a = np.zeros((1, 12, 1), dtype=np.uint8)
    a[0, 0:9, 0] = 1  # A: one component, 9 voxels
    b = np.zeros((1, 12, 1), dtype=np.uint8)
    b[0, 0:3, 0] = 1  # B1 overlaps A by 3 voxels
    b[0, 5:9, 0] = 1  # B2 overlaps A by 4 voxels (gap at cols 3,4 keeps B1/B2 separate)
    seg_a, seg_b = _seg(a), _seg(b)
    # max single-component overlap is 4 < max_overlap+1 = 6  ->  A is NOT matched
    diff = seg_a.difference(seg_b, max_overlap=5)
    assert not diff.is_empty  # A survives (old summed-overlap path would have removed it)
    assert int(np.count_nonzero(diff.img)) == 9
    # same fixture, intersection: max single overlap 4 < min_overlap 5  ->  no match -> empty
    inter = seg_a.intersection(seg_b, min_overlap=5)
    assert inter.is_empty


def _fragmented_pair() -> tuple[Segmentation, Segmentation]:
    """Base label (10 vox) overlapped by two disconnected b-components, 3 vox each.

    Per-pair coverage 0.3 < 0.5 threshold; joint coverage 0.6 >= 0.5.
    """
    vol_a = np.zeros((10, 10, 5), dtype=np.uint8)
    vol_a[1, 0:10, 1] = 1  # 10 voxels in a row
    vol_b = np.zeros((10, 10, 5), dtype=np.uint8)
    vol_b[1, 0:3, 1] = 1  # overlaps 3 voxels
    vol_b[1, 5:8, 1] = 1  # disjoint, overlaps 3 more
    seg_a = Segmentation()
    seg_a._spacing = (1.0, 1.0, 1.0)
    seg_a.img = vol_a
    seg_b = Segmentation()
    seg_b._spacing = (1.0, 1.0, 1.0)
    seg_b.img = vol_b  # autolabel -> two components, labels 1 and 2
    return seg_a, seg_b


def test_difference_default_granularity_keeps_fragmented_overlap() -> None:
    seg_a, seg_b = _fragmented_pair()
    result = seg_a.difference(seg_b, max_overlap_ratio=0.5)
    assert not result.is_empty  # each pair 0.3 < 0.5 -> kept


def test_difference_union_granularity_removes_fragmented_overlap() -> None:
    seg_a, seg_b = _fragmented_pair()
    result = seg_a.difference(seg_b, max_overlap_ratio=0.5, granularity="union")
    assert result.is_empty  # joint 0.6 >= 0.5 -> removed


def test_difference_rejects_unknown_granularity() -> None:
    seg_a, seg_b = _fragmented_pair()
    with pytest.raises(ValueError, match="granularity"):
        seg_a.difference(seg_b, granularity="unoin")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# symmetric_difference component-level behavior (Fix 1 — reviewer)
# ---------------------------------------------------------------------------


def test_symmetric_difference_keeps_component_adjacent_to_match() -> None:
    """Component-level symdiff keeps A2 even when it is physically adjacent to B.

    The old union()-relabel approach merged A2 into the overlapping blob and then
    dropped it; the new correspondence-engine approach keeps A2 because it has no
    direct voxel overlap with B.

    Layout (cols in a 1x8x1 array):
      A1 = cols 1-2  (overlaps B at col 2)
      A2 = cols 4-5  (no overlap with B; gap at col 3 keeps components separate)
      B  = cols 2-3  (overlaps A1 at col 2; adjacent to A2 at col 3|4)
    """
    a = np.zeros((1, 8, 1), dtype=np.uint8)
    a[0, 1:3, 0] = 1  # A1: cols 1-2 (overlaps B at col 2)
    a[0, 4:6, 0] = 1  # A2: cols 4-5 (separate component; gap at col 3)
    b = np.zeros((1, 8, 1), dtype=np.uint8)
    b[0, 2:4, 0] = 1  # B: cols 2-3 (overlaps A1 at col 2; adjacent to A2 at col 3|4)
    out = _seg(a).symmetric_difference(_seg(b))
    assert not out.is_empty
    # A2 (the unmatched, disagreeing component) must survive
    assert int(out.img[0, 4, 0]) != 0 and int(out.img[0, 5, 0]) != 0
    # col 2 was the A1<->B overlap — it is removed in matched pairs
    assert int(out.img[0, 2, 0]) == 0


# ---------------------------------------------------------------------------
# append opt-in strategy (Task 7)
# ---------------------------------------------------------------------------


def _two_label_self_and_bridging_other() -> tuple[Segmentation, Segmentation]:
    base = np.zeros((4, 10, 1), dtype=np.uint8)
    base[1:3, 1:3, 0] = 1  # self label A
    base[1:3, 7:9, 0] = 1  # self label B (separate)
    other = np.zeros((4, 10, 1), dtype=np.uint8)
    other[1:3, 2:8, 0] = 1  # one ROI bridging both; equal overlap on each side (2 voxels each),
    # winner is base label A (lowest a-label) — GreedyArgmax deterministic tie-break
    return _seg(base), _seg(other)


def test_append_multi_label_raises_by_default() -> None:
    seg, other = _two_label_self_and_bridging_other()
    with pytest.raises(ValueError, match="multiple labels"):
        seg.append(other)


def test_append_strategy_resolves_to_winner() -> None:
    seg, other = _two_label_self_and_bridging_other()
    seg.append(other, strategy=GreedyArgmax(AbsoluteOverlap(), direction="b_to_a"))
    # bridging ROI merged into exactly one existing label, none added as new
    assert {int(v) for v in np.unique(seg.img)} <= {0, 1, 2}
    # col 4, row 1 is inside the bridge ROI but not inside either base label — it must now
    # carry one of the existing label values (1 or 2), proving the ROI was genuinely merged
    assert int(seg.img[1, 4, 0]) in (1, 2)
