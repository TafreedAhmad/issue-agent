from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

SKIP_DIRS = {
    ".git", ".venv", ".venv312", "venv", "env", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", ".nox", "node_modules", "build", "dist",
}
MAX_LIST = 300
MAX_SEARCH_RESULTS = 40
MAX_READ_LINES = 250
MAX_FILE_BYTES = 1_000_000


class ToolError(Exception):
    """A problem the model can fix by calling the tool differently."""


def _skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.endswith(".egg-info") or name.startswith(".venv")


class RepoTools:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError(f"Repository folder not found: {self.root}")

    # ---------- helpers ----------
    def resolve(self, rel_path: str) -> Path:
        rel = (rel_path or ".").strip().replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise ToolError("Use a path relative to the repository root, like 'src/package/module.py'.")
        path = (self.root / rel).resolve()
        if path != self.root and self.root not in path.parents:
            raise ToolError("That path is outside the repository.")
        return path

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix() or "."

    def iter_files(self, start: Path, pattern: str = "*"):
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames if not _skip_dir(d))
            for name in sorted(filenames):
                if fnmatch.fnmatch(name, pattern):
                    yield Path(dirpath) / name

    def top_level(self) -> str:
        entries = []
        for p in sorted(self.root.iterdir()):
            if _skip_dir(p.name):
                continue
            entries.append(p.name + ("/" if p.is_dir() else ""))
        return "\n".join(entries)
    
    def source_files(self, limit: int = 60) -> str:
        files = [self.relative(p) for p in self.iter_files(self.root, "*.py")
                 if not {"tests", "test", "docs"} & set(p.relative_to(self.root).parts)]
        more = f"\n... and {len(files) - limit} more" if len(files) > limit else ""
        return "\n".join(files[:limit]) + more

    # ---------- tools ----------
    def list_files(self, directory: str = ".", pattern: str = "*") -> str:
        start = self.resolve(directory)
        if not start.is_dir():
            raise ToolError(f"'{directory}' is not a folder.")
        files = [self.relative(p) for p in self.iter_files(start, pattern)]
        if not files:
            return f"No files matching '{pattern}' in '{directory}'."
        shown = files[:MAX_LIST]
        more = f"\n... and {len(files) - MAX_LIST} more. Narrow the folder or pattern." if len(files) > MAX_LIST else ""
        return "\n".join(shown) + more

    def search_code(self, pattern: str, file_pattern: str = "*.py", ignore_case: bool = True) -> str:
        if not pattern:
            raise ToolError("Give a non-empty search pattern.")
        flags = re.IGNORECASE if ignore_case else 0
        note = ""
        try:
            regex = re.compile(pattern, flags)
        except re.error:
            regex = re.compile(re.escape(pattern), flags)
            note = "(Pattern was not a valid regex, so it was searched as plain text.)\n"
        hits = []
        for path in self.iter_files(self.root, file_pattern):
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for number, line in enumerate(lines, start=1):
                if regex.search(line):
                    hits.append(f"{self.relative(path)}:{number}: {line.strip()[:200]}")
        if not hits:
            return note + f"No matches for '{pattern}' in {file_pattern} files."
        more = f"\n... and {len(hits) - MAX_SEARCH_RESULTS} more matches. Use a more specific pattern." if len(hits) > MAX_SEARCH_RESULTS else ""
        return note + "\n".join(hits[:MAX_SEARCH_RESULTS]) + more

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"'{path}' is not a file. Use list_files to find the right path.")
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            raise ToolError(f"'{path}' is not a text file.") from None
        total = len(lines)
        start = max(1, start_line)
        end = total if end_line is None else min(total, end_line)
        if start > total:
            raise ToolError(f"'{path}' has only {total} lines.")
        truncated = end - start + 1 > MAX_READ_LINES
        end = min(end, start + MAX_READ_LINES - 1)
        body = "\n".join(f"{n:>5} | {lines[n - 1]}" for n in range(start, end + 1))
        footer = f"\n(Showing lines {start}-{end} of {total}. Read more with start_line={end + 1}.)" if truncated else ""
        return f"{self.relative(target)} (lines {start}-{end} of {total})\n{body}{footer}"
        
    def think(self, thought: str) -> str:
        return "Noted. Continue."


# ---------- tool schemas the model sees ----------
class ListFilesArgs(BaseModel):
    directory: str = Field(".", description="Folder relative to the repository root, e.g. 'src' or 'tests'. Use '.' for everything.")
    pattern: str = Field("*", description="File name pattern, e.g. '*.py' or 'test_*.py'.")


class SearchCodeArgs(BaseModel):
    pattern: str = Field(description="Regex or plain text to find, e.g. 'def ordinal' or 'naturaltime'.")
    file_pattern: str = Field("*.py", description="Which files to search, e.g. '*.py', '*.md' or '*'.")
    ignore_case: bool = Field(True, description="Ignore upper/lower case.")


class ReadFileArgs(BaseModel):
    path: str = Field(description="File path relative to the repository root, e.g. 'src/package/module.py'.")
    start_line: int = Field(1, description="First line to show (1-based).")
    end_line: int | None = Field(None, description="Last line to show. Leave empty for the end of the file (max 250 lines at once).")

class ThinkArgs(BaseModel):
    thought: str = Field(description="Your step-by-step reasoning.")

TOOL_SPECS = {
    "list_files": (
        ListFilesArgs,
        "List files in the repository, recursively. Use it first to learn the layout. "
        "Example: list_files(directory='src', pattern='*.py').",
    ),
    "search_code": (
        SearchCodeArgs,
        "Search file contents and return 'path:line: text' matches (max 40). Use it to find where a function, "
        "error message or name from the issue is defined or used. Example: search_code(pattern='def ordinal').",
    ),
    "read_file": (
        ReadFileArgs,
        "Read a file with line numbers, up to 250 lines per call. The 'NN | ' prefix is not part of the file: "
        "never copy it into SubmitFix. Example: read_file(path='src/pkg/number.py', start_line=40, end_line=120).",
    ),
    "think": (
        ThinkArgs,
        "Think step by step without changing anything. Use it before SubmitFix to trace the example from the issue "
        "through your planned change, line by line, and check the result is what the issue expects.",
    ),
}


def make_langchain_tools(repo: RepoTools) -> list[StructuredTool]:
    return [
        StructuredTool.from_function(func=getattr(repo, name), name=name, description=desc, args_schema=schema)
        for name, (schema, desc) in TOOL_SPECS.items()
    ]


def call_tool(repo: RepoTools, name: str, args: dict, max_chars: int = 12_000) -> str:
    """Run a tool by name and always return text, so errors go back to the model."""
    if name not in TOOL_SPECS:
        return f"Error: unknown tool '{name}'. Available: {', '.join(TOOL_SPECS)} and SubmitFix."
    schema, _ = TOOL_SPECS[name]
    try:
        parsed = schema(**(args or {}))
        output = getattr(repo, name)(**parsed.model_dump())
    except ToolError as e:
        return f"Error: {e}"
    except Exception as e:  # validation or unexpected errors
        return f"Error: {type(e).__name__}: {str(e)[:500]}"
    if len(output) > max_chars:
        output = output[:max_chars] + "\n... (output cut off; ask for less)"
    return output
