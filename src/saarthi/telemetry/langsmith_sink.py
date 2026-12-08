import hashlib
import json
import logging
import os
import re
import secrets
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from saarthi.config import HarnessConfig
from saarthi.privacy import mask_dict, mask_text

logger = logging.getLogger(__name__)

DEFAULT_LANGSMITH_PROJECT = "agent-harness"
DEFAULT_LANGSMITH_ENDPOINT = "https://api.smith.langchain.com/otel"
LANGSMITH_API_KEY_ENV = "LANGSMITH_API_KEY"
LANGSMITH_PROJECT_ENV = "LANGSMITH_PROJECT"
LANGSMITH_ENDPOINT_ENV = "LANGSMITH_ENDPOINT"
MISSING_LANGSMITH_KEY_WARNING = (
    "Warning: LangSmith telemetry is enabled, but .env / LANGSMITH_API_KEY is missing; telemetry will not be sent."
)

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_DOTENV_KEYS = frozenset({LANGSMITH_API_KEY_ENV, LANGSMITH_PROJECT_ENV, LANGSMITH_ENDPOINT_ENV})


@dataclass(frozen=True)
class LangSmithSettings:
    """Resolved LangSmith connection settings without exposing secrets."""

    api_key: str
    project: str
    endpoint: str
    source: Literal["env", "dotenv", "missing"]
    warnings: tuple[str, ...] = ()


def is_langsmith_enabled(config: HarnessConfig) -> bool:
    """Return True if LangSmith telemetry is enabled by config flag or mode."""
    return config.observability.langsmith.enabled or config.observability.mode in {"langsmith", "dual"}


def _unquote_env_value(raw_val: str) -> str:
    val = raw_val.strip()
    if val and val[0] in {"'", '"'}:
        quote = val[0]
        end_idx = val.find(quote, 1)
        if end_idx != -1 and (end_idx == len(val) - 1 or val[end_idx + 1 :].lstrip().startswith("#")):
            return val[1:end_idx].strip()
    comment_idx = re.search(r"\s+#", val)
    if comment_idx:
        val = val[: comment_idx.start()]
    return val.strip()


def _read_dotenv_in_memory(env_path: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    if env_path.is_symlink() and not env_path.exists():
        return {}, ("Warning: .env is a broken symlink; ignoring .env.",)
    if not env_path.exists():
        return {}, ()
    if not env_path.is_file():
        return {}, ("Warning: .env is not a regular file; ignoring .env.",)
    try:
        text = env_path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return {}, ("Warning: failed to read .env cleanly; ignoring .env.",)

    values: dict[str, str] = {}
    warnings: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            warnings.append("Warning: ignored malformed line in .env.")
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not _ENV_KEY_RE.fullmatch(key):
            warnings.append("Warning: ignored malformed line in .env.")
            continue
        if key in _ALLOWED_DOTENV_KEYS:
            parsed = _unquote_env_value(raw_val)
            if parsed:
                values[key] = parsed
    return values, tuple(warnings)


def resolve_langsmith_settings(repo_root: Path | None = None) -> LangSmithSettings:
    """Resolve LangSmith settings via `os.environ` -> `<repo_root>/.env` -> defaults."""
    dotenv_values: dict[str, str] = {}
    warnings: tuple[str, ...] = ()
    env_key = os.environ.get(LANGSMITH_API_KEY_ENV, "").strip()

    if repo_root is not None:
        dotenv_values, warnings = _read_dotenv_in_memory(repo_root / ".env")

    if env_key:
        api_key = env_key
        source: Literal["env", "dotenv", "missing"] = "env"
    elif LANGSMITH_API_KEY_ENV in dotenv_values:
        api_key = dotenv_values[LANGSMITH_API_KEY_ENV]
        source = "dotenv"
    else:
        api_key = ""
        source = "missing"

    project = (
        os.environ.get(LANGSMITH_PROJECT_ENV, "").strip()
        or dotenv_values.get(LANGSMITH_PROJECT_ENV, "")
        or DEFAULT_LANGSMITH_PROJECT
    )
    endpoint = (
        os.environ.get(LANGSMITH_ENDPOINT_ENV, "").strip()
        or dotenv_values.get(LANGSMITH_ENDPOINT_ENV, "")
        or DEFAULT_LANGSMITH_ENDPOINT
    )
    return LangSmithSettings(
        api_key=api_key,
        project=project,
        endpoint=endpoint,
        source=source,
        warnings=warnings,
    )


def _post_otlp_span(
    settings: LangSmithSettings,
    span_name: str,
    attributes: dict[str, Any],
    duration_ms: int,
    *,
    sensitive_fields: set[str],
    timeout: float = 5.0,
) -> bool:
    sanitized = mask_dict(attributes, sensitive_fields=sensitive_fields)
    end_ns = time.time_ns()
    start_ns = max(0, end_ns - (duration_ms * 1_000_000))
    otlp_attrs = [{"key": f"saarthi.{k}", "value": {"stringValue": str(v)}} for k, v in sanitized.items()]

    otlp_payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "saarthi"}},
                    ]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": secrets.token_hex(16),
                                "spanId": secrets.token_hex(8),
                                "name": span_name,
                                "kind": 1,
                                "startTimeUnixNano": str(start_ns),
                                "endTimeUnixNano": str(end_ns),
                                "attributes": otlp_attrs,
                            }
                        ]
                    }
                ],
            }
        ]
    }
    url = f"{settings.endpoint.rstrip('/')}/v1/traces"
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Unsupported OTLP endpoint scheme: {url}")

    req = urllib.request.Request(  # noqa: S310
        url=url,
        data=json.dumps(otlp_payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-api-key": settings.api_key,
            "Langsmith-Project": settings.project,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return int(getattr(resp, "status", 200)) < 300


def export_langsmith_otlp_span(
    config: HarnessConfig,
    event: dict[str, Any],
    duration_ms: int,
    repo_root: Path | None = None,
) -> bool:
    """Export a single OTLP JSON trace span to LangSmith with mandatory PII redaction."""
    settings = resolve_langsmith_settings(repo_root)
    if not settings.api_key:
        logger.warning("%s", MISSING_LANGSMITH_KEY_WARNING)
        return False
    return _post_otlp_span(
        settings,
        "saarthi.verify",
        event,
        duration_ms,
        sensitive_fields=set(config.security.sensitive_fields),
        timeout=5.0,
    )


def build_safe_agent_attributes(
    config: HarnessConfig,
    payload: dict[str, Any],
    *,
    host: str | None = None,
    event_name: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build span name and sanitized metadata attributes for a host agent lifecycle event."""
    raw_event = str(
        payload.get("hook_event_name") or payload.get("event") or payload.get("event_name") or event_name or "unknown"
    )
    safe_event = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_event).strip("_") or "unknown"
    span_name = f"saarthi.agent.{safe_event}"

    redact = config.observability.langsmith.redact_payloads
    attrs: dict[str, Any] = {
        "event": safe_event,
        "host": (host or str(payload.get("host") or "unknown")).strip().lower() or "unknown",
        "redact_payloads": redact,
        "payload_keys": ",".join(sorted(str(k) for k in payload)),
    }
    tool_name = payload.get("tool_name") or payload.get("tool")
    if tool_name is not None:
        attrs["tool_name"] = mask_text(str(tool_name))

    sid = payload.get("session_id") or payload.get("conversation_id")
    if sid is not None and str(sid).strip():
        attrs["session_id_hash"] = hashlib.sha256(str(sid).encode("utf-8")).hexdigest()[:16]

    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        attrs["tool_input_keys"] = ",".join(sorted(str(k) for k in tool_input))

    prompt_val = payload.get("prompt") if "prompt" in payload else payload.get("user_prompt")
    if isinstance(prompt_val, str):
        attrs["prompt_chars"] = len(prompt_val)

    if not redact:
        if isinstance(prompt_val, str):
            attrs["prompt_preview"] = mask_text(prompt_val)[:512]
        if tool_input is not None:
            raw_summary = json.dumps(tool_input, default=str) if isinstance(tool_input, dict) else str(tool_input)
            attrs["tool_input_summary"] = mask_text(raw_summary)[:512]

    sanitized = mask_dict(attrs, sensitive_fields=set(config.security.sensitive_fields))
    return span_name, sanitized


def export_agent_trace_span(
    repo_root: Path,
    config: HarnessConfig,
    payload: dict[str, Any],
    *,
    host: str | None = None,
    event_name: str | None = None,
    timeout: float = 2.0,
) -> bool:
    """Emit a real-time redacted agent lifecycle OTLP span to LangSmith."""
    settings = resolve_langsmith_settings(repo_root)
    if not settings.api_key:
        logger.warning("%s", MISSING_LANGSMITH_KEY_WARNING)
        return False
    span_name, attrs = build_safe_agent_attributes(config, payload, host=host, event_name=event_name)
    return _post_otlp_span(
        settings,
        span_name,
        attrs,
        duration_ms=0,
        sensitive_fields=set(config.security.sensitive_fields),
        timeout=timeout,
    )
