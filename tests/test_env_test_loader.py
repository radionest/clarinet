"""Tests for the .env.test loader in tests/config.py (#671)."""

import os

from tests.config import _load_env_test


def test_load_env_test_strips_inline_comments(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.test"
    env_file.write_text(
        "CLARINET_TEST_SLICER_HOST=localhost   # Slicer runs on the dev machine\n"
        "CLARINET_TEST_PACS_REST_PASS=ab#cd\n"
        'CLARINET_TEST_PG_USER="a # b"\n'
        "CLARINET_TEST_CALLING_AET=CLARINET_TEST\n"
        "CLARINET_TEST_RABBITMQ_USER= # comment only\n"
    )
    for name in (
        "CLARINET_TEST_SLICER_HOST",
        "CLARINET_TEST_PACS_REST_PASS",
        "CLARINET_TEST_PG_USER",
        "CLARINET_TEST_CALLING_AET",
        "CLARINET_TEST_RABBITMQ_USER",
    ):
        monkeypatch.delenv(name, raising=False)

    _load_env_test(env_file)

    assert os.environ["CLARINET_TEST_SLICER_HOST"] == "localhost"
    assert os.environ["CLARINET_TEST_PACS_REST_PASS"] == "ab#cd"
    assert os.environ["CLARINET_TEST_PG_USER"] == "a # b"
    assert os.environ["CLARINET_TEST_CALLING_AET"] == "CLARINET_TEST"
    assert os.environ["CLARINET_TEST_RABBITMQ_USER"] == ""
