import tomllib
from pathlib import Path
from typing import Literal

import tomli_w
from pydantic import BaseModel, Field

from saarthi.privacy import DEFAULT_SENSITIVE_FIELDS

AdapterName = Literal["claude", "gemini", "agy", "codex"]
AttackTrack = Literal["security", "logic"]


def _default_adapters() -> list[AdapterName]:
    return ["claude", "gemini", "agy", "codex"]


def _default_attack_tracks() -> list[AttackTrack]:
    return ["logic", "security"]


class HarnessMeta(BaseModel):
    version: str = "0.1.0"
    adapters: list[AdapterName] = Field(default_factory=_default_adapters)


class CommandProfile(BaseModel):
    name: str
    paths: list[str]
    format: str | None = None
    lint: str | None = None
    test: str | None = None


class SecurityConfig(BaseModel):
    blocked_paths: list[str] = Field(
        default_factory=lambda: [
            ".env*",
            "**/.env*",
            "**/secrets/**",
            "**/*.pem",
            "**/*.key",
            "**/*.sqlite*",
            "**/fixtures/*sensitive*",
        ]
    )
    sensitive_fields: list[str] = Field(default_factory=lambda: sorted(DEFAULT_SENSITIVE_FIELDS))
    scan_existing_logs: bool = True
    log_globs: list[str] = Field(default_factory=lambda: ["**/*.log", ".harness/*.jsonl", ".gemini/*.log"])


class WorkflowConfig(BaseModel):
    specs_dir: str = ".harness/specs"
    require_approved_spec: bool = True
    enforce_spec_file_scope: bool = True
    exempt_paths: list[str] = Field(
        default_factory=lambda: [
            "*.md",
            "**/*.md",
            "docs/**",
            ".geminiignore",
            ".claude/**",
            ".gemini/**",
            ".agents/**",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "uv.lock",
            "poetry.lock",
            "Cargo.lock",
            "go.sum",
        ]
    )


class MinimalDiffConfig(BaseModel):
    max_files: int = 6
    max_lines: int = 250
    protected_paths: list[str] = Field(default_factory=lambda: ["migrations/**", "terraform/**", "**/schema.graphql"])


class SkillsConfig(BaseModel):
    enabled: list[str] = Field(default_factory=lambda: ["minimal-diff", "tdd-feature", "pii-safe-logs"])
    minimal_diff: MinimalDiffConfig = Field(default_factory=MinimalDiffConfig)
    custom: dict[str, dict[str, object]] = Field(default_factory=dict)


class AdversarialConfig(BaseModel):
    enabled: bool = True
    mode: Literal["on-demand", "gate"] = "on-demand"
    attack_tracks: list[AttackTrack] = Field(default_factory=_default_attack_tracks)
    exploit_tests_dir: str = "tests/adversarial"


class LocalObservabilityConfig(BaseModel):
    metrics_file: str = ".harness/metrics.jsonl"
    otlp_endpoint: str = ""


class LangSmithObservabilityConfig(BaseModel):
    enabled: bool = False
    project: str = "agent-harness"
    endpoint: str = "https://api.smith.langchain.com/otel"
    api_key_env: str = "LANGSMITH_API_KEY"
    redact_payloads: bool = True


class ObservabilityConfig(BaseModel):
    mode: Literal["local", "langsmith", "dual"] = "local"
    local: LocalObservabilityConfig = Field(default_factory=LocalObservabilityConfig)
    langsmith: LangSmithObservabilityConfig = Field(default_factory=LangSmithObservabilityConfig)


class PreCommitHookConfig(BaseModel):
    """Settings controlling staged pre-commit verification checks."""

    run_lint: bool = True
    run_tests: bool = True


class HooksConfig(BaseModel):
    """Git hook configuration."""

    pre_commit: PreCommitHookConfig = Field(default_factory=PreCommitHookConfig)


class HarnessConfig(BaseModel):
    harness: HarnessMeta = Field(default_factory=HarnessMeta)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    workflow: WorkflowConfig = Field(default_factory=WorkflowConfig)
    commands: list[CommandProfile] = Field(default_factory=list)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    adversarial: AdversarialConfig = Field(default_factory=AdversarialConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    hooks: HooksConfig = Field(default_factory=HooksConfig)


ECOSYSTEM_DETECTORS: tuple[tuple[str, CommandProfile], ...] = (
    (
        "pyproject.toml",
        CommandProfile(
            name="python",
            paths=["**/*.py", "pyproject.toml"],
            format="uv run ruff check --fix {changed_files}",
            lint="uv run ruff check .",
            test="uv run pytest -q",
        ),
    ),
    (
        "package.json",
        CommandProfile(
            name="typescript",
            paths=["**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "package.json"],
            format="npx prettier --write {changed_files}",
            lint="npm run lint --if-present",
            test="npm test -- --watchAll=false",
        ),
    ),
    (
        "build.gradle.kts",
        CommandProfile(
            name="kotlin",
            paths=["**/*.kt", "**/*.kts", "build.gradle.kts"],
            lint="./gradlew ktlintCheck",
            test="./gradlew test",
        ),
    ),
    (
        "go.mod",
        CommandProfile(
            name="go",
            paths=["**/*.go", "go.mod"],
            format="gofmt -w {changed_files}",
            lint="go vet ./...",
            test="go test ./...",
        ),
    ),
)


def detect_language_profiles(repo_root: Path) -> list[CommandProfile]:
    """Detect active language ecosystems in `repo_root` and return default command profiles."""
    detected: list[CommandProfile] = []
    for marker, profile in ECOSYSTEM_DETECTORS:
        if (repo_root / marker).exists() or any(repo_root.glob(f"*/{marker}")):
            detected.append(profile.model_copy(deep=True))
    return detected


def save_config(config: HarnessConfig, path: Path) -> None:
    """Serialize `HarnessConfig` cleanly to TOML on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = config.model_dump(mode="json", exclude_none=True)
    path.write_text(tomli_w.dumps(raw), encoding="utf-8")


def load_config(path: Path) -> HarnessConfig:
    """Load and validate `HarnessConfig` from a TOML file."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return HarnessConfig.model_validate(data)
