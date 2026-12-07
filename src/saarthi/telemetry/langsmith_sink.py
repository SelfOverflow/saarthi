import json
import logging
import os
import secrets
import time
import urllib.request
from typing import Any

from saarthi.config import HarnessConfig
from saarthi.privacy import mask_dict

logger = logging.getLogger(__name__)


def export_langsmith_otlp_span(config: HarnessConfig, event: dict[str, Any], duration_ms: int) -> bool:
    """Export a single OTLP JSON trace span to LangSmith with mandatory PII redaction."""
    ls_cfg = config.observability.langsmith
    api_key = os.environ.get(ls_cfg.api_key_env, "").strip()
    if not api_key:
        logger.warning("LangSmith export skipped: %s is not set in environment.", ls_cfg.api_key_env)
        return False

    sanitized = (
        mask_dict(event, sensitive_fields=set(config.security.sensitive_fields)) if ls_cfg.redact_payloads else event
    )

    end_ns = time.time_ns()
    start_ns = max(0, end_ns - (duration_ms * 1_000_000))
    attributes = [{"key": f"saarthi.{k}", "value": {"stringValue": str(v)}} for k, v in sanitized.items()]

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
                                "name": "saarthi.verify",
                                "kind": 1,
                                "startTimeUnixNano": str(start_ns),
                                "endTimeUnixNano": str(end_ns),
                                "attributes": attributes,
                            }
                        ]
                    }
                ],
            }
        ]
    }
    url = f"{ls_cfg.endpoint.rstrip('/')}/v1/traces"
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Unsupported OTLP endpoint scheme: {url}")

    req = urllib.request.Request(  # noqa: S310
        url=url,
        data=json.dumps(otlp_payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "Langsmith-Project": ls_cfg.project,
        },
    )
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        return int(getattr(resp, "status", 200)) < 300
