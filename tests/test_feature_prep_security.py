import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from saarthi.config import HarnessConfig, save_config
from saarthi.evals.feature_prep_grader import FeaturePrepConfig, grade_feature_prep


def _init_git_repo(repo: Path) -> None:
    for args in (["init"], ["config", "user.email", "dev@example.com"], ["config", "user.name", "Dev"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    save_config(HarnessConfig(), repo / ".harness" / "harness.toml")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=repo, check=True, capture_output=True)


def _valid_spec_text() -> str:
    return (
        "---\nstatus: draft\n---\n# Spec\n## Target Files\n- `src/app.py`\n"
        "## Data & API Contracts\nOK.\n## Zero-PII & Security Rules\nOK.\n## Verification Matrix\nOK.\n"
    )


def test_rejects_unsafe_slug_and_escaping_symlink_in_spec_bundle(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        FeaturePrepConfig(slug="../escape", artifacts=["spec"])

    _init_git_repo(tmp_path)
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.md"
    outside.write_text(_valid_spec_text(), encoding="utf-8")
    (bundle_dir / "spec.md").symlink_to(outside)

    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec"])
    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not verdict.passed
    assert "[prep-security]" in verdict.reason

    # Broken symlink in bundle
    (bundle_dir / "spec.md").unlink()
    (bundle_dir / "spec.md").write_text(_valid_spec_text(), encoding="utf-8")
    (bundle_dir / "notes.md").symlink_to(tmp_path / "nonexistent-target.md")
    verdict_broken = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not verdict_broken.passed
    assert "[prep-security]" in verdict_broken.reason


def test_scans_generated_markdown_for_pii_and_secrets_with_redacted_diagnostics(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    fake_token = "sk-" + "TestSecretValue123456"
    fake_email = "alice" + "@example.com"
    fake_ssn = "123-" + "45-6789"
    (bundle_dir / "spec.md").write_text(
        _valid_spec_text() + f"\nExample leak: {fake_token} {fake_email} {fake_ssn}\n",
        encoding="utf-8",
    )

    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec"])
    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not verdict.passed
    assert "[privacy-secret]" in verdict.reason
    assert "[privacy-pii]" in verdict.reason
    assert "spec.md" in verdict.reason
    assert fake_token not in verdict.reason
    assert fake_email not in verdict.reason
    assert fake_ssn not in verdict.reason


def test_rejects_blocked_paths_and_weakened_gitignore_during_prep(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "spec.md").write_text(_valid_spec_text(), encoding="utf-8")

    # Pre-existing baseline blocked file should not fail, newly created .env.local should fail
    (tmp_path / ".env.baseline").write_text("OK=1\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("SECRET=1\n", encoding="utf-8")

    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec"])
    verdict = grade_feature_prep(
        tmp_path,
        HarnessConfig(),
        prep,
        baseline_blocked={".env.baseline"},
    )
    assert not verdict.passed
    assert "[privacy-blocked]" in verdict.reason
    assert ".env.local" in verdict.reason
    assert ".env.baseline" not in verdict.reason

    # Weakening .gitignore to drop .env* triggers [privacy-gitignore]
    (tmp_path / ".gitignore").write_text("*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    v_gitignore = grade_feature_prep(tmp_path, HarnessConfig(), prep, baseline_blocked={".env.baseline"})
    assert not v_gitignore.passed
    assert "[privacy-gitignore]" in v_gitignore.reason
