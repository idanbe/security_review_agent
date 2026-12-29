# Security Review Agent

Point it at a code repository and get a short security report: a map of the attack surface and up to five findings, each with a file and line numbers.

An LLM decides which files to read. The agent only reads: it never changes, installs or runs the code it reviews. Every finding must cite lines the agent actually read, and every step is logged, so you can check any claim yourself.

## Before you start

- **Your code is sent to a third party.** The files the agent reads go to [OpenRouter](https://openrouter.ai/) and to the company that hosts the model. Check that you are allowed to share the code, and read the host's data policy, especially for free models.
- **Secret hiding is not complete.** Common secrets, such as passwords, API keys and private keys, are hidden before the code is sent. This works by pattern, so some can get through.
- **It does not find everything.** Two runs on the same code can give different findings. Use it as a first look, not as a replacement for a security review.

## Quick start

You need:

- Linux or macOS. On Windows, use WSL.
- [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs the right Python version and the dependencies for you.
- An [OpenRouter API key](https://openrouter.ai/keys), with a little credit for the model in `.env.example`. There is also a [free option](#choose-a-model).

**1. Get the code**

```bash
git clone https://github.com/idanbe/security_review_agent.git
cd security_review_agent
```

**2. Add your key**

```bash
cp .env.example .env
```

Open `.env` and paste your key after `OPENROUTER_API_KEY=`. Git ignores this file, so the key stays on your computer.

**3. Review the sample app**

```bash
uv run main.py --workspace test_repos/node-notes-api --out out/sample --budget 0.10
```

When it ends, you see something like this:

```
status=done stop_reason=agent_finished observations=4 cost=$0.0134 out=/home/you/security_review_agent/out/sample
trace_check: 15/15 rules held
```

**4. Read the report**

Open `out/sample/report.md`. The sample app has security issues planted on purpose. Compare your report with the list in [test_repos/ANSWER_KEY.md](test_repos/ANSWER_KEY.md).

## Review your own project

```bash
uv run main.py --workspace /path/to/your/repo --out out/my-project --budget 0.50
```

| Option | Meaning |
| --- | --- |
| `--workspace` | the repository to review |
| `--out` | folder for the results. It must be outside the reviewed repository |
| `--budget` | the most the run may spend, in USD. The run stops before a call that could pass it |

All three are required. A new run replaces the results in the same `--out` folder, so use a new folder to keep an old report.

For better coverage, run it two or three times with different `--out` folders and combine the findings. In a larger project, you can also point `--workspace` at one part of the code at a time, since a report holds at most five findings.

## What you get

| File | What it is |
| --- | --- |
| `report.md` | the report, for reading |
| `report.json` | the same report, for other tools |
| `trajectory.jsonl` | every step of the run: what the model asked for and what it saw |

To see a finished example, open [sample_run/report.md](sample_run/report.md).

### Check a finding

Each finding gives a file, line numbers and a step id such as `tool-16`. Open the file at those lines to see the code. To see exactly what the agent read, use the command at the top of `report.md`. It needs [jq](https://jqlang.org/download/). Without jq, search `trajectory.jsonl` for `"call_id": "tool-16"`.

### How the run ended

`stop_reason` is printed at the end and written in the report.

| `stop_reason` | Meaning | Exit code |
| --- | --- | --- |
| `agent_finished` | the review is complete | 0 |
| `observation_cap` | the review found five issues, the most a report can hold. There may be more | 0 |
| `budget` | the next call could pass `--budget` | 2 |
| `iteration_limit` | the run used all 80 model calls | 2 |
| `llm_failed` | the model could not be reached. See the errors in the report | 2 |
| `llm_invalid_output_limit` | the model sent too many invalid replies in a row | 2 |
| `fatal_error` | the run could not start, or crashed | 2 |

Exit code 1 means that no report was written.

## Choose a model

The model is set in `.env`:

| Variable | Meaning |
| --- | --- |
| `OPENROUTER_API_KEY` | your key |
| `OPENROUTER_MODEL` | a model id from [openrouter.ai/models](https://openrouter.ai/models). It must support tools. If empty, the free model below is used |
| `OPENROUTER_PRICE_INPUT_PER_1K` | USD per 1,000 input tokens |
| `OPENROUTER_PRICE_OUTPUT_PER_1K` | USD per 1,000 output tokens |

**Set real prices for a paid model.** The budget is counted with these numbers, so a price that is too low lets the run spend more than `--budget`. OpenRouter lists prices per million tokens: divide by 1,000. If a model has several hosts, use the highest price.

**Free option:** set these values and leave both prices empty.

```
OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
OPENROUTER_PRICE_INPUT_PER_1K=
OPENROUTER_PRICE_OUTPUT_PER_1K=
```

It is slower: the sample app took 1.5 to 4 minutes in our tests. Free models can also be busy or disappear without notice.

## If something goes wrong

Look at the **Errors** section at the end of `report.md`.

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

The LLM only proposes. Code checks, runs and records everything.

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

1. The model asks to list folders and read files. Code checks each request and refuses any path outside the repository.
2. Secrets are hidden, and the file is marked as data, so text inside it is not treated as instructions.
3. The model records the attack surface map and its findings. Code rejects a claim about lines the agent did not read.
4. The report is written, and a separate check confirms that the run kept all 15 safety rules. This is the `trace_check` line.

This graph is simplified. The full design, with every state, event and rule, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Change the code

Run the tests. They need no API key and cost nothing:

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
