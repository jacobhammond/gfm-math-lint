"""Command line interface for gfm-math-lint."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from gfm_math_lint._version import __version__
from gfm_math_lint.comment import create_issue, create_pr, post_comment, preview_markdown
from gfm_math_lint.config import load_config
from gfm_math_lint.linter import (
    Linter,
    _escape_workflow_data,
    _escape_workflow_property,
    format_violation_github,
    format_violation_text,
    span_diff_to_dict,
    violation_to_dict,
)
from gfm_math_lint.probe import run_probes
from gfm_math_lint.rules.base import SAFE_SUBSET_DOCS_URL, get_verification_docs_url
from gfm_math_lint.rules.shell_rules import RuleS01
from gfm_math_lint.verifier import (
    VerificationIssue,
    build_preview_html,
    open_in_browser,
    verify_file_detailed,
    verify_markdown_detailed,
)


def get_version() -> str:
    """Get package version."""
    return __version__


def _write_json_report(report_path: str | None, payload: dict[str, Any]) -> None:
    """Write structured JSON diagnostics payload to ``report_path`` if specified."""
    if not report_path:
        return
    out_path = Path(report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def get_parser() -> argparse.ArgumentParser:
    """Return the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="gfm-math-lint",
        description="Linter and auto-fixer for GitHub-Flavored Markdown math, tables, code fences, and Mermaid",
        epilog=f"Safe Subset Cheat Sheet: {SAFE_SUBSET_DOCS_URL}",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # check subcommand
    check_parser = subparsers.add_parser("check", help="Check markdown files for GFM math & rule violations")
    check_parser.add_argument("paths", nargs="*", default=["."], help="Files or directories to check")
    check_parser.add_argument("--fix", action="store_true", help="Automatically fix detected violations")
    check_parser.add_argument("--diff", action="store_true", help="Print unified diff of suggested fixes")
    check_parser.add_argument("--config", help="Path to pyproject.toml configuration file")
    check_parser.add_argument(
        "--format",
        choices=["text", "github", "json"],
        default="text",
        help="Output format (default: text)",
    )
    check_parser.add_argument(
        "--target",
        choices=["dual", "github", "vscode"],
        default=None,
        help="Target rendering engine profile (dual, github, vscode)",
    )
    check_parser.add_argument(
        "--json-report",
        help="Optional file path to write structured JSON diagnostics alongside --format output",
    )

    # fix subcommand (shortcut for check --fix)
    fix_parser = subparsers.add_parser("fix", help="Automatically fix detected violations in-place")
    fix_parser.add_argument("paths", nargs="*", default=["."], help="Files or directories to fix")
    fix_parser.add_argument("--config", help="Path to pyproject.toml configuration file")
    fix_parser.add_argument(
        "--format",
        choices=["text", "github", "json"],
        default="text",
        help="Output format (default: text)",
    )
    fix_parser.add_argument(
        "--target",
        choices=["dual", "github", "vscode"],
        default=None,
        help="Target rendering engine profile (dual, github, vscode)",
    )
    fix_parser.add_argument(
        "--json-report",
        help="Optional file path to write structured JSON diagnostics alongside --format output",
    )

    # check-shell subcommand
    shell_parser = subparsers.add_parser(
        "check-shell",
        help="Scan shell scripts and workflows for unsafe math expansion",
    )
    shell_parser.add_argument("paths", nargs="*", default=["."], help="Files or directories to check")
    shell_parser.add_argument(
        "--format",
        choices=["text", "github", "json"],
        default="text",
        help="Output format (default: text)",
    )
    shell_parser.add_argument(
        "--json-report",
        help="Optional file path to write structured JSON diagnostics alongside --format output",
    )

    # comment subcommand
    comment_parser = subparsers.add_parser(
        "comment",
        aliases=["post"],
        help="Safely post GFM comments, issues, and PRs to GitHub via gh CLI",
    )
    comment_parser.add_argument("--pr", type=int, help="Pull request number to comment on")
    comment_parser.add_argument("--issue", type=int, help="Issue number to comment on")
    comment_parser.add_argument("--create-issue", action="store_true", help="Create a new GitHub issue")
    comment_parser.add_argument("--create-pr", action="store_true", help="Create a new GitHub pull request")
    comment_parser.add_argument("--title", help="Title for newly created issue or pull request")
    comment_parser.add_argument("--label", action="append", dest="labels", help="Label to apply (can be repeated)")
    comment_parser.add_argument(
        "--assignee", action="append", dest="assignees", help="Assignee to assign (can be repeated)"
    )
    comment_parser.add_argument("--milestone", help="Milestone title or number")
    comment_parser.add_argument("--base", help="Target base branch for pull request")
    comment_parser.add_argument("--head", help="Source head branch for pull request")
    comment_parser.add_argument("--file", help="File containing markdown comment")
    comment_parser.add_argument("--repo", help="Target GitHub repository (owner/repo)")
    comment_parser.add_argument("--token", help="GitHub Personal Access Token for API requests")
    comment_parser.add_argument("--preview", action="store_true", help="Preview rendered HTML via GitHub API")

    # verify subcommand
    verify_parser = subparsers.add_parser(
        "verify",
        help="Verify GFM math and diagrams locally (pass --remote for GitHub Markdown API)",
    )
    verify_parser.add_argument("paths", nargs="*", default=["."], help="Files or directories to verify")
    verify_parser.add_argument("--config", help="Path to pyproject.toml configuration file")
    verify_parser.add_argument("--token", help="GitHub Personal Access Token for API requests")
    verify_parser.add_argument(
        "--remote",
        action="store_true",
        help="Send markdown to GitHub /markdown REST API instead of running the local emulator",
    )
    verify_parser.add_argument(
        "--preview-dir",
        help="Directory to render high-DPI PNG previews of Mermaid diagrams via mmdc",
    )
    verify_parser.add_argument(
        "--no-katex",
        action="store_true",
        help="Disable optional local Node.js KaTeX validation",
    )
    verify_parser.add_argument(
        "--strict-katex",
        action="store_true",
        help="Treat KaTeX strict warnings (e.g. unknownSymbol) as verification errors",
    )
    verify_parser.add_argument("--html", help="Path to write rendered HTML preview document")
    verify_parser.add_argument("--browser", action="store_true", help="Open rendered preview in web browser")
    verify_parser.add_argument(
        "--stdout",
        "--raw",
        action="store_true",
        dest="stdout",
        help="Print rendered HTML directly to standard output",
    )
    verify_parser.add_argument(
        "--format",
        choices=["text", "github", "json"],
        default="text",
        help="Output format (default: text)",
    )
    verify_parser.add_argument(
        "--json-report",
        help="Optional file path to write structured JSON diagnostics alongside --format output",
    )

    # probe subcommand
    probe_parser = subparsers.add_parser(
        "probe",
        help="Calibrate local GFM emulator against synthetic GitHub /markdown probes (zero user data sent)",
    )
    probe_parser.add_argument("--token", help="GitHub Personal Access Token for API requests")
    probe_parser.add_argument(
        "--offline",
        action="store_true",
        help="Run built-in synthetic probes against the local emulator only without network calls",
    )
    probe_parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format (default: text)",
    )
    probe_parser.add_argument(
        "--json-report",
        help="Optional file path to write structured JSON diagnostics alongside --format output",
    )

    return parser


DEFAULT_EXCLUDE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    ".tox",
    ".nox",
    "build",
    "dist",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "site-packages",
}


def collect_markdown_files(paths: list[str], root_dir: Path) -> tuple[list[Path], list[str]]:
    """Collect all markdown files under specified paths, pruning common build and virtualenv trees."""
    found: list[Path] = []
    missing: list[str] = []

    for p_str in paths:
        p = Path(p_str)
        if not p.exists():
            missing.append(p_str)
            continue
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDE_DIRS and not d.startswith(".")]
                for f in sorted(files):
                    if f.endswith((".md", ".markdown")):
                        found.append(Path(root) / f)

    # Deduplicate while preserving order
    seen: set[Path] = set()
    result: list[Path] = []
    for file_item in found:
        resolved = file_item.resolve()
        if resolved not in seen:
            seen.add(resolved)
            result.append(file_item)
    return result, missing


def collect_shell_files(paths: list[str]) -> tuple[list[Path], list[str]]:
    """Collect shell scripts and CI workflow files under specified paths."""
    found: list[Path] = []
    missing: list[str] = []

    for p_str in paths:
        p = Path(p_str)
        if not p.exists():
            missing.append(p_str)
            continue
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDE_DIRS and not d.startswith(".")]
                for f in sorted(files):
                    if f.endswith((".sh", ".yml", ".yaml")):
                        found.append(Path(root) / f)

    seen: set[Path] = set()
    result: list[Path] = []
    for file_item in found:
        resolved = file_item.resolve()
        if resolved not in seen:
            seen.add(resolved)
            result.append(file_item)
    return result, missing


def cmd_check(args: argparse.Namespace) -> int:
    """Execute 'check' subcommand."""
    root_dir = Path.cwd()
    config_path = Path(args.config) if getattr(args, "config", None) else None
    try:
        config = load_config(config_path, is_explicit=bool(getattr(args, "config", None)))
    except (FileNotFoundError, ValueError) as e:
        sys.stderr.write(f"Configuration error: {e}\n")
        return 2

    target = getattr(args, "target", None)
    if target is not None:
        config.target = target

    linter = Linter(config=config, root_dir=root_dir)

    md_files, missing = collect_markdown_files(args.paths, root_dir)
    if missing:
        for m in missing:
            sys.stderr.write(f"Error: Path does not exist: {m}\n")
        return 2

    total_violations = 0
    total_modified = 0
    total_would_modify = 0
    is_json = args.format == "json"
    json_report_path: str | None = getattr(args, "json_report", None)
    collect_json = is_json or bool(json_report_path)
    json_files: list[dict[str, Any]] = []
    total_fixed_count = 0
    total_remaining_count = 0
    total_intended_spans = 0
    total_received_spans = 0
    total_span_diffs = 0

    format_fn = format_violation_github if args.format == "github" else format_violation_text

    for file_path in md_files:
        if config.is_file_excluded(file_path, root_dir):
            continue

        try:
            res = linter.lint_file(file_path, fix=args.fix or args.diff, in_place=args.fix)
        except (OSError, UnicodeDecodeError) as e:
            sys.stderr.write(f"Error reading {file_path}: {e}\n")
            total_violations += 1
            if collect_json:
                json_files.append(
                    {
                        "file": str(file_path),
                        "target": config.target,
                        "modified": False,
                        "error": str(e),
                        "violations": [],
                        "fixed_violations": [],
                        "remaining_violations": [],
                        "span_diff": {"intended_count": 0, "received_count": 0, "diffs": []},
                    }
                )
            continue
        except Exception as e:
            sys.stderr.write(f"Internal error processing {file_path}: {e}\n")
            return 2

        if args.fix:
            total_fixed_count += len(res.fixed_violations)
            total_remaining_count += len(res.remaining_violations)
            total_intended_spans += res.span_diff.intended_count
            total_received_spans += res.span_diff.received_count
            total_span_diffs += len(res.span_diff.diffs)
            total_violations += len(res.remaining_violations)
            if res.modified:
                total_modified += 1
            if collect_json:
                json_files.append(res.to_json_dict(target=config.target))
            if not is_json:
                if args.diff and res.diff:
                    sys.stdout.write(res.diff)
                if res.modified and args.format == "text":
                    sys.stdout.write(f"Fixed {len(res.fixed_violations)} violation(s) in {file_path}\n")
                for v in res.remaining_violations:
                    sys.stdout.write(format_fn(v, str(file_path)) + "\n")
        else:
            init_sd = res.initial_span_diff
            total_remaining_count += len(res.violations)
            total_intended_spans += init_sd.intended_count
            total_received_spans += init_sd.received_count
            total_span_diffs += len(init_sd.diffs)
            total_violations += len(res.violations)
            if args.diff and res.modified:
                total_would_modify += 1
            if collect_json:
                entry: dict[str, Any] = {
                    "file": res.file_path,
                    "target": config.target,
                    "modified": False,
                    "violations": [violation_to_dict(v) for v in res.violations],
                    "fixed_violations": [],
                    "remaining_violations": [violation_to_dict(v) for v in res.violations],
                    "span_diff": {
                        "intended_count": init_sd.intended_count,
                        "received_count": init_sd.received_count,
                        "diffs": [span_diff_to_dict(d) for d in init_sd.diffs],
                    },
                }
                if args.diff:
                    entry["would_modify"] = res.modified
                    entry["diff"] = res.diff
                json_files.append(entry)
            if not is_json:
                if args.diff and res.diff:
                    sys.stdout.write(res.diff)
                for v in res.violations:
                    sys.stdout.write(format_fn(v, str(file_path)) + "\n")

    if collect_json:
        payload = {
            "version": get_version(),
            "command": "fix" if args.fix else "check",
            "target": config.target,
            "summary": {
                "files_checked": len(json_files),
                "files_modified": total_modified,
                "total_violations": total_violations,
                "fixed_violations": total_fixed_count,
                "remaining_violations": total_remaining_count,
                "intended_math_spans": total_intended_spans,
                "received_math_spans": total_received_spans,
                "span_diffs": total_span_diffs,
            },
            "files": json_files,
        }
        if is_json:
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        _write_json_report(json_report_path, payload)

    if args.format == "text" and total_violations > 0:
        sys.stderr.write(f"Hint: Safe Subset Cheat Sheet: {SAFE_SUBSET_DOCS_URL}\n")

    if args.fix:
        return 1 if total_violations > 0 else 0
    if total_violations > 0 or total_modified > 0 or total_would_modify > 0:
        return 1
    return 0


def cmd_check_shell(args: argparse.Namespace) -> int:
    """Execute 'check-shell' subcommand."""
    shell_files, missing = collect_shell_files(args.paths)
    if missing:
        for m in missing:
            sys.stderr.write(f"Error: Path does not exist: {m}\n")
        return 2

    rule = RuleS01()
    total_violations = 0
    is_json = args.format == "json"
    json_report_path: str | None = getattr(args, "json_report", None)
    collect_json = is_json or bool(json_report_path)
    json_files: list[dict[str, Any]] = []

    format_fn = format_violation_github if args.format == "github" else format_violation_text

    for file_path in shell_files:
        try:
            with file_path.open("r", encoding="utf-8", newline="") as f:
                content = f.read()
        except (OSError, UnicodeDecodeError) as e:
            sys.stderr.write(f"Error reading {file_path}: {e}\n")
            total_violations += 1
            continue
        except Exception as e:
            sys.stderr.write(f"Internal error processing {file_path}: {e}\n")
            return 2

        lines = content.splitlines(keepends=True)
        violations = rule.check(lines, [], str(file_path))

        if collect_json:
            json_files.append(
                {
                    "file": str(file_path),
                    "violations": [violation_to_dict(v) for v in violations],
                }
            )
        if not is_json:
            for v in violations:
                sys.stdout.write(format_fn(v, str(file_path)) + "\n")

        total_violations += len(violations)

    if collect_json:
        payload = {
            "version": get_version(),
            "command": "check-shell",
            "summary": {
                "files_checked": len(json_files),
                "total_violations": total_violations,
            },
            "files": json_files,
        }
        if is_json:
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        _write_json_report(json_report_path, payload)

    if args.format == "text" and total_violations > 0:
        sys.stderr.write(f"Hint: Safe Subset Cheat Sheet: {SAFE_SUBSET_DOCS_URL}\n")

    if total_violations > 0:
        return 1
    return 0


def cmd_comment(args: argparse.Namespace) -> int:
    """Execute 'comment' / 'post' subcommand."""
    if args.pr is not None and args.issue is not None:
        sys.stderr.write("Error: Cannot specify both --pr and --issue.\n")
        return 2

    action_modes = [
        bool(args.pr is not None),
        bool(args.issue is not None),
        bool(getattr(args, "create_issue", False)),
        bool(getattr(args, "create_pr", False)),
        bool(getattr(args, "preview", False)),
    ]

    if sum(action_modes) == 0:
        sys.stderr.write("Error: Either --pr, --issue, --create-issue, --create-pr, or --preview must be specified.\n")
        return 2

    if sum(action_modes) > 1 and not (args.preview and (args.pr is not None or args.issue is not None)):
        sys.stderr.write("Error: Conflicting target action modes specified.\n")
        return 2

    if (getattr(args, "create_issue", False) or getattr(args, "create_pr", False)) and not getattr(args, "title", None):
        action_name = "--create-issue" if getattr(args, "create_issue", False) else "--create-pr"
        sys.stderr.write(f"Error: --title is required when using {action_name}.\n")
        return 2

    # Read content
    if getattr(args, "file", None):
        p = Path(args.file)
        if not p.is_file():
            sys.stderr.write(f"Error: File not found: {args.file}\n")
            return 2
        try:
            with p.open("r", encoding="utf-8", newline="") as f:
                content = f.read()
        except (OSError, UnicodeDecodeError) as e:
            sys.stderr.write(f"Error reading {args.file}: {e}\n")
            return 2
    else:
        # Read from stdin
        content = sys.stdin.read()

    try:
        if args.preview:
            rendered = preview_markdown(content, token=getattr(args, "token", None))
            sys.stdout.write(rendered + ("\n" if not rendered.endswith("\n") else ""))
            return 0

        if getattr(args, "create_issue", False):
            result = create_issue(
                title=args.title,
                content=content,
                repo=args.repo,
                labels=getattr(args, "labels", None),
                assignees=getattr(args, "assignees", None),
                milestone=getattr(args, "milestone", None),
                token=getattr(args, "token", None),
            )
            url = result.get("url", "")
            sys.stdout.write(f"Successfully created issue: {url}\n" if url else "Successfully created issue.\n")
            return 0

        if getattr(args, "create_pr", False):
            result = create_pr(
                title=args.title,
                content=content,
                repo=args.repo,
                base=getattr(args, "base", None),
                head=getattr(args, "head", None),
                labels=getattr(args, "labels", None),
                assignees=getattr(args, "assignees", None),
                milestone=getattr(args, "milestone", None),
                token=getattr(args, "token", None),
            )
            url = result.get("url", "")
            msg = f"Successfully created pull request: {url}\n" if url else "Successfully created pull request.\n"
            sys.stdout.write(msg)
            return 0

        target_type = "pr" if args.pr is not None else "issue"
        target_id = args.pr if args.pr is not None else (args.issue or 0)
        result = post_comment(
            target_type=target_type,
            target_id=target_id,
            content=content,
            repo=args.repo,
            preview=args.preview,
        )
        sys.stdout.write(f"Successfully posted {target_type} comment on #{target_id}.\n")
        return 0
    except Exception as e:
        sys.stderr.write(f"Error: {e}\n")
        return 2


def _preview_stem_for_path(file_path: Path, root_dir: Path) -> str:
    """Build a collision-free preview filename stem from a file's path relative to `root_dir`."""
    try:
        rel = file_path.resolve().relative_to(root_dir.resolve())
    except ValueError:
        rel = file_path
    parts = [p for p in rel.with_suffix("").parts if p not in (".", "..", "")]
    return "__".join(parts) if parts else file_path.stem


def _verification_issue_to_dict(issue: VerificationIssue) -> dict[str, Any]:
    return {
        "category": issue.category,
        "severity": issue.severity,
        "message": issue.message,
        "snippet": issue.snippet,
        "docs_url": get_verification_docs_url(issue.category),
    }


def _build_verify_json_payload(
    mode: str,
    files: list[dict[str, Any]],
    intended: int,
    received: int,
    errors: int,
    warnings: int,
) -> dict[str, Any]:
    return {
        "version": get_version(),
        "command": "verify",
        "mode": mode,
        "summary": {
            "files_verified": len(files),
            "intended_math_spans": intended,
            "received_math_spans": received,
            "errors": errors,
            "warnings": warnings,
        },
        "files": files,
    }


def cmd_verify(args: argparse.Namespace) -> int:
    """Execute 'verify' subcommand."""
    is_stdout = getattr(args, "stdout", False)
    is_remote = getattr(args, "remote", False)
    is_json = getattr(args, "format", "text") == "json"
    json_report_path: str | None = getattr(args, "json_report", None)
    collect_json = is_json or bool(json_report_path)
    use_katex = not getattr(args, "no_katex", False)
    strict_katex = getattr(args, "strict_katex", False)
    preview_dir_arg = getattr(args, "preview_dir", None)
    preview_dir = Path(preview_dir_arg) if preview_dir_arg else None
    diag_stream = sys.stderr if is_stdout else sys.stdout

    if "-" in args.paths:
        if len(args.paths) > 1:
            sys.stderr.write("Error: Cannot combine stdin ('-') with file paths.\n")
            return 2

        try:
            content = sys.stdin.read()
        except (OSError, UnicodeDecodeError) as e:
            sys.stderr.write(f"Error reading stdin: {e}\n")
            return 2

        if not is_json:
            if is_remote:
                diag_stream.write("Auditing <stdin> against api.github.com...\n")
            else:
                diag_stream.write("Auditing <stdin> locally (offline emulator)...\n")

        try:
            report = verify_markdown_detailed(
                content,
                file_path="<stdin>",
                token=args.token,
                stdout=is_stdout,
                remote=is_remote,
                use_katex=use_katex,
                strict_katex=strict_katex,
                preview_dir=preview_dir,
                preview_stem="stdin",
            )
        except Exception as e:
            sys.stderr.write(f"Error verifying <stdin>: {e}\n")
            return 2

        error_count = sum(1 for i in report.issues if i.severity != "warning")
        warning_count = sum(1 for i in report.issues if i.severity == "warning")

        if collect_json:
            payload = _build_verify_json_payload(
                mode=report.mode,
                files=[
                    {
                        "file": "<stdin>",
                        "mode": report.mode,
                        "intended_count": report.intended_count,
                        "received_count": report.received_count,
                        "issues": [_verification_issue_to_dict(i) for i in report.issues],
                        "mermaid_previews": [str(p) for p in report.mermaid_previews],
                    }
                ],
                intended=report.intended_count,
                received=report.received_count,
                errors=error_count,
                warnings=warning_count,
            )
            if is_json:
                diag_stream.write(json.dumps(payload, indent=2) + "\n")
            _write_json_report(json_report_path, payload)
        if not is_json:
            diag_stream.write(f"<stdin>: Recognized {report.received_count}/{report.intended_count} math spans\n")
            for issue in report.issues:
                if args.format == "github":
                    file_esc = _escape_workflow_property("<stdin>")
                    cat_esc = _escape_workflow_property(issue.category)
                    msg_esc = _escape_workflow_data(f"{issue.message} ({issue.snippet})")
                    level = "warning" if issue.severity == "warning" else "error"
                    diag_stream.write(f"::{level} file={file_esc},title={cat_esc}::{msg_esc}\n")
                else:
                    diag_stream.write(f"<stdin>: [{issue.category}] {issue.message}\n  Snippet: {issue.snippet}\n")

            if report.mermaid_previews:
                diag_stream.write(f"Rendered {len(report.mermaid_previews)} Mermaid preview(s) to {preview_dir}\n")

        if args.html:
            out_path = Path(args.html)
            full_html = build_preview_html(report.rendered_html, title="GFM Math Verification")
            out_path.write_text(full_html, encoding="utf-8")
            if not is_json:
                diag_stream.write(f"Wrote rendered HTML preview to {out_path}\n")

        if args.browser:
            opened_path = open_in_browser(report.rendered_html, title="GFM Math Verification")
            if not is_json:
                diag_stream.write(f"Opened preview in browser ({opened_path})\n")

        if error_count > 0:
            if not is_json:
                sys.stderr.write(f"Verification failed: {error_count} rendering anomaly(ies) detected.\n")
                if args.format == "text":
                    sys.stderr.write(f"Hint: Safe Subset Cheat Sheet: {SAFE_SUBSET_DOCS_URL}\n")
            return 1

        if not is_json:
            diag_stream.write("All files verified cleanly! 0 rendering anomalies detected.\n")
        return 0

    root_dir = Path.cwd()
    config_path = Path(args.config) if getattr(args, "config", None) else None
    try:
        config = load_config(config_path, is_explicit=bool(getattr(args, "config", None)))
    except (FileNotFoundError, ValueError) as e:
        sys.stderr.write(f"Configuration error: {e}\n")
        return 2

    md_files, missing = collect_markdown_files(args.paths, root_dir)
    if missing:
        for m in missing:
            sys.stderr.write(f"Error: Path does not exist: {m}\n")
        return 2

    filtered_files = [f for f in md_files if not config.is_file_excluded(f, root_dir)]
    if not filtered_files:
        if collect_json:
            payload = _build_verify_json_payload(
                mode="remote" if is_remote else "local",
                files=[],
                intended=0,
                received=0,
                errors=0,
                warnings=0,
            )
            if is_json:
                diag_stream.write(json.dumps(payload, indent=2) + "\n")
            _write_json_report(json_report_path, payload)
        if not is_json:
            sys.stderr.write("No markdown files found to verify.\n")
        return 0

    if not is_json:
        if is_remote:
            diag_stream.write(f"Auditing {len(filtered_files)} file(s) against api.github.com...\n")
        else:
            diag_stream.write(f"Auditing {len(filtered_files)} file(s) locally (offline emulator)...\n")

    total_errors = 0
    total_warnings = 0
    total_intended = 0
    total_received = 0
    all_html_chunks: list[str] = []
    json_files: list[dict[str, Any]] = []

    for file_path in filtered_files:
        try:
            report = verify_file_detailed(
                file_path,
                token=args.token,
                stdout=is_stdout,
                remote=is_remote,
                use_katex=use_katex,
                strict_katex=strict_katex,
                preview_dir=preview_dir,
                preview_stem=_preview_stem_for_path(file_path, root_dir),
            )
        except Exception as e:
            sys.stderr.write(f"Error verifying {file_path}: {e}\n")
            return 2

        all_html_chunks.append(report.rendered_html)
        total_intended += report.intended_count
        total_received += report.received_count
        file_errors = sum(1 for i in report.issues if i.severity != "warning")
        file_warnings = sum(1 for i in report.issues if i.severity == "warning")
        total_errors += file_errors
        total_warnings += file_warnings

        if collect_json:
            json_files.append(
                {
                    "file": str(file_path),
                    "mode": report.mode,
                    "intended_count": report.intended_count,
                    "received_count": report.received_count,
                    "issues": [_verification_issue_to_dict(i) for i in report.issues],
                    "mermaid_previews": [str(p) for p in report.mermaid_previews],
                }
            )
        if not is_json:
            diag_stream.write(f"{file_path}: Recognized {report.received_count}/{report.intended_count} math spans\n")
            for issue in report.issues:
                if args.format == "github":
                    file_esc = _escape_workflow_property(str(file_path))
                    cat_esc = _escape_workflow_property(issue.category)
                    msg_esc = _escape_workflow_data(f"{issue.message} ({issue.snippet})")
                    level = "warning" if issue.severity == "warning" else "error"
                    diag_stream.write(f"::{level} file={file_esc},title={cat_esc}::{msg_esc}\n")
                else:
                    diag_stream.write(f"{file_path}: [{issue.category}] {issue.message}\n  Snippet: {issue.snippet}\n")

            if report.mermaid_previews:
                diag_stream.write(
                    f"Rendered {len(report.mermaid_previews)} Mermaid preview(s) for {file_path} to {preview_dir}\n"
                )

    if collect_json:
        payload = _build_verify_json_payload(
            mode="remote" if is_remote else "local",
            files=json_files,
            intended=total_intended,
            received=total_received,
            errors=total_errors,
            warnings=total_warnings,
        )
        if is_json:
            diag_stream.write(json.dumps(payload, indent=2) + "\n")
        _write_json_report(json_report_path, payload)

    combined_html = "\n<hr>\n".join(all_html_chunks)

    if args.html:
        out_path = Path(args.html)
        full_html = build_preview_html(combined_html, title="GFM Math Verification")
        out_path.write_text(full_html, encoding="utf-8")
        if not is_json:
            diag_stream.write(f"Wrote rendered HTML preview to {out_path}\n")

    if args.browser:
        opened_path = open_in_browser(combined_html, title="GFM Math Verification")
        if not is_json:
            diag_stream.write(f"Opened preview in browser ({opened_path})\n")

    if total_errors > 0:
        if not is_json:
            sys.stderr.write(f"Verification failed: {total_errors} rendering anomaly(ies) detected.\n")
            if args.format == "text":
                sys.stderr.write(f"Hint: Safe Subset Cheat Sheet: {SAFE_SUBSET_DOCS_URL}\n")
        return 1

    if not is_json:
        diag_stream.write("All files verified cleanly! 0 rendering anomalies detected.\n")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Execute 'probe' subcommand."""
    try:
        report = run_probes(
            token=getattr(args, "token", None),
            offline=getattr(args, "offline", False),
        )
    except Exception as e:
        sys.stderr.write(f"Error running probes: {e}\n")
        return 2

    json_report_path: str | None = getattr(args, "json_report", None)
    is_json = getattr(args, "format", "text") == "json"
    if is_json or json_report_path:
        payload = report.to_json_dict()
        if is_json:
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        _write_json_report(json_report_path, payload)
    if not is_json:
        sys.stdout.write(report.format_text() + "\n")

    return 0 if report.all_passed else 1


def cmd_fix(args: argparse.Namespace) -> int:
    """Execute 'fix' subcommand (shortcut for check --fix)."""
    args.fix = True
    args.diff = False
    return cmd_check(args)


def main(argv: list[str] | None = None) -> int:
    """Run gfm-math-lint CLI."""
    parser = get_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "check":
        return cmd_check(args)
    elif args.command == "fix":
        return cmd_fix(args)
    elif args.command == "check-shell":
        return cmd_check_shell(args)
    elif args.command in ("comment", "post"):
        return cmd_comment(args)
    elif args.command == "verify":
        return cmd_verify(args)
    elif args.command == "probe":
        return cmd_probe(args)

    return 0


if __name__ == "__main__":
    sys.exit(main())
