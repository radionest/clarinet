"""Unit tests for clarinet.scripting — the @script frame for operational scripts."""

from __future__ import annotations

import io
import sys
from unittest import mock

import click
import pytest
import typer
from typer.testing import CliRunner

from clarinet.scripting import ScriptCtx, Tally, script
from clarinet.settings import settings

runner = CliRunner()

_DRY_RUN_HINT = "DRY-RUN: rerun with --commit to write changes.\n"


def test_tally_counts_and_getitem() -> None:
    tally = Tally()
    tally.count("checked")
    tally.count("checked")
    tally.count("created", 3)
    assert tally["checked"] == 2
    assert tally["created"] == 3
    assert tally["missing"] == 0


def test_tally_fail_records_and_summary() -> None:
    tally = Tally()
    tally.count("checked", 2)
    tally.fail("record 7", "boom")
    lines = tally.summary_lines()
    assert "checked: 2" in lines
    assert "failed: 1" in lines
    assert any("record 7" in line and "boom" in line for line in lines)


def test_tally_empty_summary() -> None:
    assert Tally().summary_lines() == ["failed: 0"]


def test_ctx_defaults() -> None:
    ctx = ScriptCtx()
    assert ctx.commit is False
    assert ctx.limit is None
    assert ctx.yes is False
    assert ctx.api_base is None
    assert isinstance(ctx.tally, Tally)


def test_hit_limit_unset() -> None:
    ctx = ScriptCtx()
    assert not ctx.hit_limit(0)
    assert not ctx.hit_limit(10_000)


def test_hit_limit_boundary() -> None:
    ctx = ScriptCtx(limit=2)
    assert not ctx.hit_limit(1)
    assert ctx.hit_limit(2)
    assert ctx.hit_limit(3)


def test_would_line(capsys) -> None:
    ScriptCtx().would("invalidate record 7")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "[dry-run] would invalidate record 7\n"


def test_confirm_yes_flag_skips_prompt(monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("must not prompt"))
    assert ScriptCtx(yes=True).confirm("proceed?") is True


def test_confirm_non_tty_refuses(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))  # isatty() -> False
    assert ScriptCtx().confirm("proceed?") is False
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "proceed? — refusing without --yes (stdin is not a TTY)\n"


def test_confirm_tty_prompts(monkeypatch) -> None:
    fake_stdin = mock.Mock()
    fake_stdin.isatty.return_value = True
    monkeypatch.setattr(sys, "stdin", fake_stdin)

    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert ScriptCtx().confirm("proceed?") is True

    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert ScriptCtx().confirm("proceed?") is False


class _FakeClient:
    def __init__(self, base_url: str, **kwargs: object) -> None:
        self.base_url = base_url
        self.kwargs = kwargs
        self.client = mock.Mock(is_closed=False)


def test_client_lazy_cached_and_settings_based(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_base_url", "http://from-settings/api")
    with mock.patch("clarinet.client.ClarinetClient", _FakeClient):
        ctx = ScriptCtx()
        first = ctx.client
        assert isinstance(first, _FakeClient)
        assert first.base_url == "http://from-settings/api"
        assert ctx.client is first  # cached


def test_client_api_base_override() -> None:
    with mock.patch("clarinet.client.ClarinetClient", _FakeClient):
        ctx = ScriptCtx(api_base="http://override:9999")
        assert ctx.client.base_url == "http://override:9999"


def test_client_passes_token_and_ssl(monkeypatch) -> None:
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "api_base_url", "http://x/api")
    monkeypatch.setattr(settings, "api_verify_ssl", False)
    monkeypatch.setattr(settings, "internal_service_token", SecretStr("tok-123"))
    with mock.patch("clarinet.client.ClarinetClient", _FakeClient):
        ctx = ScriptCtx()
        assert ctx.client.kwargs == {"service_token": "tok-123", "verify_ssl": False}


def test_no_client_when_untouched() -> None:
    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("ClarinetClient must not be constructed")

    with mock.patch("clarinet.client.ClarinetClient", _boom):
        ctx = ScriptCtx()
        ctx.tally.count("checked")
        assert ctx.hit_limit(5) is False
        # reaching here without AssertionError = no construction happened


def test_client_recreated_after_close(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_base_url", "http://x/api")
    with mock.patch("clarinet.client.ClarinetClient", _FakeClient):
        ctx = ScriptCtx()
        first = ctx.client
        assert ctx.client is first
        first.client.is_closed = True
        second = ctx.client
    assert second is not first
    assert isinstance(second, _FakeClient)


def test_custom_option_passthrough() -> None:
    seen: dict[str, object] = {}

    @script()
    async def main(ctx: ScriptCtx, series: str | None = None) -> None:
        """Sample framed script."""
        seen["commit"] = ctx.commit
        seen["series"] = series

    result = runner.invoke(main.app, ["--series", "1.2.3"])
    assert result.exit_code == 0
    assert seen == {"commit": False, "series": "1.2.3"}


def test_standard_options_reach_ctx() -> None:
    seen: dict[str, object] = {}

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        seen.update(commit=ctx.commit, limit=ctx.limit, yes=ctx.yes, api_base=ctx.api_base)

    result = runner.invoke(
        main.app, ["--commit", "--limit", "5", "--yes", "--api-base", "http://x"]
    )
    assert result.exit_code == 0
    assert seen == {"commit": True, "limit": 5, "yes": True, "api_base": "http://x"}


def test_limit_zero_rejected() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""

    result = runner.invoke(main.app, ["--limit", "0"])
    assert result.exit_code != 0
    # CI (GITHUB_ACTIONS) makes typer render usage errors with ANSI styling
    # interleaved inside option names — compare against the unstyled text.
    assert "--limit" in click.unstyle(result.output)


def test_positional_argument_supported() -> None:
    seen: dict[str, object] = {}

    @script()
    async def main(ctx: ScriptCtx, xlsx: str) -> None:
        """With a required positional argument."""
        seen["xlsx"] = xlsx

    result = runner.invoke(main.app, ["cohort.xlsx"])
    assert result.exit_code == 0
    assert seen["xlsx"] == "cohort.xlsx"


def test_collision_raises_at_decoration_time() -> None:
    with pytest.raises(TypeError, match="commit"):

        @script()
        async def main(ctx: ScriptCtx, commit: bool = False) -> None:
            """Colliding parameter."""


def test_first_param_must_be_ctx() -> None:
    with pytest.raises(TypeError, match="ctx"):

        @script()
        async def main(series: str) -> None:
            """Missing ctx."""


def test_var_kwargs_rejected() -> None:
    with pytest.raises(TypeError, match="kwargs"):

        @script()
        async def main(ctx: ScriptCtx, **kwargs: str) -> None:
            """Var kwargs unsupported."""


def test_sync_function_rejected() -> None:
    with pytest.raises(TypeError, match="async"):

        @script()
        def main(ctx: ScriptCtx) -> None:  # type: ignore[arg-type]
            """Sync body unsupported."""


def test_var_args_rejected() -> None:
    with pytest.raises(TypeError, match="args"):

        @script()
        async def main(ctx: ScriptCtx, *records: str) -> None:
            """Var args unsupported."""


def test_positional_only_rejected() -> None:
    with pytest.raises(TypeError, match="positional-only"):

        @script()
        async def main(ctx: ScriptCtx, xlsx: str, /) -> None:
            """Positional-only unsupported."""


def test_entry_is_callable_and_exposes_app() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""

    assert callable(main)
    assert isinstance(main.app, typer.Typer)


def test_summary_and_dry_run_hint() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.tally.count("checked", 3)
        ctx.would("invalidate record 7")

    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert "[dry-run] would invalidate record 7" in result.output
    assert "checked: 3" in result.output
    assert "rerun with --commit" in result.output


def test_commit_run_has_no_hint() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.tally.count("created")

    result = runner.invoke(main.app, ["--commit"])
    assert result.exit_code == 0
    assert "created: 1" in result.output
    assert "rerun with --commit" not in result.output


def test_failures_exit_one() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.tally.fail("record 7", "API 500")

    result = runner.invoke(main.app, [])
    assert result.exit_code == 1
    assert "failed: 1" in result.output
    assert "record 7: API 500" in result.output


def test_uncaught_exception_propagates() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        raise RuntimeError("boom")

    result = runner.invoke(main.app, [])
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    assert "rerun with --commit" not in result.output  # no clean summary after a crash


def test_help_contract() -> None:
    @script()
    async def main(ctx: ScriptCtx, series: str | None = None) -> None:
        """Backfill sample for help test."""

    result = runner.invoke(main.app, ["--help"])
    assert result.exit_code == 0
    # Styled rendering (rich, forced under GITHUB_ACTIONS/TERM) interleaves
    # ANSI codes inside option names — assert on the unstyled text.
    plain = click.unstyle(result.output)
    assert "Backfill sample for help test" in plain
    for opt in ("--commit", "--limit", "--yes", "--api-base", "--series"):
        assert opt in plain
    assert "token" not in plain.lower()


def test_framed_run_never_builds_client_unasked() -> None:
    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("ClarinetClient must not be constructed")

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Filesystem-only script."""
        ctx.tally.count("checked")

    with mock.patch("clarinet.client.ClarinetClient", _boom):
        result = runner.invoke(main.app, [])
    assert result.exit_code == 0


def test_acceptance_dry_run_vs_commit() -> None:
    """End-to-end shape of a real backfill: iterate, gate writes, tally, limit."""
    written: list[int] = []

    @script()
    async def backfill(ctx: ScriptCtx, prefix: str = "rec") -> None:
        """Create missing reviews."""
        for record_id in (1, 2, 3, 4):
            if ctx.hit_limit(ctx.tally["created"]):
                break
            if not ctx.commit:
                ctx.would(f"create review for {prefix}-{record_id}")
                ctx.tally.count("created")
                continue
            written.append(record_id)
            ctx.tally.count("created")

    dry = runner.invoke(backfill.app, ["--limit", "2"])
    assert dry.exit_code == 0
    assert written == []
    assert dry.output.count("[dry-run] would") == 2
    assert "created: 2" in dry.output

    real = runner.invoke(backfill.app, ["--commit"])
    assert real.exit_code == 0
    assert written == [1, 2, 3, 4]
    assert "created: 4" in real.output
    assert "rerun with --commit" not in real.output


def test_entry_call_runs_app(monkeypatch, capsys) -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.tally.count("checked")

    monkeypatch.setattr(sys, "argv", ["main"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "\nchecked: 1\nfailed: 0\n" + _DRY_RUN_HINT


def test_body_stdout_is_not_polluted_by_summary() -> None:
    """#722: a framed script's stdout stays exactly what the body wrote."""

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Roster-like export."""
        typer.echo("1.2.3\n4.5.6\n", nl=False)
        ctx.tally.count("studies", 2)

    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert result.stdout == "1.2.3\n4.5.6\n"
    assert result.stderr == "\nstudies: 2\nfailed: 0\n" + _DRY_RUN_HINT


def test_dry_run_leaves_stdout_empty() -> None:
    """Would-lines and the epilogue share stderr; stdout stays empty."""

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.would("invalidate record 7")
        ctx.tally.count("checked", 3)

    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert result.stdout == ""
    assert result.stderr == (
        "[dry-run] would invalidate record 7\n\nchecked: 3\nfailed: 0\n" + _DRY_RUN_HINT
    )


def test_report_lines_and_would_line_split_streams() -> None:
    """A report-emitting script in dry-run: report on stdout, would-line on stderr."""

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Evaluation report."""
        typer.echo("candidate  voxels  recall")
        typer.echo("composed   12034    0.91")
        ctx.would("write the composed candidate to /tmp/x.nii")
        ctx.tally.count("candidates", 1)

    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert result.stdout == "candidate  voxels  recall\ncomposed   12034    0.91\n"
    assert result.stderr == (
        "[dry-run] would write the composed candidate to /tmp/x.nii\n\ncandidates: 1\nfailed: 0\n"
        + _DRY_RUN_HINT
    )


def test_refusal_notice_shares_stderr_with_summary() -> None:
    """Non-interactive run without --yes: the refusal never enters the data stream."""

    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Roster-like export with a gated destructive step."""
        typer.echo("1.2.3\n4.5.6\n", nl=False)
        released = ctx.confirm("Release 2 series to RTK?")
        ctx.tally.count("studies", 2)
        assert released is False

    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert result.stdout == "1.2.3\n4.5.6\n"
    assert result.stderr == (
        "Release 2 series to RTK? — refusing without --yes (stdin is not a TTY)\n"
        "\nstudies: 2\nfailed: 0\n" + _DRY_RUN_HINT
    )


def test_failure_listing_arrives_on_stderr() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Sample."""
        ctx.tally.fail("record 7", "API 500")

    result = runner.invoke(main.app, [])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == "\nfailed: 1\n  record 7: API 500\n" + _DRY_RUN_HINT


def test_commit_run_summary_on_stderr_without_hint() -> None:
    @script()
    async def main(ctx: ScriptCtx) -> None:
        """Roster-like export."""
        typer.echo("1.2.3\n4.5.6\n", nl=False)
        ctx.tally.count("studies", 2)

    result = runner.invoke(main.app, ["--commit"])
    assert result.exit_code == 0
    assert result.stdout == "1.2.3\n4.5.6\n"
    assert result.stderr == "\nstudies: 2\nfailed: 0\n"
