## ADDED Requirements

### Requirement: No nested instruction files

The repository SHALL track no instruction file outside its root directory: no tracked path SHALL be named `CLAUDE.md` or `AGENTS.md` — names are compared without regard to case, because a case-insensitive checkout resolves `claude.md` as `CLAUDE.md` — except the root `AGENTS.md`, the root `CLAUDE.md` that points at it, and `examples/project_template/.claude/CLAUDE.md`. This SHALL be checked whenever `clarinet` is imported from a repository checkout.

#### Scenario: A nested guide is committed

- **WHEN** a tracked file `clarinet/api/CLAUDE.md` exists
- **THEN** `tests/test_kb_integrity.py` fails and names that file

#### Scenario: A nested file carries the other harness name

- **WHEN** a tracked file `clarinet/api/AGENTS.md` exists
- **THEN** the guard fails and names that file

#### Scenario: A case variant of an instruction file is committed

- **WHEN** a tracked file `clarinet/models/claude.md` exists
- **THEN** the guard fails and names that file

#### Scenario: The root router, its symlink and the project template are the only instruction files

- **WHEN** `AGENTS.md` and `CLAUDE.md` are tracked at the repository root
- **AND** `examples/project_template/.claude/CLAUDE.md` is tracked
- **THEN** the guard passes

#### Scenario: The package is imported from an installed wheel

- **WHEN** the tests run against an installed wheel with no repository checkout
- **THEN** the guard is skipped with the reason `repository checkout absent (installed wheel)`
