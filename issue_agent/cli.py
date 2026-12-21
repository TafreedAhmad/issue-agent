from __future__ import annotations

import argparse
import time
from pathlib import Path

from .config import load_settings
from .github import fetch_issue, load_issue_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="issue_agent", description="Investigate a GitHub issue and suggest a tested fix.")
    parser.add_argument("--repo", required=True, help="Path to a local checkout of the repository.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--issue", help="owner/repo#number or a GitHub issue URL.")
    source.add_argument("--issue-file", help="A local Markdown issue: '# Title' on the first line, then the body.")
    parser.add_argument("--out", default="outputs", help="Folder for the generated comment.")
    args = parser.parse_args(argv)

    settings = load_settings()
    issue = fetch_issue(args.issue) if args.issue else load_issue_file(args.issue_file)
    print(f"Issue: {issue['title']}\nModel: {settings.provider} / {settings.model}\n")

    from .graph import run_agent  # imported late so --help works without LangGraph

    start = time.perf_counter()
    state = run_agent(issue, args.repo, settings)
    elapsed = time.perf_counter() - start

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"issue-{issue['number']}.md"
    out_file.write_text(state["comment"], encoding="utf-8")
    print("\n" + "=" * 70 + "\n" + state["comment"] + "\n" + "=" * 70)
    print(f"\nOutcome: {state['outcome']} | {elapsed:.0f}s | saved to {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
