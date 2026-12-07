---
status: completed
---
# Technical Spec: Headless Worktree Evaluation Runner

## Target Files
- `src/saarthi/evals/`
- `src/saarthi/cli.py`
- `tests/test_evals.py`

## Contracts & Data Models
- `EvalTask` & `EvalSuite` (Pydantic models loaded from `.harness/evals.yaml`): each task defines `id`, `prompt`, `base_commit` (default `"HEAD"`), optional `agent_command` (e.g. `claude -p "{prompt}"`), and `expect_pass` (default `True`).
- `run_eval_suite(repo_root, evals_path, agent_cmd_override)`: creates an isolated detached `git worktree` in a temporary directory per task, executes the agent command (without `shell=True`), grades the resulting worktree via `run_all_guards`, and guarantees `git worktree remove --force` cleanup in a `finally` block.
- `saarthi eval`: CLI command running the golden suite, printing a structured summary, and exiting with `0` if all tasks match expected outcomes or `2` otherwise.

## Verification Matrix
- Task where agent produces spec-compliant, PII-safe code passes grading and cleans up worktree.
- Task where agent violates diff budget or leaks PII fails grading, records failure diagnostics, and still cleans up worktree.
- CLI `saarthi eval` loads `.harness/evals.yaml` and prints pass/fail summary.
