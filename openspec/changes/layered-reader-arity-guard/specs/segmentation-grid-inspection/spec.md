## ADDED Requirements

### Requirement: 4-D reader fails loudly on non-4-D input

`LayeredSegmentation.read_header` SHALL raise `ImageReadError` when the NRRD header's `sizes`
does not have exactly four entries, before any `space` or geometry is resolved, and the
message SHALL name the file and the 3-D reader (`Image.read_nrrd`).

#### Scenario: 3-D NRRD through the 4-D reader
- **WHEN** `LayeredSegmentation.read_header` is called on a 3-D NRRD that carries `space directions` or `spacings`
- **THEN** it SHALL raise `ImageReadError` naming the file and `Image.read_nrrd`
- **AND** it SHALL NOT raise `IndexError` or `ValueError`

#### Scenario: arity is checked before the space rule
- **WHEN** `LayeredSegmentation.read_header` is called on a 3-D NRRD whose `space directions` come without a `space` field
- **THEN** it SHALL raise the arity `ImageReadError`
- **AND** it SHALL NOT suggest `declare_nrrd_space`

#### Scenario: header with more than four axes
- **WHEN** `LayeredSegmentation.read_header` is called on a 5-D NRRD
- **THEN** it SHALL raise `ImageReadError`
- **AND** it SHALL NOT return a grid with the last axis dropped

#### Scenario: 4-D layered header still reads
- **WHEN** `LayeredSegmentation.read_header` is called on a 4-D `(L, X, Y, Z)` header — with `space directions`, with `spacings`, or without geometry
- **THEN** it SHALL return the spatial `(X, Y, Z)` grid unchanged
