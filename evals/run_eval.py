"""Run the agent on planted bugs and score the results.

    python -m evals.run_eval --repo ../humanize                  # all bugs
    python -m evals.run_eval --repo ../humanize --only ordinal-13,size-boundary
    python -m evals.run_eval --repo ../humanize --validate       # check recipes, no model calls

Each bug is planted in a temporary copy, so the real repository is never changed.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler

from issue_agent.config import Settings, load_settings
from issue_agent.patching import Edit, compute_changes, copy_repo, run_tests
from issue_agent.tools import RepoTools

from .bugs import BUGS


class UsageCounter(BaseCallbackHandler):
    """Counts model calls and tokens across one agent run."""

    def __init__(self):
        self.calls = self.input_tokens = self.output_tokens = 0

    def on_llm_end(self, response, **kwargs):
        self.calls += 1
        for generations in response.generations:
            for gen in generations:
                usage = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                self.input_tokens += usage.get("input_tokens", 0)
                self.output_tokens += usage.get("output_tokens", 0)


def plant(bug: dict, repo_copy: Path) -> str | None:
    """Apply the bug. Returns an error message if the recipe doesn't match the code."""
    path = repo_copy / bug["file"]
    if not path.is_file():
        return f"file not found: {bug['file']}"
    text = path.read_text(encoding="utf-8")
    count = text.count(bug["find"])
    if count != 1:
        return f"'find' text appears {count} times in {bug['file']} (needs exactly 1)"
    path.write_text(text.replace(bug["find"], bug["replace"], 1), encoding="utf-8")
    return None


def run_bug(bug: dict, repo: Path, settings: Settings, validate_only: bool = False, llm=None) -> dict:
    row = {"id": bug["id"], "difficulty": bug["difficulty"]}
    with tempfile.TemporaryDirectory(prefix=f"eval-{bug['id']}-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "repo"
        copy_repo(repo, copy)
        original = (copy / bug["file"]).read_text(encoding="utf-8") if (copy / bug["file"]).is_file() else None
        error = plant(bug, copy)
        if error:
            return {**row, "status": "invalid", "error": error}

        if validate_only:
            result = run_tests(copy, None, settings.test_command, settings.test_timeout)
            ok = result.ran and result.failed > 0
            return {**row, "status": "valid" if ok else "invalid",
                    "error": None if ok else "the planted bug doesn't make any test fail",
                    "tests_failing": result.failed}

        from issue_agent.graph import run_agent

        issue = {"number": bug["id"], "title": bug["title"], "body": bug["body"], "url": "planted"}
        counter = UsageCounter()
        start = time.perf_counter()
        try:
            state = run_agent(issue, copy, settings, llm=llm, callbacks=[counter])
        except Exception as e:  # keep going with the other bugs
            detail = getattr(e, "body", None) or str(e)
            return {**row, "status": "error", "error": f"{type(e).__name__}: {str(detail)[:500]}",
                    "seconds": round(time.perf_counter() - start, 1), "llm_calls": counter.calls}
        seconds = time.perf_counter() - start

        fix = state.get("fix") or {}
        edited = sorted({e["path"].replace("\\", "/").lstrip("./") for e in fix.get("edits", [])})
        after = state.get("tests_after") or {}
        exact = False
        if fix:
            changes, _ = compute_changes(RepoTools(copy), [Edit(**e) for e in fix["edits"]])
            new_text = changes.get(bug["file"], (None, None))[1]
            exact = new_text is not None and new_text.rstrip() == (original or "").rstrip()

    return {
        **row,
        "status": "done",
        "outcome": state["outcome"],
        "solved": bool(after.get("ran")) and after.get("failed", 1) == 0,
        "right_file": bug["file"] in edited,
        "exact_fix": exact,
        "files_edited": edited,
        "approved": bool((state.get("review") or {}).get("approved")),
        "steps": state.get("total_steps", 0),
        "rounds": state.get("rounds", 0),
        "llm_calls": counter.calls,
        "input_tokens": counter.input_tokens,
        "output_tokens": counter.output_tokens,
        "seconds": round(seconds, 1),
        "comment": state.get("comment", ""),
    }


def _pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "-"


def summarize(rows: list[dict], settings: Settings) -> str:
    done = [r for r in rows if r["status"] == "done"]
    yes = lambda v: "yes" if v else "no"
    lines = [
        f"# Evaluation: {settings.provider} / {settings.model}",
        f"_{datetime.now():%Y-%m-%d %H:%M}, {len(rows)} bugs_\n",
        "| Bug | Difficulty | Solved | Right file | Exact fix | Outcome | Steps | Model calls | Time (s) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if r["status"] == "done":
            lines.append(f"| {r['id']} | {r['difficulty']} | {yes(r['solved'])} | {yes(r['right_file'])} | "
                         f"{yes(r['exact_fix'])} | {r['outcome']} | {r['steps']} | {r['llm_calls']} | {r['seconds']} |")
        else:
            lines.append(f"| {r['id']} | {r['difficulty']} | {r['status']}: {r.get('error', '')} | | | | | | |")

    lines += ["", "## Summary", "", "| Metric | Result |", "|---|---|"]
    lines.append(f"| Solved (all tests pass after fix) | {_pct(sum(r['solved'] for r in done), len(rows))} |")
    for level in ("easy", "medium", "hard"):
        group = [r for r in rows if r["difficulty"] == level]
        if group:
            lines.append(f"| Solved, {level} | {_pct(sum(r.get('solved', False) for r in group), len(group))} |")
    lines.append(f"| Found the right file | {_pct(sum(r['right_file'] for r in done), len(rows))} |")
    lines.append(f"| Exactly restored the original code | {_pct(sum(r['exact_fix'] for r in done), len(rows))} |")
    if done:
        n = len(done)
        lines.append(f"| Average steps | {sum(r['steps'] for r in done) / n:.1f} |")
        lines.append(f"| Average model calls | {sum(r['llm_calls'] for r in done) / n:.1f} |")
        lines.append(f"| Average time | {sum(r['seconds'] for r in done) / n:.0f} s |")
        tokens_in = sum(r["input_tokens"] for r in done)
        tokens_out = sum(r["output_tokens"] for r in done)
        if tokens_in:
            lines.append(f"| Tokens per bug (in / out) | {tokens_in // n:,} / {tokens_out // n:,} |")
    errors = [r for r in rows if r["status"] != "done"]
    if errors:
        lines.append(f"| Errors or invalid recipes | {len(errors)} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the agent on planted bugs.")
    parser.add_argument("--repo", required=True, help="Path to a clean checkout of the target repository.")
    parser.add_argument("--only", help="Comma-separated bug ids to run.")
    parser.add_argument("--validate", action="store_true", help="Only check that each bug plants and breaks a test.")
    parser.add_argument("--out", default="evals/results", help="Folder for results.")
    args = parser.parse_args(argv)

    settings = load_settings()
    repo = Path(args.repo).resolve()
    bugs = BUGS
    if args.only:
        wanted = {b.strip() for b in args.only.split(",")}
        bugs = [b for b in BUGS if b["id"] in wanted]
        missing = wanted - {b["id"] for b in bugs}
        if missing:
            parser.error(f"unknown bug ids: {', '.join(sorted(missing))}")

    rows = []
    for i, bug in enumerate(bugs, start=1):
        print(f"\n===== [{i}/{len(bugs)}] {bug['id']} ({bug['difficulty']}) =====", flush=True)
        row = run_bug(bug, repo, settings, validate_only=args.validate)
        rows.append(row)
        if args.validate:
            print(f"{row['status']}: {row.get('error') or str(row['tests_failing']) + ' tests fail with the bug'}")
        elif row["status"] == "done":
            print(f"--> solved={row['solved']} right_file={row['right_file']} steps={row['steps']} {row['seconds']}s")
        else:
            print(f"--> {row['status']}: {row['error']}")

    if args.validate:
        bad = [r for r in rows if r["status"] != "valid"]
        print(f"\n{len(rows) - len(bad)}/{len(rows)} recipes are valid.")
        return 1 if bad else 0

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M}-{settings.provider}"
    (out / f"{stamp}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = summarize(rows, settings)
    (out / f"{stamp}.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Saved to {out / stamp}.md and .jsonl")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
