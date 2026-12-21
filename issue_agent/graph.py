"""

triage -> investigate <-> tools -> verify -> review -> report
              ^   |  (nudge)                  |
              |   +--> report (step limit)    |
              +------ rejected, retry --------+
"""

from __future__ import annotations

import json
import sys
from typing import Annotated, Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, Field, ValidationError
from typing_extensions import TypedDict

from ._compat import ensure_langgraph_importable

ensure_langgraph_importable()

from langgraph.graph import END, START, StateGraph  
from langgraph.graph.message import add_messages  

from .config import Settings  
from .patching import Edit, SubmitFix, SuiteResult, compute_changes, make_diff, run_tests, results_acceptable  
from .prompts import INVESTIGATOR_SYSTEM, REVIEW_SYSTEM, TRIAGE_SYSTEM, wrap_issue  
from .report import build_comment, outcome_of  
from .tools import RepoTools, call_tool, make_langchain_tools  



class Triage(BaseModel):
    """Classify the issue."""

    kind: Literal["bug", "feature", "question", "other"] = Field(description="What kind of issue this is.")
    has_enough_detail: bool = Field(description="True if it says what was called, what happened and what was expected.")
    summary: str = Field(description="One sentence restating the problem.") 


class Review(BaseModel):
    """Decide whether the fix should be suggested."""

    approved: bool = Field(description="True only if the fix is correct, minimal and the tests are acceptable.")
    feedback: str = Field(description="If rejected, exactly what is wrong and what to change. If approved, a short note.")


class AgentState(TypedDict, total=False):
    issue: dict
    triage: dict
    messages: Annotated[list, add_messages]
    steps: int
    total_steps: int
    nudges: int
    files_read: list[str]
    fix: dict | None
    diff: str
    tests_before: dict
    tests_after: dict
    tests_ok: bool
    review: dict
    rounds: int
    rejected_diffs: list[str]
    comment: str
    outcome: str


LOG_HOOKS: list = []  # extra listeners like the MCP server forwarding progress to the client


def _log(msg: str) -> None:
    # stderr, so the MCP server's stdout channel stays clean
    print(msg, file=sys.stderr, flush=True)
    for hook in LOG_HOOKS:
        try:
            hook(msg)
        except Exception:
            pass


def _short(args: dict) -> str:
    text = ", ".join(f"{k}={v!r}" for k, v in args.items())
    return text if len(text) <= 90 else text[:87] + "..."


def build_agent(llm, repo: RepoTools, settings: Settings):
    triager = llm.with_structured_output(Triage)
    reviewer = llm.with_structured_output(Review)
    investigator = llm.bind_tools([*make_langchain_tools(repo), SubmitFix])

    def triage(state: AgentState):
        result: Triage = triager.invoke([SystemMessage(TRIAGE_SYSTEM), HumanMessage(wrap_issue(state["issue"]))])
        _log(f"[triage] kind={result.kind}, enough detail={result.has_enough_detail}: {result.summary}")
        update: dict = {"triage": result.model_dump()}
        if result.kind == "bug" and result.has_enough_detail:
            update["messages"] = [
                SystemMessage(INVESTIGATOR_SYSTEM),
                HumanMessage(
                    "Investigate this issue and propose a fix.\n\n"
                    f"{wrap_issue(state['issue'])}\n\n"
                    f"Triage summary: {result.summary}\n\n"
                    f"Top level of the repository:\n{repo.top_level()}\n\n"
                    f"Python source files (tests not shown):\n{repo.source_files()}"
                ),
            ]
        return update

    def after_triage(state: AgentState):
        t = state["triage"]
        return "investigate" if t["kind"] == "bug" and t["has_enough_detail"] else "report"

    def investigate(state: AgentState):
        steps = state.get("steps", 0) + 1
        extra = []
        if steps == settings.max_steps:
            extra = [HumanMessage("This is your last step. Call SubmitFix now with your best fix.")]
        for attempt in range(3):
            try:
                response: AIMessage = investigator.invoke(state["messages"] + extra)
                break
            except Exception as e:  # e.g. Cohere's INVALID_TOOL_GENERATION
                if "INVALID_TOOL_GENERATION" not in f"{getattr(e, 'body', '')} {e}" or attempt == 2:
                    raise
                _log("[model] the model produced a broken tool call, asking it to try again")
                extra = extra + [HumanMessage(
                    "Your last reply could not be read as a tool call. Make one simple tool call with plain arguments."
                )]
        for call in response.tool_calls:
            _log(f"[step {steps}] {call['name']}({_short(call['args']) if call['name'] != 'SubmitFix' else '...'})")
        if not response.tool_calls:
            _log(f"[step {steps}] (no tool call)")
        return {"messages": extra + [response], "steps": steps, "total_steps": state.get("total_steps", 0) + 1}

    def after_investigate(state: AgentState):
        if state["messages"][-1].tool_calls:
            return "tools"
        if state["steps"] >= settings.max_steps or state.get("nudges", 0) >= 2:
            return "report"
        return "nudge"

    def nudge(state: AgentState):
        return {
            "messages": [HumanMessage("Keep investigating with the tools, and finish by calling SubmitFix.")],
            "nudges": state.get("nudges", 0) + 1,
        }

    def tools(state: AgentState):
        results, fix, diff = [], None, None
        files_read = list(state.get("files_read", []))
        for call in state["messages"][-1].tool_calls:
            if call["name"] == "SubmitFix":
                try:
                    submitted = SubmitFix(**call["args"])
                except ValidationError as e:
                    content = f"Error: the fix is not in the right format: {str(e)[:600]}"
                else:
                    changes, errors = compute_changes(repo, [Edit(**e) for e in submitted.to_fix()["edits"]])
                    if errors:
                        content = "The fix could not be applied:\n" + "\n".join(errors) + "\nCorrect it and call SubmitFix again."
                        _log("[submit] rejected: " + errors[0])
                    elif make_diff(changes) in state.get("rejected_diffs", []):
                        content = ("This is exactly the same change as a fix that was already rejected. "
                                   "Re-read the feedback, use think to trace the example, and try a different fix.")
                        _log("[submit] rejected: same as a previously rejected fix")
                    else:
                        fix, diff = submitted.to_fix(), make_diff(changes)
                        content = "Fix received. It will now be tested and reviewed."
                        _log(f"[submit] fix accepted, {len(changes)} file(s) changed")
            else:
                content = call_tool(repo, call["name"], call["args"])
                if call["name"] == "read_file" and not content.startswith("Error"):
                    path = content.split(" (lines", 1)[0]
                    if path not in files_read:
                        files_read.append(path)
            results.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))
        update: dict = {"messages": results, "files_read": files_read}
        if fix:
            update.update(fix=fix, diff=diff)
        return update

    def after_tools(state: AgentState):
        if state.get("fix"):
            return "verify"
        if state["steps"] >= settings.max_steps:
            return "report"
        return "investigate"

    def verify(state: AgentState):
        before = state.get("tests_before")
        if before is None:
            _log("[verify] running tests on the unchanged code...")
            before = run_tests(repo.root, None, settings.test_command, settings.test_timeout).to_dict()
        changes, _ = compute_changes(repo, [Edit(**e) for e in state["fix"]["edits"]])
        _log("[verify] running tests with the fix applied...")
        after = run_tests(repo.root, changes, settings.test_command, settings.test_timeout)
        ok = results_acceptable(SuiteResult(**before), after)
        _log(f"[verify] before: {SuiteResult(**before).summary()} | after: {after.summary()} | acceptable: {ok}")
        return {"tests_before": before, "tests_after": after.to_dict(), "tests_ok": ok}

    def review(state: AgentState):
        rounds = state.get("rounds", 0) + 1
        after = state["tests_after"]
        if not state["tests_ok"]:
            verdict = Review(
                approved=False,
                feedback="The tests are not acceptable with this change "
                f"({SuiteResult(**after).summary()}). Newly failing: {', '.join(after['failed_tests']) or 'see output'}.\n"
                f"Test output:\n{after['output_tail'][-1500:]}",
            )
        else:
            fix = state["fix"]
            verdict = reviewer.invoke([
                SystemMessage(REVIEW_SYSTEM),
                HumanMessage(
                    f"{wrap_issue(state['issue'])}\n\nRoot cause given: {fix['root_cause']}\n"
                    f"Explanation: {fix['explanation']}\n\nDiff:\n{state['diff']}\n\n"
                    f"Tests before: {SuiteResult(**state['tests_before']).summary()}\n"
                    f"Tests after: {SuiteResult(**after).summary()}"
                ),
            ])
        _log(f"[review] approved={verdict.approved}: {verdict.feedback[:150]}")
        update: dict = {"review": verdict.model_dump(), "rounds": rounds}
        if not verdict.approved and rounds <= settings.max_review_rounds:
            _log(f"[review] sending the fix back for another attempt ({rounds}/{settings.max_review_rounds})")
            update.update(
                fix=None, steps=0, nudges=0,
                rejected_diffs=state.get("rejected_diffs", []) + [state["diff"]],
                messages=[HumanMessage(
                    f"Your fix was rejected:\n{verdict.feedback}\n\n"
                    "Investigate further and call SubmitFix again with a corrected fix."
                )],
            )
        return update

    def after_review(state: AgentState):
        return "investigate" if state.get("fix") is None else "report"

    def report(state: AgentState):
        outcome = outcome_of(state)
        _log(f"[report] outcome: {outcome}")
        return {"comment": build_comment(state), "outcome": outcome}

    g = StateGraph(AgentState)
    for name, fn in [("triage", triage), ("investigate", investigate), ("nudge", nudge), ("tools", tools),
                     ("verify", verify), ("review", review), ("report", report)]:
        g.add_node(name, fn)
    g.add_edge(START, "triage")
    g.add_conditional_edges("triage", after_triage, ["investigate", "report"])
    g.add_conditional_edges("investigate", after_investigate, ["tools", "nudge", "report"])
    g.add_edge("nudge", "investigate")
    g.add_conditional_edges("tools", after_tools, ["verify", "investigate", "report"])
    g.add_edge("verify", "review")
    g.add_conditional_edges("review", after_review, ["investigate", "report"])
    g.add_edge("report", END)
    return g.compile()


def run_agent(issue: dict, repo_path: str, settings: Settings, llm=None, callbacks: list | None = None) -> dict:
    if llm is None:
        from .config import get_llm

        llm = get_llm(settings)
    agent = build_agent(llm, RepoTools(repo_path), settings)
    limit = 10 + 3 * settings.max_steps * (settings.max_review_rounds + 1)
    return agent.invoke(
        {"issue": issue},
                config={"recursion_limit": limit, "callbacks": callbacks or [], "run_name": f"issue-agent #{issue.get('number', '?')}",
                "metadata": {"issue": json.dumps({k: issue.get(k) for k in ('number', 'url')})}},
    )
