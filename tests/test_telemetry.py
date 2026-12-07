import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.guards.models import GateVerdict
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


def test_langsmith_mode_exports_redacted_otlp_payload(tmp_path: Path, monkeypatch: object) -> None:
    cfg = HarnessConfig()
    cfg.observability.mode = "langsmith"
    cfg.observability.langsmith.enabled = True
    cfg.observability.langsmith.project = "saarthi-prod"
    cfg.observability.langsmith.redact_payloads = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_pt_test_secret_key")  # type: ignore[attr-defined]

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
