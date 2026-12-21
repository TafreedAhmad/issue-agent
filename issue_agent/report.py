from __future__ import annotations

FOOTER = "\n\n---\n*Automated suggestion by issue-agent. A maintainer should review it before merging.*"


def _test_row(label: str, result: dict | None) -> str:
    if not result:
        return f"| {label} | - | - |"
    if not result["ran"]:
        return f"| {label} | could not run | - |"
    return f"| {label} | {result['failed']} | {result['passed']} |"


def outcome_of(state: dict) -> str:
    triage = state.get("triage") or {}
    if triage and triage.get("kind") != "bug":
        return "not_a_bug"
    if triage and not triage.get("has_enough_detail"):
        return "needs_info"
    if not state.get("fix"):
        return "gave_up"
    review = state.get("review") or {}
    return "fix" if review.get("approved") else "fix_unverified"


def build_comment(state: dict) -> str:
    outcome = outcome_of(state)
    triage = state.get("triage") or {}

    if outcome == "not_a_bug":
        return (f"Thanks for opening this. It looks like a **{triage.get('kind', 'non-bug')}** request rather than a bug, "
                "so I haven't proposed a code change." + FOOTER)
    if outcome == "needs_info":
        return ("Thanks for the report. To investigate, could you add:\n"
                "- the code you ran,\n- what happened (output or error),\n- what you expected instead?" + FOOTER)
    if outcome == "gave_up":
        files = ", ".join(f"`{f}`" for f in state.get("files_read", [])[:8]) or "none"
        return ("I investigated this issue but couldn't find a fix I'm confident in within my step limit.\n\n"
                f"**Files I looked at:** {files}" + FOOTER)

    fix = state["fix"]
    review = state.get("review") or {}
    if outcome == "fix":
        verdict = "Approved by an automated review."
    else:
        verdict = f"**Not approved:** {review.get('feedback', 'no details')}"
    files = ", ".join(f"`{f}`" for f in state.get("files_read", [])[:8]) or "none"
    return (
        "### Suggested fix\n\n"
        f"**Root cause:** {fix['root_cause']}\n\n"
        f"**How the change fixes it:** {fix['explanation']}\n\n"
        f"```diff\n{state.get('diff', '').rstrip()}\n```\n\n"
        "**Verification** (project test suite on a patched copy)\n\n"
        "| | Failed | Passed |\n|---|---|---|\n"
        f"{_test_row('Before fix', state.get('tests_before'))}\n"
        f"{_test_row('After fix', state.get('tests_after'))}\n\n"
        f"**Review:** {verdict}\n\n"
        f"**Confidence:** {fix['confidence']} · **Steps used:** {state.get('total_steps', 0)} · **Files read:** {files}"
        + FOOTER
    )
