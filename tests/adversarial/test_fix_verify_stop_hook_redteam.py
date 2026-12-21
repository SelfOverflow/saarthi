"""Red-team tests for the `saarthi verify --stop-hook` drafting-phase relaxation.

Each test asserts the SAFE behaviour. A failing test is a reproduced weakness.
All data is synthetic. Fake secrets are built by concatenation.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import CommandProfile, HarnessConfig, save_config
from saarthi.guards.runner import run_all_guards
from saarthi.specs import (
    approve_spec,
    create_spec_bundle,
    extract_frontmatter_status,
    get_active_spec,
    has_dirty_draft_bundle,
)

runner = CliRunner()
FAKE_SECRET = "sk-" + "1234567890abcdef123456"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")


def _specs(repo: Path) -> Path:
    return repo / ".harness" / "specs"


def _dirty_draft(repo: Path) -> None:
    """Plant an untracked draft bundle: the documented trigger for the drafting phase."""
    create_spec_bundle(_specs(repo), slug="drafting", title="Drafting")


# --------------------------------------------------------------------------------------------
# Security track: the relaxation must not weaken any gate other than the spec gate.
# --------------------------------------------------------------------------------------------


def test_planted_draft_does_not_unlock_protected_path_edits(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "001.sql").write_text("create table t (id int);\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "migration")
    _dirty_draft(tmp_path)
    (tmp_path / "migrations" / "001.sql").write_text("drop table t;\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "[minimal-diff] Protected paths" in verdict.reason


def test_planted_draft_does_not_unlock_line_budget(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (tmp_path / "big.py").write_text("x = 1\n" * 300, encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "[minimal-diff] Changed" in verdict.reason


def test_planted_draft_does_not_unlock_secret_in_source(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (tmp_path / "service.py").write_text(f"KEY = '{FAKE_SECRET}'\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "[privacy-gate]" in verdict.reason
    assert FAKE_SECRET not in verdict.reason


def test_secret_inside_the_draft_bundle_itself_is_still_scanned(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (_specs(tmp_path) / "drafting" / "notes.md").write_text(f"key: {FAKE_SECRET}\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "[privacy-gate]" in verdict.reason


def test_planted_draft_does_not_skip_language_test_command(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    cfg = HarnessConfig()
    failing = f'{sys.executable} -c "import sys; sys.exit(3)"'
    cfg.commands = [CommandProfile(name="python", paths=["**/*.py", "*.py"], test=failing)]

    verdict = run_all_guards(tmp_path, cfg, stop_hook=True)
    assert verdict.passed is False
    assert "[python:test] Failed (exit 3)" in verdict.reason


def test_non_ascii_filename_secret_slips_past_privacy_while_drafting(tmp_path: Path) -> None:
    """`git diff --name-only` / `ls-files` without `-z` C-quote non-ASCII names.

    The privacy gate then opens `cwd / '"na\\303\\257ve.py"'`, finds no file, and skips it.
    Before this feature the spec gate masked the hole on the stop-hook path. While drafting it does not.
    """
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (tmp_path / "na\u00efve.py").write_text(f"KEY = '{FAKE_SECRET}'\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False, "secret in a non-ASCII-named file passed the stop hook"
    assert "[privacy-gate]" in verdict.reason


def test_rename_protected_file_into_draft_bundle_hides_protected_path(tmp_path: Path) -> None:
    """`git mv` into the bundle both marks drafting and drops the old path from the changed list."""
    _init_git_repo(tmp_path)
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "001.sql").write_text("create table t (id int);\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "migration")
    _dirty_draft(tmp_path)
    _git(tmp_path, "mv", "migrations/001.sql", ".harness/specs/drafting/001.sql")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False, "protected migrations/001.sql was moved away without a gate failure"
    assert "[minimal-diff] Protected paths" in verdict.reason


def test_staged_plus_stop_hook_stays_strict(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")
    _git(tmp_path, "add", ".")

    verdict = run_all_guards(tmp_path, HarnessConfig(), staged=True, stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


def test_plain_verify_still_reports_undeclared_against_stale_approved_bundle(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    old = create_spec_bundle(_specs(tmp_path), slug="aaa-old", title="Old")
    old.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- other.py\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "old")
    _dirty_draft(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig())
    assert verdict.passed is False
    assert "Undeclared files modified" in verdict.reason


def test_symlinked_spec_md_to_outside_draft_does_not_mark_drafting(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "spec.md").write_text("---\nstatus: draft\n---\n", encoding="utf-8")
    bundle = _specs(repo) / "evil"
    bundle.mkdir(parents=True)
    (bundle / "spec.md").symlink_to(outside / "spec.md")
    (bundle / "plan.md").write_text("x\n", encoding="utf-8")
    (repo / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(repo, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


def test_symlinked_bundle_dir_to_outside_draft_does_not_mark_drafting(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "spec.md").write_text("---\nstatus: draft\n---\n", encoding="utf-8")
    _specs(repo).mkdir(parents=True)
    (_specs(repo) / "evil").symlink_to(outside, target_is_directory=True)
    (repo / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(repo, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason
    # Direct helper call with a forged in-bundle path must also refuse the escaping dir.
    assert has_dirty_draft_bundle(repo, ".harness/specs", [".harness/specs/evil/spec.md"]) is False


def test_gitignored_draft_bundle_does_not_mark_drafting(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n.harness/specs/\n", encoding="utf-8")
    _git(tmp_path, "add", ".gitignore")
    _git(tmp_path, "commit", "-m", "ignore specs")
    _dirty_draft(tmp_path)
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


def test_dot_slug_reads_specs_root_spec_md_as_a_bundle(tmp_path: Path) -> None:
    """Helper hardening: a `.` slug resolves to specs_root itself and passes the containment check.

    Git never emits `./` segments, so this is not reachable through `get_changed_files` today.
    """
    specs = _specs(tmp_path)
    specs.mkdir(parents=True)
    (specs / "spec.md").write_text("---\nstatus: draft\n---\n", encoding="utf-8")

    assert has_dirty_draft_bundle(tmp_path, ".harness/specs", [".harness/specs/./x.md"]) is False


def test_dotdot_and_lookalike_paths_do_not_mark_drafting(tmp_path: Path) -> None:
    create_spec_bundle(tmp_path / "docs" / "specs", slug="lookalike", title="Lookalike")
    create_spec_bundle(_specs(tmp_path), slug="real", title="Real")
    for changed in (
        [".harness/specs/../specs/real/spec.md"],
        ["docs/specs/lookalike/spec.md"],
        [".harness/specs-evil/real/spec.md"],
        [".harness/specs/real"],
        ['".harness/specs/real/spec.md"'],
    ):
        assert has_dirty_draft_bundle(tmp_path, ".harness/specs", changed) is False, changed


def test_specs_dir_config_variants(tmp_path: Path) -> None:
    create_spec_bundle(_specs(tmp_path), slug="real", title="Real")
    changed = [".harness/specs/real/plan.md"]
    for rel in (".harness/specs", ".harness/specs/", "./.harness/specs", ".harness//specs"):
        assert has_dirty_draft_bundle(tmp_path, rel, changed) is True, rel
    for rel in ("..", "../.harness/specs", ".", ""):
        assert has_dirty_draft_bundle(tmp_path, rel, changed) is False, rel


def test_absolute_specs_dir_never_marks_drafting(tmp_path: Path) -> None:
    """The shortcut comment says an absolute specs_dir never matches repo-relative paths.

    A repo dir that mirrors the absolute path (leading `/` stripped) does match,
    and the helper then reads a draft spec.md outside the repo.
    """
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    outside_specs = tmp_path / "outside-specs"
    create_spec_bundle(outside_specs, slug="lure", title="Lure")
    mirror = repo / str(outside_specs).lstrip("/") / "lure"
    mirror.mkdir(parents=True)
    (mirror / "x.txt").write_text("x\n", encoding="utf-8")
    changed = [f"{str(outside_specs).lstrip('/')}/lure/x.txt"]

    assert has_dirty_draft_bundle(repo, str(outside_specs), changed) is False


# --------------------------------------------------------------------------------------------
# Logic track: the frontmatter parse and phase transitions.
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec_text",
    [
        "\ufeff---\nstatus: draft\n---\n",
        "---\nstatus: draft\n",
        "\n---\nstatus: draft\n---\n",
        "---\nstatus: draft # wip\n---\n",
        "---\nstatus : draft\n---\n",
        "# Title\nstatus: draft\n",
    ],
    ids=["bom", "unclosed", "leading-blank", "inline-comment", "space-before-colon", "no-frontmatter"],
)
def test_malformed_frontmatter_does_not_mark_drafting(tmp_path: Path, spec_text: str) -> None:
    bundle = _specs(tmp_path) / "odd"
    bundle.mkdir(parents=True)
    (bundle / "spec.md").write_text(spec_text, encoding="utf-8")
    assert has_dirty_draft_bundle(tmp_path, ".harness/specs", [".harness/specs/odd/spec.md"]) is False


@pytest.mark.parametrize(
    "spec_text",
    [
        "---\nstatus: approved\nstatus: draft\n---\n",
        "---\nstatus: draft\nstatus: approved\n---\n",
        "---\r\nstatus: Draft\r\n---\r\n",
        "---\nstatus: 'approved'\n---\n",
    ],
)
def test_draft_and_approved_never_both_true(tmp_path: Path, spec_text: str) -> None:
    bundle = _specs(tmp_path) / "dup"
    bundle.mkdir(parents=True)
    (bundle / "spec.md").write_text(spec_text, encoding="utf-8")
    drafting = has_dirty_draft_bundle(tmp_path, ".harness/specs", [".harness/specs/dup/spec.md"])
    approved = get_active_spec(_specs(tmp_path)) is not None
    assert not (drafting and approved)


@pytest.mark.parametrize("status_line", ['status: "draft"', "status: Draft", "status: 'draft'"])
def test_approve_leaves_quoted_or_capitalized_draft_in_drafting_phase(tmp_path: Path, status_line: str) -> None:
    """The parser accepts quoted/any-case `draft`. `approve_spec` rewrites only exact `status: draft`.

    The approve command then succeeds, yet the bundle stays draft: it keeps unlocking the
    drafting phase and never becomes the active spec.
    """
    _init_git_repo(tmp_path)
    bundle = create_spec_bundle(_specs(tmp_path), slug="feat", title="Feat")
    for path in (bundle.requirements, bundle.spec, bundle.plan):
        path.write_text(f"---\n{status_line}\n---\n## Target Files\n- app.py\n", encoding="utf-8")
    assert extract_frontmatter_status(bundle.spec.read_text(encoding="utf-8")) == "draft"

    approve_spec(_specs(tmp_path), "feat", repo_root=tmp_path)

    assert extract_frontmatter_status(bundle.spec.read_text(encoding="utf-8")) == "approved"
    (tmp_path / "undeclared.py").write_text("x = 1\n", encoding="utf-8")
    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False


def test_deleted_spec_md_of_committed_draft_does_not_mark_drafting(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "draft")
    (_specs(tmp_path) / "drafting" / "spec.md").unlink()
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


def test_clean_draft_with_only_unrelated_dirty_spec_file_elsewhere_stays_strict(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _dirty_draft(tmp_path)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "draft")
    create_spec_bundle(tmp_path / "docs" / "specs", slug="lookalike", title="Lookalike")
    (tmp_path / "notes.txt").write_text("scratch\n", encoding="utf-8")

    verdict = run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)
    assert verdict.passed is False
    assert "No approved spec found" in verdict.reason


# --------------------------------------------------------------------------------------------
# CLI wiring: stop_hook_active, invalid payloads, silent skip, no slug leakage.
# --------------------------------------------------------------------------------------------


def _cli_repo(repo: Path) -> None:
    _init_git_repo(repo)
    save_config(HarnessConfig(), repo / ".harness" / "harness.toml")
    _dirty_draft(repo)
    (repo / "notes.txt").write_text("scratch\n", encoding="utf-8")


def test_cli_drafting_skip_is_silent_and_leaks_no_slug(tmp_path: Path) -> None:
    _cli_repo(tmp_path)
    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input='{"stop_hook_active": false}')
    assert res.exit_code == 0, res.output
    assert res.output.strip().splitlines() == [res.output.strip().splitlines()[-1]]
    assert res.output.startswith("saarthi verify passed")
    assert "drafting" not in res.output


def test_cli_drafting_privacy_failure_masks_secret_and_exits_2(tmp_path: Path) -> None:
    _cli_repo(tmp_path)
    (tmp_path / "service.py").write_text(f"KEY = '{FAKE_SECRET}'\n", encoding="utf-8")
    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input="{}")
    assert res.exit_code == 2
    assert "[privacy-gate]" in res.stderr
    assert FAKE_SECRET not in res.output


def test_cli_stop_hook_active_true_still_skips_before_any_git_work(tmp_path: Path) -> None:
    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input='{"stop_hook_active": true}')
    assert res.exit_code == 0
    assert "skipping verification" in res.output


@pytest.mark.parametrize("payload", ['{"stop_hook_active": "true"}', '{"stop_hook_active": 1}', "[1]", "{bad"])
def test_cli_invalid_payload_still_exits_1_in_drafting_repo(tmp_path: Path, payload: str) -> None:
    _cli_repo(tmp_path)
    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input=payload)
    assert res.exit_code == 1
    assert "Invalid stop-hook input" in res.stderr


def test_cli_plain_and_staged_verify_stay_strict_while_drafting(tmp_path: Path) -> None:
    _cli_repo(tmp_path)
    assert runner.invoke(app, ["verify", "--repo", str(tmp_path)]).exit_code == 2
    _git(tmp_path, "add", ".")
    res = runner.invoke(app, ["verify", "--staged", "--stop-hook", "--repo", str(tmp_path)], input="{}")
    assert res.exit_code == 2
    assert "No approved spec found" in res.stderr
