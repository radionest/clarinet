"""Tests for clarinet.services.image.grid (Grid + grid_relation) and
clarinet.services.image.grid_io (read_grid / classify_pair / assert_same_grid_on_disk)."""

import itertools
from pathlib import Path

import nibabel
import numpy as np
import pytest

from clarinet.exceptions.domain import GeometryMismatchError, ImageError, ImageReadError
from clarinet.services.image import FileType, Image, LayeredSegmentation
from clarinet.services.image.grid import (
    LAS_TO_LPS,
    LPS_TO_RAS,
    Grid,
    GridRelation,
    RelationKind,
    grid_relation,
)
from clarinet.services.image.grid_io import assert_same_grid_on_disk, classify_pair, read_grid

# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------

_SEED = 20260722
_BASE_SHAPE = (7, 9, 11)


def _rotation_matrix(deg_x: float, deg_y: float, deg_z: float) -> np.ndarray:
    """Fixed XYZ-order rotation matrix (degrees) — an oblique direction for tests."""
    rx, ry, rz = np.radians([deg_x, deg_y, deg_z])
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    rot_x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    rot_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rot_z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rot_z @ rot_y @ rot_x


_OBLIQUE_DIRECTION = _rotation_matrix(12.0, -7.0, 25.0)

_DIRECTIONS = [np.eye(3), _OBLIQUE_DIRECTION]
_DIRECTION_IDS = ["axis_aligned", "oblique"]


def _random_grid(
    rng: np.random.Generator, shape: tuple[int, int, int], direction: np.ndarray
) -> Grid:
    """A grid with random (but physically sane) spacing/origin over a fixed direction."""
    spacing = tuple(float(x) for x in rng.uniform(0.3, 2.5, size=3))
    origin = tuple(float(x) for x in rng.uniform(-50.0, 50.0, size=3))
    return Grid.from_components(shape, spacing, origin, direction)


def _related_grid(
    a: Grid,
    perm: tuple[int, int, int],
    flips: tuple[bool, bool, bool],
    offset_error: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> Grid:
    """Build ``b`` such that ``M = inv(a.affine) @ b.affine`` is exactly the signed
    permutation described by ``(perm, flips)``, plus ``offset_error`` added on top of
    the exact per-axis target (for boundary/FOREIGN cases).

    ``perm[i]`` = the b-axis feeding a-axis ``i``; ``flips[i]`` = whether that mapping
    is negated (mirrors ``grid_relation``'s own convention, verified by round-trip).
    """
    linear = np.zeros((3, 3))
    t = np.zeros(3)
    for i in range(3):
        j = perm[i]
        sign = -1.0 if flips[i] else 1.0
        linear[i, j] = sign
        target = (a.shape[i] - 1) if flips[i] else 0.0
        t[i] = target + offset_error[i]
    m = np.eye(4)
    m[:3, :3] = linear
    m[:3, 3] = t
    b_affine = a.affine @ m

    inv_perm = [0, 0, 0]
    for i in range(3):
        inv_perm[perm[i]] = i
    b_shape = tuple(int(a.shape[inv_perm[j]]) for j in range(3))
    return Grid(shape=b_shape, affine=b_affine)


_NAMED_TRANSFORMS: dict[str, tuple[tuple[int, int, int], tuple[bool, bool, bool]]] = {
    "slice_mirror": ((0, 1, 2), (False, False, True)),
    "inplane_transpose": ((1, 0, 2), (False, False, False)),
    "transpose_and_mirror": ((1, 0, 2), (True, False, True)),
    "full_reverse": ((0, 1, 2), (True, True, True)),
}


def _random_transforms(
    count: int,
) -> dict[str, tuple[tuple[int, int, int], tuple[bool, bool, bool]]]:
    """``count`` additional random signed-permutation transforms (deterministic, fixed seed)."""
    rng = np.random.default_rng(_SEED)
    perms = list(itertools.permutations(range(3)))
    out: dict[str, tuple[tuple[int, int, int], tuple[bool, bool, bool]]] = {}
    i = 0
    while len(out) < count:
        perm = tuple(int(x) for x in perms[rng.integers(len(perms))])
        flips = tuple(bool(x) for x in rng.integers(0, 2, size=3))
        if perm == (0, 1, 2) and flips == (False, False, False):
            continue  # identity is SAME, covered separately
        out[f"random{i}"] = (perm, flips)
        i += 1
    return out


_ALL_TRANSFORMS = {**_NAMED_TRANSFORMS, **_random_transforms(4)}


# ---------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------


class TestGrid:
    def test_from_components_roundtrip(self) -> None:
        shape = (10, 12, 8)
        spacing = (0.5, 0.6, 0.7)
        origin = (1.0, -2.5, 3.25)
        direction = _OBLIQUE_DIRECTION

        grid = Grid.from_components(shape, spacing, origin, direction)

        assert grid.shape == shape
        assert pytest.approx(grid.spacing, abs=1e-9) == spacing
        assert pytest.approx(grid.origin, abs=1e-9) == origin
        assert np.allclose(grid.direction, direction, atol=1e-9)

    def test_affine_matches_image_affine_4x4(self) -> None:
        image = Image()
        image.spacing = (0.5, 0.6, 0.7)
        image.origin = (1.0, -2.5, 3.25)
        image.direction = _OBLIQUE_DIRECTION

        grid = Grid.from_components(
            shape=(10, 12, 8),
            spacing=image.spacing,
            origin=image.origin,
            direction=image.direction,
        )

        assert np.array_equal(grid.affine, image.affine_4x4)

    def test_affine_matches_image_affine_4x4_axis_aligned(self) -> None:
        image = Image()
        image.spacing = (1.0, 1.0, 2.0)
        image.origin = (0.0, 0.0, 0.0)

        grid = Grid.from_components(
            shape=(4, 4, 4),
            spacing=image.spacing,
            origin=image.origin,
            direction=image.direction,
        )

        assert np.array_equal(grid.affine, image.affine_4x4)

    def test_summary_contains_shape_origin_spacing_full_direction(self) -> None:
        shape = (10, 12, 8)
        spacing = (0.5, 0.6, 0.7)
        origin = (1.0, -2.5, 3.25)
        grid = Grid.from_components(shape, spacing, origin, _OBLIQUE_DIRECTION)

        text = grid.summary()

        assert "shape=" in text
        assert "origin=" in text
        assert "spacing=" in text
        assert "direction=" in text
        assert str(tuple(shape)) in text
        # The off-diagonal terms of an oblique direction must be visible (not just the
        # diagonal) — an off-diagonal-only flip must be legible in a mismatch message.
        off_diagonal = round(float(_OBLIQUE_DIRECTION[0, 1]), 3)
        assert str(off_diagonal) in text

    def test_post_init_rejects_wrong_shape_length(self) -> None:
        with pytest.raises(ValueError, match="shape"):
            Grid(shape=(1, 2), affine=np.eye(4))  # type: ignore[arg-type]

    def test_post_init_rejects_wrong_affine_shape(self) -> None:
        with pytest.raises(ValueError, match="affine"):
            Grid(shape=(1, 2, 3), affine=np.eye(3))

    def test_affine_is_defensively_copied(self) -> None:
        """Mutating the constructor argument must not change the frozen Grid."""
        arr = np.eye(4)
        grid = Grid(shape=(2, 2, 2), affine=arr)
        arr[0, 3] = 99.0
        assert grid.origin == (0.0, 0.0, 0.0)

    def test_affine_is_read_only(self) -> None:
        grid = Grid(shape=(2, 2, 2), affine=np.eye(4))
        with pytest.raises(ValueError, match="read-only"):
            grid.affine[0, 0] = 5.0


# ---------------------------------------------------------------------------
# grid_relation
# ---------------------------------------------------------------------------


class TestGridRelation:
    @pytest.mark.parametrize("direction", _DIRECTIONS, ids=_DIRECTION_IDS)
    def test_identity_is_same(self, direction: np.ndarray) -> None:
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, direction)
        b = Grid(shape=a.shape, affine=a.affine.copy())

        result = grid_relation(a, b)

        assert result == GridRelation(kind=RelationKind.SAME)
        assert result.kind is RelationKind.SAME
        assert result.perm is None
        assert result.flips is None

    @pytest.mark.parametrize("direction", _DIRECTIONS, ids=_DIRECTION_IDS)
    @pytest.mark.parametrize(
        ("name", "transform"), list(_ALL_TRANSFORMS.items()), ids=list(_ALL_TRANSFORMS.keys())
    )
    def test_signed_permutation_is_rearranged(
        self,
        name: str,
        transform: tuple[tuple[int, int, int], tuple[bool, bool, bool]],
        direction: np.ndarray,
    ) -> None:
        perm, flips = transform
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, direction)
        b = _related_grid(a, perm, flips)

        result = grid_relation(a, b)

        assert result.kind is RelationKind.REARRANGED
        assert result.perm == perm
        assert result.flips == flips

    def test_shape_mismatch_is_foreign(self) -> None:
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, np.eye(3))
        b = _related_grid(a, perm=(1, 0, 2), flips=(False, False, False))
        tampered = Grid(shape=(b.shape[0] + 1, b.shape[1], b.shape[2]), affine=b.affine)

        result = grid_relation(a, tampered)

        assert result.kind is RelationKind.FOREIGN
        assert result.perm is None
        assert result.flips is None

    def test_non_integral_offset_is_foreign(self) -> None:
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, np.eye(3))
        b = _related_grid(
            a, perm=(0, 1, 2), flips=(False, False, False), offset_error=(0.8, 0.0, 0.0)
        )

        result = grid_relation(a, b)

        assert result.kind is RelationKind.FOREIGN

    @pytest.mark.parametrize("direction", _DIRECTIONS, ids=_DIRECTION_IDS)
    def test_small_rotation_is_foreign(self, direction: np.ndarray) -> None:
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, direction)
        rot = _rotation_matrix(0.0, 0.0, 3.0)
        m = np.eye(4)
        m[:3, :3] = rot
        b = Grid(shape=a.shape, affine=a.affine @ m)

        result = grid_relation(a, b)

        assert result.kind is RelationKind.FOREIGN

    @pytest.mark.parametrize(
        ("offset_error", "expected_kind"),
        [
            (0.49, RelationKind.REARRANGED),
            (0.51, RelationKind.FOREIGN),
        ],
        ids=["under_half_voxel", "over_half_voxel"],
    )
    def test_offset_tolerance_boundary(
        self, offset_error: float, expected_kind: RelationKind
    ) -> None:
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, np.eye(3))
        b = _related_grid(
            a,
            perm=(0, 1, 2),
            flips=(False, False, True),
            offset_error=(0.0, 0.0, offset_error),
        )

        result = grid_relation(a, b)

        assert result.kind is expected_kind

    def test_atol_controls_linear_part_tolerance(self) -> None:
        """A rotation small enough to hide under a loosened `atol` still classifies."""
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, np.eye(3))
        rot = _rotation_matrix(0.0, 0.0, 0.001)  # ~1.7e-5 rad sine term
        m = np.eye(4)
        m[:3, :3] = rot
        b = Grid(shape=a.shape, affine=a.affine @ m)

        assert grid_relation(a, b, atol=1e-8).kind is RelationKind.FOREIGN
        assert grid_relation(a, b, atol=1e-3).kind is RelationKind.SAME

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"kind": RelationKind.SAME, "perm": (0, 1, 2)},
            {"kind": RelationKind.FOREIGN, "flips": (False, False, True)},
            {"kind": RelationKind.REARRANGED},
            {"kind": RelationKind.REARRANGED, "perm": (0, 1, 2)},  # flips missing
        ],
    )
    def test_invalid_kind_detail_combinations_raise(self, kwargs: dict) -> None:
        """perm/flips travel only with REARRANGED — and then both are required."""
        with pytest.raises(ValueError):
            GridRelation(**kwargs)

    def test_classmethod_constructors(self) -> None:
        assert GridRelation.same() == GridRelation(kind=RelationKind.SAME)
        assert GridRelation.foreign() == GridRelation(kind=RelationKind.FOREIGN)
        rearranged = GridRelation.rearranged((1, 0, 2), (False, True, False))
        assert rearranged.kind is RelationKind.REARRANGED
        assert rearranged.perm == (1, 0, 2)
        assert rearranged.flips == (False, True, False)

    def test_singular_affine_is_foreign_not_an_exception(self) -> None:
        """A degenerate grid (zero-spacing axis — corrupt header, 2-D-as-3-D file)
        must classify FOREIGN; the docstring promises grid_relation never raises."""
        singular = Grid.from_components((4, 4, 4), (1.0, 1.0, 0.0), (0.0, 0.0, 0.0), np.eye(3))
        regular = Grid.from_components((4, 4, 4), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0), np.eye(3))

        assert grid_relation(singular, regular).kind is RelationKind.FOREIGN
        assert grid_relation(regular, singular).kind is RelationKind.FOREIGN

    def test_perm_and_flips_invert_when_arguments_swap(self) -> None:
        """kind is order-symmetric; perm/flips describe inverse mappings.
        fwd.perm[i] = b-axis feeding a-axis i  =>  rev.perm[fwd.perm[i]] == i."""
        rng = np.random.default_rng(_SEED)
        a = _random_grid(rng, _BASE_SHAPE, _OBLIQUE_DIRECTION)
        b = _related_grid(a, perm=(1, 0, 2), flips=(False, True, True))

        fwd = grid_relation(a, b)
        rev = grid_relation(b, a)

        assert fwd.kind is rev.kind is RelationKind.REARRANGED
        assert fwd.perm is not None and rev.perm is not None
        assert fwd.flips is not None and rev.flips is not None
        for i in range(3):
            assert rev.perm[fwd.perm[i]] == i
            assert rev.flips[fwd.perm[i]] == fwd.flips[i]


# ---------------------------------------------------------------------------
# read_grid / assert_same_grid_on_disk (clarinet-side disk IO)
# ---------------------------------------------------------------------------

# Z-flip convention used throughout test_image.py's TestSpatialAlignment: direction
# negates axis 2, origin shifts to the far end so the flip is a pure re-index of the
# *same* physical volume (not a translated one).
_Z_FLIP = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]])


def _write_volume(
    path: Path,
    filetype: FileType,
    *,
    shape: tuple[int, int, int] = (10, 10, 10),
    spacing: tuple[float, float, float] = (1.0, 1.0, 1.0),
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    direction: np.ndarray | None = None,
) -> Path:
    """Write a synthetic 3-D Image with explicit LPS grid metadata."""
    img = Image()
    img.spacing = spacing
    img.origin = origin
    img.direction = np.eye(3) if direction is None else direction
    img.img = np.zeros(shape, dtype=np.uint8)
    return img.save_as(path, filetype)


def _write_layered_seg(
    path: Path,
    *,
    shape: tuple[int, int, int] = (10, 10, 10),
    spacing: tuple[float, float, float] = (1.0, 1.0, 1.0),
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    direction: np.ndarray | None = None,
    num_layers: int = 2,
) -> Path:
    """Write a synthetic 4-D (L, X, Y, Z) layered segmentation NRRD."""
    layers = [(f"segment_{i}", np.zeros(shape, dtype=np.uint8)) for i in range(num_layers)]
    seg = LayeredSegmentation.from_layers(
        layers,
        spacing=spacing,
        origin=origin,
        direction=np.eye(3) if direction is None else direction,
    )
    return seg.save(path)


class TestReadGrid:
    def test_nifti_matches_image_components(self, tmp_path: Path) -> None:
        shape = (10, 12, 8)
        spacing = (0.5, 0.6, 0.7)
        origin = (1.0, -2.5, 3.25)
        path = _write_volume(
            tmp_path / "vol.nii.gz",
            FileType.NIFTI,
            shape=shape,
            spacing=spacing,
            origin=origin,
            direction=_OBLIQUE_DIRECTION,
        )

        grid = read_grid(path)

        img = Image()
        img.read(path, load_data=False)
        expected = Grid.from_components(img.shape, img.spacing, img.origin, img.direction)
        assert grid.shape == expected.shape == shape
        assert np.allclose(grid.affine, expected.affine, atol=1e-6)

    def test_nrrd_matches_image_components(self, tmp_path: Path) -> None:
        shape = (10, 12, 8)
        spacing = (0.5, 0.6, 0.7)
        origin = (1.0, -2.5, 3.25)
        path = _write_volume(
            tmp_path / "vol.nrrd",
            FileType.NRRD,
            shape=shape,
            spacing=spacing,
            origin=origin,
            direction=_OBLIQUE_DIRECTION,
        )

        grid = read_grid(path)

        img = Image()
        img.read(path, load_data=False)
        expected = Grid.from_components(img.shape, img.spacing, img.origin, img.direction)
        assert grid.shape == expected.shape == shape
        assert np.allclose(grid.affine, expected.affine, atol=1e-6)

    def test_layered_seg_reads_spatial_grid_not_list_axis(self, tmp_path: Path) -> None:
        shape = (6, 7, 5)
        spacing = (0.5, 0.6, 0.7)
        origin = (1.0, 2.0, 3.0)
        path = _write_layered_seg(
            tmp_path / "seg.seg.nrrd",
            shape=shape,
            spacing=spacing,
            origin=origin,
            direction=_OBLIQUE_DIRECTION,
        )

        grid = read_grid(path)

        # NOT the (L, X, Y, Z) row read naively off the header — the spatial grid only.
        seg = LayeredSegmentation.read_header(path)
        assert grid.shape == seg.shape == shape
        expected = Grid.from_components(seg.shape, seg.spacing, seg.origin, seg.direction)
        assert np.allclose(grid.affine, expected.affine, atol=1e-6)

    def test_nifti_4d_truncates_to_spatial_shape(self, tmp_path: Path) -> None:
        data = np.zeros((5, 6, 7, 3), dtype=np.int16)  # (X, Y, Z, T)
        affine = np.diag([0.5, 0.6, 0.7, 1.0])
        nib_img = nibabel.Nifti1Image(data, affine, dtype=np.int16)
        path = tmp_path / "4d.nii.gz"
        nibabel.save(nib_img, str(path))

        grid = read_grid(path)

        assert grid.shape == (5, 6, 7)

    def test_ras_nifti_vs_lps_nrrd_same_physical_volume(self, tmp_path: Path) -> None:
        """NIfTI (RAS-native, converted on read) and NRRD (LPS-native, no conversion)
        of the same physical volume must read back to equal LPS grids."""
        img = Image()
        img.spacing = (0.5, 0.6, 0.7)
        img.origin = (1.0, -2.5, 3.25)
        img.direction = _OBLIQUE_DIRECTION
        img.img = np.zeros((10, 9, 8), dtype=np.uint8)
        nifti_path = img.save_as(tmp_path / "vol.nii.gz", FileType.NIFTI)
        nrrd_path = img.save_as(tmp_path / "vol.nrrd", FileType.NRRD)

        grid_nifti = read_grid(nifti_path)
        grid_nrrd = read_grid(nrrd_path)

        assert grid_nifti.shape == grid_nrrd.shape
        assert grid_relation(grid_nifti, grid_nrrd).kind is RelationKind.SAME

    @pytest.mark.parametrize(
        ("name", "filetype"),
        [
            ("vol.NRRD", FileType.NRRD),
            ("vol.Seg.NRRD", FileType.NRRD),
            ("VOL.NII.GZ", FileType.NIFTI),
            ("vol.NII", FileType.NIFTI),
        ],
    )
    def test_uppercase_volume_extensions_read_spatial_grid(
        self, tmp_path: Path, name: str, filetype: FileType
    ) -> None:
        shape = (10, 12, 8)
        path = _write_volume(
            tmp_path / name,
            filetype,
            shape=shape,
            spacing=(0.5, 0.6, 0.7),
            origin=(1.0, -2.5, 3.25),
            direction=_OBLIQUE_DIRECTION,
        )

        grid = read_grid(path)

        img = Image()
        img.read(path, load_data=False)
        expected = Grid.from_components(img.shape, img.spacing, img.origin, img.direction)
        assert grid.shape == expected.shape == shape
        assert np.allclose(grid.affine, expected.affine, atol=1e-6)

    def test_uppercase_layered_seg_reads_spatial_grid_not_list_axis(self, tmp_path: Path) -> None:
        shape = (6, 7, 5)
        path = _write_layered_seg(
            tmp_path / "SEG_UPPER.SEG.NRRD",
            shape=shape,
            spacing=(0.5, 0.6, 0.7),
            origin=(1.0, 2.0, 3.0),
            direction=_OBLIQUE_DIRECTION,
        )

        grid = read_grid(path)

        # NOT the (L, X, Y, Z) row read naively off the header — the spatial grid only.
        seg = LayeredSegmentation.read_header(path)
        assert grid.shape == seg.shape == shape
        expected = Grid.from_components(seg.shape, seg.spacing, seg.origin, seg.direction)
        assert np.allclose(grid.affine, expected.affine, atol=1e-6)

    def test_unsupported_extension_raises(self, tmp_path: Path) -> None:
        path = tmp_path / "vol.mha"

        with pytest.raises(ImageError, match="Unsupported file extension"):
            read_grid(path)

    def test_corrupt_nrrd_header_wraps_as_image_read_error(self, tmp_path: Path) -> None:
        path = tmp_path / "corrupt.nrrd"
        path.write_bytes(b"not a real nrrd file")

        with pytest.raises(ImageReadError):
            read_grid(path)


class TestClassifyPair:
    def test_matching_pair_across_formats_is_same(self, tmp_path: Path) -> None:
        img = Image()
        img.spacing = (0.5, 0.6, 0.7)
        img.origin = (1.0, -2.5, 3.25)
        img.direction = _OBLIQUE_DIRECTION
        img.img = np.zeros((10, 9, 8), dtype=np.uint8)
        nifti_path = img.save_as(tmp_path / "vol.nii.gz", FileType.NIFTI)
        nrrd_path = img.save_as(tmp_path / "vol.nrrd", FileType.NRRD)

        assert classify_pair(nrrd_path, nifti_path).kind is RelationKind.SAME

    def test_subject_and_reference_grids_are_not_swapped(self, tmp_path: Path) -> None:
        """Distinct shapes make a swap detectable; a FOREIGN verdict still carries both grids."""
        subject = _write_volume(tmp_path / "seg.nrrd", FileType.NRRD, shape=(4, 5, 6))
        reference = _write_volume(tmp_path / "vol.nii.gz", FileType.NIFTI, shape=(7, 8, 9))

        verdict = classify_pair(subject, reference)

        assert verdict.kind is RelationKind.FOREIGN
        assert verdict.subject.shape == (4, 5, 6)
        assert verdict.reference.shape == (7, 8, 9)

    def test_relation_is_computed_reference_first(self, tmp_path: Path) -> None:
        """perm/flips describe the subject relative to the reference, never the reverse.

        This is the invariant the four hand-rolled copies had already started to
        disagree on: one of them passed its first positional argument as `a`. The
        fixture must be a relation that is *not* its own inverse — a mirror (its
        own inverse) would pass identically whether or not `classify_pair` swapped
        the `grid_relation` argument order, since `grid_relation(reference, subject)`
        and `grid_relation(subject, reference)` would be byte-equal. A 3-axis cyclic
        permutation's inverse is a different permutation, so a swapped *argument*
        order is caught by the final assertion below instead of passing silently.

        Note this pins argument order only, not the disk-open order: both grids are
        read before `grid_relation` runs, so swapping the two `read_grid` calls
        leaves every assertion here green. That contract is pinned separately by
        `test_reference_is_opened_before_the_subject`.
        """
        reference = _write_volume(tmp_path / "vol.nii.gz", FileType.NIFTI)
        cyclic_perm = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])
        subject = _write_volume(tmp_path / "seg.nrrd", FileType.NRRD, direction=cyclic_perm)

        verdict = classify_pair(subject, reference)

        assert verdict.kind is RelationKind.REARRANGED
        assert verdict.relation == grid_relation(read_grid(reference), read_grid(subject))
        assert verdict.relation.perm == (1, 2, 0)
        assert verdict.relation.flips == (False, False, False)
        # Asymmetry check: proves the fixture itself can't pass under a swapped
        # read order — if a future edit swaps the fixture back to an involution
        # (e.g. a plain mirror), this line starts failing.
        assert verdict.relation != grid_relation(read_grid(subject), read_grid(reference))

    def test_reference_is_opened_before_the_subject(self, tmp_path: Path) -> None:
        """When both files are unreadable, the reference's read error is the one raised.

        `classify_pair` documents this disk-open order in its Raises section, and
        three call sites (`grid_io.assert_same_grid_on_disk`,
        `segmentation.conform_seg_to_grid`, `FileValidator._grid_error`) inherit
        which path a caller sees named in an unreadable-pair error. Nothing else
        detects a swap of the two `read_grid` calls: every relation-level
        assertion is computed after both reads have completed.
        """
        subject = tmp_path / "seg.nrrd"
        reference = tmp_path / "vol.nrrd"
        subject.write_bytes(b"not a volume")
        reference.write_bytes(b"not a volume")

        with pytest.raises(ImageReadError) as excinfo:
            classify_pair(subject, reference)

        assert "vol.nrrd" in str(excinfo.value)
        assert "seg.nrrd" not in str(excinfo.value)

    def test_describe_lists_subject_before_reference(self, tmp_path: Path) -> None:
        subject = _write_volume(tmp_path / "seg.nrrd", FileType.NRRD, shape=(4, 5, 6))
        reference = _write_volume(tmp_path / "vol.nii.gz", FileType.NIFTI, shape=(7, 8, 9))

        tail = classify_pair(subject, reference).describe("seg", "volume")

        assert tail == (
            f"\n  seg: {read_grid(subject).summary()}\n  volume: {read_grid(reference).summary()}"
        )

    def test_atol_is_forwarded(self, tmp_path: Path) -> None:
        """A rotation small enough to hide under a loosened atol still classifies.

        Disk-level counterpart of test_atol_controls_linear_part_tolerance; the
        ~1.7e-5 sine term survives the NRRD round-trip (both fixtures here are
        NRRD — cross-format survival is covered by TestAssertSameGridOnDisk).
        """
        reference = _write_volume(tmp_path / "vol.nrrd", FileType.NRRD)
        subject = _write_volume(
            tmp_path / "seg.nrrd", FileType.NRRD, direction=_rotation_matrix(0.0, 0.0, 0.001)
        )

        assert classify_pair(subject, reference, atol=1e-8).kind is RelationKind.FOREIGN
        assert classify_pair(subject, reference, atol=1e-3).kind is RelationKind.SAME


class TestAssertSameGridOnDisk:
    def test_matching_grids_across_formats_pass(self, tmp_path: Path) -> None:
        img = Image()
        img.spacing = (0.5, 0.6, 0.7)
        img.origin = (1.0, -2.5, 3.25)
        img.direction = _OBLIQUE_DIRECTION
        img.img = np.zeros((10, 9, 8), dtype=np.uint8)
        nifti_path = img.save_as(tmp_path / "vol.nii.gz", FileType.NIFTI)
        nrrd_path = img.save_as(tmp_path / "vol.nrrd", FileType.NRRD)

        assert_same_grid_on_disk(nifti_path, nrrd_path)  # no raise

    def test_mirrored_pair_raises_with_both_summaries(self, tmp_path: Path) -> None:
        vol_path = _write_volume(tmp_path / "vol.nii.gz", FileType.NIFTI)
        seg_path = _write_volume(
            tmp_path / "seg.nrrd",
            FileType.NRRD,
            origin=(0.0, 0.0, 9.0),
            direction=_Z_FLIP,
        )

        with pytest.raises(GeometryMismatchError) as exc_info:
            assert_same_grid_on_disk(vol_path, seg_path)

        assert str(exc_info.value) == (
            "Files do not occupy the same physical grid:"
            f"\n  {vol_path}: {read_grid(vol_path).summary()}"
            f"\n  {seg_path}: {read_grid(seg_path).summary()}"
        )

    def test_disk_assert_catches_mismatch_in_memory_same_grid_cannot_see(
        self, tmp_path: Path
    ) -> None:
        """`Image.same_grid` only ever compares the two objects handed to it. An
        in-memory segmentation built to share the reference volume's grid
        legitimately passes that check against the pair that matters — but the
        segmentation *file* that actually lands on disk can still be a separately
        written, mirrored copy. `assert_same_grid_on_disk` reads both files fresh
        and catches that real mismatch, which the in-memory comparison never had a
        chance to see.
        """
        vol = Image()
        vol.img = np.zeros((10, 10, 10), dtype=np.uint8)
        vol_path = vol.save_as(tmp_path / "vol.nii.gz", FileType.NIFTI)

        seg_inmem = Image(template=vol, copy_data=True)
        assert seg_inmem.same_grid(vol)  # in-memory guard: passes on the pair that matters

        seg_path = _write_volume(
            tmp_path / "seg.nrrd",
            FileType.NRRD,
            origin=(0.0, 0.0, 9.0),
            direction=_Z_FLIP,
        )

        with pytest.raises(GeometryMismatchError):
            assert_same_grid_on_disk(vol_path, seg_path)


class TestFrameConstants:
    """grid.py owns the LPS/RAS and LAS/LPS world-frame transforms."""

    @pytest.mark.parametrize(
        ("const", "expected"),
        [(LPS_TO_RAS, [-1.0, -1.0, 1.0]), (LAS_TO_LPS, [1.0, -1.0, 1.0])],
    )
    def test_value_read_only_and_self_inverse(
        self, const: np.ndarray, expected: list[float]
    ) -> None:
        np.testing.assert_array_equal(const, np.diag(expected))
        assert const.dtype == np.float64
        assert not const.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            const[0, 0] = 99.0
        np.testing.assert_array_equal(const @ const, np.eye(3))

    def test_nifti_reader_lands_on_the_shared_constant(self, tmp_path: Path) -> None:
        """An identity RAS affine reads as direction == LPS_TO_RAS (the NIfTI path's flip)."""
        path = tmp_path / "identity.nii.gz"
        nibabel.save(nibabel.Nifti1Image(np.zeros((2, 3, 4), dtype=np.int16), np.eye(4)), str(path))
        img = Image()
        img.read(path, load_data=False)
        np.testing.assert_array_equal(img.direction, LPS_TO_RAS)
        assert img.origin == (0.0, 0.0, 0.0)
