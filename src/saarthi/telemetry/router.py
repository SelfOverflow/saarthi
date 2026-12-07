from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.guards.models import GateVerdict
from saarthi.telemetry.langsmith_sink import export_langsmith_otlp_span
from saarthi.telemetry.local_sink import MetricsSummary, record_local_metric, summarize_metrics

__all__ = ["MetricsSummary", "emit_verification_telemetry", "summarize_metrics"]


def emit_verification_telemetry(
    repo_root: Path,
    config: HarnessConfig,
    verdict: GateVerdict,
    duration_ms: int,
    mode: str = "working_tree",
) -> None:
    """Route verification telemetry to local JSONL, LangSmith OTLP, or both."""
    obs_mode = config.observability.mode
    sanitized_event = record_local_metric(repo_root, config, verdict, duration_ms, mode=mode)

    if obs_mode in {"langsmith", "dual"} or config.observability.langsmith.enabled:
        export_langsmith_otlp_span(config, sanitized_event, duration_ms)
