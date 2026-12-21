from __future__ import annotations

import difflib
import json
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
    """Submit your final fix. Call this once you understand the root cause."""

    root_cause: str = Field(description="One or two sentences on what is wrong in the code and why.")
    explanation: str = Field(description="How the change fixes it.")
    edits: list[Edit] = Field(description=(
        "The minimal list of search-and-replace edits. Each edit is an object like "
        '{"path": "src/package/module.py", "old_text": "exact text copied from the file", "new_text": "replacement text"}. '
        "old_text must appear exactly once in the file."
    ))
    confidence: Literal["high", "medium", "low"] = Field(description='How sure you are: "high", "medium" or "low".')

    @field_validator("edits", mode="before")
    @classmethod
    def _edits_from_json_text(cls, value):
        # Some models send the list as a JSON string, or a single edit instead of a list
        if isinstance(value, str):
            value = json.loads(value)
        return [value] if isinstance(value, dict) else value

    @field_validator("confidence", mode="before")
    @classmethod
    def _lowercase(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


Changes = dict[str, tuple[str, str]]  # relative path -> (original text, new text)


def compute_changes(repo: RepoTools, edits: list[Edit]) -> tuple[Changes, list[str]]:
    """Apply edits in memory. Returns the changed files and any problems found."""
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
        if not edit.old_text:
            errors.append(f"Edit {i}: old_text is empty.")
            continue
        original = changes[rel][0] if rel in changes else path.read_text(encoding="utf-8")
        current = changes[rel][1] if rel in changes else original
        count = current.count(edit.old_text)
        if count == 0:
            hint = " It looks like it includes the 'NN | ' line-number prefix; remove it." if re.search(r"^\s*\d+ \| ", edit.old_text, re.M) else ""
            errors.append(f"Edit {i}: old_text was not found in '{rel}'. Copy it exactly from read_file.{hint}")
            continue
        if count > 1:
            errors.append(f"Edit {i}: old_text appears {count} times in '{rel}'. Include more surrounding lines so it is unique.")
            continue
        changes[rel] = (original, current.replace(edit.old_text, edit.new_text, 1))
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
    """Copy a repository"""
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
