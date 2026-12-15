import hashlib
import json
import re
import sys
from collections.abc import Callable
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath

from jinja2 import BaseLoader, Environment, StrictUndefined, TemplateNotFound
from jinja2.sandbox import SandboxedEnvironment

from saarthi.config import HarnessConfig
from saarthi.privacy import mask_text
from saarthi.specs import SAFE_NAME_PATTERN

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_INCLUDE_TAG_RE = re.compile(r"\{%-?\s*include\b.*?%\}")


def _warn_stderr(message: str) -> None:
    """Emit a PII-masked warning line to stderr."""
    sys.stderr.write(f"{mask_text(message)}\n")


def _is_safe_filesystem_path(target: Path, root: Path) -> bool:
    """Verify `target` is an existing, non-broken-symlink file strictly within `root`."""
    try:
        root_resolved = root.resolve()
        rel = target.relative_to(root)
        current = root
        for part in rel.parts:
            current = current / part
            if current.is_symlink() and not current.exists():
                return False
            if (current.exists() or current.is_symlink()) and not current.resolve().is_relative_to(root_resolved):
                return False
        return target.is_file() and target.resolve().is_relative_to(root_resolved)
    except OSError, RuntimeError, ValueError:
        return False


class _CorePartialLoader(BaseLoader):
    """Confined Jinja2 loader allowing includes only from `saarthi.core/partials`."""

    @staticmethod
    def _validate_parts(template: str) -> tuple[str, ...] | None:
        if (
            not template
            or "\\" in template
            or template.startswith("/")
            or _WINDOWS_DRIVE_RE.match(template)
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in template)
        ):
            return None
        raw_segments = template.split("/")
        if any(not seg or seg in {".", ".."} or seg.startswith(".") for seg in raw_segments):
            return None
        parts = PurePosixPath(template).parts
        if len(parts) < 2 or parts[0] != "partials":
            return None
        return parts[1:]

    def get_source(
        self,
        environment: Environment,
        template: str,
    ) -> tuple[str, str | None, Callable[[], bool] | None]:
        del environment
        rel_parts = self._validate_parts(template)
        if rel_parts is None:
            raise TemplateNotFound(template)

        partials_root = files("saarthi.core").joinpath("partials")
        target = partials_root.joinpath(*rel_parts)
        if isinstance(partials_root, Path):
            if not isinstance(target, Path) or not _is_safe_filesystem_path(target, partials_root):
                raise TemplateNotFound(template)
        elif not target.is_file():
            raise TemplateNotFound(template)

        try:
            source = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise TemplateNotFound(template) from exc
        return source, str(target), lambda: True


def _template_context(config: HarnessConfig) -> dict[str, object]:
    return {
        "harness": config.harness.model_dump(),
        "security": config.security.model_dump(),
        "workflow": config.workflow.model_dump(),
        "minimal_diff": config.skills.minimal_diff.model_dump(),
        "adversarial": config.adversarial.model_dump(),
        "custom": config.skills.custom,
    }


def render_template_string(template_text: str, config: HarnessConfig) -> str:
    env = SandboxedEnvironment(
        loader=_CorePartialLoader(),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=False,  # noqa: S701
    )
    return env.from_string(template_text).render(**_template_context(config))


def _read_skill_template(
    repo_root: Path,
    user_dir: Path,
    core_skills: Traversable,
    skill_name: str,
) -> str | None:
    local_roots = (
        (repo_root, repo_root / ".harness" / "skills"),
        (user_dir, user_dir / "skills"),
    )
    for container_root, skills_root in local_roots:
        for suffix in ("SKILL.md.j2", "SKILL.md"):
            candidate = skills_root / skill_name / suffix
            if not candidate.exists() and not candidate.is_symlink():
                continue
            if not _is_safe_filesystem_path(candidate, container_root) or not _is_safe_filesystem_path(
                candidate, skills_root
            ):
                if candidate.is_dir() and not candidate.is_symlink():
                    continue
                _warn_stderr(f"Warning: skipped unsafe or broken symlink for skill '{skill_name}'.")
                return None
            try:
                return candidate.read_text(encoding="utf-8")
            except OSError, UnicodeDecodeError:
                _warn_stderr(f"Warning: unreadable template for skill '{skill_name}'; skipping.")
                return None

    for suffix in ("SKILL.md.j2", "SKILL.md"):
        resource = core_skills.joinpath(skill_name, suffix)
        if resource.is_file():
            try:
                return resource.read_text(encoding="utf-8")
            except OSError, UnicodeDecodeError:
                _warn_stderr(f"Warning: unreadable core template for skill '{skill_name}'; skipping.")
                return None

    _warn_stderr(f"Warning: skill '{skill_name}' was not found and will be skipped.")
    return None


def resolve_skills(repo_root: Path, config: HarnessConfig, user_harness_dir: Path | None = None) -> dict[str, str]:
    """Resolve enabled skills with precedence: repo-local -> user-global -> core."""
    user_dir = user_harness_dir or (Path.home() / ".harness")
    core_skills = files("saarthi.core").joinpath("skills")
    rendered: dict[str, str] = {}

    for skill_name in config.skills.enabled:
        if not SAFE_NAME_PATTERN.fullmatch(skill_name):
            _warn_stderr(f"Warning: invalid skill name '{skill_name}' skipped.")
            continue

        raw_template = _read_skill_template(repo_root, user_dir, core_skills, skill_name)
        if raw_template is None:
            continue

        try:
            rendered[skill_name] = render_template_string(raw_template, config)
        except TemplateNotFound as exc:
            _warn_stderr(f"Warning: missing partial '{exc.name}' in skill '{skill_name}'; skipping.")

    return rendered


def load_core_markdown_map(subdir: str, config: HarnessConfig | None = None) -> dict[str, str]:
    """Load and render all .md resources from `saarthi.core/<subdir>` keyed by stem."""
    effective_config = config or HarnessConfig()
    root = files("saarthi.core").joinpath(subdir)
    items: dict[str, str] = {}
    for entry in root.iterdir():
        if entry.is_file() and entry.name.endswith(".md"):
            try:
                raw_text = entry.read_text(encoding="utf-8")
                items[entry.name[:-3]] = render_template_string(raw_text, effective_config)
            except OSError, UnicodeDecodeError:
                _warn_stderr(f"Warning: unreadable core resource '{subdir}/{entry.name}'; skipping.")
            except TemplateNotFound as exc:
                _warn_stderr(f"Warning: missing partial '{exc.name}' in core '{subdir}/{entry.name}'; skipping.")
    return items


def compose_root_instructions(repo_root: Path, config: HarnessConfig | None = None) -> str:
    """Combine rendered core rules with user-owned `.harness/instructions.md`."""
    effective_config = config or HarnessConfig()
    raw_base = files("saarthi.core").joinpath("base_instructions.md").read_text(encoding="utf-8")
    try:
        base = render_template_string(raw_base, effective_config).strip()
    except TemplateNotFound as exc:
        _warn_stderr(f"Warning: missing partial '{exc.name}' in base_instructions.md; continuing without include.")
        cleaned_base = _INCLUDE_TAG_RE.sub("", raw_base)
        try:
            base = render_template_string(cleaned_base, effective_config).strip()
        except TemplateNotFound:
            base = cleaned_base.strip()

    local_path = repo_root / ".harness" / "instructions.md"
    local_text = ""
    if local_path.exists() or local_path.is_symlink():
        if _is_safe_filesystem_path(local_path, repo_root):
            try:
                local_text = local_path.read_text(encoding="utf-8").strip()
            except OSError, UnicodeDecodeError:
                _warn_stderr("Warning: unreadable '.harness/instructions.md'; skipping local instructions.")
        else:
            _warn_stderr("Warning: skipped unsafe or broken symlink at '.harness/instructions.md'.")

    if local_text:
        return f"{base}\n\n---\n\n## Repository-Specific Instructions\n\n{local_text}\n"
    return f"{base}\n"


def write_managed_file(repo_root: Path, rel_path: str, content: str, lock: dict[str, str]) -> None:
    """Write a generated adapter file and record its SHA-256 digest in `lock`."""
    target = repo_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    lock[rel_path] = hashlib.sha256(content.encode("utf-8")).hexdigest()


def save_lockfile(repo_root: Path, lock: dict[str, str]) -> None:
    lock_path = repo_root / ".harness" / ".lock.json"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
