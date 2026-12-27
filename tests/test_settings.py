"""Unit tests for clarinet.settings."""

import locale
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from clarinet.settings import Settings


@pytest.fixture
def settings_with_password(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Build a fresh Settings with a known password.

    `Settings.settings_customise_sources` drops `init_settings`, so kwargs to
    the constructor are ignored — values must come from env/TOML.
    """
    monkeypatch.setenv("CLARINET_DATABASE_DRIVER", "postgresql+asyncpg")
    monkeypatch.setenv("CLARINET_DATABASE_PASSWORD", "hunter2")
    monkeypatch.setenv("CLARINET_DATABASE_USERNAME", "app")
    monkeypatch.setenv("CLARINET_DATABASE_HOST", "db")
    monkeypatch.setenv("CLARINET_DATABASE_PORT", "5432")
    monkeypatch.setenv("CLARINET_DATABASE_NAME", "clarinet")
    return Settings()


class TestDatabasePasswordSecret:
    """`database_password` must be a SecretStr so dump/repr never leak it."""

    def test_password_is_secret_str(self, settings_with_password: Settings) -> None:
        assert isinstance(settings_with_password.database_password, SecretStr)
        assert settings_with_password.database_password.get_secret_value() == "hunter2"

    def test_repr_masks_password(self, settings_with_password: Settings) -> None:
        assert "hunter2" not in repr(settings_with_password)

    def test_model_dump_masks_password(self, settings_with_password: Settings) -> None:
        assert "hunter2" not in str(settings_with_password.model_dump())

    def test_model_dump_json_masks_password(self, settings_with_password: Settings) -> None:
        assert "hunter2" not in settings_with_password.model_dump_json()

    def test_database_url_still_contains_real_password(
        self, settings_with_password: Settings
    ) -> None:
        """The constructed URL must use the real password — masking is for logs only."""
        assert "hunter2" in settings_with_password.database_url


class TestGetWorkerLogFile:
    """Resolution rules for ``Settings.get_worker_log_file``."""

    @pytest.fixture
    def settings(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
        monkeypatch.setenv("CLARINET_LOG_DIR", str(tmp_path))
        monkeypatch.setenv("CLARINET_LOG_TO_FILE", "true")
        monkeypatch.delenv("CLARINET_WORKER_LOG_FILE", raising=False)
        return Settings()

    def test_default(self, settings: Settings, tmp_path: Path) -> None:
        assert settings.get_worker_log_file() == tmp_path / "clarinet_worker.log"

    def test_relative_setting_resolved_inside_log_dir(
        self, settings: Settings, tmp_path: Path
    ) -> None:
        settings.worker_log_file = "gpu.log"
        assert settings.get_worker_log_file() == tmp_path / "gpu.log"

    def test_absolute_setting_used_as_is(self, settings: Settings, tmp_path: Path) -> None:
        absolute = tmp_path.parent / "abs_worker.log"
        settings.worker_log_file = str(absolute)
        assert settings.get_worker_log_file() == absolute

    def test_override_wins_over_setting(self, settings: Settings, tmp_path: Path) -> None:
        settings.worker_log_file = "from_setting.log"
        result = settings.get_worker_log_file("override.log")
        assert result == tmp_path / "override.log"

    def test_returns_none_when_log_to_file_disabled(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("CLARINET_LOG_DIR", str(tmp_path))
        monkeypatch.setenv("CLARINET_LOG_TO_FILE", "false")
        monkeypatch.setenv("CLARINET_WORKER_LOG_FILE", "anything.log")
        s = Settings()
        assert s.get_worker_log_file() is None
        assert s.get_worker_log_file("override.log") is None

    def test_env_var_picked_up(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """Env var CLARINET_WORKER_LOG_FILE auto-populates the field."""
        monkeypatch.setenv("CLARINET_LOG_DIR", str(tmp_path))
        monkeypatch.setenv("CLARINET_LOG_TO_FILE", "true")
        monkeypatch.setenv("CLARINET_WORKER_LOG_FILE", "from_env.log")
        s = Settings()
        assert s.worker_log_file == "from_env.log"
        assert s.get_worker_log_file() == tmp_path / "from_env.log"


class TestAnonIdPrefixValidator:
    """Settings-level validation for ``anon_id_prefix``.

    Values come through env (CLARINET_ANON_ID_PREFIX) because
    ``settings_customise_sources`` drops ``init_settings`` — kwargs to
    ``Settings(...)`` are ignored.
    """

    def test_default_clarinet_is_valid(self) -> None:
        assert Settings().anon_id_prefix == "CLARINET"

    def test_empty_string_is_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "")
        assert Settings().anon_id_prefix == ""

    def test_alphanumeric_with_separators_is_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "DEMO-NDT-V2")
        assert Settings().anon_id_prefix == "DEMO-NDT-V2"

    def test_rejects_non_ascii(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "кириллица")
        with pytest.raises(ValidationError, match="anon_id_prefix"):
            Settings()

    def test_rejects_whitespace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "has space")
        with pytest.raises(ValidationError, match="anon_id_prefix"):
            Settings()

    def test_rejects_special_chars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "bad.dot")
        with pytest.raises(ValidationError, match="anon_id_prefix"):
            Settings()

    def test_rejects_over_55_chars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "A" * 56)
        with pytest.raises(ValidationError, match="too long"):
            Settings()

    def test_55_chars_exactly_is_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_ID_PREFIX", "A" * 55)
        assert len(Settings().anon_id_prefix) == 55


class TestAnonRetainTagsValidator:
    """Settings-level validation for ``anon_retain_tags``.

    Values come through env (``CLARINET_ANON_RETAIN_TAGS``, a JSON list)
    because ``settings_customise_sources`` drops ``init_settings``.
    """

    def test_default_is_empty_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CLARINET_ANON_RETAIN_TAGS", raising=False)
        assert Settings().anon_retain_tags == []

    def test_env_json_list_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_ANON_RETAIN_TAGS", '["PatientSex", "PatientAge", "PatientBirthDate"]'
        )
        assert Settings().anon_retain_tags == ["PatientSex", "PatientAge", "PatientBirthDate"]

    def test_unknown_entry_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_RETAIN_TAGS", '["PatietSex"]')
        with pytest.raises(ValidationError, match="PatietSex"):
            Settings()

    @pytest.mark.parametrize("entry", ["PatientID", "0008,0018"])
    def test_reserved_entry_rejected(self, monkeypatch: pytest.MonkeyPatch, entry: str) -> None:
        monkeypatch.setenv("CLARINET_ANON_RETAIN_TAGS", f'["{entry}"]')
        with pytest.raises(ValidationError, match=entry):
            Settings()

    def test_private_entry_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_RETAIN_TAGS", '["0019,1001"]')
        with pytest.raises(ValidationError, match="0019,1001"):
            Settings()


class TestAnonDateReplacementValidator:
    """Settings-level validation for ``anon_date_replacement``.

    Values come through env (``CLARINET_ANON_DATE_REPLACEMENT``).
    """

    def test_default_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CLARINET_ANON_DATE_REPLACEMENT", raising=False)
        assert Settings().anon_date_replacement is None

    def test_env_value_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_ANON_DATE_REPLACEMENT", "20250101")
        value = Settings().anon_date_replacement
        assert value == "20250101"
        assert isinstance(value, str)

    @pytest.mark.parametrize("value", ["2025-01-01", "20251301", "202501"])
    def test_invalid_value_rejected(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        monkeypatch.setenv("CLARINET_ANON_DATE_REPLACEMENT", value)
        with pytest.raises(ValidationError, match="anon_date_replacement"):
            Settings()


class TestDiskPathTemplateValidator:
    """Settings-level validation for ``disk_path_template``.

    Pydantic loads value from env, then ``validate_disk_path_template_setting``
    delegates to ``services.common.storage_paths.validate_template`` (the same
    validator used by the migration CLI).
    """

    def test_default_is_valid(self) -> None:
        assert (
            Settings().disk_path_template == "{anon_patient_id}/{anon_study_uid}/{anon_series_uid}"
        )

    def test_modalities_date_template_is_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_DISK_PATH_TEMPLATE",
            "{patient_auto_id}/{study_modalities}_{study_date}/{anon_series_uid}",
        )
        assert (
            Settings().disk_path_template
            == "{patient_auto_id}/{study_modalities}_{study_date}/{anon_series_uid}"
        )

    def test_rejects_unknown_placeholder(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_DISK_PATH_TEMPLATE",
            "{patient_auto_id}/{not_a_field}/{anon_series_uid}",
        )
        with pytest.raises(ValidationError, match="unknown placeholder"):
            Settings()

    def test_rejects_two_segments(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_DISK_PATH_TEMPLATE", "{patient_id}/{study_uid}")
        with pytest.raises(ValidationError, match="exactly 3"):
            Settings()

    def test_rejects_four_segments(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_DISK_PATH_TEMPLATE",
            "{patient_id}/{study_uid}/{series_uid}/extra",
        )
        with pytest.raises(ValidationError, match="exactly 3"):
            Settings()

    def test_rejects_absolute(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_DISK_PATH_TEMPLATE",
            "/{patient_id}/{study_uid}/{series_uid}",
        )
        with pytest.raises(ValidationError, match="relative"):
            Settings()

    def test_rejects_dotdot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "CLARINET_DISK_PATH_TEMPLATE",
            "../{study_uid}/{series_uid}",
        )
        with pytest.raises(ValidationError, match="'\\.\\.'"):
            Settings()


class TestBrowserTitle:
    """`browser_title` controls the SPA <title>; falls back to project_name."""

    def test_falls_back_to_project_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_PROJECT_NAME", "demo_ndt")
        s = Settings()
        assert s.project_title is None
        assert s.browser_title == "demo_ndt"

    def test_explicit_title_overrides_project_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CLARINET_PROJECT_NAME", "demo_ndt")
        monkeypatch.setenv("CLARINET_PROJECT_TITLE", "НИР Дефектоскопия")
        assert Settings().browser_title == "НИР Дефектоскопия"


def test_import_leaves_process_locale_parseable() -> None:
    """Importing clarinet.settings must not touch LC_TIME (#451).

    A setlocale(LC_TIME, "en-US") at import time succeeded on Windows but left
    a value CPython's locale.py cannot parse, so the next getlocale() caller
    in the process (e.g. _strptime on `import pandas`) raised ValueError.
    """
    locale.getlocale(locale.LC_TIME)
