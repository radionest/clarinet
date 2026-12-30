"""Verify that Alembic can use the generated multiple-directory example."""

import sys
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory

from clarinet.utils.migrations import generate_alembic_ini, get_alembic_config


@pytest.mark.parametrize("dirname", ["project", "project 50% complete"])
def test_version_locations_example(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dirname: str
) -> None:
    monkeypatch.chdir(tmp_path)
    project = tmp_path / dirname
    # Alembic applies prepend_sys_path when loading the script directory.
    monkeypatch.setattr(sys, "path", sys.path.copy())
    (project / "alembic").mkdir(parents=True)
    ini = project / "alembic.ini"
    example = generate_alembic_ini(project)
    ini.write_text(
        example.replace("# version_locations =", "version_locations ="), encoding="utf-8"
    )

    config = get_alembic_config(project)
    assert config.get_main_option("path_separator") == "os"
    assert config.get_main_option("version_path_separator") == "os"
    scripts = ScriptDirectory.from_config(config)
    assert scripts.version_locations is not None
    assert [Path(p) for p in scripts.version_locations] == [
        project / "bar",
        project / "bat",
        project / "alembic" / "versions",
    ]
