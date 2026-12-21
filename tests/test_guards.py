import subprocess
from pathlib import Path

import pytest

from saarthi.config import CommandProfile, HarnessConfig, SecurityConfig
from saarthi.guards.git_utils import (
    GitRepoError,
    StagedChange,
    ensure_git_repo,
    get_staged_changes,
    get_staged_diff_stats,
    get_staged_files,
    matches_any,
    read_staged_blob,
)
from saarthi.guards.privacy_guard import check_gitignore_coverage, check_privacy_and_logs
from saarthi.guards.runner import run_all_guards
from saarthi.specs import approve_spec, create_spec_bundle, has_dirty_draft_bundle


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_blocks_code_edits_without_approved_spec(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)

    cfg = HarnessConfig()
    verdict = run_all_guards(tmp_path, cfg)
    assert verdict.passed is False
    assert "approved spec" in verdict.reason.lower()


def test_blocks_undeclared_file_edits_and_pii_log_leaks(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="intake", title="Patient Intake")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `allowed.py`\n",
        encoding="utf-8",
    )
    approve_spec(specs_dir, "intake")

    # 1. Touching an undeclared file fails spec scope
    (tmp_path / "forbidden.py").write_text("y = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "forbidden.py"], cwd=tmp_path, check=True)
    verdict = run_all_guards(tmp_path, HarnessConfig())
    assert verdict.passed is False
    assert "forbidden.py" in verdict.reason

    # 2. Touching declared file with raw PII in logger fails AST privacy guard
    subprocess.run(["git", "reset", "--hard"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "allowed.py").write_text(
        "import logging\nlogger = logging.getLogger(__name__)\n"
        "def f(patient_id: str) -> None:\n    logger.info('Handling %s', patient_id)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "allowed.py"], cwd=tmp_path, check=True)
    verdict_pii = run_all_guards(tmp_path, HarnessConfig())
    assert verdict_pii.passed is False
    assert "patient_id" in verdict_pii.reason


def test_excludes_markdown_and_lockfiles_from_diff_budget_but_scans_for_secrets(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_files = 1
    cfg.skills.minimal_diff.max_lines = 10

    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="pokedex", title="Pokedex")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `src/app.py`\n",
        encoding="utf-8",
    )
    approve_spec(specs_dir, "pokedex")

    # Stage baseline files so `git diff --numstat HEAD` measures subsequent modifications
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text("# Notes\n", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add docs and lockfile"], cwd=tmp_path, check=True, capture_output=True)

    # Modify requirements, spec, plan, docs/*.md, and package-lock.json with 500+ lines
    huge_text = "\n".join(f"Line {i}" for i in range(200))
    bundle.requirements.write_text(f"---\nstatus: approved\n---\n{huge_text}\n", encoding="utf-8")
    bundle.plan.write_text(f"---\nstatus: approved\n---\n{huge_text}\n", encoding="utf-8")
    (tmp_path / "docs" / "notes.md").write_text(f"# Notes\n{huge_text}\n", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(f"{{\n{huge_text}\n}}\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, cfg)
    assert verdict.passed is True
    assert verdict.files_changed == 0
    assert verdict.lines_changed == 0

    # Ensure secrets pasted into Markdown files are still blocked by the privacy gate
    (tmp_path / "docs" / "notes.md").write_text("Leaked key: sk-" + "1234567890abcdef123456\n", encoding="utf-8")
    verdict_secret = run_all_guards(tmp_path, cfg)
    assert verdict_secret.passed is False
    assert "privacy-gate" in verdict_secret.reason.lower()


def test_ensure_git_repo_raises_outside_git(tmp_path: Path) -> None:
    with pytest.raises(GitRepoError):
        ensure_git_repo(tmp_path)


def test_matches_any_handles_recursive_globs_and_prefixes() -> None:
    assert matches_any(".env", [".env*"]) is True
    assert matches_any("sub/.env.local", ["**/.env*"]) is True
    assert matches_any("secrets/key.txt", ["**/secrets/**"]) is True
    assert matches_any("a/secrets/key.txt", ["**/secrets/**"]) is True
    assert matches_any("certs/dev.pem", ["**/*.pem"]) is True
    assert matches_any("dev.pem", ["**/*.pem"]) is True
    assert matches_any("docs/readme.md", ["docs/"]) is True
    assert matches_any("src/app.py", ["**/*.pem", "**/secrets/**"]) is False


def test_staged_changes_unborn_head_renames_deletions_binary_and_blobs(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=tmp_path, check=True)

    # Unborn HEAD: stage file with spaces and an untracked/unstaged file
    (tmp_path / "hello world.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (tmp_path / "untracked.py").write_text("z = 9\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello world.py"], cwd=tmp_path, check=True)

    changes = get_staged_changes(tmp_path)
    assert changes == [StagedChange(path="hello world.py", status="A", old_path=None)]
    assert get_staged_files(tmp_path) == ["hello world.py"]
    assert get_staged_diff_stats(tmp_path) == (1, 2)

    # Partial staging: modify working tree without re-staging
    (tmp_path / "hello world.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    assert read_staged_blob(tmp_path, "hello world.py") == b"a = 1\nb = 2\n"

    # Commit baseline, then test rename, deletion, binary file, and exclusions
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "old.py").write_text("line1\nline2\n", encoding="utf-8")
    (tmp_path / "remove_me.py").write_text("gone = True\n", encoding="utf-8")
    subprocess.run(["git", "add", "old.py", "remove_me.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True)

    subprocess.run(["git", "mv", "old.py", "new.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "rm", "remove_me.py"], cwd=tmp_path, check=True)
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\xff")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("doc1\ndoc2\ndoc3\n", encoding="utf-8")
    subprocess.run(["git", "add", "blob.bin", "docs/guide.md"], cwd=tmp_path, check=True)

    changes2 = get_staged_changes(tmp_path)
    by_path = {c.path: c for c in changes2}
    assert by_path["new.py"] == StagedChange(path="new.py", status="R", old_path="old.py")
    assert by_path["remove_me.py"] == StagedChange(path="remove_me.py", status="D", old_path=None)
    assert by_path["blob.bin"] == StagedChange(path="blob.bin", status="A", old_path=None)
    assert read_staged_blob(tmp_path, "remove_me.py") is None
    assert read_staged_blob(tmp_path, "blob.bin") == b"\x00\x01\xff"

    files_cnt, lines_cnt = get_staged_diff_stats(tmp_path, exclude_patterns=["docs/**"])
    # new.py (rename: 0 lines), remove_me.py (1 deleted line), blob.bin (binary: 0 lines); docs/guide.md excluded
    assert files_cnt == 3
    assert lines_cnt == 1


def test_staged_privacy_partial_staging_and_redacted_reasons(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    secret_val = "sk-" + "1234567890abcdef123456"
    target = tmp_path / "service.py"
    target.write_text("TOKEN = 'safe'\n", encoding="utf-8")
    subprocess.run(["git", "add", "service.py"], cwd=tmp_path, check=True)

    # Unstaged secret in working tree must NOT fail staged scan
    target.write_text(f"TOKEN = '{secret_val}'\n", encoding="utf-8")
    assert check_privacy_and_logs(tmp_path, ["service.py"], SecurityConfig(), staged=True) is None

    # Staged secret in index MUST fail even if working tree is subsequently cleaned
    subprocess.run(["git", "add", "service.py"], cwd=tmp_path, check=True)
    target.write_text("TOKEN = 'safe'\n", encoding="utf-8")
    err = check_privacy_and_logs(tmp_path, ["service.py"], SecurityConfig(), staged=True)
    assert err is not None
    assert "service.py" in err
    assert secret_val not in err


def test_staged_privacy_ast_markdown_deletions_binary_and_scoped_logs(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "gone.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "gone.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add gone"], cwd=tmp_path, check=True, capture_output=True)

    # Unstaged local logs containing PII must NOT block staged mode
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness" / "metrics.jsonl").write_text('{"email": "user@example.com"}\n', encoding="utf-8")
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "dev.log").write_text("ssn=123-45-6789\n", encoding="utf-8")

    subprocess.run(["git", "rm", "gone.py"], cwd=tmp_path, check=True)
    (tmp_path / "img.bin").write_bytes(b"\x00\xfe\xffsecret")
    (tmp_path / "safe.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "img.bin", "safe.py"], cwd=tmp_path, check=True)
    changes = get_staged_changes(tmp_path)
    res_none = check_privacy_and_logs(
        tmp_path, [c.path for c in changes], SecurityConfig(), staged=True, staged_changes=changes
    )
    assert res_none is None

    # Staged AST PII leak + staged log matching log_globs MUST fail without echoing raw PII
    (tmp_path / "leak.py").write_text(
        "import logging\nlogger = logging.getLogger(__name__)\n"
        "def f(patient_id: str) -> None:\n    logger.info('%s', patient_id)\n",
        encoding="utf-8",
    )
    (tmp_path / "app.log").write_text("email=alice@example.com\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("key: ghp_" + "1234567890abcdefghij1234\n", encoding="utf-8")
    subprocess.run(["git", "add", "leak.py", "app.log", "README.md"], cwd=tmp_path, check=True)
    changes2 = get_staged_changes(tmp_path)
    err = check_privacy_and_logs(
        tmp_path, [c.path for c in changes2], SecurityConfig(), staged=True, staged_changes=changes2
    )
    assert err is not None
    assert "leak.py" in err
    assert "app.log" in err
    assert "README.md" in err
    assert "alice@example.com" not in err
    assert "ghp_" + "1234567890abcdefghij1234" not in err


def test_run_all_guards_staged_empty_and_blocked_paths_hard_block(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    cfg = HarnessConfig()
    cfg.workflow.require_approved_spec = False

    # Dirty working tree with nothing staged passes in staged mode
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "untracked.py").write_text("x = 1\n", encoding="utf-8")
    verdict_empty = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict_empty.passed is True

    # Staging a blocked path fails even with require_approved_spec=False, exempt_paths, or Target Files
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="env-test", title="Env")
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `.env`\n", encoding="utf-8")
    cfg.workflow.exempt_paths.append(".env")

    subprocess.run(["git", "add", "-f", ".env"], cwd=tmp_path, check=True)
    verdict_blocked = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict_blocked.passed is False
    assert "[privacy-gate]" in verdict_blocked.reason
    assert ".env" in verdict_blocked.reason


def test_run_all_guards_staged_gates_lint_test_toggles_and_redaction(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    base_lines = "def a():\n    return 1\n\ndef b():\n    return 2\n"
    (tmp_path / "old.py").write_text(base_lines, encoding="utf-8")
    subprocess.run(["git", "add", "old.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True)

    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="feat", title="Feat")
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `new.py`\n", encoding="utf-8")
    approve_spec(specs_dir, "feat")

    # Rename old.py -> new.py (staged) while unstaged untracked secret/undeclared file exists
    subprocess.run(["git", "mv", "old.py", "new.py"], cwd=tmp_path, check=True)
    (tmp_path / "new.py").write_text(base_lines + "\nx = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "new.py"], cwd=tmp_path, check=True)
    (tmp_path / "undeclared.py").write_text("y = 9\n", encoding="utf-8")

    cfg = HarnessConfig(
        commands=[
            CommandProfile(
                name="python",
                paths=["**/*.py"],
                lint="python3 -c 'import sys; sys.exit(0)'",
                test="python3 -c 'import sys; print(\"fail user@example.com\"); sys.exit(1)'",
            )
        ]
    )
    cfg.hooks.pre_commit.run_tests = False
    verdict_pass = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict_pass.passed is True

    # Enabling run_tests runs test command and redacts PII in failure output
    cfg.hooks.pre_commit.run_tests = True
    verdict_fail = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict_fail.passed is False
    assert "[python:test]" in verdict_fail.reason
    assert "user@example.com" not in verdict_fail.reason
    assert "[REDACTED]" in verdict_fail.reason


def test_privacy_gate_enforces_gitignore_coverage(tmp_path: Path) -> None:
    assert check_gitignore_coverage(tmp_path) is not None

    gi = tmp_path / ".gitignore"
    gi.symlink_to(tmp_path / "missing.gi")
    assert check_gitignore_coverage(tmp_path) is not None

    gi.unlink()
    gi.mkdir()
    assert check_gitignore_coverage(tmp_path) is not None

    gi.rmdir()
    gi.write_text(".env*\n*.pem\n", encoding="utf-8")
    msg = check_gitignore_coverage(tmp_path)
    assert msg is not None and "*.key" in msg and "secrets" in msg

    gi.write_text(".env*\n!.env\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    assert check_gitignore_coverage(tmp_path) is not None

    gi.write_text(".env\n.env.*\n**/*.pem\n*.key\nsecrets/\n", encoding="utf-8")
    assert check_gitignore_coverage(tmp_path) is None

    gi.write_text("**/.env*\n*.pem\n**/*.key\n**/secrets/**\n", encoding="utf-8")
    assert check_gitignore_coverage(tmp_path) is None
    assert check_gitignore_coverage(Path(__file__).resolve().parents[1]) is None

    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="gi", title="GI")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `app.py`\n- `.gitignore`\n", encoding="utf-8"
    )
    approve_spec(specs_dir, "gi")

    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    wt_err = check_privacy_and_logs(repo, ["app.py"], SecurityConfig())
    assert wt_err is not None and "[privacy-gate]" in wt_err
    v_wt = run_all_guards(repo, HarnessConfig(), staged=False)
    assert v_wt.passed is False and "[privacy-gate]" in v_wt.reason

    subprocess.run(["git", "add", "app.py", ".gitignore"], cwd=repo, check=True)
    v_st = run_all_guards(repo, HarnessConfig(), staged=True)
    assert v_st.passed is False and "[privacy-gate]" in v_st.reason


def test_run_all_guards_allows_valid_new_files_globs_and_dirs(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="valid-targets", title="Valid")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `src/new_file.py`\n- `src/**/*.py`\n- `assets/`\n",
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "new_file.py").write_text("x = 1\n", encoding="utf-8")

    cfg = HarnessConfig()
    assert run_all_guards(tmp_path, cfg, staged=False).passed is True
    subprocess.run(["git", "add", "src/new_file.py"], cwd=tmp_path, check=True)
    assert run_all_guards(tmp_path, cfg, staged=True).passed is True


@pytest.mark.parametrize(
    ("spec_body", "expected_gate", "expected_text"),
    [
        ("# Missing section\n", "[spec-gate]", "Missing '## Target Files'"),
        ("## Target Files\n\n", "[spec-gate]", "must declare at least one target entry"),
        ("## Target Files\n- `<file>`\n", "[spec-gate]", "Unreplaced placeholder"),
        ("## Target Files\n- `TODO`\n", "[spec-gate]", "Unreplaced placeholder"),
        ("## Target Files\n- `...`\n", "[spec-gate]", "Unreplaced placeholder"),
        ("## Target Files\n- `path/to/file.py`\n", "[spec-gate]", "Unreplaced placeholder"),
        ("## Target Files\n- `../x`\n", "[spec-gate]", "Unsafe or invalid target path"),
        ("## Target Files\n- `/etc/passwd`\n", "[spec-gate]", "Unsafe or invalid target path"),
        ("## Target Files\n- `src\\a.py`\n", "[spec-gate]", "Unsafe or invalid target path"),
        ("## Target Files\n- `bad\x00path.py`\n", "[spec-gate]", "Unsafe or invalid target path"),
        ("## Target Files\n- `.env`\n", "[privacy-gate]", "blocked security policy"),
        ("## Target Files\n- `secrets/`\n", "[privacy-gate]", "blocked security policy"),
        ("## Target Files\n- `a.pem`\n", "[privacy-gate]", "blocked security policy"),
        ("## Target Files\n- `migrations/001.sql`\n", "[spec-gate]", "protected path policy"),
        ("## Target Files\n- `terraform/main.tf`\n", "[spec-gate]", "protected path policy"),
        ("## Target Files\n- `migrations/`\n", "[spec-gate]", "protected path policy"),
        ("## Target Files\n- `../user@example.com`\n", "[spec-gate]", "[REDACTED]"),
    ],
)
def test_run_all_guards_rejects_invalid_active_spec_targets_in_both_modes(
    tmp_path: Path, spec_body: str, expected_gate: str, expected_text: str
) -> None:
    _init_git_repo(tmp_path)
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="bad-active", title="Bad Active")
    bundle.spec.write_text(f"---\nstatus: approved\n---\n{spec_body}", encoding="utf-8")

    # Even exempt-only changes (README.md) must fail when active spec is malformed
    (tmp_path / "README.md").write_text("# Updated\n", encoding="utf-8")
    cfg = HarnessConfig()

    v_wt = run_all_guards(tmp_path, cfg, staged=False)
    assert v_wt.passed is False
    assert v_wt.spec_slug == "bad-active"
    assert expected_gate in v_wt.reason and expected_text in v_wt.reason
    assert "user@example.com" not in v_wt.reason

    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True)
    v_st = run_all_guards(tmp_path, cfg, staged=True)
    assert v_st.passed is False
    assert v_st.spec_slug == "bad-active"
    assert expected_gate in v_st.reason and expected_text in v_st.reason
    assert "user@example.com" not in v_st.reason


def test_run_all_guards_rejects_symlinks_plan_targets_custom_policies_and_unreadable_spec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("x = 1\n", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "escape.py").symlink_to(outside / "secret.py")
    (repo / "broken.py").symlink_to(repo / "missing.py")
    (repo / "README.md").write_text("# Updated\n", encoding="utf-8")

    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="edge-guards", title="Edge Guards")
    cfg = HarnessConfig()
    cfg.security.blocked_paths = [*cfg.security.blocked_paths, "vault/**"]
    cfg.skills.minimal_diff.protected_paths = [*cfg.skills.minimal_diff.protected_paths, "infra/**"]

    # Symlink escape in spec.md
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `escape.py`\n", encoding="utf-8")
    v_esc = run_all_guards(repo, cfg, staged=False)
    assert v_esc.passed is False and "escapes repository root via symlink" in v_esc.reason

    # Broken symlink in spec.md
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `broken.py`\n", encoding="utf-8")
    v_brk = run_all_guards(repo, cfg, staged=False)
    assert v_brk.passed is False and "broken symlink" in v_brk.reason

    # Custom blocked/protected pattern declared only in plan.md
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `src/ok.py`\n", encoding="utf-8")
    bundle.plan.write_text("---\nstatus: approved\n---\n## Target Files\n- `vault/token.json`\n", encoding="utf-8")
    v_plan_blk = run_all_guards(repo, cfg, staged=False)
    assert v_plan_blk.passed is False and "[privacy-gate]" in v_plan_blk.reason

    bundle.plan.write_text("---\nstatus: approved\n---\n## Target Files\n- `infra/prod.tf`\n", encoding="utf-8")
    v_plan_prot = run_all_guards(repo, cfg, staged=False)
    assert v_plan_prot.passed is False and "protected path policy" in v_plan_prot.reason

    # Unreadable active_spec.spec_path during runner validation -> controlled [spec-gate] failure
    bundle.plan.write_text("---\nstatus: approved\n---\n", encoding="utf-8")
    orig_read_text = Path.read_text
    spec_reads = 0

    def _fail_spec_read(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal spec_reads
        if self == bundle.spec:
            spec_reads += 1
            if spec_reads >= 2:
                raise OSError("cannot read")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_spec_read)
    v_unread = run_all_guards(repo, cfg, staged=False)
    assert v_unread.passed is False and "[spec-gate] Unable to read active spec.md." in v_unread.reason


def test_has_dirty_draft_bundle_matches_only_changed_draft_bundles(tmp_path: Path) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    create_spec_bundle(specs_dir, slug="drafting", title="Drafting")
    done = create_spec_bundle(specs_dir, slug="done", title="Done")
    done.spec.write_text("---\nstatus: approved\n---\n# Done\n", encoding="utf-8")

    def check(changed: list[str], specs_dir_rel: str = ".harness/specs") -> bool:
        return has_dirty_draft_bundle(tmp_path, specs_dir_rel, changed)

    assert check([".harness/specs/drafting/spec.md"]) is True
    assert check([".harness/specs/drafting/spec.md"], ".harness/specs/") is True
    assert check([".harness/specs/drafting"]) is False
    assert check(["notes.txt"]) is False
    assert check([]) is False
    assert check([".harness/specs/done/plan.md"]) is False
    assert check([".harness/specs/ghost/spec.md"]) is False
    assert check([".harness/specs/../x/spec.md"]) is False


def _dirty_draft_repo(repo: Path) -> None:
    _init_git_repo(repo)
    create_spec_bundle(repo / ".harness" / "specs", slug="drafting", title="Drafting")
    (repo / "notes.txt").write_text("scratch\n", encoding="utf-8")


def test_stop_hook_skips_spec_gate_for_dirty_draft_bundle(tmp_path: Path) -> None:
    _dirty_draft_repo(tmp_path)
    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is True, verdict.reason
    assert verdict.spec_slug == ""


def test_stop_hook_drafting_still_runs_other_gates(tmp_path: Path) -> None:
    _dirty_draft_repo(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "app"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text("x = 2\n", encoding="utf-8")

    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_files = 0
    verdict = run_all_guards(tmp_path, cfg, stop_hook=True)
    assert verdict.passed is False
    assert "[minimal-diff]" in verdict.reason

    (tmp_path / "app.py").write_text(
        "import logging\nlogger = logging.getLogger(__name__)\n"
        "def f(patient_id: str) -> None:\n    logger.info('Handling %s', patient_id)\n",
        encoding="utf-8",
    )
    verdict_pii = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict_pii.passed is False
    assert "[privacy-gate]" in verdict_pii.reason


def test_stop_hook_stays_strict_for_clean_draft_bundle(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    create_spec_bundle(tmp_path / ".harness" / "specs", slug="drafting", title="Drafting")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "draft"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


def test_plain_and_staged_verify_stay_strict_with_dirty_draft_bundle(tmp_path: Path) -> None:
    _dirty_draft_repo(tmp_path)
    assert "No approved spec found" in run_all_guards(tmp_path, HarnessConfig(), stop_hook=False).reason

    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    for kwargs in ({"staged": True}, {"staged": True, "stop_hook": True}):
        verdict = run_all_guards(tmp_path, HarnessConfig(), **kwargs)
        assert verdict.passed is False
        assert "No approved spec found" in verdict.reason


def _approve_bundle(repo: Path, slug: str, target: str) -> None:
    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug=slug, title=slug)
    bundle.spec.write_text(f"---\nstatus: draft\n---\n## Target Files\n- {target}\n", encoding="utf-8")
    approve_spec(specs_dir, slug)


def test_stop_hook_drafting_skips_scope_check_of_stale_approved_bundle(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _approve_bundle(tmp_path, "old", "src/other.py")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "old"], cwd=tmp_path, check=True, capture_output=True)
    create_spec_bundle(tmp_path / ".harness" / "specs", slug="new", title="New")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is True, verdict.reason
    assert "Undeclared files modified" not in verdict.reason
    assert "Undeclared files modified" in run_all_guards(tmp_path, HarnessConfig(), stop_hook=False).reason


def test_stop_hook_without_dirty_draft_runs_full_spec_gate(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _approve_bundle(tmp_path, "feat", "src/app.py")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is True, verdict.reason
    assert verdict.spec_slug == "feat"

    (tmp_path / "undeclared.py").write_text("y = 2\n", encoding="utf-8")
    verdict_scope = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict_scope.passed is False
    assert "Undeclared files modified" in verdict_scope.reason


def test_stop_hook_ignores_draft_spec_symlinked_outside_bundle(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    outside = tmp_path / "outside-spec.md"
    outside.write_text("---\nstatus: draft\n---\n# Outside\n", encoding="utf-8")
    linked = tmp_path / ".harness" / "specs" / "linked"
    linked.mkdir(parents=True)
    (linked / "spec.md").symlink_to(outside)
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason
