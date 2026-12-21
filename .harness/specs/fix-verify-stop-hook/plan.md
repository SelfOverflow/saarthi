---
status: completed
---
# Implementation Plan: Fix verify stop hook in claude code

Each code milestone starts with a failing test and touches at most 2 files.
All new `run_all_guards` tests use a real temporary Git repo from `_init_git_repo`, bundles from `create_spec_bundle`, and `HarnessConfig()` defaults unless a milestone says otherwise.
Use only synthetic test data.

## Milestone 1: Drafting-phase detection helper

- Goal: add `has_dirty_draft_bundle(repo_root, specs_dir_rel, changed)` to `src/saarthi/specs.py` (spec 2.1).
- Files: `src/saarthi/specs.py`, `tests/test_guards.py`.
- ACs: supports 1, 2, 4. Covers spec 2.1 rules 1-7.
- Red: in `tests/test_guards.py`, add `has_dirty_draft_bundle` to the existing `from saarthi.specs import ...` line. Add `test_has_dirty_draft_bundle_matches_only_changed_draft_bundles(tmp_path)`. It needs no Git repo. It calls the helper with explicit `changed` lists and asserts:
  - a draft bundle `drafting` with `changed=[".harness/specs/drafting/spec.md"]` returns `True`;
  - the same with `specs_dir_rel=".harness/specs/"` (trailing slash) returns `True`;
  - `changed=[".harness/specs/drafting"]` (bare slug path, no file) returns `False`;
  - `changed=["notes.txt"]` and `changed=[]` return `False`;
  - an approved bundle `done` (frontmatter `status: approved`) with `changed=[".harness/specs/done/plan.md"]` returns `False`;
  - a missing bundle `changed=[".harness/specs/ghost/spec.md"]` returns `False`;
  - a traversal path `changed=[".harness/specs/../x/spec.md"]` returns `False`.
- Expected failure: `ImportError: cannot import name 'has_dirty_draft_bundle'` at collection.
- Green: add the function next to `get_active_spec`. Follow spec 2.1 exactly: `PurePosixPath` prefix normalization, slug collection that requires `<prefix><slug>/<file>`, the containment check with `except OSError, RuntimeError`, `_read_safe_utf8(spec_dir / "spec.md", spec_dir)`, and `extract_frontmatter_status(...) == "draft"`. Add the `shortcut:` comment from spec 2.1 verbatim. Print nothing.
- Refactor: none.
- Run: `uv run pytest tests/test_guards.py::test_has_dirty_draft_bundle_matches_only_changed_draft_bundles -q`

## Milestone 2: Skip the "No approved spec" check on the stop-hook path

- Goal: add `stop_hook: bool = False` to `run_all_guards` and skip only the `[spec-gate] No approved spec found` check in the drafting phase (spec 2.2, first part).
- Files: `src/saarthi/guards/runner.py`, `tests/test_guards.py`.
- ACs: 1, 3, 4, 5.
- Red: add these tests to `tests/test_guards.py`:
  - `test_stop_hook_skips_spec_gate_for_dirty_draft_bundle` (AC 1): create an uncommitted draft bundle and an untracked `notes.txt`. Assert `run_all_guards(tmp_path, HarnessConfig(), stop_hook=True)` passes and `spec_slug == ""`.
  - `test_stop_hook_drafting_still_runs_other_gates` (AC 3): with a dirty draft bundle and an untracked `notes.txt`, set `cfg.skills.minimal_diff.max_files = 0`. Assert `stop_hook=True` fails with `[minimal-diff]`. Then reset `max_files` and add a `.py` file that logs a synthetic `patient_id`, as `test_blocks_undeclared_file_edits_and_pii_log_leaks` does. Assert `stop_hook=True` fails with `[privacy-gate]`.
  - `test_stop_hook_stays_strict_for_clean_draft_bundle` (AC 4): create a draft bundle and commit it. Add an untracked `notes.txt`. Assert `stop_hook=True` fails with `No approved spec found`.
  - `test_plain_and_staged_verify_stay_strict_with_dirty_draft_bundle` (AC 5): with a dirty draft bundle and `notes.txt`, assert `stop_hook=False` fails. Run `git add -A`. Assert `staged=True` fails and `staged=True, stop_hook=True` fails. Each reason contains `No approved spec found`.
- Expected failure: `TypeError: run_all_guards() got an unexpected keyword argument 'stop_hook'`. The `stop_hook=False` call in the AC 5 test also raises it.
- Green: add `stop_hook: bool = False` to the signature. Import `has_dirty_draft_bundle`. In section 1, compute `drafting = stop_hook and not staged and has_dirty_draft_bundle(cwd, config.workflow.specs_dir, changed)`. Add `and not drafting` to the "No approved spec" condition. Do not change `active_spec` yet.
- Refactor: none.
- Run: `uv run pytest tests/test_guards.py::test_stop_hook_skips_spec_gate_for_dirty_draft_bundle tests/test_guards.py::test_stop_hook_drafting_still_runs_other_gates tests/test_guards.py::test_stop_hook_stays_strict_for_clean_draft_bundle tests/test_guards.py::test_plain_and_staged_verify_stay_strict_with_dirty_draft_bundle -q`

## Milestone 3: Skip the stale approved-bundle scope check in the drafting phase

- Goal: in the drafting phase, do not select an active spec, so target validation and the `Undeclared files modified` check do not run (spec 2.2, second part).
- Files: `src/saarthi/guards/runner.py`, `tests/test_guards.py`.
- ACs: 2, 6. Also covers the symlink-safety row of the Verification Matrix.
- Red: add these tests to `tests/test_guards.py`:
  - `test_stop_hook_drafting_skips_scope_check_of_stale_approved_bundle` (AC 2): create bundle `old` that declares only `src/other.py`, approve it with `approve_spec`, and commit it. Create an uncommitted draft bundle `new`. Write `src/app.py`. Assert `stop_hook=True` passes and `Undeclared files modified` is not in the reason. Assert `stop_hook=False` still fails with `Undeclared files modified`.
  - `test_stop_hook_without_dirty_draft_runs_full_spec_gate` (AC 6): approve bundle `feat` that declares `src/app.py`. Write `src/app.py`. Assert `stop_hook=True` passes and `spec_slug == "feat"`. Add an untracked `undeclared.py`. Assert `stop_hook=True` fails with `Undeclared files modified`.
  - `test_stop_hook_ignores_draft_spec_symlinked_outside_bundle`: create bundle dir `linked` whose `spec.md` is a symlink to a file outside the bundle that has `status: draft`. Add an untracked `notes.txt`. Assert `stop_hook=True` fails with `No approved spec found`.
- Expected failure: the AC 2 test fails with `[spec-gate] Undeclared files modified: src/app.py`. The AC 6 and symlink tests already pass. They guard the change.
- Green: change the `active_spec` line to `active_spec = None if drafting else get_active_spec(cwd / config.workflow.specs_dir)`. Keep `and not drafting` from Milestone 2.
- Refactor: none.
- Run: `uv run pytest tests/test_guards.py::test_stop_hook_drafting_skips_scope_check_of_stale_approved_bundle tests/test_guards.py::test_stop_hook_without_dirty_draft_runs_full_spec_gate tests/test_guards.py::test_stop_hook_ignores_draft_spec_symlinked_outside_bundle -q`

## Milestone 4: CLI wiring and help text

- Goal: `saarthi verify` passes `stop_hook=stop_hook` to `run_all_guards` (spec 2.3, 2.6).
- Files: `src/saarthi/cli.py`, `tests/test_cli.py`.
- ACs: 1, 5, 7, 8.
- Red:
  - Edit `test_cli_verify_stop_hook_false_or_absent_runs_guards_and_staged`. Change the fake to `fake_guards(root, _cfg, *, staged=False, stop_hook=False)`. Record `(root, staged, stop_hook)`. Assert `calls == [(tmp_path.resolve(), True, True), (tmp_path.resolve(), True, True)]`.
  - Add `test_cli_verify_stop_hook_skips_spec_gate_for_dirty_draft_bundle`. Initialize Git inline, as `test_cli_verify_modes_exit_2_on_invalid_active_spec_and_0_when_valid` does. Save `HarnessConfig()`. Create an uncommitted draft bundle and an untracked `notes.txt`. Assert `verify --stop-hook` with input `{"stop_hook_active": false}` exits `0` and prints no new line. Assert plain `verify` exits `2`. Run `git add notes.txt`. Assert `verify --staged` exits `2`.
- Expected failure: the edited test fails on the `calls` assertion with `stop_hook=False`. The new test fails because `verify --stop-hook` exits `2`.
- Green: change the call to `run_all_guards(root, cfg, staged=staged, stop_hook=stop_hook)`. Replace the `--stop-hook` help text with the text in spec 2.3. Do not change `_should_skip_stop_hook`.
- Refactor: none.
- Run: `uv run pytest tests/test_cli.py::test_cli_verify_stop_hook_false_or_absent_runs_guards_and_staged tests/test_cli.py::test_cli_verify_stop_hook_skips_spec_gate_for_dirty_draft_bundle tests/test_cli.py::test_cli_verify_stop_hook_active_true_skips_guards_and_telemetry tests/test_cli.py::test_cli_verify_stop_hook_invalid_inputs_exit_1_without_pii tests/test_cli.py::test_cli_verify_stop_hook_invalid_binary_and_stream_errors_exit_1 -q`

## Milestone 5: README (docs, no test)

- Goal: document the drafting-phase skip (spec 2.5).
- Files: `README.md`.
- ACs: none (docs).
- Change: under `### Preventing Infinite Stop-Hook Loops (`--stop-hook`)`, add one bullet after the `"stop_hook_active": false` bullet. State that while a bundle under `workflow.specs_dir` has `spec.md` at `status: draft` and has uncommitted or untracked changes, `--stop-hook` skips the spec gate only. State that all other gates still run, and that `saarthi verify` and `saarthi verify --staged` stay strict.
- Red, Green, Refactor: not applicable.

## Milestone 6: Full suite and lint

- Goal: confirm no regressions.
- Files: none.
- ACs: 9.
- Run, in order:
  - `uv run pytest -q`
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src`
- All four commands must exit `0`. These are the lint commands in `.harness/harness.toml`. The repo has no Makefile.

## Milestone 7: Mark old approved bundles completed (manual, non-TDD)

- Done on 2026-12-21, before Milestone 1, by user decision. Without it, `get_active_spec` picked `asd-ste100`, and the stop hook blocked every implementation turn.
- After Milestone 6, run only `uv run saarthi verify`.
- This is manual cleanup. It is not a code change, and it has no test.
- Change `status: approved` to `status: completed` in the frontmatter of `requirements.md`, `spec.md` and `plan.md` of each bundle: `asd-ste100`, `centralize-skill`, `eval-feature-prep-files`, `github-install`, `langsmith-hardening`, `spec-target-files-correction`, `stop-hook-guard`.
- Use the existing completed bundles (for example `format-and-hooks`) as the model.
- Then run `uv run saarthi verify`.

## Notes

- Milestone 7 edits 21 files under `.harness/specs/`. These files are not in the spec Target Files list, and the count is over the 2-file milestone limit. The spec and `requirements.md` require this step as manual cleanup, so the plan keeps it last and manual. `.harness/` paths are exempt from the spec gate.
- Spec section "Run the full gate after implementation" lists `uv run saarthi verify`. In this repo, `get_active_spec` picks `asd-ste100` first (alphabetical order). Plain `saarthi verify` then fails with `Undeclared files modified` on the files of this change, also after `saarthi spec approve fix-verify-stop-hook`. It can pass only after Milestone 7. For this reason, Milestone 6 does not run `uv run saarthi verify`, and Milestone 7 runs it. Milestone 7 is now done, and `fix-verify-stop-hook` is the active spec.
- In Milestone 3, the AC 6 and symlink tests pass before the Green change. They are guard tests, not Red tests. Only the AC 2 test is Red there.
