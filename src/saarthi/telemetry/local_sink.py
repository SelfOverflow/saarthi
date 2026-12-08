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
    if metrics_path.is_symlink() and not metrics_path.exists():
        raise OSError(f"Broken metrics symlink at {metrics_path}")
    if metrics_path.exists() and not metrics_path.is_file():
        raise OSError(f"Metrics path is not a file: {metrics_path}")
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

    records: list[dict[str, Any]] = []
    for ln in lines:
        r = json.loads(ln)
        if not isinstance(r, dict) or not {"passed", "files_changed", "lines_changed"} <= r.keys():
            raise ValueError("Invalid metrics record schema")
        if not isinstance(r["passed"], bool) or any(
            isinstance(r[k], bool) or not isinstance(r[k], (int, float)) for k in ("files_changed", "lines_changed")
        ):
            raise ValueError("Invalid metrics field types")
        records.append(r)

    total = len(records)
    passed = sum(1 for r in records if r["passed"])
    avg_files = sum(int(r["files_changed"]) for r in records) / total
    avg_lines = sum(int(r["lines_changed"]) for r in records) / total
    pass_rate = round((passed / total) * 100.0, 2)
    return MetricsSummary(
        total_runs=total,
        passed_runs=passed,
        pass_rate=pass_rate,
        avg_files_changed=round(avg_files, 2),
        avg_lines_changed=round(avg_lines, 2),
    )
