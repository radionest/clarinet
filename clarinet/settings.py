"""
Configuration settings for Clarinet.

This module provides a settings class for Clarinet, with support for loading
configuration from TOML files and environment variables.
"""

import os
import re
from datetime import date
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)
from taskiq.acks import AcknowledgeType

from clarinet.utils.validators import resolve_anon_retain_tags


class DatabaseDriver(str, Enum):
    """Supported database drivers."""

    SQLITE = "sqlite"
    POSTGRESQL = "postgresql+psycopg2"
    POSTGRESQL_ASYNC = "postgresql+asyncpg"


class QueueConfig(BaseSettings):
    """Configuration for message queue requirements."""

    have_gpu: bool = False
    have_dicom: bool = False
    have_quarto: bool = False

    def has_not(self, conditions: Self) -> bool:
        """Check if the current configuration doesn't meet the specified conditions.

        Args:
            conditions: Another QueueConfig with requirements to check against

        Returns:
            True if any condition is not met, False otherwise
        """
        for cond_name, cond_value in conditions.model_dump(exclude_none=True).items():
            if getattr(self, cond_name) != cond_value:
                return True
        return False


# PBKDF2 parameters for the internal service token derived from admin_password.
# Changing any of these breaks the cross-process contract between API and
# workers — they must be updated on both sides simultaneously, and downstream
# deployments will need to re-derive any cached tokens. Mirrored in the
# acceptance test deploy/test/acceptance/test_service_token.py.
SERVICE_TOKEN_SALT = b"clarinet-internal-service"
SERVICE_TOKEN_PBKDF2_ITERATIONS = 200_000


# maxsize=4 covers the realistic range: production runs with one password,
# tests can rotate through a small number of values per process. The cached
# string already lives in the long-lived Settings singleton, so the cache
# adds no extra plaintext exposure beyond what is already retained.
@lru_cache(maxsize=4)
def _derive_service_token(password: str) -> str:
    import hashlib

    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        SERVICE_TOKEN_SALT,
        iterations=SERVICE_TOKEN_PBKDF2_ITERATIONS,
    ).hex()


class PacsNodeSettings(BaseModel):
    """C-STORE destination for anonymized instances.

    Structurally mirrors ``services.dicom.models.DicomNode``; duplicated
    deliberately — ``services/dicom/__init__.py`` imports settings, so
    settings importing ``services.dicom.models`` would be circular.
    """

    aet: str
    host: str
    port: int


class Settings(BaseSettings):
    """Main settings class for Clarinet.

    This class handles loading configuration from TOML files and environment variables,
    with support for custom settings sources.
    """

    model_config = SettingsConfigDict(
        toml_file=["settings.toml", "settings.custom.toml"],
        env_file=".env",
        env_prefix="CLARINET_",
        extra="ignore",
    )

    # Server settings
    port: int = 8000
    host: str = "127.0.0.1"
    root_url: str = ""
    api_base_url: str = ""
    api_verify_ssl: bool = True
    debug: bool = False
    coerce_null_query_params: bool = True

    # Storage settings
    storage_path: str = str(Path.home() / "clarinet/data")
    storage_path_client: str | None = None
    anon_id_prefix: str = "CLARINET"

    # On-disk path template for working folders + anonymized output.
    # Exactly 3 '/'-separated segments → patient / study / series levels.
    # Supported placeholders are listed in
    # ``clarinet.files._template.SUPPORTED_PLACEHOLDERS``.
    # Default reproduces the legacy hard-coded layout.
    #
    # "Shape" settings — not part of the template itself, but baked into
    # the values its placeholders resolve to:
    #   * anon_id_prefix (every mode — prefixes {anon_patient_id})
    #   * anon_uid_salt
    #   * anon_per_study_patient_id
    #   * anon_per_study_patient_id_hex_length
    # Changing any of these between anonymize and read invalidates resolved
    # disk paths even when ``disk_path_template`` is unchanged. Only template
    # changes are migratable: the ``clarinet anon migrate-paths`` CLI has no
    # notion of the previous shape's values.
    disk_path_template: str = "{anon_patient_id}/{anon_study_uid}/{anon_series_uid}"

    @field_validator("anon_id_prefix")
    @classmethod
    def validate_anon_id_prefix(cls, v: str) -> str:
        """Validate prefix is DICOM-safe and reserves space for the hash suffix.

        The prefix appears in DICOM LO/PN values (PatientID, PatientName) and
        in f-strings like ``f"{prefix}_{auto_id}"``. PACS implementations
        reject non-ASCII silently or substitute characters, breaking
        correlation with previously anonymized studies. Restricting to
        ``[A-Za-z0-9_-]`` avoids portability surprises.

        Length cap (55) reserves 1 underscore + 8-hex hash within the
        64-char DICOM LO limit at the default
        ``anon_per_study_patient_id_hex_length``. Custom hex lengths are
        re-checked at call time by ``compute_per_study_patient_id``.

        Empty string is valid (legacy bare-hash mode for backward compat).
        """
        if v and not re.fullmatch(r"[A-Za-z0-9_-]+", v):
            raise ValueError(f"anon_id_prefix must match [A-Za-z0-9_-]+, got {v!r}")
        if len(v) > 55:
            raise ValueError(
                f"anon_id_prefix too long ({len(v)} chars); max 55 to fit "
                "within DICOM LO (64) alongside '_' + 8-hex hash"
            )
        return v

    @field_validator("storage_path")
    @classmethod
    def resolve_storage_path(cls, v: str) -> str:
        """Resolve relative storage_path to absolute so external tools get correct paths."""
        return str(Path(v).resolve())

    @field_validator("disk_path_template")
    @classmethod
    def validate_disk_path_template_setting(cls, v: str) -> str:
        """Validate the 3-segment disk path template.

        Delegates to ``clarinet.files._template.validate_template`` —
        the same helper the migration CLI uses, so settings-time and
        runtime-supplied templates share rules. Imported from the private leaf
        rather than the package, since it is not among the six names
        ``clarinet.files`` re-exports.
        """
        from clarinet.files._template import validate_template

        return validate_template(v)

    @model_validator(mode="after")
    def _check_dicomweb_external_root(self) -> Self:
        """Require dicomweb_external_root (an absolute path) when backend is 'external'."""
        if self.dicomweb_backend == "external":
            if not self.dicomweb_external_root:
                msg = (
                    "dicomweb_backend='external' requires dicomweb_external_root (e.g. '/pacs-web')"
                )
                raise ValueError(msg)
            if not self.dicomweb_external_root.startswith("/"):
                msg = (
                    "dicomweb_external_root must be an absolute path starting with '/' "
                    "(e.g. '/pacs-web') — it is prefixed with the deploy base path at render time"
                )
                raise ValueError(msg)
        return self

    anon_names_list: str | None = None

    # Frontend settings
    frontend_enabled: bool = True

    # Slicer settings
    slicer_script_paths: list[str] = []
    slicer_port: int = 2016
    slicer_timeout: float = 20.0

    # PACS server settings (used by backend DICOM service for anonymization etc.)
    pacs_host: str = "localhost"
    pacs_port: int = 4242
    pacs_aet: str = "ORTHANC"

    # RabbitMQ settings
    rabbitmq_login: str = "guest"
    rabbitmq_password: str = "guest"
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_exchange: str = "clarinet"
    rabbitmq_management_port: int = 15672
    rabbitmq_management_url: str | None = None
    rabbitmq_management_login: str | None = None
    rabbitmq_management_password: str | None = None
    rabbitmq_max_consumers: int = 0

    # Queue requirements
    have_gpu: bool = False
    have_dicom: bool = False
    have_quarto: bool = False
    have_keras: bool = False
    have_torch: bool = False

    # Database settings
    database_driver: DatabaseDriver = DatabaseDriver.SQLITE
    database_host: str = "localhost"
    database_port: int = 5432
    database_name: str = "clarinet"
    database_username: str = "postgres"
    database_password: SecretStr = SecretStr("postgres")

    # DICOM settings (local node)
    dicom_aet: str = "CLARINET"
    dicom_port: int = 11112
    dicom_ip: str | None = None
    dicom_max_pdu: int = 16384
    # Per process — NOT fleet-wide: the API and each worker install their own
    # cap, so the API plus N workers can hold (N+1) x this many associations.
    dicom_max_concurrent_associations: PositiveInt = 8
    dicom_retrieve_mode: Literal["c-get", "c-get-study", "c-move", "c-move-study"] = "c-get"
    # Which process owns the C-MOVE listener, per process — NOT fleet-wide.
    # None = auto: the API owns one when the retrieve mode is a c-move mode;
    # a worker takes one only when asked (--dicom AET:PORT, or true here).
    # Only one process per host can bind a given port and the PACS routes by
    # AET, so `true` in a shared EnvironmentFile makes every process claim the
    # same port and the second to start crash-loops. Give each its own (AET,
    # port); use false for a process that must not retrieve via C-MOVE at all.
    dicom_scp_enabled: bool | None = None
    dicom_cmove_timeout: float = 300.0  # seconds to wait for SCP to receive instances
    dicom_log_identifiers: bool = False

    # DICOMweb proxy settings
    dicomweb_enabled: bool = True
    dicomweb_cache_ttl_hours: int = 24
    dicomweb_cache_max_size_gb: float = 10.0
    dicomweb_memory_cache_ttl_minutes: int = 30
    dicomweb_memory_cache_max_entries: int = 200
    dicomweb_cache_cleanup_enabled: bool = True
    dicomweb_cache_cleanup_interval: int = 86400  # 24 hours in seconds
    dicomweb_disk_write_concurrency: int = 4  # Max concurrent background disk writes
    # dcm_anon path resolution cache — caps the staleness window of negative
    # entries (series whose dcm_anon dir didn't exist at first lookup) so
    # "first read precedes anonymize" races recover without an API restart.
    dicomweb_dcm_anon_path_cache_max_entries: int = 1000
    dicomweb_dcm_anon_path_cache_ttl_seconds: int = 300

    # --- DICOMweb backend selection (which proxy OHIF talks to) ---
    # "builtin" = in-process proxy router (/dicom-web); "external" = a separate
    # DICOMweb server (e.g. Orthanc) reverse-proxied same-origin by nginx.
    # Drives the OHIF app-config.js dataSources block (clarinet/api/ohif_config.py).
    dicomweb_backend: Literal["builtin", "external"] = "builtin"
    # Same-origin path OHIF uses for QIDO/WADO when backend == "external"
    # (e.g. "/pacs-web"); nginx proxies it to the local DICOMweb server. The
    # deploy base path is prepended at render time. Required when "external".
    dicomweb_external_root: str | None = None
    dicomweb_friendly_name: str = "Clarinet PACS"
    # OHIF capability flags. None -> per-backend default (builtin: False,
    # external: True), resolved in clarinet/api/ohif_config.py.
    dicomweb_qido_supports_include_field: bool | None = None
    dicomweb_supports_fuzzy_matching: bool | None = None
    dicomweb_supports_wildcard: bool | None = None

    # OHIF viewer settings
    ohif_enabled: bool = True
    ohif_default_version: str = "3.12.0"

    @property
    def ohif_path(self) -> Path:
        """Path to OHIF Viewer runtime files."""
        return Path(self.storage_path) / "ohif"

    # Security settings
    secret_key: str = "insecure-change-this-key-in-production"  # For session signing

    # Cross-origin callers allowed to use the API with the session cookie, e.g.
    # ["https://ui.example.org"]. Empty = no CORS at all: the bundled SPA and
    # OHIF are served same-origin and need none.
    cors_origins: list[str] = []

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, v: list[str]) -> list[str]:
        """Refuse origins that are unsafe with credentials, which CORS is mounted with.

        ``"*"`` makes Starlette echo any Origin back, so every site could call
        the API as the logged-in user. ``"null"`` is what sandboxed iframes and
        ``data:`` documents send, so any page can wrap itself into it.
        """
        unsafe = {"*", "null"} & set(v)
        if unsafe:
            raise ValueError(f"cors_origins must list exact origins; not allowed: {sorted(unsafe)}")
        return v

    # Role settings
    extra_roles: list[str] = []
    # Maps a role name to the capabilities it grants (e.g. {"analyst": ["reports"]}).
    # Roles named here are auto-created at startup; capability values are
    # validated against the known vocabulary (clarinet/models/capability.py).
    # Env override: CLARINET_ROLE_CAPABILITIES as JSON.
    role_capabilities: dict[str, list[str]] = {}

    # Admin user settings
    admin_username: str = "admin"
    admin_email: str = "admin@clarinet.ru"
    admin_password: str | None = None  # Required in production
    admin_auto_create: bool = True  # Auto-create admin on initialization
    admin_require_strong_password: bool = False  # Enforce in production

    # Public self-registration (POST /api/auth/register). Off by default: admins
    # create accounts via /api/user. A self-registered account has no roles.
    registration_enabled: bool = False

    # Session settings (KISS - only essentials)
    cookie_name: str = "clarinet_session"
    session_expire_hours: int = 24
    session_sliding_refresh: bool = True  # Auto-extend on activity
    session_absolute_timeout_days: int = 30  # Maximum session age
    session_idle_timeout_minutes: int = 60  # Inactivity timeout

    # Cleanup service settings
    session_cleanup_enabled: bool = True
    session_cleanup_interval: int = 3600  # Run every hour (in seconds)
    session_cleanup_batch_size: int = 1000
    session_cleanup_retention_days: int = 30

    # Session security settings
    session_concurrent_limit: int = 5  # Max sessions per user (0 = unlimited)
    session_ip_check: bool = False  # Validate IP consistency
    session_secure_cookie: bool = True  # HTTPS only in production
    # /dicom-web only: reuse a passed session cookie this long (0 = off). Keep it
    # below the idle timeout: read_token subtracts it from the idle budget (#680)
    session_cache_ttl_seconds: int = 30

    # Failed-auth throttling (login + X-Internal-Token); see api/auth_config.py.
    # Per-IP is looser than per-account: hospital users often share one NAT address.
    login_max_failures_per_account: int = 5
    login_max_failures_per_ip: int = 20
    login_lockout_minutes: int = 15  # 0 = throttling disabled

    # SSE push (single-process in-memory bus; see services/events/bus.py)
    sse_enabled: bool = True
    sse_revalidate_seconds: int = 300  # session re-check interval per connection
    sse_send_queue_size: int = (
        256  # per-connection send queue; overflow -> close stream (slow consumer)
    )

    # Internal service token for ClarinetClient (RecordFlow, pipeline tasks).
    # If empty, auto-derived from admin_password so API and workers share
    # the same token without explicit configuration.
    internal_service_token: SecretStr = SecretStr("")

    # Anonymization settings
    anon_uid_salt: str = "clarinet-anon-salt-change-in-production"
    anon_save_to_disk: bool = True
    anon_send_to_pacs: bool = False
    anon_failure_threshold: float = 0.5  # Max allowed failure ratio (0.0-1.0)
    anon_per_study_patient_id: bool = False  # Use per-study SHA-256 hash as PatientID/PatientName
    anon_per_study_patient_id_hex_length: int = 8  # Hex slice length for per-study hash
    anon_record_type_name: str = "anonymize-study"  # RecordType tracking anonymization
    anon_extra_pacs_nodes: list[
        PacsNodeSettings
    ] = []  # extra C-STORE destinations for anonymized instances
    anon_fail_on_send_error: bool = False  # raise AnonymizationSendError on any C-STORE failure
    anon_retain_tags: list[str] = []  # keywords / GGGG,EEEE kept verbatim on the anonymized copy
    anon_date_replacement: str | None = None  # YYYYMMDD replacing the 00010101 date sentinels

    @field_validator("anon_retain_tags")
    @classmethod
    def validate_anon_retain_tags(cls, v: list[str]) -> list[str]:
        """Reject entries that do not resolve or name a reserved or private tag.

        ``DicomAnonymizer`` runs the same check for programmatic callers; here it
        turns a typo into a startup failure instead of a failed Record per run.
        """
        resolve_anon_retain_tags(v)
        return v

    @field_validator("anon_date_replacement")
    @classmethod
    def validate_anon_date_replacement(cls, v: str | None) -> str | None:
        """Require a real ``YYYYMMDD`` calendar date.

        ``date.fromisoformat`` alone would also accept ``2025-01-01``.
        """
        if v is None:
            return None
        if not re.fullmatch(r"[0-9]{8}", v):
            raise ValueError(f"anon_date_replacement must be a DICOM date YYYYMMDD, got {v!r}")
        try:
            date.fromisoformat(v)
        except ValueError:
            raise ValueError(
                f"anon_date_replacement must be a real calendar date YYYYMMDD, got {v!r}"
            ) from None
        return v

    # C-GET retry settings
    dicom_cget_max_retries: int = 3
    dicom_cget_retry_backoff: float = 2.0

    # Series filter settings
    series_filter_excluded_modalities: list[str] = [
        "SR",
        "KO",
        "PR",
        "DOC",
        "RTDOSE",
        "RTPLAN",
        "RTSTRUCT",
        "REG",
        "FID",
        "RWV",
    ]
    series_filter_min_instance_count: int | None = None
    series_filter_unknown_modality_policy: str = "include"
    series_filter_excluded_descriptions: list[str] = []
    series_filter_on_import: bool = False

    # Config mode settings
    config_mode: Literal["toml", "python"] = "toml"
    config_tasks_path: str = "./tasks/"
    config_delete_orphans: bool = False

    # Config file locations (relative to config_tasks_path)
    config_record_types_file: str = "record_types.py"
    config_files_catalog_file: str = "files_catalog.py"
    config_context_hydrators_file: str = "slicer_hydrators.py"
    config_schema_hydrators_file: str = "schema_hydrators.py"
    config_validators_file: str = "validators.py"

    # Reports settings (custom SQL reports, downloaded as CSV/XLSX by superusers)
    reports_path: str = "./review/"
    reports_query_timeout_seconds: int = 300  # 5 minutes

    # Quarto reports settings (*.qmd rendered to DOCX/PDF in the background)
    quarto_reports_path: str = "./review/"  # *.qmd discovered here (alongside *.sql)
    quarto_render_timeout_seconds: float = 600.0  # 10 minutes (kernel start + render)
    # Conservative default for older glibc targets (e.g. Astra Linux SE 1.7);
    # newer hosts can bump it. Used by `clarinet quarto install`.
    quarto_default_version: str = "1.4.557"
    quarto_executable: str | None = None  # explicit path; None → auto-resolve (install dir, PATH)
    quarto_output_path: str | None = None  # None → {storage_path}/quarto_renders

    # RecordFlow settings
    recordflow_enabled: bool = False  # Enable RecordFlow workflow engine
    recordflow_paths: list[str] = []  # Directories containing *_flow.py files

    # Pipeline settings
    pipeline_enabled: bool = False  # Enable pipeline task queue
    pipeline_result_backend_url: str | None = None  # Redis URL for result backend (optional)
    pipeline_worker_prefetch: int = 10  # Max tasks prefetched per worker
    pipeline_default_timeout: int = 3600  # Default task timeout in seconds
    pipeline_retry_count: int = 3  # Max retries for failed tasks
    pipeline_retry_delay: int = 5  # Initial retry delay (seconds)
    pipeline_retry_max_delay: int = 120  # Max retry delay with backoff
    pipeline_ack_type: AcknowledgeType = AcknowledgeType.WHEN_EXECUTED
    # Gate workers by version fingerprint (queue-name segment); also enables the worker startup diagnostic
    pipeline_version_check_enabled: bool = True

    # Viewer plugin settings (nested dict, configured via [viewers.<name>] in TOML)
    viewers: dict[str, dict[str, Any]] = {}

    # Template settings
    template_dir: str | None = None
    static_dir: str | None = None

    # Logging settings
    log_level: str = "INFO"
    log_to_file: bool = True
    log_dir: str | None = None  # If None, will use {storage_path}/logs
    log_rotation: str = "20 MB"
    log_retention: str = "1 week"
    log_format: str | None = None  # Use default if None
    log_console_level: str | None = None  # If None, uses log_level
    log_serialize: bool = True  # JSON format for file logs
    log_noisy_libraries: list[str] = [
        "pynetdicom",
        "aiormq",  # RabbitMQ frame writer — DEBUG frames dominate worker logs
        "aio_pika",
        "pamqp",
    ]  # Suppress console/file INFO/DEBUG from these (WARNING+ still shown)
    log_silenced_libraries: list[str] = [
        "pydicom",  # VR conformance WARNINGs from non-conformant PACS — unactionable
    ]  # Raise these stdlib loggers to ERROR (drops their WARNING noise too)
    worker_log_file: str | None = (
        None  # Override worker log path; None → "{log_dir}/clarinet_worker.log"
    )

    # Remote logging (Loki-compatible push API)
    log_remote_url: str | None = (
        None  # e.g. https://logs-prod-us-central1.grafana.net/loki/api/v1/push
    )
    log_remote_auth: str | None = None  # Authorization header, e.g. "Basic dXNlcjprZXk="
    log_remote_level: str | None = None  # Min level for remote sink (defaults to log_level)
    log_remote_labels: dict[str, str] = {}  # Extra Loki stream labels

    def model_post_init(self, __context: Any) -> None:
        """Link debug flag to log_level when log_level is not explicitly set."""
        if self.debug and self.log_level == "INFO":
            self.log_level = "DEBUG"
        # Default console to INFO when debug makes file-level DEBUG
        if self.log_console_level is None and self.log_level == "DEBUG":
            self.log_console_level = "INFO"

    # Project branding
    project_name: str = "Clarinet"
    project_description: str = "Imaging Research Framework"
    project_title: str | None = None  # Browser tab <title>; falls back to project_name

    # Project customization
    project_path: Path | None = None
    project_static_path: Path | None = None

    @property
    def browser_title(self) -> str:
        """Title shown in the browser tab. Falls back to ``project_name``."""
        return self.project_title or self.project_name

    @property
    def pipeline_task_namespace(self) -> str:
        """Normalized project name for use as a pipeline task name prefix.

        Converts ``project_name`` to lowercase, replaces spaces and hyphens
        with underscores, and strips non-alphanumeric characters.
        Falls back to ``'clarinet'`` if the result is empty.
        """
        import re

        name = self.project_name.lower().replace(" ", "_").replace("-", "_")
        name = re.sub(r"[^a-z0-9_]", "", name)
        return name or "clarinet"

    def _versioned_queue(self, kind: str) -> str:
        """Queue name with an optional version-fingerprint segment.

        With the gate enabled (default), embeds a short fingerprint of the
        clarinet version + ``plan/`` content so workers on stale code listen on
        different (dead) queues. Lazy import avoids a settings↔fingerprint cycle.
        """
        ns = self.pipeline_task_namespace
        if not self.pipeline_version_check_enabled:
            return f"{ns}.{kind}"
        from clarinet.services.pipeline.fingerprint import queue_version_segment

        return f"{ns}.{queue_version_segment()}.{kind}"

    @property
    def default_queue_name(self) -> str:
        """Project-namespaced default queue name (version-gated)."""
        return self._versioned_queue("default")

    @property
    def gpu_queue_name(self) -> str:
        """Project-namespaced GPU queue name (version-gated)."""
        return self._versioned_queue("gpu")

    @property
    def dicom_queue_name(self) -> str:
        """Project-namespaced DICOM queue name (version-gated)."""
        return self._versioned_queue("dicom")

    @property
    def quarto_queue_name(self) -> str:
        """Project-namespaced Quarto render queue name (version-gated)."""
        return self._versioned_queue("quarto")

    @property
    def dlq_queue_name(self) -> str:
        """Project-namespaced dead letter queue name."""
        return f"{self.pipeline_task_namespace}.dead_letter"

    @property
    def rabbitmq_management_auth(self) -> tuple[str, str]:
        """Credentials for RabbitMQ Management HTTP API.

        Falls back to AMQP credentials when management-specific ones
        are not configured.
        """
        return (
            self.rabbitmq_management_login or self.rabbitmq_login,
            self.rabbitmq_management_password or self.rabbitmq_password,
        )

    @property
    def rabbitmq_management_base_url(self) -> str:
        """Base URL for RabbitMQ Management HTTP API.

        Returns ``rabbitmq_management_url`` if set explicitly (e.g.
        ``https://rmq.example.com:15672``), otherwise constructs
        ``http://{rabbitmq_host}:{rabbitmq_management_port}``.
        """
        if self.rabbitmq_management_url:
            return self.rabbitmq_management_url.rstrip("/")
        return f"http://{self.rabbitmq_host}:{self.rabbitmq_management_port}"

    @property
    def effective_api_base_url(self) -> str:
        """Base URL for internal API client connections.

        When behind a reverse proxy (e.g. nginx with TLS termination),
        set ``api_base_url`` to the external URL so that the internal
        HTTP client receives valid Secure cookies.
        """
        return self.api_base_url or f"http://{self.host}:{self.port}/api"

    @property
    def session_expire_seconds(self) -> int:
        """Get session expiration time in seconds."""
        return self.session_expire_hours * 3600

    @property
    def effective_service_token(self) -> str:
        """Service token for internal API clients (RecordFlow, pipeline).

        Returns the explicit token if configured, otherwise derives one from
        ``admin_password`` so that API and worker processes share the same
        token without extra configuration.
        """
        explicit = self.internal_service_token.get_secret_value()
        if explicit:
            return explicit
        if self.admin_password:
            return _derive_service_token(self.admin_password)
        return ""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Customize the sources for settings.

        Priority order: environment variables, then TOML config files
        """
        return env_settings, dotenv_settings, TomlConfigSettingsSource(settings_cls)

    @property
    def queue_config(self) -> QueueConfig:
        """Get queue requirements configuration."""
        return QueueConfig(
            have_gpu=self.have_gpu,
            have_dicom=self.have_dicom,
            have_quarto=self.have_quarto,
        )

    @property
    def database_url(self) -> str:
        """Get the database URL for SQLAlchemy."""
        if self.database_driver == DatabaseDriver.SQLITE:
            return f"sqlite:///{self.database_name}.db"
        else:
            return f"{self.database_driver.value}://{self.database_username}:{self.database_password.get_secret_value()}@{self.database_host}:{self.database_port}/{self.database_name}"

    @property
    def sync_database_url(self) -> str:
        """Database URL for synchronous operations (Alembic, sync engines).

        Alembic's env.py and migration utilities use synchronous SQLAlchemy,
        so async drivers (asyncpg) must be converted to sync equivalents
        (psycopg2). SQLite is sync-compatible by default and returned as-is.
        """
        url = self.database_url
        if url.startswith("sqlite"):
            return url
        if "postgresql+asyncpg" in url:
            return url.replace("postgresql+asyncpg", "postgresql+psycopg2")
        return url

    def get_template_dir(self) -> str:
        """Get the template directory path."""
        if self.template_dir:
            return self.template_dir
        return os.path.join(os.path.dirname(__file__), "..", "templates")

    def get_static_dir(self) -> str:
        """Get the static files directory path."""
        if self.static_dir:
            return self.static_dir
        return os.path.join(os.path.dirname(__file__), "..", "static")

    def get_log_dir(self) -> Path:
        """Get the log directory path.

        Returns:
            Path to the log directory. Uses log_dir if specified,
            otherwise creates logs directory in storage_path.
        """
        if self.log_dir:
            return Path(self.log_dir)
        return Path(self.storage_path) / "logs"

    def get_worker_log_file(self, override: str | None = None) -> Path | None:
        """Resolve worker log file path.

        Priority: explicit override > settings.worker_log_file > default
        ``clarinet_worker.log``. Absolute paths used as-is; relative paths
        resolved inside :meth:`get_log_dir`. Returns ``None`` when
        ``log_to_file`` is disabled.
        """
        if not self.log_to_file:
            return None
        raw = override or self.worker_log_file or "clarinet_worker.log"
        path = Path(raw)
        return path if path.is_absolute() else self.get_log_dir() / path

    def get_reports_path(self) -> Path:
        """Resolve :attr:`reports_path` to an absolute :class:`Path`.

        Relative paths are anchored to ``project_path`` when set, otherwise
        left as-is and interpreted relative to the current working directory.
        Without this anchoring, the default ``./review/`` would silently miss
        a populated reports folder when the API is started from a different
        directory (e.g. via systemd unit).
        """
        p = Path(self.reports_path)
        if p.is_absolute():
            return p
        if self.project_path is not None:
            return Path(self.project_path) / p
        return p

    def get_quarto_reports_path(self) -> Path:
        """Resolve :attr:`quarto_reports_path` to an absolute :class:`Path`.

        Mirrors :meth:`get_reports_path`: relative paths are anchored to
        ``project_path`` when set, so ``*.qmd`` discovery finds the folder
        regardless of the process working directory (e.g. a systemd unit).
        """
        p = Path(self.quarto_reports_path)
        if p.is_absolute():
            return p
        if self.project_path is not None:
            return Path(self.project_path) / p
        return p

    @property
    def quarto_install_path(self) -> Path:
        """Directory where ``clarinet quarto install`` unpacks the Quarto CLI."""
        return Path(self.storage_path) / "quarto"

    def get_quarto_output_path(self) -> Path:
        """Directory holding rendered Quarto outputs and their status sidecars.

        A relative ``quarto_output_path`` is anchored to ``project_path`` (when
        set) so the API and a worker started from a different working directory
        resolve the same directory. The default lives under the absolute
        ``storage_path``.
        """
        if self.quarto_output_path:
            p = Path(self.quarto_output_path)
            if not p.is_absolute() and self.project_path is not None:
                return Path(self.project_path) / p
            return p
        return Path(self.storage_path) / "quarto_renders"

    @property
    def static_path(self) -> Path:
        """Path to built frontend static files."""
        return Path(__file__).parent / "static"

    @property
    def custom_static_path(self) -> Path | None:
        """Path to project-level static files (favicon, CSS overrides, etc.).

        Resolution order: explicit ``project_static_path`` setting →
        ``<project_path>/static`` → legacy ``CWD/clarinet_custom``.
        """
        if self.project_static_path:
            p = Path(self.project_static_path)
            if p.is_dir():
                return p
        if self.project_path:
            p = Path(self.project_path) / "static"
            if p.is_dir():
                return p
        # Legacy fallback
        custom_path = Path.cwd() / "clarinet_custom"
        return custom_path if custom_path.is_dir() else None

    @property
    def static_directories(self) -> list[Path]:
        """List of static directories in priority order."""
        dirs = []
        if self.custom_static_path:
            dirs.append(self.custom_static_path)
        if self.static_path.exists():
            dirs.append(self.static_path)
        return dirs


@lru_cache
def get_settings() -> Settings:
    """Get the settings instance, with caching.

    Returns:
        Cached Settings instance
    """
    return Settings()


# Create a global settings instance for easy imports
settings = get_settings()
