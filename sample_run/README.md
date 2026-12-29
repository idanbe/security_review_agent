# Sample run

**Cost: $0.00.** 6 LLM calls for 28 tool calls, about 27k input and 2.1k output tokens, 28 seconds.

To run the same review again (a free model can word or choose things differently):

```bash
uv run main.py --workspace test_repos/node-notes-api --out out/node-notes-api --budget 0.10
```

- **Target:** `test_repos/node-notes-api`, a small Express API written for this project, with security issues planted on purpose. They are listed in `test_repos/ANSWER_KEY.md`, which is outside the reviewed workspace, so the agent cannot read it.
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b:free`, which answered all 6 calls.
- **How the calls were used:** 4 calls to explore, one per directory level, with up to 7 tool calls in one reply, reading 13 files and listing 5 directories. Then 1 call recorded all five attack surface sections, and 1 call recorded all five observations. No entry was rejected.
- **Result:** stopped at the limit of five observations. They cover every planted issue, each citing the lines in the answer key: the SQL injection, the missing owner checks on `GET` and `DELETE /notes/:id`, the hardcoded JWT secret and the hardcoded passwords. No false alarm.

The earlier sample, from before batching, made 28 LLM calls (one tool call each) for about 169k input tokens. It is in git history.

| File | What it is |
|---|---|
| `report.json` | the structured report, the source of truth |
| `report.md` | the same report rendered as Markdown |
| `trajectory.jsonl` | the full log, one step per line |

To read the trajectory indented, one step after another:

```bash
jq . sample_run/trajectory.jsonl
```

To trace an observation, take its step id from the report (for example `tool-16`). It is the `call_id` of the step that read the cited lines:

```bash
jq -r 'select(.call_id == "tool-16").outputs.content' sample_run/trajectory.jsonl
```
