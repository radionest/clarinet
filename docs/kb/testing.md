---
applies_to:
  - "tests/**"
---

# Testing Conventions

## Stack

- **pytest** + **pytest-asyncio** for async tests
- Configuration in `tests/conftest.py`
- Run: `make test-fast` (default) — the commands and where the report lands: [Run tests](./test-debugging.md#run-tests); the full target list is in the root `AGENTS.md` → Essential Commands.

## Structure

- `tests/integration/` — integration tests (API endpoints, CRUD)
- `tests/e2e/` — end-to-end tests (auth workflows)
- `tests/schema/` — Schemathesis property-based API schema tests
- `tests/utils/` — test helpers
- Root `tests/` — unit tests (client, file patterns, validation)

## Key Test Files

Test files follow naming convention: `test_{feature}.py` (unit), `integration/test_{feature}.py` (integration).
Major groups: recordflow DSL, pipeline (+ real RabbitMQ), dicomweb cache, config loader/reconciler/TOML sync, parent-child, schema hydration, app startup regression.
E2E: `tests/e2e/test_slicer_pacs_workflow.py` — Slicer ↔ PACS (C-GET/C-MOVE) without mocks. Requires running 3D Slicer + Orthanc PACS. Uses `xdist_group("slicer")`.

## Guidelines

- Mock external dependencies
- Use fixtures (defined in `conftest.py`) for code reuse
- All async tests need `@pytest.mark.asyncio`
- Use `AsyncClient` from httpx2 for API testing
- `pytest.mark.pipeline` marker for tests requiring RabbitMQ (auto-skip when unreachable)

## Auth Fixtures Reference

| Fixture | Auth Level | Source | Used By |
|---------|-----------|--------|---------|
| `client` | superuser (overridden) | `conftest.py` | Most integration + unit tests |
| `unauthenticated_client` | no auth | `conftest.py` | Auth workflow e2e tests |
| `clarinet_client` | real login (cookies) | `conftest.py` | RecordFlow integration, ClarinetClient tests |
| `fresh_client` | session override only | `conftest.py` | Lazy-load regression tests |

### Mock User Helper

Use `create_mock_superuser()` and `create_authenticated_client()` from `tests/conftest.py`
when overriding the `client` fixture in e2e tests:

```python
from tests.conftest import create_authenticated_client, create_mock_superuser


@pytest_asyncio.fixture
async def client(test_session, test_settings) -> AsyncGenerator[AsyncClient]:
    mock_user = await create_mock_superuser(test_session, email="my_test@test.com")
    async for ac in create_authenticated_client(mock_user, test_session, test_settings):
        yield ac
```

`create_mock_superuser` **expunges** the user after `refresh()` — this prevents
`MissingGreenlet` (or `StatementError` wrapping it on sqlite under 2.1) when other fixtures (e.g. `demo_record_types`) call
`session.expire_all()`. Without expunge, accessing `user.is_superuser` in an
endpoint triggers a lazy-load on the expired object in async context.

`create_authenticated_client` (via `setup_auth_overrides`) also overrides
`current_dicomweb_user`. A fixture that sets `app.dependency_overrides` by hand
and hits `/dicom-web` must override it alongside `current_active_user`, or
DICOMweb requests return 401.

## Pitfalls

### MagicMock Auto-Creates Attributes

`MagicMock()` returns a new mock object (truthy) for any attribute access — not `None`.
When production code adds `if record.field is not None`, all mock records in tests
must explicitly set `record_mock.field = None` or the branch will execute unexpectedly.

Prefer `spec=` to constrain mocks:
```python
record_mock = MagicMock(spec=Record)
record_mock.id = 1
record_mock.parent_record_id = None  # explicit — MagicMock default is NOT None
```

### Identity Map Caching

Why: [Pitfalls](./persistence.md#pitfalls) (`expire_on_commit=False` is global).

Fix: call `session.expire_all()` (or `session.expire(entity)`) before re-fetching:
```python
session.add(link)
await session.commit()
session.expire_all()  # clear cached empty collection

result = await session.execute(
    select(Model).options(selectinload(Model.links).selectinload(Link.child))
)
```

Production endpoints get a fresh session per request, but the same rule holds
*within* one request: a mutation that leaves a loaded collection stale is served
as-is by a later `repo.get()` in that session — #567 was exactly that (see
[M2M Link Lifecycle](./repositories.md#m2m-link-lifecycle)).

**Reconciler tests:** calling `reconcile_record_types()` twice in a row (create
then update) leaves stale cached `FileDefinition` attributes — call
`test_session.expire_all()` between the passes.

### `fresh_session` Fixture

Use `fresh_session` (from `conftest.py`) instead of `test_session` when you need to
verify eager loading works correctly. It provides an empty identity map, simulating
production behavior and catching illegal lazy-loads (`MissingGreenlet`, or
`StatementError` wrapping it on sqlite under 2.1) that `test_session` masks.

### Module-level Singletons in Tests

Why: [Lifespan resources must be re-creatable](./architecture.md#lifespan-resources-must-be-re-creatable). Two fixes:
1. `_reset_singletons` fixture — save/restore originals (see `test_app_startup.py:62`)
2. Re-create in shutdown — `_resource = _make_resource()` after shutdown (see `fs.py:shutdown_fs_executor`)

## API Test Patterns

### URL Constants

Use the constants from `tests/utils/urls.py`, never hardcoded URL strings: [API URL Reference for Tests](./api-urls.md).

### Model Factories

| Helper | Module | Mode | Returns | Use for |
|---|---|---|---|---|
| `make_patient(pid, name, auto_id=)` | `factories.py` | sync, no DB | `Patient` | unit tests, in-memory ORM checks |
| `make_study(patient_id, uid=)` | `factories.py` | sync, no DB | `Study` | same |
| `make_series(study_uid, uid=, num=)` | `factories.py` | sync, no DB | `Series` | same |
| `make_user(**kw)` | `factories.py` | sync, no DB | `User` | building auth fixtures, role/permission unit tests |
| `make_record_type(name=, **kw)` | `factories.py` | sync, no DB | `RecordType` | unit tests touching record types |
| `make_record_type_config(name, level=)` | `factories.py` | sync, no DB | `RecordTypeCreate` | reconciler/config tests |
| `seed_record(session, ...)` | `factories.py` | async, commits | `Record` | when a record must exist before the request under test |
| `PatientFactory.create_patient(session, ...)` | `test_helpers.py` | async, commits | `Patient` | integration tests; can also create `Study`/`Series` |
| `RecordFactory.create_record_with_relations(session, *, patient, record_type, ...)` | `test_helpers.py` | async, commits | `RecordRead` | persisted record with eager-loaded relations; mirrors `RecordRepository.get_with_relations()` |
| `UserFactory.create_user(...)` | `test_helpers.py` | async, commits | `User` | persisted user with hashed password |
| `create_mock_superuser(session, email=)` | `conftest.py` | async, commits + expunges | `User` | overriding `client` fixture in e2e/auth tests |
| `create_authenticated_client(user, session, settings)` | `conftest.py` | async generator | `AsyncClient` | drop-in replacement for the `client` fixture |
| `next_auto_id()` | `factories.py` | sync, no DB | `int` | shared counter — `make_patient` and `PatientFactory` both call it; do NOT instantiate `Patient(...)` directly |

#### Recipe: permission test

Downgrade a mock superuser (`user.is_superuser = False` after
`create_mock_superuser`), persist a `Patient` + `RecordType` (sync factories +
manual commit) and a `Record` via
`RecordFactory.create_record_with_relations(session, patient=, record_type=)`,
then assert through `create_authenticated_client(user, ...)` — e.g.
`DELETE /api/admin/records/{id}` → 403. Working examples: grep
`is_superuser = False` in `tests/integration/` (e.g. `test_rbac.py`,
`test_workflow_router.py`).

Mix sync (`make_*`) and async (`*Factory.create_*`) freely — sync factories produce instances you `session.add()` yourself; async factories commit and refresh for you.

### Fixture Hierarchy

`test_engine` (session) → `test_session` (function, DELETE cleanup) → `client` (function, httpx2).
`fresh_session` — clean identity map, simulates production (catches illegal lazy loads).

### Expected Status Codes

Expected status codes per endpoint: [API URL Reference for Tests](./api-urls.md).

## Parallel Test Execution

pytest-xdist: each worker gets its own in-memory SQLite DB (`StaticPool`). Session-scoped engine, data cleaned via `DELETE FROM` after each test.

Service markers: `pipeline` (RabbitMQ, `xdist_group`), `dicom` (PACS, `xdist_group`; seeds its dataset and registers its AET, see below), `slicer` (`xdist_group`). Unreachable services auto-skip — but a reachable broker that rejects the login fails every `pipeline` test with `ACCESS_REFUSED`, and `CLARINET_TEST_REQUIRE_RABBITMQ=1` turns an unreachable broker into a failure too (`tests/utils/rabbitmq.py`). In stage 5 and the PostgreSQL pass, `make test-all-stages` `eval`s `scripts/vm-test-env.sh`, which forces the pipeline VM as PACS and as broker — every `CLARINET_TEST_RABBITMQ_*` (host, standard ports, its `clarinet` admin user read off the VM) plus that switch — whatever the environment or `.env.test` say.

Every DICOM fixture gates on `require_test_pacs()` (`tests/utils/dicom.py`): an absent Orthanc skips, but a 401/403 **fails** — a reachable PACS with wrong credentials must not hide the DICOM suite. `PACS_REST_URL` carries the REST credentials (`CLARINET_TEST_PACS_REST_USER`/`_PASS`, default stock `orthanc:orthanc`), so never print it; print `PACS_HOST`.

The DICOM suite brings its own data. The tests query a `SHIPILOV*` patient; `require_test_pacs()` uploads a synthetic dataset (`tests/utils/pacs_dataset.py`: one MR study for `SHIPILOV^TEST`, one CT study for `PHANTOM^CT`, deterministic UIDs, real pixel data and slice geometry). The upload is idempotent and repeated every session, so an interrupted seeding heals itself; a PACS that holds a `SHIPILOV*` study other than the synthetic one — real data — is never written to. The properties the tests rely on — exactly one SHIPILOV study and it is MR, a CT study elsewhere, loadable volumes — are pinned in `tests/test_pacs_dataset.py`; change the generator and that file together.

The gate also registers the module's calling AET as an Orthanc modality: stock Orthanc answers C-FIND/C-GET from an unknown AET with **zero matches, not an error**, so an unregistered AET looks like an empty PACS. A module with its own AET passes it — `require_test_pacs(reason, calling_aet=CALLING_AET)`. C-MOVE tests skip unless the PACS can connect back; the probe ssh-es to `CLARINET_TEST_PACS_SSH` (default `klara`), and `make test-all-stages` uses `""` (assume reachable) wherever its PACS is the pipeline's own NAT VM: always in stage 5 and the PostgreSQL pass, which force the VM as PACS host, and by default in the slicer stage 5b. Only 5b honours a `CLARINET_TEST_PACS_HOST` set in the environment or in `.env.test` (the environment wins); point it at another PACS and set `CLARINET_TEST_PACS_SSH` to that host's alias yourself.

**Do NOT run multiple `make test-*` targets in parallel.** Different test suites may conflict on DB schema creation, service ports, or shared fixtures. Always run them sequentially (one at a time). `make test-all-stages` also treats `.venv` as immutable once running: it syncs `uv sync --frozen --group e2e` once before Stage 1 and exports `UV_NO_SYNC=1` to every recipe, sub-make, and test script (#826), so do not run `uv sync` or `uv pip install` in that checkout while the pipeline is running.

## Verbosity

Makefile targets use `-q` by default; it lives in Makefile/scripts, NOT in
`pyproject.toml` addopts — so direct `uv run pytest tests/ -v` works without
fighting config (`-v` identifies hanging tests). Inside make targets override
via `PYTEST_ADDOPTS="-v" make test-fast`; file-scoped on PostgreSQL:
`make vm-test-pg FILE="tests/test_services.py -v"`.

## Background and CI

JSON report: `/tmp/clarinet-test-report.json` (written atomically at session end; `scripts/run_tests.sh` deletes it first, so it is absent during a run and after a run killed early — bare `uv run pytest` leaves the previous one in place). `CLARINET_TEST_REPORT=<path>` moves it for `scripts/run_tests.sh` only; bare `uv run pytest` calls, including some pipeline stages, still write the default path. pynetdicom loguru errors at end of output are noise.

## Debugging / Schema Tests

See `docs/kb/test-debugging.md` and `docs/kb/schemathesis.md` (read when editing tests/).
