import io
import json
import os
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.guards.models import GateVerdict
from saarthi.telemetry.langsmith_sink import (
    DEFAULT_LANGSMITH_ENDPOINT,
    DEFAULT_LANGSMITH_PROJECT,
    MISSING_LANGSMITH_KEY_WARNING,
    build_safe_agent_attributes,
    export_agent_trace_span,
    is_langsmith_enabled,
    resolve_langsmith_settings,
)
from saarthi.telemetry.local_sink import record_local_metric
from saarthi.telemetry.router import emit_verification_telemetry, summarize_metrics

runner = CliRunner()


def test_local_mode_writes_masked_jsonl_and_computes_stats(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    cfg.observability.mode = "local"
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    verdict_pass = GateVerdict(passed=True, files_changed=2, lines_changed=40, spec_slug="obs")
    verdict_fail = GateVerdict(
        passed=False,
        files_changed=3,
        lines_changed=90,
        spec_slug="obs",
        reason="Leaked jane.doe@clinic.org in log",
    )

    emit_verification_telemetry(tmp_path, cfg, verdict_pass, duration_ms=120)
    emit_verification_telemetry(tmp_path, cfg, verdict_fail, duration_ms=180)

    metrics_file = tmp_path / ".harness" / "metrics.jsonl"
    assert metrics_file.exists()
    raw_lines = metrics_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(raw_lines) == 2
    assert "jane.doe@clinic.org" not in raw_lines[1]
    assert "[REDACTED]" in raw_lines[1]

    summary = summarize_metrics(metrics_file)
    assert summary.total_runs == 2
    assert summary.passed_runs == 1
    assert summary.pass_rate == 50.0
    assert summary.avg_lines_changed == 65.0


def test_langsmith_mode_exports_redacted_otlp_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = HarnessConfig()
    cfg.observability.mode = "langsmith"
    cfg.observability.langsmith.enabled = True
    cfg.observability.langsmith.redact_payloads = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_test_secret_key")
    monkeypatch.setenv("LANGSMITH_PROJECT", "saarthi-prod")

    mock_response = MagicMock()
    mock_response.status = 200
    mock_response.__enter__.return_value = mock_response

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        verdict = GateVerdict(
            passed=False,
            files_changed=1,
            lines_changed=12,
            spec_slug="obs",
            reason="secret leak patient@hospital.org",
        )
        emit_verification_telemetry(tmp_path, cfg, verdict, duration_ms=95)

        assert mock_open.called
        req = mock_open.call_args[0][0]
        assert req.full_url == "https://api.smith.langchain.com/otel/v1/traces"
        assert req.headers["X-api-key"] == "lsv2_pt_test_secret_key"
        assert req.headers["Langsmith-project"] == "saarthi-prod"
        body = json.loads(req.data.decode("utf-8"))
        serialized = json.dumps(body)
        assert "patient@hospital.org" not in serialized
        assert "[REDACTED]" in serialized

    for var in ("LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / ".env").write_text(
        "LANGSMITH_API_KEY=dotenv-otlp-key\nLANGSMITH_PROJECT=dotenv-proj\n"
        "LANGSMITH_ENDPOINT=https://dotenv-ls.example.com/otel\n",
        encoding="utf-8",
    )
    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open2:
        emit_verification_telemetry(tmp_path, cfg, GateVerdict(passed=True), duration_ms=25)
        assert mock_open2.called
        req2 = mock_open2.call_args[0][0]
        assert req2.full_url == "https://dotenv-ls.example.com/otel/v1/traces"
        assert req2.headers["X-api-key"] == "dotenv-otlp-key"
        assert req2.headers["Langsmith-project"] == "dotenv-proj"


def test_cli_sync_toggles_langsmith_and_stats_runs(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    (tmp_path / ".harness" / "instructions.md").write_text("# Rules\n", encoding="utf-8")

    res_ls = runner.invoke(app, ["sync", "--langsmith", "--repo", str(tmp_path)])
    assert res_ls.exit_code == 0

    res_stats = runner.invoke(app, ["stats", "--repo", str(tmp_path)])
    assert res_stats.exit_code == 0
    assert "Total verify runs: 0" in res_stats.output


def test_record_local_metric_tags_mode_and_summarizes_mixed_records(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    metrics_path = tmp_path / ".harness" / "metrics.jsonl"
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    # Historical entry without "mode"
    metrics_path.write_text(
        json.dumps({"timestamp": "2026-01-01T00:00:00+00:00", "passed": True, "files_changed": 1, "lines_changed": 10})
        + "\n",
        encoding="utf-8",
    )

    rec_default = record_local_metric(tmp_path, cfg, GateVerdict(passed=True, files_changed=2, lines_changed=20), 50)
    assert rec_default["mode"] == "working_tree"

    rec_staged = record_local_metric(
        tmp_path,
        cfg,
        GateVerdict(passed=False, files_changed=3, lines_changed=30, reason="leak user@example.com"),
        60,
        mode="staged",
    )
    assert rec_staged["mode"] == "staged"
    assert "user@example.com" not in rec_staged["reason"]

    summary = summarize_metrics(metrics_path)
    assert summary.total_runs == 3
    assert summary.passed_runs == 2
    assert summary.avg_files_changed == 2.0
    assert summary.avg_lines_changed == 20.0


def test_emit_verification_telemetry_propagates_mode_to_local_and_langsmith(
    tmp_path: Path, monkeypatch: object
) -> None:
    cfg = HarnessConfig()
    cfg.observability.mode = "dual"
    cfg.observability.langsmith.enabled = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_test_secret_key")  # type: ignore[attr-defined]

    mock_response = MagicMock()
    mock_response.status = 200
    mock_response.__enter__.return_value = mock_response

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        verdict = GateVerdict(passed=False, files_changed=1, lines_changed=5, reason="leak user@example.com")
        emit_verification_telemetry(tmp_path, cfg, verdict, duration_ms=42, mode="staged")

        metrics_lines = (tmp_path / ".harness" / "metrics.jsonl").read_text(encoding="utf-8").splitlines()
        local_record = json.loads(metrics_lines[-1])
        assert local_record["mode"] == "staged"
        assert "user@example.com" not in local_record["reason"]

        req = mock_open.call_args[0][0]
        body = json.loads(req.data.decode("utf-8"))
        attrs = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]
        attr_map = {item["key"]: item["value"]["stringValue"] for item in attrs}
        assert attr_map["saarthi.mode"] == "staged"
        assert "user@example.com" not in json.dumps(body)


def test_resolve_langsmith_settings_precedence_and_no_env_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)

    cfg = HarnessConfig()
    assert is_langsmith_enabled(cfg) is False
    cfg.observability.langsmith.enabled = True
    assert is_langsmith_enabled(cfg) is True

    missing = resolve_langsmith_settings(tmp_path)
    assert (missing.api_key, missing.project, missing.endpoint, missing.source) == (
        "",
        DEFAULT_LANGSMITH_PROJECT,
        DEFAULT_LANGSMITH_ENDPOINT,
        "missing",
    )

    (tmp_path / ".env").write_text(
        "# comment\n\nexport LANGSMITH_API_KEY='dotenv-key-123'\n"
        'LANGSMITH_PROJECT="dotenv-proj" # inline\n'
        "LANGSMITH_ENDPOINT=https://dotenv.example.com/otel\n"
        "UNRELATED_VAR=should-not-leak\n",
        encoding="utf-8",
    )
    from_dotenv = resolve_langsmith_settings(tmp_path)
    assert from_dotenv.api_key == "dotenv-key-123"
    assert from_dotenv.project == "dotenv-proj"
    assert from_dotenv.endpoint == "https://dotenv.example.com/otel"
    assert from_dotenv.source == "dotenv"
    assert "LANGSMITH_API_KEY" not in os.environ
    assert "UNRELATED_VAR" not in os.environ

    monkeypatch.setenv("LANGSMITH_API_KEY", "   ")
    assert resolve_langsmith_settings(tmp_path).source == "dotenv"

    monkeypatch.setenv("LANGSMITH_API_KEY", "env-key-999")
    monkeypatch.setenv("LANGSMITH_PROJECT", "env-proj")
    from_env = resolve_langsmith_settings(tmp_path)
    assert (from_env.api_key, from_env.project, from_env.source) == ("env-key-999", "env-proj", "env")


def test_dotenv_malformed_and_broken_symlink_warn_safely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)

    env_path = tmp_path / ".env"
    env_path.symlink_to(tmp_path / "missing.env")
    broken = resolve_langsmith_settings(tmp_path)
    assert broken.source == "missing" and any("broken symlink" in w for w in broken.warnings)

    env_path.unlink()
    env_path.mkdir()
    non_file = resolve_langsmith_settings(tmp_path)
    assert non_file.source == "missing" and any("not a regular file" in w for w in non_file.warnings)

    env_path.rmdir()
    env_path.write_bytes(b"\xff\xfeBADSECRET\n")
    bad_utf8 = resolve_langsmith_settings(tmp_path)
    assert bad_utf8.source == "missing" and bad_utf8.warnings
    assert all("BADSECRET" not in w for w in bad_utf8.warnings)

    env_path.write_text("NOT_A_VALID_LINE_SECRET_XYZ\n123BAD=secretval\n", encoding="utf-8")
    malformed = resolve_langsmith_settings(tmp_path)
    assert malformed.source == "missing" and malformed.warnings
    assert all("SECRET_XYZ" not in w and "secretval" not in w for w in malformed.warnings)


def test_build_safe_agent_attributes_and_export_agent_trace_span(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = HarnessConfig()
    cfg.observability.langsmith.enabled = True
    payload = {
        "hook_event_name": "Pre Tool/Use",
        "session_id": "raw-session-id-999",
        "tool_name": "Bash",
        "prompt": "Fix user@example.com bug",
        "last_assistant_message": "secret assistant text",
        "transcript_path": "/secret/path/transcript.jsonl",
        "tool_input": {"command": "echo " + "sk-" + "1234567890abcdef1234"},
        "tool_output": "raw output",
    }

    span_name, attrs = build_safe_agent_attributes(cfg, payload, host="Claude")
    assert span_name == "saarthi.agent.Pre_Tool_Use"
    assert attrs["event"] == "Pre_Tool_Use"
    assert attrs["host"] == "claude"
    assert attrs["tool_name"] == "Bash"
    assert len(str(attrs["session_id_hash"])) == 16
    assert "raw-session-id-999" not in json.dumps(attrs)
    assert "user@example.com" not in json.dumps(attrs)
    assert "secret assistant text" not in json.dumps(attrs)
    assert "transcript.jsonl" not in json.dumps(attrs)
    assert "1234567890abcdef" not in json.dumps(attrs)
    assert attrs["payload_keys"] == ",".join(sorted(payload))
    assert attrs["tool_input_keys"] == "command"
    assert attrs["prompt_chars"] == len("Fix user@example.com bug")

    cfg.observability.langsmith.redact_payloads = False
    _, unredacted = build_safe_agent_attributes(cfg, payload, host="claude")
    assert "user@example.com" not in str(unredacted["prompt_preview"])
    assert "1234567890abcdef" not in str(unredacted["tool_input_summary"])
    assert "[REDACTED]" in str(unredacted["prompt_preview"])

    for var in ("LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / ".env").write_text("LANGSMITH_API_KEY=dotenv-agent-key\n", encoding="utf-8")

    mock_response = MagicMock()
    mock_response.status = 200
    mock_response.__enter__.return_value = mock_response
    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        ok = export_agent_trace_span(tmp_path, cfg, payload, host="claude", timeout=2.0)
        assert ok is True
        assert mock_open.call_args.kwargs["timeout"] == 2.0
        req = mock_open.call_args[0][0]
        assert req.headers["X-api-key"] == "dotenv-agent-key"
        body = json.loads(req.data.decode("utf-8"))
        assert body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "saarthi.agent.Pre_Tool_Use"


def test_sync_and_verify_warn_non_blocking_when_key_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    (tmp_path / ".harness" / "instructions.md").write_text("# Rules\n", encoding="utf-8")

    res_sync = runner.invoke(app, ["sync", "--langsmith", "--repo", str(tmp_path)])
    assert res_sync.exit_code == 0
    assert MISSING_LANGSMITH_KEY_WARNING in res_sync.stderr

    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))
    res_verify = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert res_verify.exit_code == 0
    assert MISSING_LANGSMITH_KEY_WARNING in res_verify.stderr


def test_verify_stop_hook_active_skips_without_dotenv_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    cfg = HarnessConfig()
    cfg.observability.langsmith.enabled = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input='{"stop_hook_active": true}')
    assert res.exit_code == 0
    assert "Stop hook already active" in res.stdout
    assert res.stderr == ""


def test_cli_trace_disabled_exits_zero_without_network(tmp_path: Path) -> None:
    with patch("urllib.request.urlopen") as mock_open:
        assert runner.invoke(app, ["trace", "--repo", str(tmp_path)], input="{}").exit_code == 0

        cfg_path = tmp_path / ".harness" / "harness.toml"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.symlink_to(tmp_path / "missing.toml")
        assert runner.invoke(app, ["trace", "--repo", str(tmp_path)], input="{}").exit_code == 0

        cfg_path.unlink()
        cfg_path.write_text("[bad", encoding="utf-8")
        assert runner.invoke(app, ["trace", "--repo", str(tmp_path)], input="{}").exit_code == 0

        save_config(HarnessConfig(), cfg_path)
        assert runner.invoke(app, ["trace", "--repo", str(tmp_path)], input="{}").exit_code == 0
        assert not mock_open.called


def test_cli_trace_resilience_and_gemini_json_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    cfg = HarnessConfig()
    cfg.observability.langsmith.enabled = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    tty_stream = SimpleNamespace(isatty=lambda: True, read=lambda _n: (_ for _ in ()).throw(AssertionError("read")))
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=tty_stream))
    r_tty = runner.invoke(app, ["trace", "--repo", str(tmp_path), "--host", "gemini", "--event", "BeforeAgent"])
    assert r_tty.exit_code == 0 and r_tty.stdout.strip() == "{}"
    assert MISSING_LANGSMITH_KEY_WARNING in r_tty.stderr

    (tmp_path / ".env").write_text("LANGSMITH_API_KEY=dotenv-trace-key\n", encoding="utf-8")
    for bad in (
        "",
        "x" * 65_537,
        '{"email":"alice@example.com","token":"' + "sk-" + 'secret1234567890abcdef"',
        '{"event":"a","event":"b"}',
        '{"val":NaN}',
        "[]",
    ):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            res = runner.invoke(app, ["trace", "--repo", str(tmp_path), "--json-stdout"], input=bad)
        assert res.exit_code == 0 and res.stdout.strip() == "{}"
        assert "alice@example.com" not in res.output and "sk-secret" not in res.output

    bad_utf8 = io.TextIOWrapper(io.BytesIO(b"\xff\xfe"), encoding="utf-8")
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=bad_utf8))
    with patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
        r_bin = runner.invoke(app, ["trace", "--repo", str(tmp_path), "--host", "gemini"])
    assert r_bin.exit_code == 0 and r_bin.stdout.strip() == "{}"

    (tmp_path / ".env").write_text(
        "LANGSMITH_API_KEY=dotenv-trace-key\nLANGSMITH_ENDPOINT=ftp://invalid\n", encoding="utf-8"
    )
    r_scheme = runner.invoke(app, ["trace", "--repo", str(tmp_path), "--host", "claude"], input="{}")
    assert r_scheme.exit_code == 0 and "Warning:" in r_scheme.stderr


def test_cli_trace_emits_redacted_agent_span_from_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    cfg = HarnessConfig()
    cfg.observability.langsmith.enabled = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")
    (tmp_path / ".env").write_text("LANGSMITH_API_KEY=dotenv-live-key\nLANGSMITH_PROJECT=live-proj\n", encoding="utf-8")

    mock_response = MagicMock()
    mock_response.status = 200
    mock_response.__enter__.return_value = mock_response
    payload = json.dumps(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "session_id": "sess-secret-123",
            "tool_input": {"command": "echo " + "sk-" + "secret1234567890abcdef"},
        }
    )
    with patch("urllib.request.urlopen", return_value=mock_response) as mock_open:
        res = runner.invoke(app, ["trace", "--repo", str(tmp_path), "--host", "claude"], input=payload)
    assert res.exit_code == 0 and res.stdout == ""
    assert mock_open.called
    req = mock_open.call_args[0][0]
    assert req.headers["X-api-key"] == "dotenv-live-key"
    assert req.headers["Langsmith-project"] == "live-proj"
    body = json.loads(req.data.decode("utf-8"))
    serialized = json.dumps(body)
    assert body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "saarthi.agent.PostToolUse"
    assert "sess-secret-123" not in serialized and "sk-secret" not in serialized
