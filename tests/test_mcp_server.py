import json

import anyio
from mcp import Client

from issue_agent.mcp_server import create_server

FIX = [{"path": "src/toy/__init__.py", "old_text": "in (11, 12):", "new_text": "in (11, 12, 13):"}]


def run(server, fn):
    async def main():
        async with Client(server) as client:
            return await fn(client)
    return anyio.run(main)


def test_tools_are_listed_with_safety_annotations(toy_repo, settings):
    async def check(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {"list_files", "search_code", "read_file", "run_tests", "verify_patch",
                              "get_issue", "investigate_issue"}
        assert tools["verify_patch"].annotations.read_only_hint is True
        assert tools["verify_patch"].annotations.open_world_hint is False
        assert tools["investigate_issue"].annotations.open_world_hint is True
        assert tools["verify_patch"].output_schema is not None
    run(create_server(toy_repo, settings), check)


def test_exploration_tools_and_path_safety(toy_repo, settings):
    async def check(client):
        out = await client.call_tool("search_code", {"pattern": "def ordinal"})
        assert "src/toy/__init__.py:1:" in out.content[0].text
        out = await client.call_tool("read_file", {"path": "../secret.txt"})
        assert out.is_error and "outside the repository" in out.content[0].text
    run(create_server(toy_repo, settings), check)


def test_verify_patch_proves_the_fix_without_touching_the_repo(toy_repo, settings):
    async def check(client):
        out = await client.call_tool("verify_patch", {"edits": FIX})
        result = out.structured_content
        assert result["applied"] and result["acceptable"]
        assert result["tests_before"]["failed"] == 1 and result["tests_after"]["failed"] == 0
        assert result["now_passing"] == ["tests/test_toy.py::test_teens"] and result["newly_failing"] == []
        assert "+    if value % 100 in (11, 12, 13):" in result["diff"]
        last = await client.read_resource("results://last-verification")
        assert json.loads(last.contents[0].text)["acceptable"] is True
    run(create_server(toy_repo, settings), check)
    assert "(11, 12):" in (toy_repo / "src" / "toy" / "__init__.py").read_text()


def test_verify_patch_reports_bad_edits_and_new_failures(toy_repo, settings):
    async def check(client):
        bad = await client.call_tool("verify_patch", {"edits": [{**FIX[0], "old_text": "nope"}]})
        assert bad.structured_content["applied"] is False and "not found" in bad.structured_content["errors"][0]
        breaks = [{"path": "src/toy/__init__.py", "old_text": '"th", "st"', "new_text": '"th", "xx"'}]
        out = (await client.call_tool("verify_patch", {"edits": breaks})).structured_content
        assert out["newly_failing"] == ["tests/test_toy.py::test_basic"] and out["acceptable"] is False
    run(create_server(toy_repo, settings), check)


def test_run_tests_accepts_paths_but_not_options(toy_repo, settings):
    async def check(client):
        out = (await client.call_tool("run_tests", {"select": ["tests/test_toy.py::test_basic"]})).structured_content
        assert out["passed"] == 1 and out["failed"] == 0
        bad = await client.call_tool("run_tests", {"select": ["-p", "evil_plugin"]})
        assert bad.is_error and "isn't a test path" in bad.content[0].text
        outside = await client.call_tool("run_tests", {"select": ["../other/test_x.py"]})
        assert outside.is_error
    run(create_server(toy_repo, settings), check)


def test_resources_and_prompt(toy_repo, settings):
    async def check(client):
        overview = (await client.read_resource("repo://overview")).contents[0].text
        assert "src/toy/__init__.py" in overview and "pytest" in overview
        source = (await client.read_resource("repo://file/src/toy/__init__.py")).contents[0].text
        assert source.startswith("def ordinal")
        prompt = await client.get_prompt("fix_issue", {"issue": "owner/repo#1"})
        assert "verify_patch" in prompt.messages[0].content.text
    run(create_server(toy_repo, settings), check)


def test_investigate_issue_needs_an_issue(toy_repo, settings):
    async def check(client):
        out = await client.call_tool("investigate_issue", {})
        assert out.is_error and "Give either issue" in out.content[0].text
    run(create_server(toy_repo, settings), check)


def test_agent_progress_is_forwarded(toy_repo, settings, monkeypatch):
    from issue_agent import graph

    def fake_run_agent(issue, repo, settings):
        graph._log("[step 1] search_code(...)")
        return {"outcome": "fix", "comment": "### Suggested fix", "tests_before": None, "tests_after": None}

    monkeypatch.setattr(graph, "run_agent", fake_run_agent)
    seen = []

    async def main():
        async def on_progress(progress, total, message):
            seen.append(message)
        async with Client(create_server(toy_repo, settings)) as client:
            return await client.call_tool("investigate_issue", {"title": "t", "body": "b"},
                                          progress_callback=on_progress)
    out = anyio.run(main)
    assert out.structured_content["outcome"] == "fix" and "[step 1] search_code(...)" in seen
    assert graph.LOG_HOOKS == []