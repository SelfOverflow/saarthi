---
status: completed
---
# Technical Spec: Fix verify stop hook in claude code

## 1. Overview

The stop hook runs `saarthi verify --stop-hook` after each agent turn.
During the drafting phase, the spec gate fails with exit `2`, and the host blocks the stop.
This change skips the spec gate on the `--stop-hook` path when a draft bundle has uncommitted changes.
All other gates still run.
Plain `saarthi verify` and `saarthi verify --staged` stay strict.

The design adds one keyword flag and one detection helper:

- `run_all_guards` gets a keyword flag `stop_hook: bool = False`.
- `verify` in `src/saarthi/cli.py` passes `stop_hook=stop_hook`.
- `has_dirty_draft_bundle` in `src/saarthi/specs.py` detects the drafting phase from the `changed` list that `run_all_guards` already computes.

The design adds no config option, no pointer file, no frontmatter value, and no adapter change.

Do not change `src/saarthi/adapters/*`, `.claude/settings.json`, `.gemini/settings.json`, or `.agents/settings.json`.
Do not change the 7 older approved bundles. Marking them `status: completed` is a manual cleanup step after this change (see `requirements.md`, `## Post-Implementation Step`).

## Target Files

- src/saarthi/specs.py
- src/saarthi/guards/runner.py
- src/saarthi/cli.py
- tests/test_guards.py
- tests/test_cli.py
- README.md
- tests/adversarial/test_fix_verify_stop_hook_redteam.py
- src/saarthi/guards/git_utils.py

## 2. Data and API Contracts

### 2.1 Drafting-phase detection (`src/saarthi/specs.py`)

Add one public function next to `get_active_spec`:

```python
def has_dirty_draft_bundle(repo_root: Path, specs_dir_rel: str, changed: Sequence[str]) -> bool:
    """Return True if a changed path is inside a bundle whose spec.md is `status: draft`."""
```

Rules:

1. Normalize the prefix as `f"{PurePosixPath(specs_dir_rel).as_posix().strip('/')}/"`. This is the same normalization that `src/saarthi/evals/worktree_runner.py` uses.
2. Collect slugs from `changed`. A path counts only if it starts with the prefix and has at least one more `/` after the slug (`<prefix><slug>/<file>`). A path equal to `<prefix><slug>` (for example a tracked symlink) does not count.
3. For each slug, set `spec_dir = repo_root / specs_dir_rel / slug`.
4. Skip the slug if `spec_dir` is not a directory or does not resolve inside `(repo_root / specs_dir_rel).resolve()`. Use the same containment check and the same `except OSError, RuntimeError` handling as `get_active_spec`.
5. Read `spec_dir / "spec.md"` with the existing `_read_safe_utf8(path, spec_dir)`.
6. Return `True` when `extract_frontmatter_status(spec_text) == "draft"`.
7. Return `False` in all other cases: no matching path, missing or unsafe `spec.md`, unreadable file, or any other status.

All failures resolve to `False`. `False` means strict mode, so an error never weakens the gate.

`shortcut: an absolute workflow.specs_dir never matches the repo-relative changed paths, so the stop hook stays strict; add path normalization only if a user sets an absolute specs_dir.`

### 2.2 Guard runner (`src/saarthi/guards/runner.py`)

New signature:

```python
def run_all_guards(cwd: Path, config: HarnessConfig, *, staged: bool = False, stop_hook: bool = False) -> GateVerdict:
```

Change section 1 (`# 1. Spec & Scope Gate`) only:

```python
drafting = stop_hook and not staged and has_dirty_draft_bundle(cwd, config.workflow.specs_dir, changed)
active_spec = None if drafting else get_active_spec(cwd / config.workflow.specs_dir)
if non_exempt and config.workflow.require_approved_spec and active_spec is None and not drafting:
    ...  # unchanged failure
```

Effects when `drafting` is `True`:

- The `[spec-gate] No approved spec found` check does not fire.
- `active_spec` is `None`, so `_validate_active_spec_targets` does not run.
- `active_spec` is `None`, so the `[spec-gate] Undeclared files modified` check does not run.
- `spec_slug` is `""`.
- Sections 0, 2, 3 and 4 run as before: blocked paths (staged only), protected paths, file and line budgets, privacy, lint and test.
- The runner prints nothing. The skip is silent.

Effects when `drafting` is `False`: behaviour is identical to the current code.

The `not staged` term keeps `verify --staged` strict, also when a caller combines `--staged` with `--stop-hook`.

Other callers keep the default `stop_hook=False` and do not change:

- `src/saarthi/evals/worktree_runner.py:211` (`run_all_guards(wt_dir, config)`).
- All direct calls in `tests/test_guards.py` and `tests/adversarial/test_staged_precommit_redteam.py`.

### 2.3 CLI (`src/saarthi/cli.py`)

- Change the call in `verify` to `run_all_guards(root, cfg, staged=staged, stop_hook=stop_hook)`.
- Do not change `_should_skip_stop_hook`. The `stop_hook_active: true` skip and the exit `1` path for invalid payloads stay as they are.
- Update the `--stop-hook` help text to: `"Read host stop-hook JSON from stdin; skip verification when stop_hook_active is true, and skip the spec gate while a draft spec bundle has uncommitted changes"`.

### 2.4 Exit-code contract for `saarthi verify --stop-hook`

| Condition | Result |
| --- | --- |
| Invalid payload | Exit `1`, unchanged |
| `stop_hook_active: true` | Exit `0`, guards and telemetry skipped, unchanged |
| Drafting phase, all non-spec gates pass | Exit `0` |
| Drafting phase, a non-spec gate fails | Exit `2` with that gate's message |
| Not drafting phase | Unchanged: exit `0` or `2` |

### 2.5 Docs (`README.md`)

Add one bullet under `### Preventing Infinite Stop-Hook Loops (`--stop-hook`)`, after the `"stop_hook_active": false` bullet:

- State that while a bundle under `workflow.specs_dir` has `spec.md` at `status: draft` and has uncommitted or untracked changes, `--stop-hook` skips the spec gate only.
- State that all other gates still run, and that `saarthi verify` and `saarthi verify --staged` stay strict.

### 2.6 Test contract changes

- `tests/test_cli.py::test_cli_verify_stop_hook_false_or_absent_runs_guards_and_staged` defines `fake_guards(root, _cfg, *, staged=False)`. The new `stop_hook=` keyword breaks it with `TypeError`. Add `stop_hook: bool = False` to that fake and record it. Assert that it receives `stop_hook=True`.
- Other monkeypatched fakes use `*a, **k` and need no change. `tests/adversarial/test_stop_hook_guard_redteam.py` and `tests/test_telemetry.py` need no change.

## 3. Zero-PII and Security Rules

1. Skip only the spec gate. Skip it only when `stop_hook=True`, `staged=False`, and `has_dirty_draft_bundle` returns `True`.
2. Keep the pre-commit hook (`saarthi verify --staged`) strict. It still blocks commits with no approved spec and commits with undeclared files.
3. Keep privacy, protected-path, file-budget, line-budget, lint and test gates active in the drafting phase.
4. Read only `spec.md` under `workflow.specs_dir` through `_read_safe_utf8`. Do not follow symlinks out of the bundle or out of `specs_dir`.
5. Do not read `.env*`, keys, `.sqlite` files, or any path in `security.blocked_paths`. The helper reads no file outside `specs_dir`.
6. Print no new output. Do not log slugs, file paths, or file content from the helper.
7. Any error in detection returns `False`, so the gate stays strict.
8. Test fixtures use only synthetic data. Do not put real `patient_id`, `mrn`, `ssn`, `dob`, `email`, or `token` values in tests. Use obvious fake values only when a privacy-gate test needs a trigger.
9. Known limit: if an approved bundle is under implementation while a different draft bundle is dirty, the stop hook does not run the scope check. The pre-commit hook still catches undeclared files.
10. Known limit: a user can enter the drafting phase on purpose by editing any draft bundle. The pre-commit hook is the real enforcement point.

## Verification Matrix

All `tests/test_guards.py` cases use a real temporary Git repo (`_init_git_repo`), `create_spec_bundle`, and `run_all_guards(...)`.

| AC | Scenario | Test location | Expected |
| --- | --- | --- | --- |
| 1 | Dirty draft bundle, no approved bundle, untracked `notes.txt` | `tests/test_guards.py` | `stop_hook=True` passes |
| 2 | Dirty draft bundle, committed approved bundle that does not declare `src/app.py`, dirty `src/app.py` | `tests/test_guards.py` | `stop_hook=True` passes; reason has no `Undeclared files modified` |
| 3 | Dirty draft bundle, `max_files=0` (or a protected path), dirty non-exempt file | `tests/test_guards.py` | `stop_hook=True` fails with `[minimal-diff]` |
| 3 | Dirty draft bundle, file with a synthetic secret or PII trigger | `tests/test_guards.py` | `stop_hook=True` fails with `[privacy-gate]` |
| 4 | Draft bundle committed (clean), no approved bundle, untracked `notes.txt` | `tests/test_guards.py` | `stop_hook=True` fails with `No approved spec found` |
| 5 | Dirty draft bundle, no approved bundle, dirty non-exempt file | `tests/test_guards.py` | `stop_hook=False` fails; `staged=True` fails; `staged=True, stop_hook=True` fails |
| 6 | Approved bundle that declares the dirty file, no dirty draft bundle | `tests/test_guards.py` | `stop_hook=True` passes, `spec_slug` is the approved slug |
| 6 | Approved bundle, dirty undeclared file, no dirty draft bundle | `tests/test_guards.py` | `stop_hook=True` fails with `Undeclared files modified` |
| 1, 5 | CLI end to end: dirty draft bundle, untracked `notes.txt` | `tests/test_cli.py` | `verify --stop-hook` with `{"stop_hook_active": false}` exits `0`; `verify` exits `2`; `verify --staged` (after `git add notes.txt`) exits `2` |
| 1 | CLI wiring | `tests/test_cli.py::test_cli_verify_stop_hook_false_or_absent_runs_guards_and_staged` | fake receives `stop_hook=True` and `staged=True` |
| 7 | `stop_hook_active: true` | existing `tests/test_cli.py::test_cli_verify_stop_hook_active_true_skips_guards_and_telemetry` | Exit `0`, guards not called |
| 8 | Invalid payloads | existing `tests/test_cli.py::test_cli_verify_stop_hook_invalid_inputs_exit_1_without_pii` and `..._invalid_binary_and_stream_errors_exit_1` | Exit `1` |
| 9 | Regression | full suite | `uv run pytest tests/test_cli.py tests/test_adapters.py tests/adversarial/test_stop_hook_guard_redteam.py tests/test_guards.py` passes |
| - | Symlink safety | `tests/test_guards.py` | A bundle whose `spec.md` is a symlink to a file outside the bundle does not count as draft; `stop_hook=True` still fails with `No approved spec found` |

Run the full gate after implementation:

```bash
uv run pytest
uv run saarthi verify
```
