import importlib.metadata
import subprocess
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.guards.git_utils import GitRepoError, get_changed_files, get_diff_stats
from saarthi.guards.models import GateVerdict
from saarthi.specs import SpecError, approve_spec, create_spec_bundle, validate_safe_name
from saarthi.sync import SUPPORTED_ADAPTERS, SyncResult, sync_workspace
from saarthi.telemetry.local_sink import MetricsSummary, summarize_metrics


@pytest.mark.parametrize("bad", ["", "   ", ".", "..", "../x", "a/b", "a\\b", ".hidden", "-flag", "bad name"])
def test_validate_safe_name_rejects_unsafe(bad: str) -> None:
    with pytest.raises(SpecError):
        validate_safe_name(bad, label="spec slug")


def test_spec_bundle_and_approve_checks(tmp_path: Path) -> None:
    specs_dir = tmp_path / "specs"
    first = create_spec_bundle(specs_dir, "feat-1", "Feature 1")
    assert (first.created_files, first.existing_files) == (("requirements.md", "spec.md", "plan.md"), ())
    second = create_spec_bundle(specs_dir, "feat-1", "Feature 1")
    assert (second.created_files, second.existing_files) == ((), ("requirements.md", "spec.md", "plan.md"))
    with pytest.raises(SpecError):
        approve_spec(specs_dir, "missing")
    (specs_dir / "no-spec").mkdir()
    with pytest.raises(SpecError):
        approve_spec(specs_dir, "no-spec")


def test_sync_workspace_reports_rendered_and_skipped(tmp_path: Path) -> None:
    assert SUPPORTED_ADAPTERS == ("claude", "gemini", "agy")
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    assert sync_workspace(tmp_path, user_harness_dir=tmp_path / "none") == SyncResult(
        rendered=("claude", "gemini", "agy"), skipped=("codex",)
    )
    assert (tmp_path / ".harness" / ".lock.json").is_file()


def test_git_utils_errors_and_symlink_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(GitRepoError, match="Not a Git repository"):
        get_changed_files(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    with pytest.raises(GitRepoError):
        get_diff_stats(tmp_path)
    (tmp_path / "a.txt").write_text("ok\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@e.com", "commit", "-q", "-m", "i"], cwd=tmp_path, check=True
    )
    (tmp_path / "link.txt").symlink_to(tmp_path / "a.txt")
    assert get_diff_stats(tmp_path) == (1, 0)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(GitRepoError, match="git executable not found"):
        get_changed_files(tmp_path)


def test_summarize_metrics_validates_path_and_schema(tmp_path: Path) -> None:
    assert summarize_metrics(tmp_path / "missing.jsonl") == MetricsSummary(0, 0, 0.0, 0.0, 0.0)
    broken = tmp_path / "broken.jsonl"
    broken.symlink_to(tmp_path / "nope")
    for p in (broken, tmp_path):
        with pytest.raises(OSError):
            summarize_metrics(p)
    bad = tmp_path / "bad.jsonl"
    for ln in (
        "[]",
        '{"passed":true}',
        '{"passed":"y","files_changed":1,"lines_changed":1}',
        '{"passed":true,"files_changed":true,"lines_changed":1}',
    ):
        bad.write_text(ln + "\n", encoding="utf-8")
        with pytest.raises((ValueError, TypeError)):
            summarize_metrics(bad)


runner = CliRunner()


@pytest.mark.parametrize("args", [[], ["spec"], ["skill"], ["hook"]])
def test_cli_groups_show_help_with_no_args(args: list[str]) -> None:
    res = runner.invoke(app, args)
    assert res.exit_code == 0
    assert "Usage:" in res.output
    assert "Missing command" not in res.output


def test_cli_version_command_and_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = f"saarthi {importlib.metadata.version('saarthi')}"
    for args in (["version"], ["--version"], ["-V"]):
        res = runner.invoke(app, args)
        assert res.exit_code == 0 and res.output.strip() == expected
    monkeypatch.setattr(
        importlib.metadata, "version", lambda _: (_ for _ in ()).throw(importlib.metadata.PackageNotFoundError())
    )
    assert runner.invoke(app, ["--version"]).output.strip() == "saarthi 0.1.0"


def test_cli_help_and_output_accuracy(tmp_path: Path) -> None:
    assert "Scaffold custom skills." in runner.invoke(app, ["skill", "--help"]).output
    assert "claude, gemini, agy" in runner.invoke(app, ["sync", "--help"]).output
    init_res = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert init_res.exit_code == 0 and "claude, gemini, agy" in init_res.output and "codex" in init_res.output
    sync_res = runner.invoke(app, ["sync", "--repo", str(tmp_path)])
    assert sync_res.exit_code == 0 and "claude, gemini, agy" in sync_res.output and "codex" in sync_res.output


def test_cli_sync_conflicting_flags_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / ".harness" / "harness.toml"
    save_config(HarnessConfig(), cfg)
    before = cfg.read_text(encoding="utf-8")
    res = runner.invoke(app, ["sync", "--repo", str(tmp_path), "--langsmith", "--local"])
    assert res.exit_code == 2 and "Traceback" not in res.output and cfg.read_text(encoding="utf-8") == before


def test_cli_init_resilience(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / ".harness" / "harness.toml"
    cfg.parent.mkdir(parents=True)
    cfg.symlink_to(tmp_path / "missing.toml")
    r1 = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert r1.exit_code == 1 and "Traceback" not in r1.output
    cfg.unlink()
    cfg.write_text("[broken", encoding="utf-8")
    r2 = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert r2.exit_code == 1 and "Traceback" not in r2.output
    cfg.write_text("[observability]\nmode='bad'\n", encoding="utf-8")
    assert runner.invoke(app, ["init", "--repo", str(tmp_path)]).exit_code == 1
    cfg.unlink()
    monkeypatch.setattr("saarthi.cli.sync_workspace", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    r4 = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert r4.exit_code == 1 and "Traceback" not in r4.output


def test_cli_spec_approve_missing_fails(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    res = runner.invoke(app, ["spec", "approve", "missing", "--repo", str(tmp_path)])
    assert res.exit_code == 1 and "Traceback" not in res.output


def test_cli_spec_and_skill_validation_and_idempotency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    for cmd in (["spec", "new", "-t", "T"], ["skill", "new"]):
        for bad in ("../x", "a/b", ""):
            res = runner.invoke(app, [*cmd, bad, "--repo", str(tmp_path)])
            assert res.exit_code == 1 and "Traceback" not in res.output
    assert "Created" in runner.invoke(app, ["spec", "new", "feat-1", "-t", "F", "--repo", str(tmp_path)]).output
    assert "already exist" in runner.invoke(app, ["spec", "new", "feat-1", "-t", "F", "--repo", str(tmp_path)]).output
    (tmp_path / ".harness" / "specs" / "feat-1" / "plan.md").unlink()
    assert "already existed" in runner.invoke(app, ["spec", "new", "feat-1", "-t", "F", "--repo", str(tmp_path)]).output
    sk1 = runner.invoke(app, ["skill", "new", "my-skill", "--repo", str(tmp_path)])
    assert sk1.exit_code == 0 and "Created" in sk1.output and "[skills]" in sk1.output and "enabled" in sk1.output
    sk2 = runner.invoke(app, ["skill", "new", "my-skill", "--repo", str(tmp_path)])
    assert sk2.exit_code == 0 and "already exists" in sk2.output
    tpl = tmp_path / ".harness" / "skills" / "bad-link" / "SKILL.md.j2"
    tpl.parent.mkdir(parents=True)
    tpl.symlink_to(tmp_path / "missing")
    assert runner.invoke(app, ["skill", "new", "bad-link", "--repo", str(tmp_path)]).exit_code == 1
    assert runner.invoke(app, ["hook", "install", "--repo", str(tmp_path)]).exit_code == 1
    monkeypatch.setattr("saarthi.cli.uninstall_pre_commit_hook", lambda *a, **k: (_ for _ in ()).throw(OSError("e")))
    assert runner.invoke(app, ["hook", "uninstall", "--repo", str(tmp_path)]).exit_code == 1


def test_cli_verify_resilience_and_telemetry_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.invoke(app, ["verify", "--repo", str(tmp_path)]).exit_code == 0
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    r1 = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert r1.exit_code == 1 and isinstance(r1.exception, SystemExit)
    for passed, code in ((True, 0), (False, 2)):
        monkeypatch.setattr(
            "saarthi.cli.run_all_guards",
            lambda *a, p=passed, **k: GateVerdict(passed=p, reason="" if p else "gate fail"),
        )
        monkeypatch.setattr(
            "saarthi.cli.emit_verification_telemetry",
            lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("down")),
        )
        res = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
        assert res.exit_code == code and (res.exception is None or isinstance(res.exception, SystemExit))


def test_cli_stats_resilience(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    m = tmp_path / ".harness" / "metrics.jsonl"
    for payload in ("{bad json", '{"passed": true}', "[]"):
        m.write_text(payload + "\n", encoding="utf-8")
        res = runner.invoke(app, ["stats", "--repo", str(tmp_path)])
        assert res.exit_code == 1 and isinstance(res.exception, SystemExit)


def test_cli_eval_resilience_and_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    assert runner.invoke(app, ["eval", "--repo", str(tmp_path)]).exit_code == 1
    ev = tmp_path / ".harness" / "evals.yaml"
    ev.symlink_to(tmp_path / "missing.yaml")
    assert runner.invoke(app, ["eval", "--repo", str(tmp_path)]).exit_code == 1
    ev.unlink()
    ev.write_text("tasks: [", encoding="utf-8")
    assert runner.invoke(app, ["eval", "--repo", str(tmp_path)]).exit_code == 1
    ev.write_text("tasks: []\n", encoding="utf-8")
    monkeypatch.setattr("saarthi.cli.load_eval_suite", lambda p: SimpleNamespace(tasks=[]))
    for exc in (FileNotFoundError("no agent"), subprocess.TimeoutExpired("cmd", 1), GitRepoError("bad git")):
        monkeypatch.setattr("saarthi.cli.run_eval_suite", lambda *a, e=exc, **k: (_ for _ in ()).throw(e))
        res = runner.invoke(app, ["eval", "--repo", str(tmp_path)])
        assert res.exit_code == 1 and isinstance(res.exception, SystemExit)
    fail_item = SimpleNamespace(
        task_id="t1", duration_ms=1, verdict=GateVerdict(passed=False, reason="token=" + "sk-" + "secret1234567890abcd")
    )
    monkeypatch.setattr(
        "saarthi.cli.run_eval_suite",
        lambda *a, **k: SimpleNamespace(results=[fail_item], passed=0, total=1),
    )
    res_fail = runner.invoke(app, ["eval", "--repo", str(tmp_path)])
    assert res_fail.exit_code == 2 and "sk-secret" not in res_fail.output and "[REDACTED]" in res_fail.output


def test_cli_config_errors_no_traceback(tmp_path: Path) -> None:
    cmds = (["sync"], ["spec", "new", "s", "-t", "T"], ["spec", "approve", "s"], ["stats"], ["eval"])
    for c in cmds:
        r = runner.invoke(app, [*c, "--repo", str(tmp_path)])
        assert r.exit_code == 1 and isinstance(r.exception, SystemExit)
    cfg = tmp_path / ".harness" / "harness.toml"
    cfg.parent.mkdir(parents=True)
    cfg.symlink_to(tmp_path / "missing.toml")
    for c in (*cmds, ["verify"]):
        r = runner.invoke(app, [*c, "--repo", str(tmp_path)])
        assert r.exit_code == 1 and isinstance(r.exception, SystemExit)
    cfg.unlink()
    cfg.write_text("[bad", encoding="utf-8")
    for c in (*cmds, ["verify"]):
        r = runner.invoke(app, [*c, "--repo", str(tmp_path)])
        assert r.exit_code == 1 and isinstance(r.exception, SystemExit)


def test_cli_masks_pii_in_errors_and_warnings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    monkeypatch.setattr(
        "saarthi.cli.run_all_guards",
        lambda *a, **k: GateVerdict(passed=True),
    )
    monkeypatch.setattr(
        "saarthi.cli.emit_verification_telemetry",
        lambda *a, **k: (_ for _ in ()).throw(OSError("leak user@example.com " + "sk-" + "1234567890abcdef1234")),
    )
    res = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert res.exit_code == 0 and "user@example.com" not in res.output and "sk-1234" not in res.output
    assert "[REDACTED]" in res.output
