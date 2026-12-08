import ast
import re
from pathlib import Path

from saarthi.config import SecurityConfig
from saarthi.guards.git_utils import StagedChange, get_staged_changes, matches_any, read_staged_blob
from saarthi.privacy import TEXT_REDACTION_PATTERNS

SECRET_DIFF_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]+PRIVATE KEY-----)"
)


def _log_call_name(func: ast.expr) -> str:
    """Return a display name if `func` is `print` or a logger method call, else empty string."""
    if isinstance(func, ast.Name) and func.id == "print":
        return "print"
    if isinstance(func, ast.Attribute):
        val = func.value
        if isinstance(val, ast.Name) and val.id in {"logger", "log", "logging"}:
            return f"{val.id}.{func.attr}"
        if isinstance(val, ast.Attribute) and val.attr in {"logger", "log", "logging"}:
            return f"{val.attr}.{func.attr}"
        if isinstance(val, ast.Call) and isinstance(val.func, ast.Attribute) and val.func.attr == "getLogger":
            return f"getLogger().{func.attr}"
    return ""


def _find_python_log_leaks(source: str, sensitive_fields: set[str]) -> list[str]:
    """AST-scan Python source for logger.*/print() calls referencing sensitive field names."""
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return []

    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = _log_call_name(node.func)
        if not func_name:
            continue

        exprs = [*node.args, *(kw.value for kw in node.keywords)]
        for arg in exprs:
            for sub in ast.walk(arg):
                ident: str | None = None
                if isinstance(sub, ast.Name) and sub.id.lower() in sensitive_fields:
                    ident = sub.id
                elif isinstance(sub, ast.Attribute) and sub.attr.lower() in sensitive_fields:
                    ident = sub.attr
                if ident is not None:
                    findings.append(f"Line {node.lineno}: `{func_name}` logs sensitive identifier `{ident}`")
    return findings


def _scan_text_content(rel: str, text: str, sensitive: set[str]) -> list[str]:
    """Scan decoded source/text for hardcoded secrets and Python AST PII log leaks."""
    findings: list[str] = []
    if SECRET_DIFF_PATTERN.search(text):
        findings.append(f"{rel}: hardcoded secret or private key detected")
    if rel.endswith(".py"):
        for leak in _find_python_log_leaks(text, sensitive):
            findings.append(f"{rel}: {leak}")
    return findings


def _has_redaction_leak(content: str) -> bool:
    """Return True if `content` contains unmasked PII or secret token patterns."""
    return any(rx.search(content) for rx in TEXT_REDACTION_PATTERNS)


def check_gitignore_coverage(cwd: Path) -> str | None:
    """Ensure `<cwd>/.gitignore` exists and ignores `.env*` and common secret file patterns."""
    gitignore_path = cwd / ".gitignore"
    if gitignore_path.is_symlink() and not gitignore_path.exists():
        return ".gitignore is a broken symlink"
    if not gitignore_path.exists():
        return "missing .gitignore (must ignore .env*, *.pem, *.key, **/secrets/**)"
    if not gitignore_path.is_file():
        return ".gitignore is not a regular file"

    try:
        raw_lines = gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return "failed to read .gitignore"

    positives: set[str] = set()
    negations: set[str] = set()
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            negations.add(line[1:].strip().lstrip("/"))
        else:
            positives.add(line.lstrip("/"))

    env_negated = bool(negations & {".env", ".env*", "**/.env", "**/.env*"})
    has_env = not env_negated and (
        bool(positives & {".env*", "**/.env*"}) or (".env" in positives and ".env.*" in positives)
    )
    has_pem = bool(positives & {"*.pem", "**/*.pem"})
    has_key = bool(positives & {"*.key", "**/*.key"})
    has_secrets = bool(positives & {"**/secrets/**", "secrets/**", "secrets/", "secrets"})

    missing: list[str] = []
    if not has_env:
        missing.append(".env*")
    if not has_pem:
        missing.append("*.pem")
    if not has_key:
        missing.append("*.key")
    if not has_secrets:
        missing.append("**/secrets/**")

    if missing:
        return f".gitignore must ignore secret patterns: {', '.join(missing)}"
    return None


def check_privacy_and_logs(
    cwd: Path,
    changed_files: list[str],
    security: SecurityConfig,
    *,
    staged: bool = False,
    staged_changes: list[StagedChange] | None = None,
) -> str | None:
    """Check modified or staged files for secret/PII log leaks and scan scoped logs."""
    sensitive = {f.lower() for f in security.sensitive_fields}
    violations: list[str] = []
    gitignore_err = check_gitignore_coverage(cwd)
    if gitignore_err:
        violations.append(gitignore_err)

    if staged:
        changes = staged_changes if staged_changes is not None else get_staged_changes(cwd)
        for change in changes:
            if change.status == "D":
                continue
            raw = read_staged_blob(cwd, change.path)
            if raw is None:
                continue
            text = raw.decode("utf-8", errors="ignore")
            violations.extend(_scan_text_content(change.path, text, sensitive))
            if (
                security.scan_existing_logs
                and matches_any(change.path, security.log_globs)
                and _has_redaction_leak(text)
            ):
                violations.append(f"{change.path}: unmasked PII/token found in log file")
    else:
        for rel in changed_files:
            path = cwd / rel
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            violations.extend(_scan_text_content(rel, text, sensitive))

        if security.scan_existing_logs:
            for pattern in security.log_globs:
                for log_file in cwd.glob(pattern):
                    if not log_file.is_file():
                        continue
                    content = log_file.read_text(encoding="utf-8", errors="ignore")
                    if _has_redaction_leak(content):
                        violations.append(f"{log_file.relative_to(cwd)}: unmasked PII/token found in log file")

    if violations:
        return "[privacy-gate] Blocked sensitive exposure:\n" + "\n".join(violations)
    return None
