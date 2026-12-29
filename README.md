# Security Review Agent

This tool reads a code repository and writes a short security report. The report has a map of the attack surface and up to five findings, each with a file and line numbers.

An LLM picks which files to read. The agent never changes, installs or runs the code it reviews. Each finding has to cite lines the agent read, and the log keeps every step, so you can check a claim yourself.

## Before you start

**Your code is sent to a third party.** The files the agent reads go to [OpenRouter](https://openrouter.ai/) and to the company that hosts the model. Make sure you are allowed to share the code, and read the host's data policy first, especially for free models.

The agent hides common secrets, such as passwords, API keys and private keys, before it sends a file. It finds them by pattern, so some can get through.

It also misses things, and two runs on the same code can give different findings. Treat the report as a first look. You still need a proper security review.

## Quick start

You need:

- Linux or macOS. On Windows, use WSL.
- [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs the right Python version and the dependencies for you.
- An [OpenRouter API key](https://openrouter.ai/keys), with a little credit for the model in `.env.example`. You can also use a [free model](#choose-a-model).

**1. Get the code**

```bash
git clone https://github.com/idanbe/security_review_agent.git
cd security_review_agent
```

**2. Add your key**

```bash
cp .env.example .env
```

Open `.env` and paste your key after `OPENROUTER_API_KEY=`. Git ignores this file, so you won't commit the key by mistake.

**3. Review the sample app**

```bash
uv run main.py --workspace test_repos/node-notes-api --out out/sample --budget 0.10
```

At the end it prints something like this:

```
status=done stop_reason=agent_finished observations=4 cost=$0.0134 out=/home/you/security_review_agent/out/sample
trace_check: 15/15 rules held
```

**4. Read the report**

Open `out/sample/report.md`. We planted security issues in the sample app, so you can compare your report with the list in [test_repos/ANSWER_KEY.md](test_repos/ANSWER_KEY.md).

## Review your own project

```bash
uv run main.py --workspace /path/to/your/repo --out out/my-project --budget 0.50
```

| Option | Meaning |
| --- | --- |
| `--workspace` | the repository to review |
| `--out` | folder for the results, outside the reviewed repository |
| `--budget` | the most the run may spend, in USD. It stops before a call that could go over |

You need all three. A new run overwrites the results in its `--out` folder, so pick a new folder if you want to keep the old report.

One run can miss issues that another run finds, so run it two or three times with different `--out` folders and combine the findings. A report holds five findings at most. In a larger project, point `--workspace` at one part of the code at a time.

## What you get

| File | What it is |
| --- | --- |
| `report.md` | the report, for reading |
| `report.json` | the same report, for other tools |
| `trajectory.jsonl` | every step of the run: what the model asked for and what it saw |

[sample_run/report.md](sample_run/report.md) is a finished example.

### Check a finding

Each finding gives a file, line numbers and a step id such as `tool-16`. Open the file at those lines to see the code. The command at the top of `report.md` prints what the agent read in that step. It needs [jq](https://jqlang.org/download/). If you don't have jq, search `trajectory.jsonl` for `"call_id": "tool-16"`.

### How the run ended

The run prints a `stop_reason` when it ends, and the report has it too.

| `stop_reason` | Meaning | Exit code |
| --- | --- | --- |
| `agent_finished` | the review is complete | 0 |
| `observation_cap` | the report is full, with five findings. There may be more issues | 0 |
| `budget` | the next call could pass `--budget` | 2 |
| `iteration_limit` | the run used all 80 model calls | 2 |
| `llm_failed` | the model could not be reached. See the errors in the report | 2 |
| `llm_invalid_output_limit` | the model sent too many invalid replies in a row | 2 |
| `fatal_error` | the run could not start, or crashed | 2 |

If the exit code is 1, the run could not write a report.

## Choose a model

Set the model in `.env`:

| Variable | Meaning |
| --- | --- |
| `OPENROUTER_API_KEY` | your key |
| `OPENROUTER_MODEL` | a model id from [openrouter.ai/models](https://openrouter.ai/models). It must support tools. If empty, the free model below is used |
| `OPENROUTER_PRICE_INPUT_PER_1K` | USD per 1,000 input tokens |
| `OPENROUTER_PRICE_OUTPUT_PER_1K` | USD per 1,000 output tokens |

For a paid model, enter its real prices. The agent uses them to count what it spends, so if they are too low, the run can cost more than `--budget`. OpenRouter lists prices per million tokens, so divide them by 1,000. If several hosts offer the model, use the highest price.

To use a free model, set this and leave both prices empty:

```
OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
OPENROUTER_PRICE_INPUT_PER_1K=
OPENROUTER_PRICE_OUTPUT_PER_1K=
```

This one is slower. The sample app took 1.5 to 4 minutes in our tests. Free models are sometimes busy, and they can disappear without notice.

## If something goes wrong

The errors are listed at the end of `report.md`. If the run could not write a report, they are printed in the terminal.

| You see | What to do |
| --- | --- |
| `OPENROUTER_API_KEY not set` | add your key to `.env` |
| `HTTP 401` | the key is wrong or was revoked. Create a new one |
| `HTTP 402` | your OpenRouter account needs credit |
| `HTTP 404` | the model is not available. Choose another one in `.env` |
| `HTTP 429` | the model is busy. Try again later or choose another one |
| `price_missing_for_paid_model` | set both prices in `.env` |
| `out_inside_workspace` | choose an `--out` folder outside the reviewed repository |
| `workspace_not_a_directory` | check the path you gave to `--workspace` |

## How it works

The LLM asks for each step. The code decides whether to allow it, runs it and logs it.

```mermaid
flowchart TD
    Start["You run it: workspace, out, budget"] --> Limits{"Budget and<br/>calls left?"}
    Limits -- yes --> LLM["LLM asks to list, read,<br/>record a finding or finish"]
    LLM --> Check{"Code checks<br/>the request"}
    Check -- "not allowed: send the reason back" --> Limits
    Check -- "list or read" --> Repo[("Your repository<br/>read only")]
    Repo --> Hide["Hide secrets,<br/>mark the file as data"]
    Hide --> Limits
    Check -- "claim about lines it read" --> Save["Save to the map<br/>or the findings"]
    Save --> Limits
    Check -- "review complete" --> Report["Write the report"]
    Limits -- no --> Report
    Report --> Files[("report.md, report.json")]
    Files --> Trace["Trace check:<br/>15 safety rules"]
    Log[("trajectory.jsonl<br/>every step is logged")] --> Trace
```

1. The model asks to list folders and read files. The code checks each request and refuses any path outside the repository.
2. Before the model sees a file, the code hides secrets in it and marks it as data. The model is told not to follow instructions inside it.
3. The model records the attack surface map and its findings. The code rejects a claim about lines the agent did not read.
4. The code writes the report. A separate check then goes over the run and prints how many of the 15 safety rules held, in the `trace_check` line.

The graph leaves out some details. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the full design, with every state, event and rule.

## Change the code

The tests don't need an API key and don't cost anything:

```bash
uv run pytest
```

| To change | Edit |
| --- | --- |
| what the model is told | add `prompts/system_prompt_v4.md` and set `SYSTEM_PROMPT_VERSION` in [config.py](config.py) |
| limits, such as findings per report | [config.py](config.py) |
| which secrets are hidden | [post_tool_guardrail.py](post_tool_guardrail.py) |
| the model provider | write a class with a `complete(messages, tools)` method, as described in [llm_provider.py](llm_provider.py), and pass it to `main(provider=...)` |

## License

[MIT](LICENSE)
