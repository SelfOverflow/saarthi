import textwrap
from pathlib import Path

import pytest

from saarthi.specs import (
    SpecError,
    TargetFilesValidationResult,
    approve_spec,
    create_spec_bundle,
    get_active_spec,
    validate_spec_target_files,
    validate_target_file_entries,
)


def test_create_spec_bundle_scaffolds_clean_target_files(tmp_path: Path) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="prior-auth-api", title="Prior Auth API")

    assert bundle.created_files == ("requirements.md", "spec.md", "plan.md")
    assert bundle.existing_files == ()
    spec_text = bundle.spec.read_text(encoding="utf-8")
    assert spec_text == "---\nstatus: draft\n---\n# Technical Spec: Prior Auth API\n\n## Target Files\n"
    assert "src/saarthi/" not in spec_text
    assert "tests/" not in spec_text

    # Re-running create_spec_bundle is idempotent
    second = create_spec_bundle(specs_dir, slug="prior-auth-api", title="Prior Auth API")
    assert second.created_files == ()
    assert second.existing_files == ("requirements.md", "spec.md", "plan.md")


def test_spec_lifecycle_creates_draft_and_transitions_to_approved(tmp_path: Path) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="prior-auth-api", title="Prior Auth API")

    assert bundle.requirements.exists()
    assert bundle.spec.exists()
    assert bundle.plan.exists()
    assert get_active_spec(specs_dir) is None  # Still draft

    bundle.spec.write_text(
        textwrap.dedent(
            """\
            ---
            status: draft
            ---
            # Technical Spec: Prior Auth API

            ## Target Files
            - `src/auth/api.py` — modify endpoint
            - `tests/test_auth.py` (create)
            """
        ),
        encoding="utf-8",
    )
    approve_spec(specs_dir, slug="prior-auth-api")
    active = get_active_spec(specs_dir)
    assert active is not None
    assert active.slug == "prior-auth-api"
    assert active.status == "approved"
    assert active.target_files == ["src/auth/api.py", "tests/test_auth.py"]
    assert "status: approved" in bundle.requirements.read_text(encoding="utf-8")
    assert "status: approved" in bundle.plan.read_text(encoding="utf-8")


def test_extracts_target_files_from_markdown_table_and_bullets(tmp_path: Path) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="pokedex", title="Pokedex")
    bundle.spec.write_text(
        textwrap.dedent(
            """\
            ---
            status: draft
            ---
            ## Target Files (allowlist)

            | # | Path | Action | Purpose |
            |---|------|--------|---------|
            | 1 | `package.json` | modify | Add test script |
            | 2 | `vite.config.ts` | modify | Configure jsdom |
            | 3 | `src/Roster.tsx` | create | Roster component |
            """
        ),
        encoding="utf-8",
    )
    approve_spec(specs_dir, "pokedex")
    active = get_active_spec(specs_dir)
    assert active is not None
    assert active.target_files == ["package.json", "src/Roster.tsx", "vite.config.ts"]


def test_validate_spec_target_files_rejects_missing_or_empty_section() -> None:
    missing = validate_spec_target_files("---\nstatus: draft\n---\n# Spec\n\n## Overview\nText\n")
    assert isinstance(missing, TargetFilesValidationResult)
    assert missing.passed is False
    assert missing.targets == ()
    assert missing.violations == ("[spec-gate] Missing '## Target Files' section in spec.md.",)

    empty_cases = [
        "## Target Files\n\n## Next\nOK\n",
        "## Target Files\nJust some prose without bullets.\n",
        "## Target Files\n<!-- comment only -->\n",
        "## Target Files\n| # | Path | Action |\n|---|------|--------|\n",
    ]
    for spec_text in empty_cases:
        res = validate_spec_target_files(spec_text)
        assert res.passed is False
        assert res.violations == (
            "[spec-gate] '## Target Files' section in spec.md must declare at least one target entry.",
        )


@pytest.mark.parametrize(
    "placeholder",
    ["<path/to/file>", "<slug>", "...", "TODO", "tbd", "placeholder", "none", "N/A", "path/to/file.py"],
)
def test_validate_spec_target_files_rejects_unreplaced_placeholders(placeholder: str) -> None:
    res = validate_spec_target_files(f"## Target Files\n- `{placeholder}`\n")
    assert res.passed is False
    assert res.violations == (f"[spec-gate] Unreplaced placeholder in '## Target Files': '{placeholder}'",)


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        "a\x00b",
        "a\nb",
        "/etc/passwd",
        "C:foo.py",
        "C:\\foo.py",
        "src\\a.py",
        ".",
        "..",
        "../x",
        "a/../b",
    ],
)
def test_validate_target_file_entries_rejects_unsafe_path_syntax(bad_path: str) -> None:
    violations = validate_target_file_entries([bad_path])
    assert violations == (f"[spec-gate] Unsafe or invalid target path in '## Target Files': '{bad_path}'",)


def test_validate_spec_target_files_allows_valid_new_files_globs_dirs_and_tables() -> None:
    bullet_spec = textwrap.dedent(
        """\
        ## Target Files
        - `src/new_module.py` (create)
        - `src/existing.py` — modify handler
        - `src/**/*.py`
        - `src/components/`
        """
    )
    res_bullets = validate_spec_target_files(bullet_spec)
    assert res_bullets.passed is True
    assert res_bullets.violations == ()
    assert res_bullets.targets == ("src/new_module.py", "src/existing.py", "src/**/*.py", "src/components/")

    table_spec = textwrap.dedent(
        """\
        ## Target Files
        | # | Path | Action |
        |---|------|--------|
        | 1 | `src/app.py` | modify |
        | 2 | `tests/test_app.py` | create |
        """
    )
    res_table = validate_spec_target_files(table_spec)
    assert res_table.passed is True
    assert res_table.targets == ("src/app.py", "tests/test_app.py")


def test_validate_target_file_entries_rejects_symlink_escapes_and_broken_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.txt"
    outside_file.write_text("nope", encoding="utf-8")

    (repo / "escape_file.py").symlink_to(outside_file)
    (repo / "escape_dir").symlink_to(outside)
    (repo / "broken_link.py").symlink_to(repo / "does_not_exist.py")
    (repo / "broken_dir").symlink_to(repo / "missing_dir")

    assert validate_target_file_entries(["escape_file.py"], repo_root=repo) == (
        "[spec-gate] Target path escapes repository root via symlink: 'escape_file.py'",
    )
    assert validate_target_file_entries(["escape_dir/sub.py"], repo_root=repo) == (
        "[spec-gate] Target path escapes repository root via symlink: 'escape_dir/sub.py'",
    )
    assert validate_target_file_entries(["escape_dir/*.py"], repo_root=repo) == (
        "[spec-gate] Target path escapes repository root via symlink: 'escape_dir/*.py'",
    )
    assert validate_target_file_entries(["broken_link.py"], repo_root=repo) == (
        "[spec-gate] Target path references broken symlink in '## Target Files': 'broken_link.py'",
    )
    assert validate_target_file_entries(["broken_dir/file.py"], repo_root=repo) == (
        "[spec-gate] Target path references broken symlink in '## Target Files': 'broken_dir/file.py'",
    )

    # Simulated OSError / RuntimeError during resolution becomes controlled violation
    (repo / "src").mkdir()
    original_resolve = Path.resolve

    def _boom_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "boom.py":
            raise RuntimeError("symlink loop")
        return original_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _boom_resolve)
    assert validate_target_file_entries(["src/boom.py"], repo_root=repo) == (
        "[spec-gate] Invalid or unresolvable target path in '## Target Files': 'src/boom.py'",
    )


@pytest.mark.parametrize(
    "blocked",
    [".env", ".env.local", "sub/.env", "secrets/k.txt", "a.pem", "secrets/"],
)
def test_validate_target_file_entries_rejects_blocked_paths(tmp_path: Path, blocked: str) -> None:
    violations = validate_target_file_entries([blocked], repo_root=tmp_path)
    assert violations == (f"[privacy-gate] Target path matches blocked security policy: '{blocked}'",)


def test_validate_target_file_entries_rejects_existing_blocked_dir_and_custom_patterns(tmp_path: Path) -> None:
    (tmp_path / "secrets").mkdir()
    assert validate_target_file_entries(["secrets"], repo_root=tmp_path) == (
        "[privacy-gate] Target path matches blocked security policy: 'secrets'",
    )
    assert validate_target_file_entries(
        ["vault/token.json"],
        repo_root=tmp_path,
        blocked_paths=["vault/**"],
    ) == ("[privacy-gate] Target path matches blocked security policy: 'vault/token.json'",)


@pytest.mark.parametrize(
    "protected",
    ["migrations/001.sql", "terraform/main.tf", "migrations/", "api/schema.graphql"],
)
def test_validate_target_file_entries_rejects_protected_paths(tmp_path: Path, protected: str) -> None:
    violations = validate_target_file_entries([protected], repo_root=tmp_path)
    assert violations == (f"[spec-gate] Target path matches protected path policy: '{protected}'",)


def test_validate_target_file_entries_rejects_custom_protected_paths(tmp_path: Path) -> None:
    assert validate_target_file_entries(
        ["infra/prod.yaml"],
        repo_root=tmp_path,
        protected_paths=["infra/**"],
    ) == ("[spec-gate] Target path matches protected path policy: 'infra/prod.yaml'",)


def test_validate_target_file_entries_masks_pii_and_tokens_and_never_reads_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    violations = validate_target_file_entries(
        ["../user@example.com", "../sk-1234567890abcdef1234"],
        repo_root=tmp_path,
    )
    assert len(violations) == 2
    assert all("[REDACTED]" in v for v in violations)
    assert "user@example.com" not in " ".join(violations)
    assert "sk-1234567890abcdef1234" not in " ".join(violations)

    secret_env = tmp_path / ".env"
    secret_env.write_text("API_KEY=sk-supersecret1234567890\n", encoding="utf-8")
    secret_env.chmod(0o000)
    try:
        read_calls: list[Path] = []
        orig_read_text = Path.read_text
        orig_read_bytes = Path.read_bytes
        orig_path_open = Path.open

        def _spy_read_text(self: Path, *args: object, **kwargs: object) -> str:
            read_calls.append(self)
            return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

        def _spy_read_bytes(self: Path) -> bytes:
            read_calls.append(self)
            return orig_read_bytes(self)

        def _spy_open(self: Path, *args: object, **kwargs: object) -> object:
            read_calls.append(self)
            return orig_path_open(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "read_text", _spy_read_text)
        monkeypatch.setattr(Path, "read_bytes", _spy_read_bytes)
        monkeypatch.setattr(Path, "open", _spy_open)

        res = validate_spec_target_files("## Target Files\n- `.env`\n", repo_root=tmp_path)
        assert res.passed is False
        assert res.violations == ("[privacy-gate] Target path matches blocked security policy: '.env'",)
        assert read_calls == []
    finally:
        secret_env.chmod(0o644)


@pytest.mark.parametrize(
    ("spec_body", "expected_fragment"),
    [
        ("# No Target Files\n", "Missing '## Target Files'"),
        ("## Target Files\n\n", "must declare at least one target entry"),
        ("## Target Files\n- `<path/to/file>`\n", "Unreplaced placeholder"),
        ("## Target Files\n- `../escape.py`\n", "Unsafe or invalid target path"),
        ("## Target Files\n- `.env`\n", "[privacy-gate]"),
        ("## Target Files\n- `migrations/001.sql`\n", "protected path policy"),
        ("## Target Files\n- `../user@example.com`\n", "[REDACTED]"),
    ],
)
def test_approve_spec_rejects_invalid_targets_atomically(
    tmp_path: Path, spec_body: str, expected_fragment: str
) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="feat-x", title="Feat X")
    bundle.spec.write_text(f"---\nstatus: draft\n---\n{spec_body}", encoding="utf-8")

    with pytest.raises(SpecError) as exc_info:
        approve_spec(specs_dir, "feat-x")

    err_msg = str(exc_info.value)
    assert expected_fragment in err_msg
    assert "user@example.com" not in err_msg
    for artifact in (bundle.requirements, bundle.spec, bundle.plan):
        assert "status: draft" in artifact.read_text(encoding="utf-8")
        assert "status: approved" not in artifact.read_text(encoding="utf-8")


def test_approve_spec_infers_repo_root_and_respects_custom_policies(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "out.py").write_text("x = 1\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "escape.py").symlink_to(outside / "out.py")

    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="sym-test", title="Sym Test")
    bundle.spec.write_text("---\nstatus: draft\n---\n## Target Files\n- `escape.py`\n", encoding="utf-8")

    with pytest.raises(SpecError, match="escapes repository root via symlink"):
        approve_spec(specs_dir, "sym-test")

    bundle.spec.write_text("---\nstatus: draft\n---\n## Target Files\n- `vault/data.json`\n", encoding="utf-8")
    with pytest.raises(SpecError, match="blocked security policy"):
        approve_spec(specs_dir, "sym-test", repo_root=repo, blocked_paths=["vault/**"])

    with pytest.raises(SpecError, match="protected path policy"):
        approve_spec(specs_dir, "sym-test", repo_root=repo, blocked_paths=[], protected_paths=["vault/**"])


def test_approve_spec_rejects_unsafe_bundle_files_and_unreadable_spec(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_spec = outside / "spec.md"
    outside_spec.write_text("---\nstatus: draft\n---\n## Target Files\n- `app.py`\n", encoding="utf-8")

    specs_dir = tmp_path / "repo" / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="bad-bundle", title="Bad Bundle")
    bundle.spec.unlink()
    bundle.spec.symlink_to(outside_spec)

    with pytest.raises(SpecError):
        approve_spec(specs_dir, "bad-bundle")

    # Broken symlink for spec.md
    bundle.spec.unlink()
    bundle.spec.symlink_to(tmp_path / "missing.md")
    with pytest.raises(SpecError):
        approve_spec(specs_dir, "bad-bundle")

    # Invalid UTF-8 bytes in spec.md -> SpecError (no UnicodeDecodeError)
    bundle.spec.unlink()
    bundle.spec.write_bytes(b"\xff\xfe---\nstatus: draft\n---\n")
    with pytest.raises(SpecError):
        approve_spec(specs_dir, "bad-bundle")


def test_approve_spec_never_reads_blocked_target_file_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    secret_env = repo / ".env"
    secret_env.write_text("SECRET=sk-1234567890abcdef1234\n", encoding="utf-8")
    secret_env.chmod(0o000)
    try:
        specs_dir = repo / ".harness" / "specs"
        bundle = create_spec_bundle(specs_dir, slug="env-guard", title="Env Guard")
        bundle.spec.write_text("---\nstatus: draft\n---\n## Target Files\n- `.env`\n", encoding="utf-8")

        opened_paths: list[Path] = []
        orig_read_text = Path.read_text

        def _spy_read_text(self: Path, *args: object, **kwargs: object) -> str:
            opened_paths.append(self)
            return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "read_text", _spy_read_text)
        with pytest.raises(SpecError, match=r"\[privacy-gate\]"):
            approve_spec(specs_dir, "env-guard")
        assert secret_env not in opened_paths
    finally:
        secret_env.chmod(0o644)


def test_get_active_spec_handles_broken_and_escaping_symlinks_safely(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "spec.md").write_text("---\nstatus: approved\n---\n## Target Files\n- `a.py`\n", encoding="utf-8")
    (outside / "plan.md").write_text("---\nstatus: approved\n---\n## Target Files\n- `b.py`\n", encoding="utf-8")

    specs_dir = tmp_path / "repo" / ".harness" / "specs"
    b1 = create_spec_bundle(specs_dir, slug="01-broken", title="Broken")
    b1.spec.unlink()
    b1.spec.symlink_to(tmp_path / "missing.md")

    b2 = create_spec_bundle(specs_dir, slug="02-escape", title="Escape")
    b2.spec.unlink()
    b2.spec.symlink_to(outside / "spec.md")

    b3 = create_spec_bundle(specs_dir, slug="03-valid", title="Valid")
    b3.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `src/ok.py`\n", encoding="utf-8")
    b3.plan.unlink()
    b3.plan.symlink_to(outside / "plan.md")

    active = get_active_spec(specs_dir)
    assert active is not None
    assert active.slug == "03-valid"
    assert active.target_files == ["src/ok.py"]
