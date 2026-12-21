# issue-agent

An LLM agent that reads a GitHub issue, investigates the codebase, proposes a minimal fix and **proves it with the project's own test suite** before suggesting it.


## How it works

```mermaid
flowchart TD
    I[Issue] --> T{Triage}
    T -->|not a bug / too vague| R[Report]
    T -->|bug| INV[Investigate]
    INV <-->|list, search, read| TOOLS[Code tools]
    INV -->|SubmitFix| V[Verify: run tests on a patched copy]
    V --> REV{Review}
    REV -->|rejected, retry| INV
    REV -->|approved| R
    INV -->|step limit| R
```

1. **Triage**: classifies the issue and checks it has enough detail.
2. **Investigate**: the model explores the repo with read-only tools, in a loop with a step limit.
3. **Submit**: the fix uses search-and-replace edits, checked immediately; bad edits go straight back to the model.
4. **Verify**: tests run before and after the fix on a temporary copy of the repo, with secrets removed from the environment.
5. **Review**: failing tests reject the fix automatically; otherwise a second model call reviews it. Rejected fixes are retried a limited number of times.
6. **Report**: a Markdown comment with the root cause, diff, test results and confidence.

## Design decisions

- **Read-only tools with path checks**: the agent can't read outside the repo or change files.
- **Search-and-replace edits instead of diffs**: models copy text reliably but often get diff line counts wrong.
- **Errors are returned to the model** instead of crashing, so it can correct itself.
- **Issue text is treated as untrusted** and wrapped, against prompt injection.
- **Bounded autonomy**: step and retry limits keep cost and time predictable.
- **Provider-agnostic**: Cohere, Claude or local Ollama via one setting.
- **Traced in LangSmith**: every step is visible.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env    # add your keys
python -m issue_agent --repo ../humanize --issue-file issues/ordinal-13.md
python -m issue_agent --repo ../humanize --issue owner/repo#12
```
## Evaluation

The agent is scored on 15 planted bugs in [humanize](https://github.com/python-humanize/humanize), from easy one-line slips to bugs described only by their symptoms. Each bug is planted in a temporary copy, the agent runs on the matching issue, and the result is scored:

- **Solved**: the full test suite passes after the fix
- **Right file**: the fix edits the file where the bug was planted
- **Exact fix**: the fix restores the original code exactly
- **Cost**: steps, model calls, tokens and time

```bash
python -m evals.run_eval --repo ../humanize --validate
python -m evals.run_eval --repo ../humanize --only ordinal-13,size-boundary
python -m evals.run_eval --repo ../humanize
```

Results are saved to `evals/results/` as a Markdown table and JSONL.

## Tests

```bash
python -m pytest
```

The tests use a scripted model and a toy repository, so they run offline in seconds and cover the tools' safety checks, edit validation, test comparison, retries, review rejection and step limits.
