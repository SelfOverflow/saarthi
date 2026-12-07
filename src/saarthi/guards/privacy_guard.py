import ast
import re
from pathlib import Path

from saarthi.config import SecurityConfig
from saarthi.privacy import TEXT_REDACTION_PATTERNS

SECRET_DIFF_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]+PRIVATE KEY-----)"
)


def _find_python_log_leaks(source: str, sensitive_fields: set[str]) -> list[str]:
    """AST-scan Python source for logger.*/print() calls referencing sensitive field names."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = ""
        if isinstance(node.func, ast.Name) and node.func.id == "print":
            func_name = "print"
        elif (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"logger", "log", "logging"}
        ):
            func_name = f"{node.func.value.id}.{node.func.attr}"

        if not func_name:
            continue

        for arg in node.args:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Name) and sub.id.lower() in sensitive_fields:
                    findings.append(
                        f"Line {node.lineno}: `{func_name}` logs sensitive identifier `{sub.id}`"
                    )
    return findings


def check_privacy_and_logs(
    cwd: Path, changed_files: list[str], security: SecurityConfig
) -> str | None:
    """Check modified files for secret/PII log leaks and scan existing logs on disk."""
    sensitive = {f.lower() for f in security.sensitive_fields}
    violations: list[str] = []

    for rel in changed_files:
        path = cwd / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if SECRET_DIFF_PATTERN.search(text):
            violations.append(f"{rel}: hardcoded secret or private key detected")
        if rel.endswith(".py"):
            for leak in _find_python_log_leaks(text, sensitive):
                violations.append(f"{rel}: {leak}")

    if security.scan_existing_logs:
        for pattern in security.log_globs:
            for log_file in cwd.glob(pattern):
                if not log_file.is_file():
                    continue
                content = log_file.read_text(encoding="utf-8", errors="ignore")
                for rx in TEXT_REDACTION_PATTERNS:
                    if rx.search(content):
                        violations.append(
                            f"{log_file.relative_to(cwd)}: unmasked PII/token found in log file"
                        )
                        break

    if violations:
        return "[privacy-gate] Blocked sensitive exposure:\n" + "\n".join(violations)
    return None
