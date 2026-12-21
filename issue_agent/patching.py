from __future__ import annotations

import difflib
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .tools import SKIP_DIRS, RepoTools, ToolError

SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


class Edit(BaseModel):
    path: str = Field(description="File to change, relative to the repository root.")
    old_text: str = Field(description="Exact text to replace, copied from the file without the line-number prefix. Must appear exactly once in the file.")
    new_text: str = Field(description="The replacement text.")


class SubmitFix(BaseModel):
    """Submit your final fix as one search-and-replace edit. Call this once you understand the root cause."""

    root_cause: str = Field(description="One or two sentences on what is wrong in the code and why.")
    explanation: str = Field(description="How the change fixes it.")
    path: str = Field(description="File to change, relative to the repository root, e.g. 'src/package/module.py'.")
    old_text: str = Field(description=(
        "The exact lines to replace, copied from read_file without the 'NN | ' prefix. Must appear exactly once in "
        "the file. To change several nearby lines, include all of them."
    ))
    new_text: str = Field(description="The replacement lines, with the same indentation as the original.")
    confidence: Literal["high", "medium", "low"] = Field(description='How sure you are: "high", "medium" or "low".')

    @field_validator("confidence", mode="before")
    @classmethod
    def _lowercase(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    def to_fix(self) -> dict:
        return {
            "root_cause": self.root_cause,
            "explanation": self.explanation,
            "edits": [{"path": self.path, "old_text": self.old_text, "new_text": self.new_text}],
            "confidence": self.confidence,
        }


Changes = dict[str, tuple[str, str]]  # relative path -> (original text, new text)


_LINE_PREFIX = re.compile(r"^\s*\d+ \|(?: |$)", re.M)


def _strip_line_numbers(text: str) -> str:
    """Remove read_file's 'NN | ' prefixes if every non-empty line has one."""
    lines = [line for line in text.splitlines() if line.strip()]
    if lines and all(_LINE_PREFIX.match(line) for line in lines):
        return _LINE_PREFIX.sub("", text)
    return text


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _locate(current: str, old: str) -> tuple[slice | None, int, tuple[str, str] | None]:
    """Find old in current: exactly first, then ignoring indentation and trailing spaces.

    Returns (span, number of matches, (model indent, real indent) if indentation differed).
    """
    count = current.count(old)
    if count == 1:
        start = current.index(old)
        return slice(start, start + len(old)), 1, None
    if count > 1:
        return None, count, None

    old_lines = old.splitlines()
    while old_lines and not old_lines[0].strip():
        old_lines.pop(0)
    while old_lines and not old_lines[-1].strip():
        old_lines.pop()
    if not old_lines:
        return None, 0, None
    want = [line.strip() for line in old_lines]
    file_lines = current.splitlines(keepends=True)
    hits = [i for i in range(len(file_lines) - len(want) + 1)
            if [line.strip() for line in file_lines[i:i + len(want)]] == want]
    if len(hits) != 1:
        return None, len(hits), None
    i = hits[0]
    start = sum(len(line) for line in file_lines[:i])
    block = "".join(file_lines[i:i + len(want)])
    end = start + len(block) - (1 if block.endswith("\n") else 0)
    return slice(start, end), 1, (_indent(old_lines[0]), _indent(file_lines[i]))


def _reindent(new: str, model_indent: str, real_indent: str) -> str:
    lines = new.splitlines(keepends=True)
    return "".join(real_indent + line[len(model_indent):] if line.strip() and line.startswith(model_indent) else line
                   for line in lines)


def _closest_lines(current: str, old: str, n: int = 3) -> list[str]:
    first = next((line.strip() for line in old.splitlines() if line.strip()), "")
    lines = current.splitlines()
    stripped = [line.strip() for line in lines]
    return [f"line {stripped.index(m) + 1}: {lines[stripped.index(m)]}"
            for m in difflib.get_close_matches(first, stripped, n=n, cutoff=0.5)]


def compute_changes(repo: RepoTools, edits: list[Edit]) -> tuple[Changes, list[str]]:
    """Apply edits in memory. Returns the changed files and any problems found.

    Common copying slips are tolerated: 'NN | ' prefixes, HTML-escaped characters,
    and wrong indentation, as long as the text still matches exactly one place.
    """
    changes: Changes = {}
    errors: list[str] = []
    if not edits:
        return changes, ["The fix has no edits."]
    for i, edit in enumerate(edits, start=1):
        try:
            path = repo.resolve(edit.path)
        except ToolError as e:
            errors.append(f"Edit {i}: {e}")
            continue
        rel = repo.relative(path)
        if not path.is_file():
            errors.append(f"Edit {i}: '{edit.path}' is not an existing file.")
            continue
        original = changes[rel][0] if rel in changes else path.read_text(encoding="utf-8")
        current = changes[rel][1] if rel in changes else original

        old, new = edit.old_text, edit.new_text
        if _strip_line_numbers(old) != old:
            old, new = _strip_line_numbers(old), _strip_line_numbers(new)
        if old != html.unescape(old) and old not in current:
            old, new = html.unescape(old), html.unescape(new)
        if not old.strip():
            errors.append(f"Edit {i}: old_text is empty.")
            continue

        span, count, indents = _locate(current, old)
        if count > 1:
            errors.append(f"Edit {i}: old_text appears {count} times in '{rel}'. Include more surrounding lines so it is unique.")
            continue
        if span is None:
            first = next((line for line in old.splitlines() if line.strip()), "")
            close = _closest_lines(current, old)
            hint = ("\nThe closest lines in the file are:\n" + "\n".join(close)) if close else ""
            errors.append(f"Edit {i}: old_text was not found in '{rel}'. Your first line was: {first.strip()!r}.{hint}\n"
                          "Copy the text exactly from the file and try again.")
            continue
        if indents:
            new = _reindent(new, *indents)
        changes[rel] = (original, current[:span.start] + new + current[span.stop:])
    return changes, errors


def make_diff(changes: Changes) -> str:
    parts = []
    for rel, (old, new) in sorted(changes.items()):
        parts.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile=f"a/{rel}", tofile=f"b/{rel}"))
    return "".join(parts)


@dataclass
class SuiteResult:
    ran: bool
    passed: int = 0
    failed: int = 0
    failed_tests: list[str] = field(default_factory=list)
    duration: float = 0.0
    output_tail: str = ""

    def summary(self) -> str:
        if not self.ran:
            return "tests could not run"
        return f"{self.failed} failed, {self.passed} passed"

    def to_dict(self) -> dict:
        return asdict(self)


def _count(pattern: str, text: str) -> int:
    found = re.findall(pattern, text)
    return int(found[-1]) if found else 0


def _safe_env(copy_root: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not any(h in k.upper() for h in SECRET_HINTS)}
    paths = [str(p) for p in (copy_root / "src", copy_root) if p.is_dir()]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def copy_repo(src: Path, dst: Path) -> None:
    """Copy a repository without its .git folder, virtual environments or caches."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*SKIP_DIRS, "*.egg-info", ".venv*"))


def run_tests(repo_root: Path, changes: Changes | None, command: list[str], timeout: int) -> SuiteResult:
    """Copy the repo, apply the changes, and run the test command on the copy."""
    command = [sys.executable if part == "python" else part for part in command]
    with tempfile.TemporaryDirectory(prefix="issue-agent-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "repo"
        copy_repo(Path(repo_root), copy)
        for rel, (_, new) in (changes or {}).items():
            (copy / rel).write_text(new, encoding="utf-8")
        start = time.perf_counter()
        try:
            proc = subprocess.run(command, cwd=copy, env=_safe_env(copy), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return SuiteResult(ran=False, duration=timeout, output_tail=f"Tests timed out after {timeout} seconds.")
        except OSError as e:
            return SuiteResult(ran=False, output_tail=f"Could not start the test command: {e}")
        duration = time.perf_counter() - start

    output = proc.stdout + proc.stderr
    failed_tests = [line.split()[1] for line in output.splitlines() if line.startswith(("FAILED ", "ERROR ")) and len(line.split()) > 1]
    failed = _count(r"(\d+) failed", output) + _count(r"(\d+) errors?\b", output)
    if proc.returncode not in (0, 5) and failed == 0:  # e.g. import error before tests ran
        failed, failed_tests = 1, ["(test run failed before tests ran)"]
    return SuiteResult(
        ran=True,
        passed=_count(r"(\d+) passed", output),
        failed=failed,
        failed_tests=sorted(set(failed_tests)),
        duration=round(duration, 1),
        output_tail="\n".join(output.strip().splitlines()[-25:]),
    )


def results_acceptable(before: SuiteResult, after: SuiteResult) -> bool:
    if not after.ran:
        return False
    if set(after.failed_tests) - set(before.failed_tests):
        return False
    return after.failed == 0 or after.failed < before.failed