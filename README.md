# Security Review Agent

Reads a code repository, without changing or running it, and writes a security report: a map of the attack surface and up to five observations. An LLM decides what to look at next, several tool calls per reply. Code checks every call, and every claim must cite lines the agent actually read.

The project was built from its architecture document, written before the code: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). It defines the goal, the system rules, the state, the events and the transition table, and includes a graph of the whole system.

## Run it

You need [uv](https://docs.astral.sh/uv/) and an [OpenRouter](https://openrouter.ai/) API key.

```bash
cp .env.example .env
```

Put your key in `.env` as `OPENROUTER_API_KEY`, then:

```bash
uv run main.py --workspace /path/to/repo --out ./review --budget 2.00
```

`--out` is a **folder** and must be outside the reviewed repository. It will contain:

| File               | What it is                                                         |
| ------------------ | ------------------------------------------------------------------ |
| `report.json`      | the report, validated against a schema; the source of truth        |
| `report.md`        | the same report rendered as Markdown                               |
| `trajectory.jsonl` | every step of the run, written to disk before the next step starts |

To read the trajectory indented, one step after another:

```bash
jq . review/trajectory.jsonl
```

[sample_run/](sample_run/) holds a complete run that cost $0.00. The tests run with `uv run pytest`.

### Choosing a model

| Variable in `.env`                                                | Meaning                                                                                 |
| ----------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `OPENROUTER_API_KEY`                                              | your key                                                                                |
| `OPENROUTER_MODEL`                                                | model id; `.env.example` uses `openrouter/free`, which picks a free model for each call |
| `OPENROUTER_PRICE_INPUT_PER_1K`, `OPENROUTER_PRICE_OUTPUT_PER_1K` | USD per 1,000 tokens, required for a paid model                                         |

If a variable is set both in `.env` and in your terminal, the value from `.env` is used. A paid model without prices is refused at the start, because the budget would mean nothing.

### Plugging in your own provider

A provider is any class with one method, `complete(messages, tools) -> LLMReply`. Messages and tools use the OpenAI format. Raise `LLMError(status)` on failure, and the loop handles retries.

Create a new file named `my_review.py` in the project's root folder, beside `main.py`. No existing file changes:

```python
import sys

from config import load_env_file
from llm_provider import LLMReply, ToolCall
from main import main


class MyProvider:
    def complete(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        ...  # call your model here
        return LLMReply(tool_calls=[ToolCall(name="list_dir", args_raw='{"path": "."}', id="1")],
                        content="", input_tokens=0, output_tokens=0)


load_env_file()  # reads .env
sys.exit(main(provider=MyProvider()))
```

Run it with the same arguments as `main.py`:

```bash
uv run my_review.py --workspace /path/to/repo --out ./review --budget 2.00
```

If your provider costs money, open the `.env` file and fill in its price on these two lines, so the budget counts it:

```
OPENROUTER_PRICE_INPUT_PER_1K=0.003
OPENROUTER_PRICE_OUTPUT_PER_1K=0.015
```

## How it works

The agent is a closed feedback loop: what comes back from each action changes the next one.

1. **Plan:** code checks the budget and the iteration limit, then the LLM proposes the next actions (up to 12 tool calls in one reply).
2. **Act:** for each action, in order, the pre-tool guardrail checks the action, the tool runs it, and the post-tool guardrail checks and cleans the output. A rejected action never runs.
3. **Observe:** the loop takes what actually happened (a result, a failure or a rejection reason), logs it and updates the state. It then goes back to the LLM as feedback, so the next action continues, corrects the mistake, or ends the run.

The loop repeats until a stop condition is met: the report was requested, five observations were recorded, the budget or iteration limit was reached, or the model kept failing.

There are five tools: `list_dir`, `read_file`, `record_attack_surface`, `record_observation` and `request_report`. The two record tools take a list of entries, so the whole map or every observation fits in one call. The loop splits the list, and each entry goes through the guardrails and the trajectory on its own.

| Requirement           | How it is met                                                                                                                                                                                                                                 | Code                                   |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| Read-only workspace   | No tool writes, deletes or runs anything. Absolute paths, `..` escapes and symlinks pointing out are refused.                                                                                                                                 | `workspace.py`                         |
| Agent loop            | The LLM sees a summary of what it has read and which sections are empty. The run ends for exactly one recorded reason.                                                                                                                        | `feedback_loop.py`, `state.py`         |
| Central orchestration | One loop, which knows no tool or provider by name.                                                                                                                                                                                            | `feedback_loop.py`, `tool_registry.py` |
| Observability         | Every LLM and tool call is logged with inputs, outputs, retries, tokens, latency and cost. Each claim carries the `read_id` of the read behind it.                                                                                            | `output.py`                            |
| Fault tolerance       | 429, 5xx and timeouts are retried up to 4 times with backoff, and a run has at most 80 LLM calls. Malformed tool arguments do not run: the error goes back to the model, and three replies in a row with a rejected call end the run with a partial report (one reply counts once, however many of its calls were rejected). Schema-invalid output is covered by Structured I/O below. | `feedback_loop.py`                     |
| Hard budget           | Before each call, its worst-case cost is estimated. If it does not fit, the run stops and writes what it has.                                                                                                                                 | `feedback_loop.py`                     |
| Structured I/O        | Tool arguments and the report are validated with strict Pydantic models, and a validation error goes back to the model. Any new LLM boundary would get the same: its own model, and the same feedback path and limit.                         | `strict_model.py`, `report.py`         |

After each run, `trace_verification.py` re-checks 15 system rules from the files on disk and prints the result, for example `trace_check: 15/15 rules held`.

## Main choices

- **OpenRouter.** It is free, supports tool calls, and reaches many models through one OpenAI-style API, so changing model is one line in `.env`.
- **Plain Python, not LangGraph.** I debated between the two and chose plain Python. There is one loop with three steps, so a graph framework would add a dependency and hide the part that matters most. In plain Python, every step, limit and state change is visible in one file.
- **The LLM proposes, code decides.** Limits, paths and citations are enforced in code. The prompt also mentions some of them, but nothing depends on the model obeying.
- **File content is data.** It reaches the model inside a marked block. Text that looks like instructions is flagged, not hidden, because a reviewer should see it.
- **Secrets are hidden before they reach the model and the log.** The line stays visible with a "hardcoded secret" label, so it can still be reported.
- **Several tool calls per reply, run in order.** Each LLM call resends the whole conversation, so batching cuts both calls and tokens. Every call still gets its own guardrail checks and trajectory step. A call that ends the run stops the rest of its reply.

## What was tested

- **Automated tests** cover the main safety rules and full runs with a scripted model.
- **Live runs** used a small Node.js project written for this purpose: [test_repos/node-notes-api](test_repos/node-notes-api).
- **Results vary between runs.** A free model can miss an issue it found in the previous run. The sample run found every planted issue; some other runs did not.
- **A stronger model was tried once.** With the same prompt and code, Claude Opus 5.5 found a missing ownership check (any logged-in user could read or delete another user's notes) that the free model had missed. After the prompt was improved, the free model found it too. The Opus run cost $0.34, the only money spent on the project.

## Not finished

Because of the 8-hour limit, I did not have time to:

- **Test on projects in different languages.** The final version was tested on one project only, in Node.js.
- **Review the code in depth.**
- **Write the extension memo.**

## With another week

1. Spend more time on the architecture design.
2. Spend more time cleaning up and organizing the code.
3. Add a second pass that tries to disprove each observation before it enters the report.
4. Test different models, system prompt versions, and projects that use different frameworks.
5. Reduce token use: cache the fixed part of the prompt, and trim old file content from the conversation, so larger repositories fit.
