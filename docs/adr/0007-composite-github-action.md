# ADR 0007: Composite GitHub Action Architecture & Security Boundaries

## Status
Accepted

## Date
2026-12-28

## Context
Users adopting `gfm-math-lint` in CI need a low-friction GitHub Action supporting linting (`check` / `fix`), offline verification (`verify`), shell scanning (`check-shell`), and synthetic `/markdown` calibration (`probe`), without duplicating CLI formatting logic, leaking `GITHUB_TOKEN` to offline steps, or breaking across Linux/Windows runners and multi-step jobs.

## Decision
Implement `actions/gfm-math-lint-action` as a composite GitHub Action with five explicit design constraints:
1. **Pinned Default Version (`version: "1.0.0"`):** Install a pinned PyPI release by default (`latest` and `local` remain opt-in), and pin upstream action steps (`astral-sh/setup-uv`) by immutable 40-char commit SHA.
2. **CLI-Owned JSON Sidecar (`--json-report PATH`):** Never re-implement CLI annotation formatting inside `action.yml` or import private package helpers. When `json-output` or `post-comment` is enabled, pass `--json-report` to the CLI so stdout preserves the exact requested `--format` (`github` / `text` / `json`) with zero drift.
3. **Scoped Token Exposure:** Pass `inputs.github-token` only into steps/modes that perform GitHub API calls (`probe` without `--offline`, `verify --remote`, and `post-comment`), never exporting `GITHUB_TOKEN` / `GH_TOKEN` to offline `check`, `fix`, or `check-shell` runs.
4. **Idempotent, Safe PR Comments:** Tag summary comments with a hidden mode marker (`<!-- gfm-math-lint-action:<mode> -->`), edit existing comments in place via `gh api -X PATCH` (or create via `gfm-math-lint comment --repo "$GITHUB_REPOSITORY" --file`), and wrap diagnostic messages in dynamically fenced Markdown code spans so raw `$` and `\` tokens never corrupt comment rendering.
5. **Cross-Platform, Re-Entrant Venv Isolation:** Run `uv venv --clear`, resolve `Scripts/*.exe` on Windows vs `bin/*` on POSIX, and split `paths` with `shlex.split(..., posix=False)` so Windows backslash paths and multi-step invocations in the same job work reliably.

## Consequences
### Positive
- Annotations remain identical whether or not `json-output` or `post-comment` is configured.
- Offline linting steps never receive a GitHub API token in their process environment.
- Re-running the action multiple times in a single job (e.g., `check` then `check-shell`) and running on `windows-latest` both work without friction.

### Negative
- Requires `gfm-math-lint >= 1.0.0` (which provides `--json-report`).
