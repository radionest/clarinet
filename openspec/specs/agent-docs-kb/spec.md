# agent-docs-kb Specification

## Purpose
The repository's agent-facing documentation has one home: the knowledge base under `docs/kb/`, routed by `AGENTS.md`. It is harness-independent — no per-directory instruction file and no harness-specific rule directory shadows it — and it stays navigable: every relative link resolves to a tracked file, every page scope glob matches tracked files, and the index lists every page.

## Requirements
### Requirement: Agent documentation lives in the knowledge base

The repository's agent-facing documentation SHALL live under `docs/kb/`, and this SHALL be checked whenever `clarinet` is imported from a repository checkout. No tracked text file SHALL contain the string `.claude/rules`, except an explicit allowlist of files that state where `clarinet agent init` installs documentation today.

#### Scenario: A tracked file names the retired rules directory

- **WHEN** a tracked text file outside the allowlist contains the string `.claude/rules`
- **THEN** `tests/test_kb_integrity.py` fails and names that file

#### Scenario: A downstream-delivery fact names the install destination

- **WHEN** an allowlisted file such as `clarinet/utils/agent_scaffold.py` contains the string `.claude/rules`
- **THEN** the guard passes

#### Scenario: The package is imported from an installed wheel

- **WHEN** the tests run against an installed wheel with no repository checkout
- **THEN** the guard is skipped with the reason `repository checkout absent (installed wheel)`

### Requirement: Knowledge base links resolve

Every relative markdown link in `docs/kb/*.md` and `AGENTS.md` SHALL resolve to a tracked file. Fenced code blocks SHALL be out of scope; absolute URLs, `mailto:` targets and fragment-only links SHALL NOT be checked; a `#fragment` SHALL be stripped before the target is resolved.

#### Scenario: A page links to a missing sibling

- **WHEN** a `docs/kb/` page links to `./missing.md` and no such file is tracked
- **THEN** the guard fails and names the page and the link target

#### Scenario: A link carries a fragment

- **WHEN** a page links to `../grid-workflows.md#some-section` and `docs/grid-workflows.md` exists
- **THEN** the guard passes

### Requirement: Page scope globs match tracked files

Every `applies_to:` glob of a `docs/kb/` page SHALL match at least one tracked file, unless the glob names a downstream project directory (a `plan/` or `tasks/` path segment). A page MAY omit `applies_to:`.

#### Scenario: A scoped file is renamed

- **WHEN** a page declares `applies_to: ["clarinet/services/slicer/service.py"]` and that file is no longer tracked
- **THEN** the guard fails and names the page and the glob

#### Scenario: A glob targets a downstream project

- **WHEN** a page declares `applies_to: ["plan/validators/**"]` and no such file is tracked in this repository
- **THEN** the guard passes

### Requirement: The index lists every page

`docs/kb/index.md` SHALL link every page under `docs/kb/` except `index.md` and `log.md`, and SHALL NOT link a `docs/kb/` page that does not exist.

#### Scenario: A page is missing from the index

- **WHEN** `docs/kb/new-page.md` exists and `docs/kb/index.md` does not link it
- **THEN** the guard fails and names the page

#### Scenario: The index links a page that does not exist

- **WHEN** `docs/kb/index.md` links `./gone.md` and no such file exists
- **THEN** the guard fails and names the link

