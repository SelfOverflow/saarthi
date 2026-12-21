---
status: completed
---
# Requirements: Fix verify stop hook in claude code

## Problem

The Claude Code `Stop` and `SubagentStop` hooks run `saarthi verify --stop-hook` after every agent turn.
This also happens during the drafting phase (`requirements.md`, `spec.md`, `plan.md` at `status: draft`).
In that phase no approved spec exists, so the spec gate fails with exit code `2`.
Claude Code treats exit code `2` as "block the stop" and sends `stderr` back to the agent.
The agent then gets a gate error for work that is not implementation work.

The user does not want the requirements and planning phase covered by the verify stop hook.

## Current Behaviour

- Hook registration:
  - `.claude/settings.json` runs `saarthi verify --stop-hook` under `hooks.Stop` and `hooks.SubagentStop`.
  - `src/saarthi/adapters/claude.py:29-32` and `:55-57` generate these entries.
  - `src/saarthi/adapters/gemini.py:38-39` registers the same command under `AfterAgent`.
  - `src/saarthi/adapters/agy.py:71-72` registers plain `saarthi verify` (no `--stop-hook`) under `AfterAgent`.
- `--stop-hook` handling: `src/saarthi/cli.py:453-455` skips verification only when the payload has `stop_hook_active: true`. It has no phase check.
- Phase signal: the only phase signal is the YAML frontmatter `status` value (`src/saarthi/specs.py:226-238`).
  - `saarthi spec new` writes all three files with `status: draft` (`src/saarthi/specs.py:284-289`).
  - `saarthi spec approve` changes `status: draft` to `status: approved` in all three files at once (`src/saarthi/specs.py:349-360`).
- Active spec: `get_active_spec` returns the first bundle, in alphabetical order, whose `spec.md` is `status: approved` (`src/saarthi/specs.py:371-383`). Draft bundles are ignored. If no bundle is approved, it returns `None`.
- Root cause: `run_all_guards` fails when there is at least one non-exempt changed file and no approved spec (`src/saarthi/guards/runner.py:126-132`).
  - Files under `.harness/` and `workflow.exempt_paths` are not "non-exempt" (`src/saarthi/guards/runner.py:113`).
  - Any other dirty or untracked file triggers the failure. Examples: earlier work in progress, an untracked `.gitignore`, a scratch file.
  - `get_changed_files` includes untracked files (`src/saarthi/guards/git_utils.py:69-73`).
- Second cause (stale approved bundles): when older bundles are `status: approved`, `get_active_spec` picks the first one alphabetically. In this repo that is `asd-ste100`. While the user drafts a new bundle, `run_all_guards` checks the dirty files against that stale bundle and fails with `[spec-gate] Undeclared files modified` (`src/saarthi/guards/runner.py:141-148`).
- This repo has 7 approved bundles and 2 old draft bundles (`eval-prep-bullets-trap`, `eval-prep-demo`). So "any draft bundle exists" cannot mark the drafting phase.
- Reproduction (temporary Git repo, one draft bundle):
  - Only `.harness/specs/<slug>/*.md` changed: `saarthi verify --stop-hook` passes (exit `0`).
  - Add one untracked `notes.txt`: it fails with `[spec-gate] No approved spec found. Create and approve a spec via \`saarthi spec\` first.` (exit `2`).

## Desired Behaviour

- Drafting phase: at least one bundle under `workflow.specs_dir` has `spec.md` at `status: draft`, and that bundle has uncommitted or untracked changes in Git.
  - Old draft bundles with no uncommitted changes do not count.
  - After `saarthi spec approve <slug>`, the bundle is not at `status: draft`, so it does not mark the drafting phase.
- When `saarthi verify --stop-hook` runs in the drafting phase, it skips the whole spec gate (section 1 in `src/saarthi/guards/runner.py`):
  - the `[spec-gate] No approved spec found` check,
  - the active-spec target validation,
  - the `[spec-gate] Undeclared files modified` scope check.
- The skip is silent. It prints no extra line.
- All other gates still run in the drafting phase: protected paths, minimal-diff budgets, privacy (zero-PII and secrets), language, lint and test.
- Outside the drafting phase, `saarthi verify --stop-hook` behaves as it does now.
- `saarthi verify` (without `--stop-hook`) and `saarthi verify --staged` (pre-commit) keep the current strict behaviour in all phases.
- The fix lives in `saarthi verify` on the `--stop-hook` path. Every host that calls `--stop-hook` gets it: Claude Code (`Stop`, `SubagentStop`) and Gemini CLI (`AfterAgent`).

## Scope

- Detection of the drafting phase from frontmatter `status` and Git changed files.
- `saarthi verify --stop-hook` behaviour in the drafting phase.
- Tests for the new behaviour and for the unchanged strict behaviour of plain `verify` and `verify --staged`.

## Out of Scope

- Changes to hook registration in `.claude/settings.json` or the adapters. No `saarthi sync` is necessary.
- The `agy` adapter. Its hook runs plain `saarthi verify` (`src/saarthi/adapters/agy.py:71-72`) and stays strict.
- A pointer file, a new frontmatter value, or a new "phase" field.
- A change to how `get_active_spec` picks among several approved bundles outside the drafting phase.

## Post-Implementation Step

- After the fix is implemented and verified, change the frontmatter of the older approved bundles to `status: completed`, in all three files of each bundle. The bundles are `asd-ste100`, `centralize-skill`, `eval-feature-prep-files`, `github-install`, `langsmith-hardening`, `spec-target-files-correction`, and `stop-hook-guard`.
- The CLI has no `complete` command. Edit the frontmatter by hand, as the existing completed bundles (for example `format-and-hooks`) show.
- `get_active_spec` ignores `status: completed` because `_is_approved` accepts only `approved` (`src/saarthi/specs.py:273-274`), so this step removes the stale-approved bundles from the active-spec selection.
- This step is cleanup only. The fix must pass all acceptance criteria before this step, so it still covers repos that keep old approved bundles.

## Acceptance Criteria

1. Given a dirty draft bundle, no approved bundle, and a non-exempt dirty file, `saarthi verify --stop-hook` does not fail on the spec gate. With all other gates passing, it exits `0`.
2. Given a dirty draft bundle, an older approved bundle, and a non-exempt dirty file that the older bundle does not declare, `saarthi verify --stop-hook` does not fail with `[spec-gate] Undeclared files modified`.
3. Given a dirty draft bundle and a gate failure outside the spec gate (for example a privacy or minimal-diff failure), `saarthi verify --stop-hook` still exits `2` with that gate's message.
4. Given only committed (clean) draft bundles, no approved bundle, and a non-exempt dirty file, `saarthi verify --stop-hook` still exits `2` with `[spec-gate] No approved spec found`.
5. Given a dirty draft bundle, `saarthi verify` and `saarthi verify --staged` still exit `2` on the spec gate, as they do now.
6. Given an approved bundle and no dirty draft bundle, `saarthi verify --stop-hook` runs all gates as it does now.
7. Given `stop_hook_active: true`, the current skip at `src/saarthi/cli.py:453-455` is unchanged.
8. Invalid hook payloads still exit `1`, as `tests/test_cli.py:380-400` requires.
9. Existing tests in `tests/test_cli.py`, `tests/test_adapters.py`, and `tests/adversarial/test_stop_hook_guard_redteam.py` pass.

## Security and Privacy Boundaries

- The skip removes only the spec gate, only on the stop-hook path, and only in the drafting phase. Privacy, protected-path and diff-budget gates stay active.
- The pre-commit hook (`saarthi verify --staged`, `src/saarthi/hooks.py:10`) stays strict. It still blocks commits without an approved spec and commits with undeclared files.
- Known limit: if the user implements an approved bundle while a different draft bundle is dirty, the stop hook does not run the scope check. The pre-commit hook still catches undeclared files at commit time.
- Known limit: a user can mark the drafting phase on purpose by editing any draft bundle. The pre-commit hook is the real enforcement point.
- The detection reads only frontmatter of `spec.md` files under `workflow.specs_dir` and Git status. It does not read `.env*`, keys, or other blocked paths.

## Decisions

1. Skip scope: skip only the spec gate. Keep all other gates. (User decision.)
2. Drafting signal: a bundle with `spec.md` at `status: draft` that has uncommitted or untracked changes in Git. (User decision.)
3. Fix location: `saarthi verify`, on the `--stop-hook` path only. (User decision.)
4. Hosts: all hosts that call `--stop-hook` (Claude Code and Gemini CLI). `agy` stays strict. (User decision.)
5. Output: skip silently. Print no extra line. (User decision.)
6. Stale approved bundles: in scope. The drafting phase also skips the scope check against an older approved bundle. (User decision.)
