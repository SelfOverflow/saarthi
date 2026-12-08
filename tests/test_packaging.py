import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_HTTPS = "https://github.com/SelfOverflow/saarthi"
REPO_GIT_URL = f"git+{REPO_HTTPS}.git"


def test_pyproject_packaging_metadata() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]

    assert project["name"] == "saarthi"
    assert project["description"] != "Add your description here"
    assert len(project["description"]) > 10
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE.md"]
    assert (ROOT / "LICENSE.md").is_file()
    assert project["requires-python"] == ">=3.14"
    assert project["scripts"]["saarthi"] == "saarthi.cli:app"
    assert project["urls"]["Homepage"] == REPO_HTTPS
    assert project["urls"]["Repository"] == REPO_HTTPS
    assert project["urls"]["Issues"] == f"{REPO_HTTPS}/issues"


def test_core_assets_exist_for_wheel_packaging() -> None:
    core_dir = ROOT / "src" / "saarthi" / "core"
    required = [
        core_dir / "base_instructions.md",
        core_dir / "skills" / "minimal-diff" / "SKILL.md.j2",
        core_dir / "skills" / "tdd-feature" / "SKILL.md.j2",
        core_dir / "skills" / "pii-safe-logs" / "SKILL.md.j2",
        core_dir / "agents" / "spec-architect.md",
        core_dir / "workflows" / "gather-reqs.md",
    ]
    for path in required:
        assert path.is_file(), f"Missing core asset: {path}"


def test_readme_documents_github_install_methods() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert f"uv tool install {REPO_GIT_URL}" in readme
    assert f"uvx --from {REPO_GIT_URL} saarthi --version" in readme
    assert f"pipx install {REPO_GIT_URL}" in readme
    assert "uv sync" in readme


def test_ci_smoke_verifies_core_assets_and_installed_init() -> None:
    ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "saarthi/core/base_instructions.md" in ci_yml
    assert "saarthi init" in ci_yml
    assert "saarthi verify" in ci_yml
