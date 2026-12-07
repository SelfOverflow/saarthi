import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from saarthi.config import HarnessConfig
from saarthi.guards.models import GateVerdict
from saarthi.privacy import mask_dict


@dataclass(frozen=True)
class MetricsSummary:
    total_runs: int
    passed_runs: int
    pass_rate: float
    avg_files_changed: float
    avg_lines_changed: float


def record_local_metric(
    repo_root: Path,
    config: HarnessConfig,
    verdict: GateVerdict,
    duration_ms: int,
    mode: str = "working_tree",
) -> dict[str, Any]:
    """Append a PII-masked JSONL metric event (tagged with verification `mode`) and return it."""
    raw_event: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "spec_slug": verdict.spec_slug,
        "mode": mode,
        "passed": verdict.passed,
        "files_changed": verdict.files_changed,
        "lines_changed": verdict.lines_changed,
        "duration_ms": duration_ms,
        "reason": verdict.reason,
    }
    sanitized = mask_dict(raw_event, sensitive_fields=set(config.security.sensitive_fields))

    metrics_path = repo_root / config.observability.local.metrics_file
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    with metrics_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(sanitized, sort_keys=True) + "\n")
    return sanitized


def summarize_metrics(metrics_path: Path) -> MetricsSummary:
    """Aggregate local JSONL telemetry into high-level governance metrics."""
    if not metrics_path.is_file():
        return MetricsSummary(
            total_runs=0,
            passed_runs=0,
            pass_rate=0.0,
            avg_files_changed=0.0,
            avg_lines_changed=0.0,
        )

    lines = [ln for ln in metrics_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return MetricsSummary(0, 0, 0.0, 0.0, 0.0)

    records = [json.loads(ln) for ln in lines]
    total = len(records)
    passed = sum(1 for r in records if r.get("passed"))
    avg_files = sum(int(r.get("files_changed", 0)) for r in records) / total
    avg_lines = sum(int(r.get("lines_changed", 0)) for r in records) / total
    pass_rate = round((passed / total) * 100.0, 2)
    return MetricsSummary(
        total_runs=total,
        passed_runs=passed,
        pass_rate=pass_rate,
        avg_files_changed=round(avg_files, 2),
        avg_lines_changed=round(avg_lines, 2),
    )
