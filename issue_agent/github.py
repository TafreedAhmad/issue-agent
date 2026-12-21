from __future__ import annotations

import os
import re
from pathlib import Path

import requests

API = "https://api.github.com"


def parse_issue_ref(ref: str) -> tuple[str, str, int]:
    """Accepts 'owner/repo#12' or 'https://github.com/owner/repo/issues/12'."""
    match = re.search(r"github\.com/([^/]+)/([^/]+)/issues/(\d+)", ref) or re.fullmatch(r"([^/\s]+)/([^#\s]+)#(\d+)", ref.strip())
    if not match:
        raise ValueError("Use owner/repo#number or a full GitHub issue URL.")
    owner, repo, number = match.groups()
    return owner, repo, int(number)


def _headers() -> dict:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_issue(ref: str, max_comments: int = 10) -> dict:
    owner, repo, number = parse_issue_ref(ref)
    resp = requests.get(f"{API}/repos/{owner}/{repo}/issues/{number}", headers=_headers(), timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if "pull_request" in data:
        raise ValueError(f"#{number} is a pull request, not an issue.")
    body = data.get("body") or ""
    if data.get("comments"):
        comments = requests.get(data["comments_url"], headers=_headers(), params={"per_page": max_comments}, timeout=30)
        comments.raise_for_status()
        for c in comments.json():
            body += f"\n\n--- Comment by {c['user']['login']} ---\n{c.get('body') or ''}"
    return {"number": number, "title": data["title"], "body": body, "url": data["html_url"], "repo": f"{owner}/{repo}"}


def load_issue_file(path: str | Path) -> dict:
    """A Markdown file whose first line is '# Title' and the rest is the body."""
    text = Path(path).read_text(encoding="utf-8").strip()
    first, _, rest = text.partition("\n")
    return {"number": Path(path).stem, "title": first.lstrip("# ").strip(), "body": rest.strip(), "url": str(path)}
