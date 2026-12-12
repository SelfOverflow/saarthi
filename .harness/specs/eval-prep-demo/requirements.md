---
status: draft
---
# Requirements: Stats JSON Output

## Actors
- Developers and CI scripts running `saarthi stats --json` via `src/saarthi/cli.py`.

## Edge Cases
- Empty or missing `.harness/metrics.jsonl` returns zeroed summary fields in valid JSON.
- Unit tests in `tests/test_cli.py` verify both default text output and `--json` output.

## Failure Modes
- Corrupted JSON lines in metrics or unreadable files exit with code `1` and a masked error message on stderr.

## PII & Security Boundaries
- Never read `.env*`, private keys, or secrets; redact any error diagnostics via `mask_text()`.
