from conftest import GOOD_FIX, ScriptedLLM, call

from evals.run_eval import run_bug, summarize

BUG = {
    "id": "toy-13", "difficulty": "easy", "file": "src/toy/__init__.py",
    "find": "in (11, 12, 13):", "replace": "in (11, 12):",
    "title": "13 gets 'rd'", "body": "ordinal(13) returns '13rd'.",
}
TRIAGE = {"kind": "bug", "has_enough_detail": True, "summary": "s", "search_terms": ["ordinal"]}


def fixed_repo(toy_repo):
    path = toy_repo / "src" / "toy" / "__init__.py"
    path.write_text(path.read_text().replace("in (11, 12):", "in (11, 12, 13):"))
    return toy_repo


def test_validate_detects_good_and_bad_recipes(toy_repo, settings):
    repo = fixed_repo(toy_repo)
    assert run_bug(BUG, repo, settings, validate_only=True)["status"] == "valid"
    missing = run_bug({**BUG, "find": "nope"}, repo, settings, validate_only=True)
    assert missing["status"] == "invalid" and "appears 0 times" in missing["error"]
    harmless = run_bug({**BUG, "find": '"""Return', "replace": '"""Gives'}, repo, settings, validate_only=True)
    assert harmless["status"] == "invalid" and "doesn't make any test fail" in harmless["error"]


def test_scored_run_does_not_touch_the_real_repo(toy_repo, settings):
    repo = fixed_repo(toy_repo)
    llm = ScriptedLLM([call("SubmitFix", GOOD_FIX)], {"Triage": [TRIAGE], "Review": [{"approved": True, "feedback": "ok"}]})
    row = run_bug(BUG, repo, settings, llm=llm)
    assert row["solved"] and row["right_file"] and row["exact_fix"] and row["outcome"] == "fix"
    assert "in (11, 12, 13):" in (repo / "src" / "toy" / "__init__.py").read_text()
    report = summarize([row, {"id": "x", "difficulty": "hard", "status": "error", "error": "boom"}], settings)
    assert "| Solved (all tests pass after fix) | 1/2 (50%) |" in report and "error: boom" in report
