## 1. OpenSpec artifacts

- [x] 1.1 Author this change (this task): `.openspec.yaml` via
  `openspec new change layered-reader-arity-guard --schema spec-driven`, plus `proposal.md`,
  `design.md` (D1–D3 and their reasons), `tasks.md` and
  `specs/segmentation-grid-inspection/spec.md` (one ADDED requirement, four scenarios).
  Verify: `(cd "<worktree>" && openspec validate layered-reader-arity-guard --strict --no-interactive)`
  → exit 0. Commit `docs(openspec): propose layered reader arity guard`.

## 2. Arity guard (TDD)

Tests live in `tests/test_layered_segmentation.py`, new class
`TestLayeredSegmentationReadHeaderArity` with a module-level
`_write_raw_nrrd(path, shape, header)` helper (zero uint8 NRRD written with exactly the given
header). RED before GREEN; every command runs from the worktree root with the project venv
active.

- [x] 2.1 RED → GREEN: 3-D refusal. `test_read_header_rejects_3d_nrrd_whatever_its_geometry`,
  parametrized over `space-directions` / `ras-spacings` / `spacings-no-space` / `no-geometry` /
  `directions-without-space` on a `(4, 5, 6)` header: each must raise `ImageReadError` matching
  `got a 3-D header (sizes=[4, 5, 6])`, naming the file and `Image.read_nrrd` — never
  `IndexError`, never the `declare_nrrd_space` hint. Files: `tests/test_layered_segmentation.py`
  (RED), then `clarinet/services/image/layered_segmentation.py` (GREEN: the guard in
  `_apply_grid_from_header` right after the `sizes` parse and before the resolver call;
  `source` becomes required; `Raises:` docstring notes in `read_header` and
  `_apply_grid_from_header`). Verify RED `5 failed, 13 passed` then GREEN `18 passed`:
  `python -B -m pytest tests/test_layered_segmentation.py -q -o addopts="" -p no:cacheprovider`;
  `ruff format --check` + `ruff check` on both files and
  `mypy clarinet/services/image/layered_segmentation.py` clean. Commit
  `fix(image): reject 3-D headers in LayeredSegmentation.read_header`.
- [x] 2.2 RED → GREEN: every non-4-D arity. `test_read_header_rejects_every_non_4d_arity`,
  parametrized over `1-d` / `2-d` / `5-d-directions` / `5-d-no-geometry`: each must raise
  `ImageReadError` matching `got a {arity}-D header`. Files:
  `tests/test_layered_segmentation.py` (RED), `clarinet/services/image/layered_segmentation.py`
  (GREEN: the condition becomes `len(sizes) != 4`). Verify RED `4 failed, 18 passed` (or report
  the four as regression controls if 2.1 already used `!= 4`) then GREEN `22 passed`:
  `python -B -m pytest tests/test_layered_segmentation.py -q -o addopts="" -p no:cacheprovider`;
  same quality checks. Commit
  `fix(image): require exactly four axes in the layered reader`.
- [x] 2.3 Regression controls (pass before and after the guard — never labelled RED):
  `test_read_header_still_reads_4d_layered_headers` (4-D `(1, 4, 5, 6)` `layered.seg.nrrd` over
  `space-directions` / `ras-spacings` / `no-geometry`; asserts shape `(4, 5, 6)`, spacing,
  origin, direction and segments against hand-derived literals pinned on the base) and
  `test_3d_headers_without_space_fields_read_through_image_read_nrrd` (3-D `(4, 5, 6)`
  `flat.nrrd` through `Image.read_nrrd` with `spacings-only` / `no-geometry`). File:
  `tests/test_layered_segmentation.py` only, no production change. Verify:
  `python -B -m pytest tests/test_layered_segmentation.py --collect-only -q -o addopts="" -p no:cacheprovider`
  → 27 collected, then
  `python -B -m pytest tests/test_layered_segmentation.py -q -o addopts="" -p no:cacheprovider`
  → 27 passed; neighbours:
  `python -B -m pytest tests/test_nrrd_space.py -q -o addopts="" -p no:cacheprovider` →
  20 passed;
  `python -B -m pytest tests/test_image.py -k "nrrd or Nrrd or layered or Layered or declare" -q -o addopts="" -p no:cacheprovider`
  → 59 passed. Commit
  `test(image): pin 4-D layered reads and the 3-D fallback as regression controls`.

## 3. Docs, changelog and final gates

- [x] 3.1 Docs and CHANGELOG: `clarinet/services/image/nrrd_space.py` — in the
  `nrrd_grid_from_header` Warning block, replace the `Image.read_nrrd` sentence with the one
  naming both guarded callers (docstring only; `git diff` must show docstring lines only);
  `clarinet/services/image/CLAUDE.md` — append the arity sentence to the `LayeredSegmentation`
  bullet; `CHANGELOG.md` — insert the #584 bullet as the FIRST bullet under `## Unreleased` →
  `### Fixed`; tick this file's 2.x/3.x boxes and reconcile names in `proposal.md` /
  `design.md`. Verify: `openspec validate layered-reader-arity-guard --strict --no-interactive`
  → exit 0; the three test selections unchanged (27 / 20 / 59 passed); `git diff --check`
  clean; changed files are LF (`grep -IUlr $'\r' <changed files>` prints nothing). Commit
  `docs(image): document the layered reader arity guard`.
- [x] 3.2 Final gates (controller): `make check` from the worktree root (first run builds
  `.venv` —
  background it, never poll), then `git status --short` empty and
  `git diff --name-only origin/main...HEAD` within the change's allowlist; whole-branch review;
  push + PR (`Closes #584`) only after a clean review.
