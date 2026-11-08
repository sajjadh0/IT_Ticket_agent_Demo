# IntelligenzIT — Ticket Agent

A human-in-the-loop IT ticket agent. A user describes a problem ("check the
health of payments-api"), the agent looks up the company's runbook for it,
plans the next step from that procedure, asks a human to approve, and only then
runs a tool.

Everything is one LangGraph state machine in `app/agent/graph.py`, served by a
small FastAPI app in `app/main.py`.

---

## 1. The LangGraph flow (the "brain")

It's a **state machine with 4 nodes**:

```
START -> guard -> retrieve -> reason --(no tool call)--> END
                        ^          |
                        |          +--(tool call)--> approval
                        |                              |
                        +------ loop back --------------+
                              (after the tool runs)
```

| Node | What it does | Uses LLM? |
|---|---|---|
| **guard** | Reads the user's message and checks every service name against the registry (`payments-api`, `user-db`, ...). An unknown name is rejected immediately. | No — pure regex |
| **retrieve** | Embeds the user's message with Google and searches Qdrant for the matching runbook chunks (RB-01 ... RB-05). Stores the text in state. | No |
| **reason** | The only LLM node. Gets the system prompt + retrieved runbook + tool catalog + chat history. It either writes a final answer, or emits **one tool call**. | Yes |
| **approval** | Validates the tool arguments in Python, applies policy blocks, then `interrupt()` — the graph **freezes** and waits for a human to say approved / rejected. If approved, the dummy tool actually runs. | No |

### The key trick: `interrupt()`

`approval` calls LangGraph's `interrupt(plan)`. That pauses the graph mid-run
and returns the plan to the caller. **Nothing is executed.** Later,
`Command(resume="approved")` wakes the graph up *at that same point*, and only
then does the tool run.

So approval is enforced by the graph, not by the LLM's good manners. The model
literally cannot execute anything by itself.

### The shared state (`app/agent/state.py`)

One dict carried through every node:

- `messages` — full chat history (auto-appended)
- `runbook_context` — runbook text retrieved for this turn
- `is_new_user_turn` / `turn_rejected` — guard bookkeeping
- `reason_steps` — loop counter, hard cap of 6 (`MAX_REASON_STEPS`) so it can
  never spin forever

### Why it loops back to `reason`

After a tool result arrives, the LLM has to see it to decide the next step
(diagnose -> restart -> re-diagnose -> report). So `approval -> reason` closes
the loop. The loop ends when the LLM answers with plain text instead of a tool
call — `_route_after_reason` sees no `tool_calls` and goes to `END`.

Two deterministic shortcuts inside `reason` make demos reliable (they skip the
LLM call entirely):

- `_diagnosis_followup` — after a CRITICAL diagnose, auto-proposes the restart
- `_fleet_report` — formats an all-services scan into a readable report

---

## 2. The whole application flow

```
Browser (app/static/index.html)
   |  POST /chat  {message}
   v
FastAPI (app/main.py)
   |  graph.invoke({messages: [HumanMessage], ...}, thread_id)
   v
LangGraph: guard -> retrieve -> reason -> approval ...
   |
   +-- graph finished -> {"type": "message", "content": "..."}          -> chat bubble
   +-- graph paused   -> {"type": "approval_required", "plan": {...}}   -> approval card
                              |  user clicks Approve / Reject
                              v
                        POST /approve {decision}
                              |  Command(resume="approved")
                              v
                        tool runs -> back to reason -> next card or final message
```

Supporting pieces:

- **`app/knowledge/store.py`** — splits each runbook `.md` on its `## section`
  headers, embeds with Gemini (`gemini-embedding-001`, 768 dims), and stores
  the result in a **local, file-based Qdrant** (no server). Ingested once at
  startup.
- **`app/tools/dummy_tools.py`** — 3 fake tools (`diagnose`, `restart_service`,
  `clear_disk_space`) over a canned "world" of 9 services. `validate_call` does
  deterministic argument checking. `restart_service` actually flips the fake
  world to HEALTHY, so a re-diagnosis shows the recovery.
- **`app/agent/prompts.py`** — the system prompt (the "law"): cite runbook id +
  step, one tool call per message, never claim execution, obey
  `POLICY_BLOCKED` / `USER_REJECTED`.
- **`MemorySaver`** — in-memory checkpointer keyed by `thread_id`, so each
  conversation keeps its history and its paused state.

### One concrete example

`"check the health of edge-gateway"`

1. **guard** — `edge-gateway` is in the registry -> pass.
2. **retrieve** — Qdrant returns RB-01 (health check) chunks.
3. **reason** — the LLM emits `diagnose(targets="edge-gateway")` with a
   one-line justification.
4. **approval** — args are valid -> `interrupt()` -> the API returns an
   approval card: *"Run diagnostics -> targets='edge-gateway'"*.
5. The user approves -> the dummy `diagnose` runs -> status comes back
   `CRITICAL`.
6. **reason** — `_diagnosis_followup` sees CRITICAL and proposes
   `restart_service("edge-gateway")` -> **another** approval card.
7. Approve -> the service is marked healthy -> **reason** re-diagnoses
   (RB-02 step 3) -> HEALTHY -> the LLM writes the final report -> **END**.

That two-card chain is the loop doing its job.

**In one sentence:** the LLM only *proposes*; Python decides *whether the
proposal is legal*, a human decides *whether to run it*, and the graph
guarantees the runbook order.

---

## 3. Runbooks

Runbooks are the company's written procedures, stored as markdown in
`app/knowledge/runbooks/`:

| File | Covers |
|---|---|
| `RB-01_service_health_check.md` | Check a service (or the whole fleet) |
| `RB-02_service_down.md` | A service is down / CRITICAL -> restart protocol |
| `RB-03_disk_space.md` | Low disk on a storage node -> cleanup |
| `RB-04_latency_sla.md` | Latency above the 500 ms SLA |
| `RB-05_log_triage.md` | Reading logs and error signatures |

At startup the store splits each file on its `## section` headers and indexes
every chunk. At request time only the **2 most relevant chunks** are retrieved
(`top_k=2`) and pasted into the system prompt under "Runbook(s) retrieved for
the current request". Editing a runbook changes agent behavior — no code
changes needed. Re-run `python scripts/ingest_runbooks.py` to refresh the index.

### The LLM is instructed to follow them, but is not *trusted* to

The runbook text is just a prompt. A model can misread it or ignore it. So the
rules that actually matter are also enforced in Python:

**Soft rules (prompt only — the LLM could deviate):**

- which runbook applies and the order of steps (RB-02: diagnose -> restart ->
  re-diagnose)
- citing "RB-02 step 3"
- one tool call per message, conversational tone
- "never claim you executed something"
- RB-02's "don't restart twice unless it came back CRITICAL again"
- RB-03's "mention the threshold in the final report"

**Hard rules (enforced in code, the LLM cannot bypass):**

| Runbook rule | Enforced where |
|---|---|
| Only registered services | `guard.py` — rejects before the LLM even runs |
| Tool args must be valid and registered | `validate_call()` in `dummy_tools.py` |
| Risky action needs human approval | `interrupt()` in the `approval` node — the graph freezes |
| RB-03: no cleanup while `storage-node-1` is CRITICAL | hardcoded `POLICY_BLOCKED` check in `_approval_node` |
| RB-02: after a CRITICAL diagnose, propose a restart | `_diagnosis_followup()` — builds the tool call in Python, no LLM |
| Don't loop forever | `MAX_REASON_STEPS = 6` |
| Can't invent tools | `bind_tools()` only exposes the 3 real tools |

The RB-03 block is the clearest example: the runbook says "stop if CRITICAL",
and the code *also* refuses the call even if the model tries it anyway.

**Where it still relies on the LLM (known gaps):**

1. `clear_disk_space` on a non-storage service — `validate_call` only checks
   that the node is registered, so `clear_disk_space(node="payments-api")`
   would pass. RB-03 says "storage nodes only", but nothing enforces it.
2. Restarting twice — RB-02's rule is prompt-only; there is no counter in code.
3. Skipping the re-diagnose — after a restart only `POST_ACTION_NUDGE` reminds
   the model; a stubborn model could write the final report early.
4. Retrieval quality — if Qdrant returns the wrong chunks, the LLM follows the
   wrong runbook.

**Rule of thumb:** runbooks are the LLM's instructions; code enforces the parts
of the runbooks you can't afford to have ignored. The model proposes, Python
disposes.

---

## Run it

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

copy .env.example .env          # set LLM_API_KEY and GOOGLE_API_KEY
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 and chat.

## Where things live

| Path | Purpose |
|---|---|
| `app/agent/graph.py` | the whole flow as a LangGraph state machine |
| `app/agent/guard.py` | deterministic service-registry gate |
| `app/agent/state.py` | the shared graph state |
| `app/agent/prompts.py` | the system prompt |
| `app/tools/dummy_tools.py` | the toolset + deterministic argument validation |
| `app/knowledge/runbooks/*.md` | the org runbooks |
| `app/knowledge/store.py` | Qdrant ingestion + retrieval |
| `app/main.py` | FastAPI: `/chat`, `/approve`, UI |
| `app/static/index.html` | chat UI with approve / reject cards |

## Quick start (Windows)
1. In PowerShell at the project root, copy `.env.example` to `.env` with `Copy-Item .env.example .env`.
2. Edit `.env` and set `LLM_API_KEY` to your Groq API key and `GOOGLE_API_KEY` to your Google AI Studio key; keep these keys private.
3. Create and activate a virtual environment, then install dependencies: `python -m venv .venv`, `.venv\Scripts\Activate.ps1`, and `pip install -r requirements.txt`.
4. Start the app with `uvicorn app.main:app --reload`, then open http://127.0.0.1:8000.

## Run tests

From the project root, run the full test suite with:

```powershell
python -m unittest discover -s tests -v
```

To run only the failure-path tests:

```powershell
python -m unittest tests.test_failure_paths -v
```
