from pathlib import Path

import pytest
from pydantic import ValidationError

from saarthi.config import (
    HarnessConfig,
    detect_language_profiles,
    load_config,
    save_config,
)


def test_default_config_roundtrip(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    config_path = tmp_path / ".harness" / "harness.toml"
    save_config(cfg, config_path)

    loaded = load_config(config_path)
    assert loaded.observability.mode == "local"
    assert loaded.observability.langsmith.enabled is False
    assert ".env*" in loaded.security.blocked_paths
    assert "minimal-diff" in loaded.skills.enabled
    assert loaded.workflow.require_approved_spec is True


def test_invalid_observability_mode_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        HarnessConfig.model_validate({"observability": {"mode": "invalid-sink"}})


def test_detect_language_profiles_for_polyglot_repo(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='api'\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name": "web"}', encoding="utf-8")
    (tmp_path / "go.mod").write_text("module example.com/svc\n", encoding="utf-8")

    profiles = detect_language_profiles(tmp_path)
    names = {p.name for p in profiles}
    assert {"python", "typescript", "go"}.issubset(names)


def test_hooks_pre_commit_defaults_and_roundtrip(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    assert cfg.hooks.pre_commit.run_lint is True
    assert cfg.hooks.pre_commit.run_tests is True

    cfg.hooks.pre_commit.run_tests = False
    config_path = tmp_path / ".harness" / "harness.toml"
    save_config(cfg, config_path)

    loaded = load_config(config_path)
    assert loaded.hooks.pre_commit.run_lint is True
    assert loaded.hooks.pre_commit.run_tests is False


def test_load_config_without_hooks_section_is_backwards_compatible(tmp_path: Path) -> None:
    config_path = tmp_path / ".harness" / "harness.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text('[harness]\nversion = "0.1.0"\n', encoding="utf-8")

    loaded = load_config(config_path)
    assert loaded.hooks.pre_commit.run_lint is True
    assert loaded.hooks.pre_commit.run_tests is True
