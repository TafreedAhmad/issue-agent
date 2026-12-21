from issue_agent.patching import Edit, compute_changes, make_diff, run_tests, results_acceptable
from issue_agent.tools import RepoTools, call_tool


def test_paths_cannot_escape_repo(toy_repo):
    tools = RepoTools(toy_repo)
    assert "outside the repository" in call_tool(tools, "read_file", {"path": "../outside.txt"})
    assert "relative to the repository root" in call_tool(tools, "read_file", {"path": "C:/Windows/win.ini"})
    assert "relative to the repository root" in call_tool(tools, "list_files", {"directory": "/etc"})


def test_list_and_search_skip_git_folder(toy_repo):
    tools = RepoTools(toy_repo)
    listing = call_tool(tools, "list_files", {"pattern": "*.py"})
    assert "src/toy/__init__.py" in listing and ".git" not in listing
    hits = call_tool(tools, "search_code", {"pattern": "def ordinal"})
    assert hits.startswith("src/toy/__init__.py:1:") and ".git" not in hits


def test_invalid_regex_falls_back_to_plain_text(toy_repo):
    out = call_tool(RepoTools(toy_repo), "search_code", {"pattern": "(11, 12"})
    assert "searched as plain text" in out and "src/toy/__init__.py:4" in out


def test_read_file_numbers_lines_and_handles_bad_input(toy_repo):
    tools = RepoTools(toy_repo)
    out = call_tool(tools, "read_file", {"path": "src/toy/__init__.py", "start_line": 4, "end_line": 4})
    assert "    4 |     if value % 100 in (11, 12):" in out
    assert call_tool(tools, "read_file", {"path": "src/nope.py"}).startswith("Error")
    assert call_tool(tools, "read_file", {"wrong_arg": 1}).startswith("Error")
    assert call_tool(tools, "delete_everything", {}).startswith("Error: unknown tool")


def test_edit_validation_messages(toy_repo):
    tools = RepoTools(toy_repo)
    _, errors = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text="th", new_text="x")])
    assert "appears" in errors[0]
    _, errors = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text="if value % 100 in (11, 12, 14):", new_text="x")])
    assert "not found" in errors[0] and "line 4:     if value % 100 in (11, 12):" in errors[0]
    changes, errors = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text="in (11, 12):", new_text="in (11, 12, 13):")])
    assert not errors and "+    if value % 100 in (11, 12, 13):" in make_diff(changes)


def test_common_copying_slips_are_tolerated(toy_repo):
    tools = RepoTools(toy_repo)
    expected = "    if value % 100 in (11, 12, 13):\n        return"
    slips = [
        ("    4 |     if value % 100 in (11, 12):", "    4 |     if value % 100 in (11, 12, 13):"),   # line-number prefix
        ("if value % 100 in (11, 12):\n    return f\"{value}th\"",                                   # lost indentation
         "if value % 100 in (11, 12, 13):\n    return f\"{value}th\""),
        ("if value % 100 in (11, 12):  ", "if value % 100 in (11, 12, 13):"),                        # trailing spaces
    ]
    for old, new in slips:
        changes, errors = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text=old, new_text=new)])
        assert not errors, (old, errors)
        assert expected in changes["src/toy/__init__.py"][1], old
    changes, errors = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text="if value &lt; 0: pass", new_text="x")])
    assert errors  # escaped text that doesn't exist still fails


def test_tests_run_on_a_copy_and_compare(toy_repo, settings):
    tools = RepoTools(toy_repo)
    before = run_tests(toy_repo, None, settings.test_command, 120)
    assert before.ran and before.failed == 1 and before.passed == 1
    assert before.failed_tests == ["tests/test_toy.py::test_teens"]
    changes, _ = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text="in (11, 12):", new_text="in (11, 12, 13):")])
    after = run_tests(toy_repo, changes, settings.test_command, 120)
    assert after.failed == 0 and after.passed == 2 and results_acceptable(before, after)
    assert "(11, 12):" in (toy_repo / "src" / "toy" / "__init__.py").read_text()  # original untouched


def test_new_failures_are_not_acceptable(toy_repo, settings):
    tools = RepoTools(toy_repo)
    before = run_tests(toy_repo, None, settings.test_command, 120)
    changes, _ = compute_changes(tools, [Edit(path="src/toy/__init__.py", old_text='"th", "st"', new_text='"th", "xx"')])
    after = run_tests(toy_repo, changes, settings.test_command, 120)
    assert "tests/test_toy.py::test_basic" in after.failed_tests and not results_acceptable(before, after)


def test_submit_fix_is_flat_and_converts_to_edits():
    from issue_agent.patching import SubmitFix
    fix = SubmitFix(root_cause="r", explanation="e", path="a.py", old_text="x", new_text="y", confidence="High")
    assert fix.confidence == "high"
    assert fix.to_fix()["edits"] == [{"path": "a.py", "old_text": "x", "new_text": "y"}]