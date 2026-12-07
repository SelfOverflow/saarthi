---
status: completed
---
# Technical Spec: Dual-Mode Observability Router

## Target Files
- `src/saarthi/telemetry/`
- `src/saarthi/cli.py`
- `src/saarthi/sync.py`
- `tests/test_telemetry.py`

## Contracts & Data Models
- `LocalMetricsRecorder`: appends PII-masked JSON lines to `.harness/metrics.jsonl` on every `verify` run and aggregates summary metrics for `saarthi stats`.
- `LangSmithOtelExporter`: exports OTLP HTTP spans to `https://api.smith.langchain.com/otel` when `observability.mode` is `"langsmith"` or `"dual"`, reading `$LANGSMITH_API_KEY` from the environment and stripping raw code diffs when `redact_payloads = true`.
- `saarthi sync --langsmith` / `--local`: toggles `observability.mode` cleanly in `.harness/harness.toml`.

## Verification Matrix
- Local mode writes masked JSONL records without outbound HTTP calls.
- `saarthi stats` computes total runs, pass rate, and average diff size accurately.
- LangSmith/dual mode sends OTLP payload with `x-api-key` and `Langsmith-Project` headers and redacts PII/diffs.
