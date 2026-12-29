## Why

`LayeredSegmentation.read_header` never checks the header's arity. A 3-D NRRD — the job of
`Image.read_nrrd` — fed to the 4-D layered reader escapes with a bare `IndexError` or a numpy
`ValueError` raised from the shared space resolver, or, when `space directions` come without a
`space` field, with a `declare_nrrd_space` hint that does not apply to a wrong-arity header.
A 5-D header is worse: it reads silently as 4-D with its last axis dropped. Found in the
pre-PR review of #585. `Image.read_nrrd` has had the mirror guard — a 3-D reader refusing
4-D input — since #497, so today the failure contract is one-sided.

## What Changes

- `LayeredSegmentation.read_header` (through `_apply_grid_from_header`) checks the header
  arity before any `space` or geometry is resolved: `len(sizes) != 4` raises `ImageReadError`
  whose message names the file and the 3-D reader —
  `"{source}: read_header expects a 4-D (layer, X, Y, Z) header, got a {len(sizes)}-D header (sizes={sizes}). A 3-D volume is read via Image.read_nrrd."`
  The `source` parameter becomes required: it has one caller, which always passes the path.
- The shared resolver (`clarinet/services/image/nrrd_space.py`) gains one Warning sentence in
  its docstring — no executable line — naming both guarded callers.
- `CHANGELOG.md` gains one bullet under `## Unreleased`.

## Capabilities

### Modified Capabilities

- `segmentation-grid-inspection`: adds the mirror of "3-D readers fail loudly on 4-D input" —
  the 4-D layered reader fails loudly on non-4-D input.

## Impact

- `clarinet/services/image/layered_segmentation.py` (the guard, the required `source`),
  `clarinet/services/image/nrrd_space.py` (docstring Warning only),
  `tests/test_layered_segmentation.py`, `clarinet/services/image/CLAUDE.md`, `CHANGELOG.md`.
- No DB schema, HTTP API, dependency or lockfile change.

## Non-Goals

- Resolver code and its slice behaviour (`nrrd_grid_from_header`, `nrrd_space_to_lps`,
  `nrrd_space_transform` are untouched).
- `Image.read_nrrd` — its #497 guard stays as it is.
- The missing-`sizes` `KeyError`: a header without the mandatory `sizes` field leaks a bare
  `KeyError` from both readers — separate issue.
- Name-based `.seg.nrrd` dispatch.
