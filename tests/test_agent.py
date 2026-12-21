from conftest import GOOD_FIX, ISSUE, ScriptedLLM, call

from issue_agent.graph import run_agent

BUG = {"kind": "bug", "has_enough_detail": True, "summary": "13 gets 'rd'.", "search_terms": ["ordinal"]}
APPROVE = {"approved": True, "feedback": "Looks right."}


def test_happy_path_produces_tested_fix(toy_repo, settings):
    llm = ScriptedLLM(
        [call("search_code", {"pattern": "def ordinal"}),
         call("read_file", {"path": "src/toy/__init__.py"}),
         call("SubmitFix", GOOD_FIX)],
        {"Triage": [BUG], "Review": [APPROVE]},
    )
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix"
    assert state["tests_before"]["failed"] == 1 and state["tests_after"]["failed"] == 0
    assert "+    if value % 100 in (11, 12, 13):" in state["comment"]
    assert "| Before fix | 1 | 1 |" in state["comment"] and "| After fix | 0 | 2 |" in state["comment"]
    assert state["files_read"] == ["src/toy/__init__.py"]
    assert "<issue" in llm.seen[0][1].content  # issue text is wrapped as untrusted


def test_bad_edit_is_returned_to_the_model(toy_repo, settings):
    bad = {**GOOD_FIX, "old_text": "not in file", "new_text": "x"}
    llm = ScriptedLLM([call("SubmitFix", bad), call("SubmitFix", GOOD_FIX)], {"Triage": [BUG], "Review": [APPROVE]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix"
    assert any("could not be applied" in m.content for m in llm.seen[1] if m.type == "tool")


def test_failing_tests_send_fix_back_then_retry_succeeds(toy_repo, settings):
    breaks = {**GOOD_FIX, "old_text": '"th", "st"', "new_text": '"th", "xx"'}
    llm = ScriptedLLM([call("SubmitFix", breaks), call("SubmitFix", GOOD_FIX)], {"Triage": [BUG], "Review": [APPROVE]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix" and state["rounds"] == 2
    assert any("rejected" in m.content for m in llm.seen[1] if m.type == "human")


def test_reviewer_rejection_until_limit_gives_unverified(toy_repo, settings):
    reject = {"approved": False, "feedback": "Too broad."}
    other = {**GOOD_FIX, "new_text": "in (11, 12, 13, 13):"}
    llm = ScriptedLLM([call("SubmitFix", GOOD_FIX), call("SubmitFix", other)], {"Triage": [BUG], "Review": [reject, reject]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix_unverified" and "Not approved" in state["comment"]


def test_feature_request_is_not_investigated(toy_repo, settings):
    llm = ScriptedLLM([], {"Triage": [{**BUG, "kind": "feature"}]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "not_a_bug" and not llm.seen


def test_vague_bug_asks_for_details(toy_repo, settings):
    llm = ScriptedLLM([], {"Triage": [{**BUG, "has_enough_detail": False}]})
    assert run_agent(ISSUE, toy_repo, settings, llm=llm)["outcome"] == "needs_info"


def test_step_limit_stops_the_loop(toy_repo, settings):
    llm = ScriptedLLM([call("list_files", {}) for _ in range(20)], {"Triage": [BUG]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "gave_up" and len(llm.seen) == settings.max_steps


def test_model_that_stops_using_tools_is_nudged_then_stopped(toy_repo, settings):
    llm = ScriptedLLM([], {"Triage": [BUG]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "gave_up" and len(llm.seen) == 3
    


def test_repeating_a_rejected_fix_is_refused(toy_repo, settings):
    breaks = {**GOOD_FIX, "old_text": '"th", "st"', "new_text": '"th", "xx"'}
    llm = ScriptedLLM([call("SubmitFix", breaks), call("think", {"thought": "13 -> th"}), call("SubmitFix", breaks),
                       call("SubmitFix", GOOD_FIX)], {"Triage": [BUG], "Review": [APPROVE]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix" and state["rounds"] == 2
    assert any("same change" in m.content for m in llm.seen[-1] if m.type == "tool")




class BrokenToolCall(Exception):
    body = {"error_type": "INVALID_TOOL_GENERATION"}


def test_broken_tool_call_from_the_model_is_retried(toy_repo, settings):
    llm = ScriptedLLM([BrokenToolCall("422"), call("SubmitFix", GOOD_FIX)], {"Triage": [BUG], "Review": [APPROVE]})
    state = run_agent(ISSUE, toy_repo, settings, llm=llm)
    assert state["outcome"] == "fix"
    assert "could not be read as a tool call" in llm.seen[1][-1].content