# issue-agent

![tests](https://github.com/TafreedAhmad/issue-agent/actions/workflows/tests.yml/badge.svg)
[![PyPI](https://img.shields.io/pypi/v/issue-agent-mcp)](https://pypi.org/project/issue-agent-mcp/)

<!-- mcp-name: io.github.TafreedAhmad/issue-agent -->

**An AI agent that reads a GitHub issue, investigates the codebase, and proposes a fix that it has checked against the project's own test suite.**

It runs as a GitHub Action: label an issue `agent-fix`, and about two minutes later the agent replies with the root cause, a diff, and before/after test results.

**[Live demo: issue #1 in the demo repository](https://github.com/TafreedAhmad/humanize/issues/1)** · **[Full agent trace in LangSmith](https://aws.smith.langchain.com/public/b9407d4f-1e27-4be6-a88e-9a5f6f9cfe96/r/01a29864-1b2b-7260-82e4-b8cf3e8a7d3f?start_time=2026-12-21T11%3A37%3A07.115117Z)**

## Demo

https://github.com/user-attachments/assets/607b1d7d-718d-462c-aed9-86928934c133

## Highlights

- **Proves its fixes**: runs the full test suite before and after every proposed change, on a temporary copy of the repository
- **Self-correcting**: failing tests or a reviewer rejection send the fix back for another attempt, with the feedback
- **Knows when not to fix**: triage replies to vague reports and feature requests instead of inventing a change
- **Measured**: an evaluation harness scores the agent on 15 planted bugs of increasing difficulty
- **Deployed**: a GitHub Action with least-privilege permissions, gated by a maintainer-only label
- **Observable**: every step traced in LangSmith
- **MCP server**: Claude Code, Claude Desktop, Cursor or any MCP client can use the agent's tools and prove fixes before suggesting them
- **Sandboxed verification**: AI-written code runs in a locked-down Docker container with no network, no secrets and a non-root user

## How it works

```mermaid
flowchart TD
    I[Issue labelled agent-fix] --> T{Triage}
    T -->|vague or not a bug| R[Comment on the issue]
    T -->|bug| INV[Investigate]
    INV <-->|list, search, read, think| TOOLS[Read-only code tools]
    INV -->|SubmitFix| V[Verify: run tests on a patched copy]
    V --> REV{Review}
    REV -->|rejected, retry with feedback| INV
    REV -->|approved| R
    INV -->|step limit| R
```

1. **Triage** classifies the issue and checks it has enough detail.
2. **Investigate** is a tool-using loop: the model lists, searches and reads files, and uses a `think` tool to trace the issue's example through its planned change.
3. **Submit**: the fix is a search-and-replace edit, validated immediately. Problems go straight back to the model.
4. **Verify** runs the project's tests before and after the change, on a temporary copy with secrets removed from the environment.
5. **Review**: failing tests reject the fix automatically; otherwise a second model call reviews it. Rejected fixes are retried a limited number of times, and an identical resubmission is refused.
6. **Report** posts a Markdown comment with the root cause, diff, test results and confidence.

## Use it from Claude Code: the MCP server

issue-agent also runs as an [MCP](https://modelcontextprotocol.io) server, so any MCP client can investigate a repository and **prove a fix with the test suite before suggesting it**. The server never modifies the repository: every patch is tested on a copy, and the client decides whether to apply it.



https://github.com/user-attachments/assets/7c8d971a-d993-446d-aee6-8d8a0b2a985f



| Tool | What it does |
|---|---|
| `list_files`, `search_code`, `read_file` | Read-only, path-checked exploration |
| `run_tests` | Run all or selected tests to reproduce a bug. Only test paths are accepted, never command-line options |
| `verify_patch` | Apply edits, across several files if needed, to a temporary copy and run the full suite before and after. Returns the diff, newly failing tests and now-passing tests |
| `get_issue` | Fetch a GitHub issue and its comments |
| `investigate_issue` | Run the full autonomous agent, streaming its steps as progress updates |

It also provides **resources** (`repo://overview`, `repo://file/{path}`, `results://last-verification`), a **prompt** (`fix_issue`), safety **annotations** on every tool (read-only, closed-world or open-world), and typed, structured results. Built on the official MCP Python SDK v2.

### Sandboxed verification

Tests run inside a Docker container with:

- **no network** (`--network none`): nothing can be downloaded or sent out
- **no secrets**: no environment variables from the host
- a **non-root user**, a read-only filesystem, no Linux capabilities and no privilege escalation
- memory, CPU and process limits, and a timeout

The image is built once per set of dependencies; that is the only time the network is used. When Docker isn't running, verification falls back to a temporary copy with secrets removed (`AGENT_SANDBOX=auto|docker|local`). An integration test proves the isolation, and CI runs it on every push.

### Set it up

Install it from [PyPI](https://pypi.org/project/issue-agent-mcp/) and add it to Claude Code:

```bash
pip install issue-agent-mcp
claude mcp add issue-agent -- issue-agent-mcp --repo /path/to/repository
```

Or, with [uv](https://docs.astral.sh/uv/), without installing anything first:

```bash
claude mcp add issue-agent -- uvx issue-agent-mcp --repo /path/to/repository
```

It is also listed in the [official MCP registry](https://registry.modelcontextprotocol.io) as `io.github.TafreedAhmad/issue-agent`.

Then in Claude Code, run `/mcp__issue-agent__fix_issue owner/repo#1`, or just ask it to use the issue-agent tools.

## Evaluation

The agent is evaluated on **15 bugs planted in [humanize](https://github.com/python-humanize/humanize)**, a Python library with 762 tests. Each bug comes with a realistic issue report: easy one-line slips, off-by-one boundaries and sign errors, and hard bugs described only by their symptoms. Every bug is checked to make at least one test fail. A bug counts as **solved** when the whole test suite passes after the agent's fix.

Model: Cohere `command-a-03-2025` (free trial tier).

### Run 1: first version, all 15 bugs

| Metric | Result |
|---|---|
| Solved | **8/15 (53%)** |
| Easy / medium / hard | 3/5 · 3/7 · 2/3 |
| Found the right file | 9/15 |
| Runs that crashed | 4 (malformed tool calls from the model) |
| Average model calls per bug | 13 |

### What the failures showed, and what changed

| Failure seen in run 1 | Change |
|---|---|
| The model knew the fix but couldn't copy the original line exactly (wrong indentation, line-number prefixes, escaped characters), and used up its steps resubmitting | Edit matching tolerates these slips when the text still matches exactly one place; otherwise the error shows the closest real lines |
| The model's provider crashed generating a nested list of edits | Flattened the fix schema to plain fields, and retry when the model produces a malformed tool call |
| A fix that *reproduced* the bug, resubmitted unchanged after failing | A `think` tool to trace the example before submitting, and repeated failed fixes are refused |
| Searches for invented function names | The agent gets the list of source files up front, and suggested search terms were removed |

### Run 2: improved version, rerun on the 7 bugs that failed in run 1

| Metric | Result |
|---|---|
| Solved | **4/7** of the previous failures |
| Found the right file | 7/7 |
| Runs that crashed | 0 |

Across the two runs, **12 of 15 bugs were solved**. A single full run of the improved version is the next step. Results vary between runs, as with any LLM agent.

The harness is reusable:

```bash
python -m evals.run_eval --repo ../humanize --validate        # check every bug plants and breaks a test
python -m evals.run_eval --repo ../humanize --only ordinal-13 # run selected bugs
python -m evals.run_eval --repo ../humanize                   # run all 15
```

Results are written to `evals/results/` as a Markdown table and JSONL.

## Design decisions

- **Read-only tools with path checks**: the agent can't read outside the repository or change files directly.
- **Search-and-replace edits instead of diffs**: models copy text more reliably than they write correct diff line counts.
- **Errors go back to the model** instead of crashing the run, so it can correct itself.
- **Issue text is treated as untrusted**: it's wrapped and the prompts say never to follow instructions inside it.
- **Bounded autonomy**: step, retry and time limits keep cost and runtime predictable.
- **Isolated verification**: AI-written code is only ever run in a sandboxed copy, never in the real repository.
- **Least privilege in CI**: the job that runs the agent can only read; a separate job with write access only posts the comment. Credentials aren't left on disk.
- **Provider-agnostic**: Cohere, Claude or local Ollama via one setting.

## Limitations and future work

- **Single-edit fixes**: a fix is one search-and-replace edit, which can span several lines but not several files.
- **Sandbox start-up**: the first verification on a new machine builds the sandbox image, which takes a minute or two.
- **Next for the MCP server**: publishing to PyPI and the MCP registry, and a hosted HTTP version with authentication.
- **Scope of the evaluation**: 15 planted bugs in one small library. Next: a subset of SWE-bench Lite, repeated runs per bug, and a comparison across models.
- **Reasoning limits**: the free-tier model still struggles with some boundary bugs, and the reviewer occasionally rejects a fix that passes every test.

## Tech stack

Python 3.12 · LangGraph · LangChain · MCP (Python SDK v2) · Docker · Cohere Command A · LangSmith · GitHub Actions · pytest

## Run it locally

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
cp .env.example .env                           # add your keys
python -m issue_agent --repo ../humanize --issue-file issues/ordinal-13.md
python -m issue_agent --repo ../humanize --issue owner/repo#12
```

## Deploy it on a repository

1. Copy [`deploy/issue-agent.yml`](deploy/issue-agent.yml) to `.github/workflows/` in the target repository.
2. Add `COHERE_API_KEY` (and optionally `LANGSMITH_API_KEY`) as repository secrets.
3. Create an `agent-fix` label, and add it to an issue.

## Project structure

```
issue_agent/
  graph.py      LangGraph state machine: triage, investigate, verify, review, report
  mcp_server.py MCP server: tools, resources, prompt, sandboxed verification
  tools.py      read-only repository tools (list, search, read, think)
  patching.py   edit validation, diffs, Docker sandbox and test runs
  prompts.py    system prompts
  report.py     the issue comment
  github.py     loading issues from GitHub or a file
evals/
  bugs.py       15 planted bugs with issue reports
  run_eval.py   evaluation harness and scoring
tests/          32 tests: unit tests, MCP client tests and a Docker isolation test
deploy/         the GitHub Actions workflow for the issue bot
.github/        CI: all tests on every push, including real Docker
```

## Tests

```bash
python -m pytest
RUN_DOCKER_TESTS=1 python -m pytest    # also runs the real Docker isolation test
```

The tests use a scripted model and a toy repository, so they run offline in seconds. They cover the tools' safety checks, edit matching, test comparison, retries, review rejection, repeated-fix refusal and step limits. The MCP tests talk to the server through a real MCP client, and the Docker test proves the sandbox has no network, no root and no host secrets.
