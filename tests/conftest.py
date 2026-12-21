import textwrap

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from issue_agent.config import Settings

BUGGY_SOURCE = textwrap.dedent('''\
    def ordinal(value):
        """Return 1st, 2nd, 3rd, 4th..."""
        suffixes = ("th", "st", "nd", "rd", "th", "th", "th", "th", "th", "th")
        if value % 100 in (11, 12):
            return f"{value}th"
        return f"{value}{suffixes[value % 10]}"
''')

TESTS = textwrap.dedent('''\
    from toy import ordinal

    def test_basic():
        assert ordinal(1) == "1st"
        assert ordinal(2) == "2nd"

    def test_teens():
        assert ordinal(11) == "11th"
        assert ordinal(13) == "13th"
''')

ISSUE = {"number": 7, "title": "ordinal(13) returns '13rd'", "body": "ordinal(13) gives '13rd', expected '13th'.", "url": "local"}


@pytest.fixture
def toy_repo(tmp_path):
    repo = tmp_path / "toy-repo"
    (repo / "src" / "toy").mkdir(parents=True)
    (repo / "src" / "toy" / "__init__.py").write_text(BUGGY_SOURCE)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_toy.py").write_text(TESTS)
    (repo / ".git").mkdir()  # should be ignored by the tools
    (repo / ".git" / "secret.py").write_text("def ordinal(): pass\n")
    return repo


@pytest.fixture
def settings():
    return Settings(provider="test", model="scripted", max_steps=6, max_review_rounds=1,
                    test_command=["python", "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider"], test_timeout=120,
                    sandbox="local")


def call(name, args, i=[0]):
    i[0] += 1
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{i[0]}"}])


GOOD_FIX = {
    "root_cause": "13 is missing from the teen special case.",
    "explanation": "Treat 11, 12 and 13 as 'th'.",
    "path": "src/toy/__init__.py",
    "old_text": "in (11, 12):",
    "new_text": "in (11, 12, 13):",
    "confidence": "high",
}


class ScriptedLLM:
    """Stands in for a chat model: returns pre-written tool calls and structured outputs."""

    def __init__(self, turns, structured):
        self.turns = list(turns)
        self.structured = {k: list(v) for k, v in structured.items()}
        self.seen = []

    def bind_tools(self, tools):
        return RunnableLambda(self._next_turn)

    def _next_turn(self, messages):
        self.seen.append(messages)
        if not self.turns:
            return AIMessage(content="I am not sure.")
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn

    def with_structured_output(self, schema):
        return RunnableLambda(lambda _: schema(**self.structured[schema.__name__].pop(0)))
