"""Database migration utilities using Alembic."""

import asyncio
import os
from functools import partial
from logging.config import fileConfig
from pathlib import Path
from textwrap import dedent
from typing import Any, Literal

from alembic import command
from alembic.autogenerate import renderers
from alembic.autogenerate.api import AutogenContext
from alembic.config import Config
from alembic.operations import ops
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from sqlalchemy import DefaultClause, Uuid, create_engine, engine_from_config, pool, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.sql import functions as sql_functions
from sqlalchemy.sql.expression import False_, True_
from sqlmodel import SQLModel

from clarinet.exceptions import MigrationError
from clarinet.settings import settings
from clarinet.utils.db_manager import get_async_database_url
from clarinet.utils.logger import logger


def generate_alembic_ini(project_path: Path | None = None) -> str:
    """Generate alembic.ini content from settings.

    Args:
        project_path: Path to the project directory

    Returns:
        Content for alembic.ini file
    """
    if project_path is None:
        project_path = Path.cwd()

    # Get database URL from settings (sync — Alembic uses synchronous SQLAlchemy)
    db_url = settings.sync_database_url

    # Generate alembic.ini content
    content = dedent(f"""
    # A generic, single database configuration.

    [alembic]
    # path to migration scripts
    script_location = alembic

    # template used to generate migration file names; The default value is %%(rev)s_%%(slug)s
    # Uncomment the line below if you want the files to be prepended with date and time
    # file_template = %%(year)d%%(month).2d%%(day).2d_%%(hour).2d%%(minute).2d-%%(rev)s_%%(slug)s

    # sys.path path, will be prepended to sys.path if present.
    # defaults to the current working directory.
    prepend_sys_path = .

    # timezone to use when rendering the date within the migration file
    # as well as the filename.
    # If specified, requires the python>=3.9 or backports.zoneinfo library.
    # Any required deps can installed by adding `alembic[tz]` to the pip requirements
    # string value is passed to ZoneInfo()
    # leave blank for localtime
    # timezone =

    # max length of characters to apply to the "slug" field
    # truncate_slug_length = 40

    # set to 'true' to run the environment during
    # the 'revision' command, regardless of autogenerate
    # revision_environment = false

    # set to 'true' to allow .pyc and .pyo files without
    # a source .py file to be detected as revisions in the
    # versions/ directory
    # sourceless = false

    # version location specification; This defaults
    # to alembic/versions.  When using multiple version
    # directories, initial revisions must be specified with --version-path.
    # When moving this file between POSIX and Windows, update the separators below.
    # version_locations = %(here)s/bar{os.pathsep}%(here)s/bat{os.pathsep}%(here)s/alembic/versions

    # Valid values for version_path_separator include:
    #
    # version_path_separator = :
    # version_path_separator = ;
    # version_path_separator = space
    # Use os.pathsep (':' on POSIX and ';' on Windows).
    version_path_separator = os
    # path_separator (Alembic >= 1.16) supersedes version_path_separator; both are
    # set so newer Alembic does not warn and older versions keep the legacy key.
    # No inline comment on the value: Alembic validates it strictly and ini
    # inline comments are not stripped.
    path_separator = os

    # set to 'true' to search source files recursively
    # in each "version_locations" directory
    # new in Alembic version 1.10
    # recursive_version_locations = false

    # the output encoding used when revision files
    # are written from script.py.mako
    # output_encoding = utf-8

    sqlalchemy.url = {db_url}


    [post_write_hooks]
    # post_write_hooks defines scripts or Python functions that are run
    # on newly generated revision scripts.  See the documentation for further
    # detail and examples

    # format using "black" - use the console_scripts runner, against the "black" entrypoint
    # hooks = black
    # black.type = console_scripts
    # black.entrypoint = black
    # black.options = -l 79 REVISION_SCRIPT_FILENAME

    # lint with attempts to fix using "ruff" - use the exec runner, execute a binary
    # hooks = ruff
    # ruff.type = exec
    # ruff.executable = %(here)s/.venv/bin/ruff
    # ruff.options = --fix REVISION_SCRIPT_FILENAME

    # Logging configuration
    [loggers]
    keys = root,sqlalchemy,alembic

    [handlers]
    keys = console

    [formatters]
    keys = generic

    [logger_root]
    level = WARN
    handlers = console
    qualname =

    [logger_sqlalchemy]
    level = WARN
    handlers =
    qualname = sqlalchemy.engine

    [logger_alembic]
    level = INFO
    handlers =
    qualname = alembic

    [handler_console]
    class = StreamHandler
    args = (sys.stderr,)
    level = NOTSET
    formatter = generic

    [formatter_generic]
    format = %(levelname)-5.5s [%(name)s] %(message)s
    datefmt = %H:%M:%S
    """)

    return content.strip()


def render_item(
    type_: str,
    obj: object,
    autogen_context: AutogenContext,
) -> str | Literal[False]:
    """Alembic ``render_item`` hook that keeps ``server_default`` dialect-neutral.

    Autogenerate compiles a ``server_default`` with the dialect it is connected
    to: ``sql_expression.false()`` generated on SQLite lands as ``sa.text('0')``,
    which PostgreSQL rejects (#450), and ``func.now()`` generated on PostgreSQL
    lands as ``sa.text('now()')``, which SQLite rejects. ``sa.false()`` /
    ``sa.func.now()`` are compiled by whichever database applies the migration.

    Everything else returns ``False`` (Alembic's own rendering); returning
    ``None`` would silently drop the default.
    """
    if type_ == "server_default" and isinstance(obj, DefaultClause):
        prefix = autogen_context.opts["sqlalchemy_module_prefix"] or ""
        if isinstance(obj.arg, True_):
            return f"{prefix}true()"
        if isinstance(obj.arg, False_):
            return f"{prefix}false()"
        if isinstance(obj.arg, sql_functions.now):
            return f"{prefix}func.now()"
    return False


class _IrreversibleDowngradeOp(ops.MigrateOperation):
    """Rendered as a ``raise`` heading a downgrade that would destroy data."""

    def __init__(self, message: str) -> None:
        self.message = message


@renderers.dispatch_for(_IrreversibleDowngradeOp)
def _render_irreversible_downgrade(
    autogen_context: AutogenContext,  # noqa: ARG001
    op: _IrreversibleDowngradeOp,
) -> str:
    return f"raise NotImplementedError({op.message!r})"


def _refuse_lossy_uuid_downgrade(directives: list[ops.MigrationScript]) -> None:
    """Make a downgrade that turns a ``Uuid`` column into another type raise.

    On a SQLite database created before #655 the user-id columns reflect as
    ``NUMERIC``, so the revision that rebuilds them as ``Uuid`` gets a downgrade
    back to ``NUMERIC`` — and the batch rebuild's ``CAST(col AS NUMERIC)`` keeps
    only each hex UUID's leading numeric prefix. The ops stay below the
    ``raise`` for whoever writes a lossless downgrade by hand.
    """
    for script in directives:
        for downgrade_ops in script.downgrade_ops_list:
            columns = [
                f"{table_ops.table_name}.{op.column_name}"
                for table_ops in downgrade_ops.ops
                if isinstance(table_ops, ops.ModifyTableOps)
                for op in table_ops.ops
                if isinstance(op, ops.AlterColumnOp)
                and isinstance(op.existing_type, Uuid)
                and op.modify_type is not None
                and not isinstance(op.modify_type, Uuid)
            ]
            if columns:
                message = (
                    f"converting {', '.join(columns)} from Uuid may destroy ids - "
                    "a cast to NUMERIC does (#655); write this downgrade by hand"
                )
                downgrade_ops.ops.insert(0, _IrreversibleDowngradeOp(message))


def run_env(**configure_overrides: Any) -> None:
    """Body of every project's ``alembic/env.py`` (a short shim, #655).

    ``env.py`` is written once by ``init-migrations`` and never refreshed, so
    render/compare/batch policy lives here and reaches existing projects with
    the package. Model modules imported before the call are part of the
    autogenerate target — everything on ``SQLModel.metadata`` is.

    ``configure_overrides`` go to ``context.configure`` over the defaults below
    (``include_object``, ``version_table``, …); a project's
    ``process_revision_directives`` runs after the framework's own.
    """
    from alembic import context

    import clarinet.models  # noqa: F401 — registers the framework tables

    config = context.config
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)

    project_directives = configure_overrides.pop("process_revision_directives", None)

    def process_revision_directives(
        context: MigrationContext, revision: object, directives: list[ops.MigrationScript]
    ) -> None:
        _refuse_lossy_uuid_downgrade(directives)
        if project_directives is not None:
            project_directives(context, revision, directives)

    url = config.get_main_option("sqlalchemy.url") or ""
    defaults: dict[str, Any] = {
        "target_metadata": SQLModel.metadata,
        "render_item": render_item,
        # Alembic's default since 1.12; explicit because the #655 UUID fix
        # depends on type comparison.
        "compare_type": True,
        # Batch on every dialect: a revision must apply on both SQLite and
        # PostgreSQL whichever one generated it. PostgreSQL runs plain ALTERs
        # (recreate="auto"); SQLite has no ALTER COLUMN, so it rebuilds the
        # table and copies rows through CAST(col AS <new type>) - safe because
        # the model types are portable (Uuid -> CHAR(32), TEXT affinity).
        "render_as_batch": True,
        "process_revision_directives": process_revision_directives,
    }
    configure = partial(context.configure, **(defaults | configure_overrides))

    # Offline (--sql) mode cannot reflect, so a batch op that rebuilds a SQLite
    # table raises CommandError there unless the revision passes copy_from.
    if context.is_offline_mode():
        configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"})
        with context.begin_transaction():
            context.run_migrations()
        return

    # Never enable PRAGMA foreign_keys on this engine: a batch rebuild DROPs
    # the old table, and SQLite's implicit DELETE would cascade into children.
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


def generate_alembic_env(
    project_path: Path | None = None,  # noqa: ARG001
) -> str:
    """Generate env.py content for Alembic.

    Args:
        project_path: Path to the project directory

    Returns:
        Content for env.py file
    """
    content = dedent('''
    """Alembic environment - the body is clarinet.utils.migrations.run_env().

    It ships with the clarinet package, so env-level fixes arrive on upgrade.
    Import project model modules above the run_env() call to include their
    tables in autogenerate; pass context.configure() options to run_env(...)
    to override its defaults.
    """

    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent.parent))

    from clarinet.utils.migrations import run_env  # noqa: E402

    run_env()
    ''')

    return content.strip()


def get_alembic_config(project_path: Path | None = None) -> Config:
    """Get Alembic configuration.

    Args:
        project_path: Path to the project directory. If None, uses current directory.

    Returns:
        Alembic Config object configured with project settings.
    """
    if project_path is None:
        project_path = Path.cwd()

    alembic_ini = project_path / "alembic.ini"

    if not alembic_ini.exists():
        raise FileNotFoundError(
            f"Alembic configuration not found at {alembic_ini}. "
            f"Run 'clarinet init-migrations' to initialize Alembic for this project."
        )

    config = Config(str(alembic_ini))
    # ConfigParser interpolates %(here)s recursively, including '%' in directory names.
    parser = config.file_config
    parser.set(parser.default_section, "here", parser.defaults()["here"].replace("%", "%%"))
    config.set_main_option("script_location", str(project_path / "alembic").replace("%", "%%"))
    # Set the database URL from settings (sync — Alembic uses synchronous SQLAlchemy)
    config.set_main_option("sqlalchemy.url", settings.sync_database_url)

    return config


def _warn_if_env_outdated(project_path: Path) -> None:
    """Warn when a project's env.py predates :func:`run_env` (#655)."""
    env_py = project_path / "alembic" / "env.py"
    if env_py.exists() and "run_env(" not in env_py.read_text():
        logger.warning(
            f"{env_py} does not call clarinet.utils.migrations.run_env(): it misses the "
            "framework's render/compare/batch settings, so autogenerated migrations may "
            "not apply on the other database dialect. Replace its body — see the "
            "CHANGELOG entry for #655."
        )


def create_migration(
    message: str, autogenerate: bool = True, project_path: Path | None = None
) -> Script | list[Script | None] | None:
    """Create a new migration.

    Args:
        message: Description of the migration
        autogenerate: Whether to auto-generate migration from model changes
        project_path: Path to the project directory

    Returns:
        Path to the created migration file
    """
    config = get_alembic_config(project_path)

    logger.info(f"Creating migration: {message}")

    if autogenerate:
        # Auto-generate migration from model changes
        _warn_if_env_outdated(project_path or Path.cwd())
        revision = command.revision(config, message=message, autogenerate=True)
    else:
        # Create empty migration
        revision = command.revision(config, message=message)

    logger.info(f"Created migration: {revision}")
    return revision


def run_migrations(target: str = "head", project_path: Path | None = None) -> None:
    """Apply database migrations.

    Args:
        target: Migration target (e.g., "head", "+1", "-1", specific revision)
        project_path: Path to the project directory
    """
    config = get_alembic_config(project_path)

    logger.info(f"Running migrations to: {target}")

    if target == "head":
        command.upgrade(config, target)
    elif target.startswith("-"):
        command.downgrade(config, target)
    else:
        command.upgrade(config, target)

    logger.info("Migrations completed successfully")


def get_current_revision(project_path: Path | None = None) -> str | None:
    """Get the current database migration revision.

    Args:
        project_path: Path to the project directory

    Returns:
        Current revision ID or None if no migrations applied
    """
    get_alembic_config(project_path)

    # Create engine to check current revision (sync — needs sync driver URL)
    engine = create_engine(settings.sync_database_url)

    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        current_rev = context.get_current_revision()

    engine.dispose()

    return current_rev


def get_pending_migrations(project_path: Path | None = None) -> list[str]:
    """Get list of pending migrations.

    Args:
        project_path: Path to the project directory

    Returns:
        List of pending migration revision IDs
    """
    config = get_alembic_config(project_path)
    script_dir = ScriptDirectory.from_config(config)

    current = get_current_revision(project_path)
    head = script_dir.get_current_head()

    if current == head:
        return []

    # Get all revisions between current and head
    pending = []
    if not (current and head):
        raise MigrationError
    for revision in script_dir.walk_revisions(head, current):
        if revision.revision != current:
            pending.append(revision.revision)

    return pending


def verify_migrations_applied(project_path: Path | None = None) -> None:
    """Fail-fast check: raise if alembic is misconfigured or out of sync.

    Called from the FastAPI lifespan before any DB access. All production
    projects are initialized via ``clarinet init-migrations``.

    Args:
        project_path: Path to the project directory. Defaults to cwd.

    Raises:
        MigrationError: Four distinct cases, each with an actionable hint:

            1. alembic not initialized in the project —
               ``clarinet init-migrations``
            2. DB has no ``alembic_version`` row while scripts exist —
               ``clarinet db migrate``
            3. DB has a revision but no alembic scripts are present —
               ``clarinet db migrate status`` (state mismatch)
            4. pending migrations exist — ``clarinet db migrate``
    """
    try:
        pending = get_pending_migrations(project_path)
    except FileNotFoundError as exc:
        raise MigrationError(
            "Alembic not initialized in project. Run: clarinet init-migrations"
        ) from exc
    except MigrationError as exc:
        # ``get_pending_migrations`` raises a bare ``MigrationError`` when
        # either ``current`` or ``head`` is None but not both — disambiguate
        # so the operator sees an actionable message for their case.
        config = get_alembic_config(project_path)
        head = ScriptDirectory.from_config(config).get_current_head()
        current = get_current_revision(project_path)
        if head is not None and current is None:
            raise MigrationError(
                "Database has no alembic_version (fresh database). Run: clarinet db migrate"
            ) from exc
        raise MigrationError(
            f"Alembic state mismatch (db current={current!r}, "
            f"scripts head={head!r}). Run: clarinet db migrate status"
        ) from exc

    if pending:
        raise MigrationError(
            f"{len(pending)} pending migration(s): {', '.join(pending)}. Run: clarinet db migrate"
        )


def get_migration_history(
    project_path: Path | None = None,
) -> list[tuple[str, str | set[str], str]]:
    """Get migration history.

    Args:
        project_path: Path to the project directory

    Returns:
        List of tuples (revision_id, branch_labels, message)
    """
    config = get_alembic_config(project_path)
    script_dir = ScriptDirectory.from_config(config)

    history = []
    for revision in script_dir.walk_revisions():
        history.append((revision.revision, revision.branch_labels or "", revision.doc or ""))

    return history


async def run_migrations_async(target: str = "head") -> None:
    """Apply database migrations asynchronously.

    Args:
        target: Migration target (e.g., "head", "+1", "-1", specific revision)
    """
    # Run alembic in subprocess to avoid blocking
    cmd = ["alembic", "upgrade" if not target.startswith("-") else "downgrade", target]

    logger.info(f"Running async migrations to: {target}")

    process = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )

    _stdout, stderr = await process.communicate()

    if process.returncode != 0:
        error_msg = stderr.decode() if stderr else "Unknown error"
        logger.error(f"Migration failed: {error_msg}")
        raise RuntimeError(f"Migration failed: {error_msg}")

    logger.info("Async migrations completed successfully")


async def check_database_initialized() -> bool:
    """Check if database has been initialized with migrations.

    Returns:
        True if alembic_version table exists, False otherwise
    """
    db_url = get_async_database_url()
    engine = create_async_engine(db_url)

    try:
        async with engine.connect() as conn:
            # Check if alembic_version table exists
            if db_url.startswith("sqlite"):
                result = await conn.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'"
                    )
                )
            else:
                result = await conn.execute(text("SELECT to_regclass('alembic_version')"))

            return result.scalar() is not None
    finally:
        await engine.dispose()


async def initialize_database() -> None:
    """Initialize database with migrations if not already done."""
    if not await check_database_initialized():
        logger.info("Database not initialized, running migrations...")
        await run_migrations_async("head")
        logger.info("Database initialized successfully")
    else:
        # Check for pending migrations
        try:
            pending = get_pending_migrations()
            if pending:
                logger.info(f"Found {len(pending)} pending migrations")
                await run_migrations_async("head")
            else:
                logger.info("Database is up to date")
        except FileNotFoundError:
            logger.warning("Alembic not initialized in project, skipping migration check")


def rollback_migration(steps: int = 1, project_path: Path | None = None) -> None:
    """Rollback migrations by specified number of steps.

    Args:
        steps: Number of migrations to rollback
        project_path: Path to the project directory
    """
    config = get_alembic_config(project_path)
    target = f"-{steps}"

    logger.info(f"Rolling back {steps} migration(s)")
    command.downgrade(config, target)
    logger.info("Rollback completed successfully")


def show_migration_sql(
    target: str = "head", offline: bool = False, project_path: Path | None = None
) -> str:
    """Generate SQL for migrations without applying them.

    Args:
        target: Migration target
        offline: Whether to generate offline SQL
        project_path: Path to the project directory

    Returns:
        SQL statements as string
    """
    config = get_alembic_config(project_path)

    if offline:
        # Generate offline SQL
        command.upgrade(config, target, sql=True)
    else:
        # Use online mode to generate SQL
        command.upgrade(config, target, sql=True)

    # Note: The SQL is printed to stdout by Alembic
    return "SQL generated and printed to console"


def init_alembic_in_project(project_path: Path | None = None) -> None:
    """Initialize Alembic in a project.

    Args:
        project_path: Path to the project directory. If None, uses current directory.
    """
    if project_path is None:
        project_path = Path.cwd()

    # Create alembic directory
    alembic_dir = project_path / "alembic"
    alembic_dir.mkdir(exist_ok=True)

    # Create versions directory
    versions_dir = alembic_dir / "versions"
    versions_dir.mkdir(exist_ok=True)

    # Generate and write alembic.ini
    alembic_ini_path = project_path / "alembic.ini"
    if not alembic_ini_path.exists():
        logger.info(f"Creating alembic.ini in {project_path}")
        alembic_ini_content = generate_alembic_ini(project_path)
        alembic_ini_path.write_text(alembic_ini_content)
    else:
        logger.warning(f"alembic.ini already exists in {project_path}")

    # Generate and write env.py
    env_py_path = alembic_dir / "env.py"
    if not env_py_path.exists():
        logger.info(f"Creating env.py in {alembic_dir}")
        env_py_content = generate_alembic_env(project_path)
        env_py_path.write_text(env_py_content)
    else:
        logger.warning(f"env.py already exists in {alembic_dir}")
        _warn_if_env_outdated(project_path)

    # Create script.py.mako
    script_mako_path = alembic_dir / "script.py.mako"
    if not script_mako_path.exists():
        logger.info(f"Creating script.py.mako in {alembic_dir}")
        script_mako_content = '''"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
import sqlmodel
${imports if imports else ""}

# revision identifiers, used by Alembic.
revision: str = ${repr(up_revision)}
down_revision: Union[str, None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
'''
        script_mako_path.write_text(script_mako_content.strip())
    else:
        logger.warning(f"script.py.mako already exists in {alembic_dir}")

    logger.info(f"Alembic initialized successfully in {project_path}")

    # Auto-generate and apply initial migration
    try:
        config = get_alembic_config(project_path)
        revision = command.revision(config, message="initial", autogenerate=True)
        logger.info(f"Created initial migration: {revision}")
        command.upgrade(config, "head")
        logger.info("Applied initial migration")
    except Exception as e:
        logger.error(f"Failed to create initial migration: {e}")
        logger.info('You can create it manually: alembic revision --autogenerate -m "initial"')


# CLI helper functions for common operations
def cli_init() -> None:
    """Initialize Alembic for the current project."""
    init_alembic_in_project()


def cli_create(message: str) -> None:
    """Create a new migration from CLI."""
    try:
        migration_file = create_migration(message, autogenerate=True)
        logger.info(f"Created migration: {migration_file}")
    except Exception as e:
        logger.error(f"Failed to create migration: {e}")
        raise


def cli_upgrade(target: str = "head") -> None:
    """Apply migrations from CLI."""
    try:
        run_migrations(target)
    except Exception as e:
        logger.error(f"Failed to apply migrations: {e}")
        raise


def cli_downgrade(steps: int = 1) -> None:
    """Rollback migrations from CLI."""
    try:
        rollback_migration(steps)
    except Exception as e:
        logger.error(f"Failed to rollback migrations: {e}")
        raise


def cli_current() -> None:
    """Show current migration revision."""
    try:
        current = get_current_revision()
    except FileNotFoundError:
        logger.error("Alembic not initialized. Run 'clarinet init-migrations' first.")
        return
    current = get_current_revision()
    if current:
        logger.info(f"Current revision: {current}")
    else:
        logger.info("No migrations applied yet")


def cli_history() -> None:
    """Show migration history."""
    try:
        history = get_migration_history()
        current = get_current_revision()
    except FileNotFoundError:
        logger.error("Alembic not initialized. Run 'clarinet init-migrations' first.")
        return

    for rev_id, _labels, message in history:
        marker = " (current)" if rev_id == current else ""
        logger.info(f"{rev_id}{marker}: {message}")


def cli_pending() -> None:
    """Show pending migrations.

    Reports alembic state errors (fresh DB without ``alembic_version``,
    script/DB mismatch) as info instead of raising a traceback — this
    command is intended to *describe* state, not abort on anomalies.
    """
    try:
        pending = get_pending_migrations()
    except FileNotFoundError:
        logger.error("Alembic not initialized. Run 'clarinet init-migrations' first.")
        return
    except MigrationError as exc:
        detail = str(exc) or "alembic state mismatch (current or head missing)"
        logger.info(f"Cannot list pending migrations: {detail}")
        return
    if pending:
        logger.info(f"Pending migrations: {', '.join(pending)}")
    else:
        logger.info("No pending migrations")
