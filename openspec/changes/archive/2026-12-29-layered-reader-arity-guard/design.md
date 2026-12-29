## Context

`LayeredSegmentation.read_header` (`layered_segmentation.py:190`) hands the header to
`_apply_grid_from_header`, which does `sizes = [int(s) for s in header["sizes"]]` and indexes
`sizes[1..3]`: a 3-D header escapes as `IndexError` / numpy `ValueError` from the shared resolver or as an
inapplicable `declare_nrrd_space` hint; a 5-D header silently reads as 4-D; `Image.read_nrrd` has had the mirror guard since #497 (`image.py:482-486`).

## Goals / Non-Goals

Every non-4-D header raises `ImageReadError` naming the file and `Image.read_nrrd`, before any `space` / geometry resolution; 4-D `(L, X, Y, Z)` reads unchanged. Non-goals: resolver code and its slice behaviour; `Image.read_nrrd`; the missing-`sizes` `KeyError`; name-based `.seg.nrrd` dispatch.

## Decisions

### D1 — exact arity `len(sizes) != 4`

Rejects 1-D, 2-D, 3-D and ≥5-D. A 5-D header is today read silently as 4-D with its last axis
dropped (verified by execution); `== 3` alone would leave that hole open.

### D2 — guard in `_apply_grid_from_header`, right after the `sizes` parse; `source` required

Immediately before `nrrd_grid_from_header(...)`; `source: Path | str` (the `| None = None` default removed: one caller,
always passes `path`). Rejected: the resolver's `where` idiom prefix (`nrrd_space.py:85`); the guard in `read_header` (parses `sizes` twice).

### D3 — message mirrors `Image.read_nrrd` (`image.py:482-486`), verbatim format

`f"{source}: read_header expects a 4-D (layer, X, Y, Z) header, got a {len(sizes)}-D header (sizes={sizes}). A 3-D volume is read via Image.read_nrrd."`

## Risks

A caller that caught `IndexError` around `read_header` now gets `ImageReadError`; none for valid 4-D files.
