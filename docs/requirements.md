# Requirements — Security Review Agent (Lenovo Home Assignment)

Source: `LenovoResearch_HA.pdf`. Checklist of everything the assignment asks for.

---

## 1. The tool

- [ ] CLI that mounts a codebase **read-only** and writes a security review report using an **LLM agent loop**.
- [ ] Invocation shape:
  ```
  <your-tool> --workspace /path/to/some/repo --out ./report.md --budget 2.00
  ```
- [ ] Runs locally with **one command** (Docker / `make run` / `uv run` / shell script — your choice).
- [ ] Works on **any** directory ("some kind of code repository"), including stacks you didn't optimize for. Degrade gracefully.

## 2. Report content

### 2.1 Attack surface map (required, graded hardest)

- [ ] What the project is: languages, frameworks, how it runs.
- [ ] Entry points: network listeners, API routes, CLI arguments, file parsers.
- [ ] Trust boundaries.
- [ ] How secrets and configuration are handled.
- [ ] Dependency posture.
- [ ] Structured inventory with a security lens (a weak model should be able to produce it).

### 2.2 Observations (up to 5, tests honesty)

- [ ] **Max 5** observations. Precision over recall.
- [ ] Examples: missing input validation, risky pattern, credentials in repo, notable absence.
- [ ] Each observation carries:
  - [ ] **file path**
  - [ ] **line range the agent actually read**
  - [ ] **confidence level**
- [ ] 2 well-grounded observations = complete. 0 is acceptable **if** the report says "nothing notable stood out, here is what I checked and why."
- [ ] Graded on **groundedness**, not count or severity. Every claim must trace to code the agent read. If the repo is boring, say it's boring.

### 2.3 Output format

- [ ] Source of truth = **JSON validated against a schema you define**.
- [ ] `report.md` is only a **rendering** of that JSON.
- [ ] Prose can be rough; groundedness must not be.

## 3. Agent behavior

- [ ] LLM in a **loop with tool calls**. A single one-shot prompt does not count.
- [ ] Minimum tools:
  - [ ] list directory contents in the workspace
  - [ ] read a file or a slice of a file (line range)
  - [ ] record a structured observation
- [ ] Loop picks what to look at next based on what it has already seen.
- [ ] Loop decides when it has seen enough and stops.
- [ ] Extra tools only if they earn their place.

## 4. Provider

- [ ] Any LLM provider. **Justify the choice in the README.**
- [ ] Free options: OpenRouter `:free` models (rate limited, so plan retry/backoff), or self-hosted (Ollama / LM Studio / llama.cpp) with a tool-calling model (Llama, Qwen, Mistral instruct).
- [ ] Paid is allowed, but **$5 is the ceiling**.
- [ ] Expect malformed tool calls and schema violations from weak models. Handle them.

## 5. Hard requirements (non-negotiable)

### HR1 — Workspace is read-only

- [ ] Agent cannot write to, modify, or escape the workspace.
- [ ] Validate **every** path in every tool call. Don't trust the LLM.
- [ ] Block: absolute paths (`/etc/passwd`), traversal (`../../../`), and **symlinks pointing outside**.
- [ ] They will **test this directly**. It must be real enforcement.

### HR2 — Agent loop, not a single prompt

- [ ] Tool calls + iteration.
- [ ] Coherent state of "what the agent knows so far".
- [ ] Decides the next action and knows when to stop.

### HR3 — Centralized orchestration

- [ ] **One place** runs the loop, dispatches tool calls, validates LLM output, and persists state.
- [ ] Adding a tool = no loop rewrite.
- [ ] Swapping the LLM provider = no loop rewrite. **They may plug in their own provider** through your abstraction, so keep the provider interface clean and documented.

### HR4 — Observability (trajectory)

- [ ] Each run writes a **trajectory log** that lets a teammate reconstruct what the agent did and why.
- [ ] For every **LLM call** and **tool call**, record: inputs, outputs, retries, outcome.
- [ ] Any observation in the report can be **traced to the calls that support it** (e.g. observation → call IDs).
- [ ] Per call: token counts, latency, cost. Required for paid providers; best effort (0 is fine) for local.

### HR5 — Fault tolerance on the model side _(scope-flexible)_

- [ ] **Build end to end:**
  - [ ] Retry with backoff on **429 / 5xx**.
  - [ ] **Runaway-loop guard**: hard cap on iterations.
- [ ] **Describe in the README:** how malformed tool-call arguments and schema-invalid output are handled (saying HR7 covers schema-invalid output counts).
- [ ] Graceful degradation: partial output plus a clear failure record, never a stack trace.

### HR6 — Cost is a hard stop

- [ ] `--budget <dollars>` per run.
- [ ] Budget exhausted → run **stops cleanly** with partial output. A warning that lets the run continue does not count.
- [ ] Mechanism required even for free/local models (cost per call = 0).

### HR7 — Structured I/O at the LLM boundary _(scope-flexible)_

- [ ] **Build** schema-validate-and-retry for:
  - [ ] the final report/observation object
  - [ ] tool-call arguments
- [ ] On failure, retry with the **validator error fed back** to the model.
- [ ] **Describe in the README** how you'd extend this to any other LLM boundary.

## 6. Scope guardrails

- [ ] **Static review only.** Do not execute the target code, install its dependencies, or probe running systems.
- [ ] **No exploitation.** No PoCs or payloads.
- [ ] **Observations ≤ 5.**
- [ ] **No fine-tuning, no embeddings, no RAG.**
- [ ] **No fabrication.** Every claim must trace to file content read via tool calls.

## 7. Deliverables

Single archive (zip/tarball) **or** private Git repo containing:

1. [ ] **Source code**, runnable with one command.
   - [ ] State host-environment assumptions.
   - [ ] State where the API key goes and **which env var** the tool reads.
2. [ ] **README.md** covering:
   - [ ] how to run
   - [ ] major choices and why (including provider choice)
   - [ ] trade-offs knowingly accepted within the time budget
   - [ ] what you'd do with another week
   - [ ] **explicit list of what's unfinished** (marked gaps count in your favor)
   - [ ] HR5 description (malformed args, schema-invalid output)
   - [ ] HR7 description (extending to other boundaries)
   - [ ] any ambiguous points and the call you made on each
3. [ ] **One sample run** against my own repo (no repo was pinned; note the repo name and commit SHA so the run can be reproduced):
   - [ ] `report.md`
   - [ ] the structured JSON
   - [ ] the full trajectory log
   - [ ] one line on rough cost
4. [ ] **Extension memo**: **one page**, MD or PDF. Pick **2** of:
   - Secure code generation (write/modify code, self-review before proposing)
   - PR review in CI (diff, not whole repo; CI time budget)
   - Scanner triage (raw SAST/SCA → deduped, prioritized, evidence-checked list)
   - Security review preparation (evidence package: data flows, auth map, open questions)

   For each pick:
   - [ ] what stays **fixed** (loop, orchestration, budget, trajectory)
   - [ ] what **changes** (tools, schemas, prompts, stopping conditions)
   - [ ] where a **human must stay in the loop**, and why
   - [ ] at least one concrete **tool signature or schema sketch**
   - [ ] if a stage would force an architecture rewrite, say so and say what you'd change

5. [ ] **Reflection**, **half a page max**: something that surprised you, something you got wrong on the first attempt, or a decision you'd revisit. Specific, not generic.

## 8. Constraints

- [ ] **Time: 8 hours of focused work, hard cap.** At 8h, stop and write up next steps. Over-investment is penalized.
- [ ] **Cut order when short:**
  1. report content depth (2 grounded observations is enough)
  2. the described-not-built parts of HR5 and HR7
  3. memo depth
- [ ] **Never cut the harness**: working loop, real read-only enforcement, clean trajectory.
- [ ] **Cost:** free/self-hosted preferred. Paid ≤ $5 total.

## 9. Optional

- [ ] Tests welcome, not required. Each must earn its place. Good candidate: a test pinning the path-sandbox contract (absolute path, `..`, outbound symlink → rejected).
- [ ] AI assistants allowed. Be ready to explain any part in a follow-up.

## 10. Submission note

- [ ] Send the archive or private repo link with a one-line note:
  - [ ] rough hours spent
  - [ ] provider/model used
  - [ ] rough cost ($0 is fine)
  - [ ] anything they should know before opening it
