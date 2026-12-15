# Sample run

**Cost: $0.00.** 28 LLM calls, about 169k input and 8.6k output tokens, under 2 minutes.

To run the same review again (a free model can word or choose things differently):

```bash
uv run main.py --workspace test_repos/node-notes-api --out out/node-notes-api --budget 0.10
```

- **Target:** `test_repos/node-notes-api`, a small Express API written for this project, with security issues planted on purpose. They are listed in `test_repos/ANSWER_KEY.md`, which is outside the reviewed workspace, so the agent cannot read it.
- **Model:** `openrouter/free`, which picks a free model for each call. `meta/muse-ember-1.1:free` answered all 28.
- **Result:** stopped at the limit of five observations. Together they cover every planted issue.

| File | What it is |
|---|---|
| `report.json` | the structured report, the source of truth |
| `report.md` | the same report rendered as Markdown |
| `trajectory.jsonl` | the full log, one step per line |
| `trajectory.json` | the same log, indented for reading |

To trace an observation, take its `read_id` from `report.json` (for example `tool-9`) and search for it in the trajectory.
