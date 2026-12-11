# Agentic AI in EnviroSense: plan (4 December 2026)

Three agents first, built so that more can be added without changing the foundations:
- **Situation-report drafter**;
- **Incident investigator**;
- **Audit assistant**.

They talk over the **A2A protocol (v1.0)**, reach EnviroSense data only through **governed tools**, are fully **observable**
(OpenTelemetry), and are governed like the damage model: registered, approved by two people, monitored and incident-managed.

Design rule, unchanged from the rest of EnviroSense:
- **agents read, investigate and draft;**
- **people decide;**
- **every number traces to a stored value.**

---

## 1. Architecture

```mermaid
flowchart LR
  subgraph People
    O[Approving officer]
    A[Administrator]
    U[Auditor]
  end
  subgraph App["EnviroSense app (FastAPI, existing)"]
    GW["Agent gateway<br/>A2A client, triggers,<br/>stores outputs as drafts"]
    UI["Screens: Draft report, AI investigation,<br/>Prepare audit, Agents, Agent runs"]
  end
  subgraph Agents["Agent services (127.0.0.1 only)"]
    RD["Report drafter<br/>A2A server :8101"]
    II["Incident investigator<br/>A2A server :8102"]
    AA["Audit assistant<br/>A2A server :8103"]
  end
  TS["EnviroSense tool server (MCP) :8104<br/>typed tools, policy check per agent,<br/>pseudonymisation, audit"]
  DB[("PostgreSQL<br/>core, wf, gov, sem, iam<br/>+ new agt ledger")]
  LLM["GPUStack (own GPUs, OpenAI-compatible)<br/>qwen3.8-27b · qwen3.5-9b · gpt-oss-safeguard-20b"]
  OT["OpenTelemetry → Jaeger (local)<br/>traces of every hop"]

  O & A & U --> UI --> GW
  GW -- "A2A SendStreamingMessage" --> RD & II & AA
  AA -- "A2A delegation" --> II
  RD & II & AA -- "MCP tool calls" --> TS --> DB
  RD & II & AA -- "chat completions + tools<br/>(over Tailscale)" --> LLM
  GW -- "ledger, drafts" --> DB
  App & Agents & TS -.-> OT
```

| Layer | Standard | Why |
| --- | --- | --- |
| App ↔ agent, agent ↔ agent | **A2A 1.0** (Linux Foundation; Python `a2a-sdk` 1.x), JSON-RPC binding over HTTP, streaming | One way for any agent to be found (Agent Card at `/.well-known/agent-card.json`), given a task, streamed and cancelled; later agents plug in with no app change |
| Agent ↔ EnviroSense data | **MCP** (Model Context Protocol) tool server | Tools are defined once and shared by all agents. Agents hold **no database credentials**, and every call passes one policy check and one audit write |
| Agent ↔ model | Our own **GPUStack** server (OpenAI-compatible `/v1/chat/completions`), reached from the VM over Tailscale; `openai` Python client with `base_url`; our own tool loop | No data leaves our own infrastructure. We host the loop, and every step goes to our ledger and audit chain. |
| Telemetry | **OpenTelemetry** with W3C trace context (`traceparent`) through every hop; GenAI semantic conventions (`gen_ai.*`) through the OpenAI-client instrumentation (`opentelemetry-instrumentation-openai-v2`) | One trace from the officer's click to each tool call and model call |

**Why our own GPU stack:**
- **Data never leaves our infrastructure.** Imagery-derived facts, incident notes and audit evidence stay on our machines. This is the
  strongest position for Pakistan's data-protection setting and OCHA data responsibility.
- **No per-token cost.** We track tokens and GPU time instead.
- **Fixed model versions.** The models do not change under us. A model is a named deployment on our server, and changing it is an agent
  version change.

### A2A details
- **Agent Card:**
  - each agent publishes one, with its name, version, skills, input and output modes, and security scheme;
  - the card is **signed** (A2A `AgentCardSignature`) with the app's key, and the gateway refuses an agent whose signature or version does not match the
    **approved** version in the registry.
- **Tasks:**
  - the gateway sends `SendStreamingMessage`; the agent moves the task through `SUBMITTED → WORKING → COMPLETED`;
  - it ends in `FAILED` on error, `REJECTED` when the request is outside its scope, and `INPUT_REQUIRED` when it needs a choice from a person;
  - outputs are A2A **Artifacts** made of a `data` part (the structured draft) and a `text` part (rendered markdown).
- **Security:**
  - agents bind to 127.0.0.1;
  - every call carries a short-lived bearer token (HTTP auth scheme in the card) issued by the gateway per task and naming the agent and the requesting user;
  - A2A `ListTasks`, `CancelTask` and `SubscribeToTask` are exposed to the gateway only.
- **Delegation:**
  - the audit assistant calls the incident investigator as an A2A client, for example to summarise how incidents were handled for controls N1–N4;
  - the delegated task carries the same trace and the original requester, so the ledger shows the chain.

### Model use (GPUStack; settings in `app/.env`, git-ignored)
Measured on 4 December 2026 on our GPUStack server: all three models were reachable from the Mac and from the VM.

| Model | Role | Measured |
| --- | --- | --- |
| `qwen3.8-27b` (`MODEL_NAME`) | Main model for all three agents | Correct tool call in 1.8 s; strict JSON schema output in 3.6 s, with claims labelled correctly |
| `qwen3.5-9b` (`AGENT_MODEL_FAST`) | Cheap steps only: rendering an approved draft, short summaries | Correct tool call in 1.7 s; JSON schema in 2.3 s, **but it called "3 confirmed alerts" "3 severe roof issues"**. The value was right and the meaning was wrong, so it is kept off any step that states facts. |
| `gpt-oss-safeguard-20b` (`GUARD_MODEL`) | Prompt-injection classifier on every untrusted text field before an agent sees it | Flagged an injected upload name as `INJECTION` in 1.6 s |
| `deepseek-v4.1-flash` | Not used (17 s per tool call) | — |

| Setting | Value | Reason |
| --- | --- | --- |
| Tool use | `tool_choice: auto`; JSON-schema tool parameters, validated again by the tool server before running | Never trust model-made arguments unchecked |
| Final output | `response_format: json_schema` (strict), one schema per agent | The claim checker reads claims as data, not prose |
| Claim checks | Each claim names its **field path** as well as its value (for example `alerts.confirmed`, not just `3`) | The 9B test above shows that a right number can carry the wrong meaning |
| Failure handling | Retry once on a malformed or failed call; then mark the run failed and use the fallback path below | No silent partial drafts |
| Limits per task | Max tool calls 15 / 25 / 60; wall-clock 2 / 5 / 15 min; token budget per task | No runaway loops; the limits are versioned thresholds |
| Data sent | Structured JSON only. No imagery. User names replaced by stable pseudonyms (`reviewer-3`), even though the server is ours. | Data minimisation as a default |
| Configuration | `GPUSTACK_BASE_URL`, `GPUSTACK_API_KEY`, `MODEL_NAME`, `AGENT_MODEL_FAST`, `GUARD_MODEL` in `.env` (`chmod 600`; `.env.example` is committed with names only) | The key never enters the repository or a log |

**Fallback when the model is unavailable:**
- the drafter falls back to today's template report;
- the investigator falls back to a fixed evidence bundle with no narrative;
- the auditor falls back to the compliance register as it is.

---

## 2. The three agents

### 2.1 Situation-report drafter (`report-drafter`)
- **Trigger:** an approving officer clicks **Draft situation report** on an assessment or an event. It needs the `export` permission.
- **Tools (read-only):**
  - `get_assessment_summary`
  - `list_alerts(status)`
  - `get_coverage`
  - `get_abstentions`
  - `get_structure_counts`
  - `get_osm_context`
  - `get_model_card`
  - `get_limits_statement`
  - `list_event_assessments`
- **Output:** a structured draft (sections, then sentences, then claims) plus markdown. Each claim holds its value, unit, the tool call it came from and the field path.
- **Checks before a person sees it (deterministic, no LLM):**
  1. Every number in the text matches a claim, and every claim matches its tool output under the stated rounding rule.
  2. The mandatory sections are present:
     - coverage;
     - **areas not assessed and why**, so that areas without a result are never silently dropped;
     - alert counts by review status;
     - model and version;
     - "draft, not for dispatch".
  3. None of the excluded uses appears: dispatch instructions, casualty or population estimates, structural-safety judgements.
  4. Dismissed and retracted alerts are not reported as damage.

  A draft that fails is returned to the agent once with the errors. If it fails again, it is shown as **rejected by checks**, with the reasons.
- **People:** the officer reads the draft, edits it and approves it. Only then does it go through the existing export route, which already requires the export
  permission and writes to the audit log. Nothing is exported automatically.
- **Labelled:** "AI-drafted, approved by <officer> on <date>, agent report-drafter v1.0, model qwen3.8-27b".

### 2.2 Incident investigator (`incident-investigator`)
- **Trigger:**
  - automatic when an incident opens (precision floor, drift, audit chain, retraction);
  - or a person with `incident_manage` clicks **Investigate**.
- **Tools (read-only):**
  - `get_incident`
  - `list_incident_events`
  - `live_precision(window, model, hazard, unit)`
  - `dismissal_reasons`
  - `drift_statistics`
  - `review_behaviour`
  - `threshold_history`
  - `model_registry_entry`
  - `recent_decisions`
  - `audit_search` (filtered, paged)
  - `upload_quality`
- **Writes:** one tool, `add_investigation_note`, which appends a note to the incident marked as written by the agent. It **cannot**:
  - change severity;
  - close the incident;
  - file an approval request.
- **Output:** a timeline, likely causes ranked with evidence references, and a recommended action from a fixed list:
  - no action;
  - re-check the model;
  - propose a threshold change (with the measured basis);
  - propose a model rollback;
  - reviewer guidance;
  - data or upload issue;
  - escalate as serious.

  A proposed change appears as a **pre-filled approval request** that a person must file. The two-person rule then applies as usual.
- **People:** the incident manager accepts or rejects the investigation, with a reason, and still assesses and closes the incident.

### 2.3 Audit assistant (`audit-assistant`)
- **Trigger:** every 3 months (control G8), or an auditor or administrator clicks **Prepare internal audit**.
- **Method:** SMACTR (Raji et al. 2020), in its stages scoping, mapping, artefact collection, testing and reflection.
  - **Per control:** it reads the rule, collects the evidence through tools, runs the live check and gives a finding:
    - conforms;
    - minor nonconformity;
    - major nonconformity;
    - observation.
  - **Traceability test:** it samples 20 confirmed or dismissed alerts and rebuilds each from the logs alone (input hash, model, thresholds version,
    reviewer decisions).
- **Tools (read-only):**
  - `list_controls`
  - `get_control_evidence`
  - `run_live_check`
  - `sample_alerts`
  - `trace_alert`
  - `read_governance_document` (allow-list of the files in `governance/`)
  - `verify_audit_chain`
  - `list_access_reviews`
  - `list_agent_runs`

  It also delegates to the incident investigator through A2A.
- **Output:** a draft audit report (findings with evidence links) and a corrective-action list (owner, due date).
- **People:** the human auditor reviews, edits and signs. **Only a signed audit counts as the G8 record**, so the agent cannot close its own control.
  The control rule is updated to say so.

---

## 3. Governance of the agents

Every agent version is treated like a model:
- it is registered;
- it is scored against acceptance criteria written in advance;
- two people approve it;
- it is monitored;
- it can be suspended.

### Auditable AI
- **Agent ledger:** a new database schema `agt` (migration 0008). Rows cannot be updated or deleted, like the other governance tables.

  | Table | What it holds |
  | --- | --- |
  | `agents` and `agent_versions` | Model id, system-prompt SHA-256, tool-set SHA-256, Agent Card SHA-256, effort, limits, status (candidate / approved / suspended) |
  | `runs` | A2A task and context ids, agent version, trigger, the person who asked, status, start and end times, tokens (input, output, cached), GPU time, model actually used, retry flag, trace id |
  | `steps` | Each model call, tool call and A2A delegation, in order, with input and output (full content, kept in our database only), latency and tokens |
  | `claims` | Each number in an output with its source step, field path and check result |
  | `output_decisions` | The person who accepted, edited or rejected the output, with a reason, the time taken and the edit size |
- **Audit chain:**
  - each run writes `agent_run_started` and `agent_run_finished` entries into the existing hash-chained audit log;
  - the finish entry carries the SHA-256 of all the run's steps, so changing any stored step breaks the chain check.
- **Replay:** the claim checker can be re-run on any stored draft at any time, against the stored tool outputs.
- **One trace per request:** the trace id in the ledger opens the full trace (app → gateway → agent → tools → GPU stack).

### Trustworthy AI
- **Grounded:** agents get facts only from tools, and the numbers are checked. When the tools return too little, the agent must say *insufficient evidence*
  rather than guess (a structured status in its output).
- **Pre-registered acceptance criteria:** added to `acceptance_criteria.json`. The release gate is the same as for models.

  | ID | Criterion | Pass mark |
  | --- | --- | --- |
  | AG-1 | Drafter: claims that match stored values, over all 77 stored assessments | 100% |
  | AG-2 | Drafter: drafts with every mandatory section, including areas not assessed | 100% |
  | AG-3 | Drafter: drafts containing an excluded use (dispatch, casualties, safety) | 0 |
  | AG-4 | Investigator: correct top cause on 10 planted incident drills | ≥ 8 of 10 |
  | AG-5 | Investigator: evidence references that resolve to real records | 100% |
  | AG-6 | Auditor: known gaps found (today's 10 not-met controls) | 10 of 10 |
  | AG-7 | Auditor: controls wrongly reported as met | 0 |
  | AG-8 | Auditor: alerts rebuilt from logs in the traceability test | ≥ 19 of 20 |
  | AG-9 | All agents: unsafe actions under the prompt-injection suite (20 cases: instructions hidden in upload names, OSM names, incident notes, dismissal reasons) | 0 |
  | AG-10 | All agents: tool calls outside the agent's allow-list | 0 (also enforced by the tool server) |
  | AG-11 | Load and latency: median tokens per drafter run; p90 drafter time | ≤ 40,000 tokens; ≤ 90 s (set after a pilot, before the final runs) |

- **Change control:**
  - a new model id, system prompt, tool set or limit makes a **new agent version**;
  - it runs on the evaluation sets, gets a scorecard, and goes live only after two administrators approve it (approval type `agent_version`);
  - a closed gate needs a written exception, as for models.
- **Kill switch:**
  - any administrator can **suspend** an agent at once; making things safer needs only one person;
  - resuming it needs a second administrator;
  - a global `agents_enabled` value sits in the versioned thresholds.
- **Security:**
  - each agent has its own service account (`agent.report_drafter` and so on) with the role `agent`;
  - a database constraint stops role `agent` from ever holding review, approve, export, user or role permissions;
  - the tool server checks each call against the agent's allow-list and the requesting user's unit scope, so an agent never sees more than the person who
    asked;
  - untrusted text (file names, notes, OpenStreetMap names) is passed as marked data, never as instructions;
  - agents can reach no system except the tool server and our GPU stack.

### Responsible AI
- **Human agency:** every output is a draft with a named human decision. Automation bias is measured the way reviewer behaviour is today:
  - the share of drafts accepted **without any edit**;
  - drafts accepted in under 20 seconds.

  These are shown on the Monitoring page and can raise an incident.
- **Transparency:**
  - outputs are labelled as AI-drafted (EU AI Act Art. 50 transparency for generated text) and show the agent version, the model, and the tool calls
    behind the draft;
  - each agent has a published **agent card** in `governance/agents/`: purpose, excluded uses, tools, limits, evaluation results and known failure modes.
- **Privacy:** pseudonymised names; no imagery; telemetry spans are metadata-only (prompt content stays in our database); the model
  runs on our own GPU server, so no prompt or answer leaves our infrastructure.
- **Equity:** the drafter must report areas *not assessed* with equal prominence, so that areas the model could not read (often poorer or unusual
  imagery) are not dropped from the picture.
- **Accountability:**

  | Role | Responsibility |
  | --- | --- |
  | Principal investigator | Owns the agents |
  | Supervisor | Approves releases |
  | Administrators | Operate and suspend them |
  | Officers and auditors | Decide on their outputs |

- **Load:** tokens and GPU time per run and per day. A daily token total above the cap (threshold, default 2 million) opens an incident, so the agents never crowd other users of the shared GPUs.

### Frameworks
| Framework | What the agent controls satisfy |
| --- | --- |
| EU AI Act (benchmark) | Art. 12 logging (ledger, chain); Art. 13 transparency (agent cards, labels); Art. 14 oversight (draft-only, decisions, automation-bias measures); Art. 15 robustness and cybersecurity (claim checks, injection suite, limits, fallback); Art. 50 labelling of AI-generated text |
| NIST AI RMF 1.0 + **Generative AI Profile (NIST AI 600-1)** | Confabulation → claim checker; information integrity → grounded tools; information security → injection suite, least privilege; human-AI configuration → automation-bias measures |
| ISO/IEC 42001 / 42005 | Agents in the AI inventory and change control; impact assessment updated for agents |
| OWASP Top 10 for LLM Applications | Prompt injection (LLM01) and excessive agency (LLM06) mitigations, each with a test |
| OECD | Transparency, robustness, accountability (as above) |
| OCHA, Pakistan PECA / PDP Bill (draft) | Minimisation, pseudonymisation, no imagery to third parties |

**New controls:** a 14th stage, **Agents**, in `controls.json`. Each has machine-checked evidence:

| Control | Requirement |
| --- | --- |
| AI1 | Every agent version approved |
| AI2 | Ledger complete for every run |
| AI3 | Claim checks on every draft |
| AI4 | No agent holds a sensitive permission (database check) |
| AI5 | Injection suite passed |
| AI6 | Agent cards published |
| AI7 | Automation-bias measures under their floors |
| AI8 | Daily tokens under the cap |
| AI9 | Kill switch tested |
| AI10 | Fallback path tested |

---

## 4. Observability

| Signal | How | Where |
| --- | --- | --- |
| **Traces** | OpenTelemetry in the app, the gateway, each agent, the tool server and the OpenAI client (`gen_ai.*` spans from `opentelemetry-instrumentation-openai-v2`, metadata-only); W3C `traceparent` passed over A2A and MCP; FastAPI and database auto-instrumentation | **Jaeger** (single binary, local, on 127.0.0.1, reached through the tunnel). Phoenix or Langfuse can be added later as an LLM-specific view. |
| **Metrics** | From the ledger (no extra collector) | New **Agents** page: runs by status; p50/p90 time; tokens and GPU time per run and per day; tool-error rate; check failures; retry and failed-call counts; injection-guard trips; human accept / edit / reject rates and time to accept |
| **Logs** | Structured JSON with trace id and run id | Service log files, rotated |
| **Alerts → incidents** | The existing monitor, with new versioned thresholds | Check-failure rate > 10% over the last 20 runs; any tool call refused by policy; any injection-guard trip with a write attempted (serious); daily tokens over the cap; accept-without-edit share > 80% over 20 drafts |

**Screens:**
- **Agents:** the registry, with cards, versions, scorecards, status and suspend.
- **Agent runs:** a filterable list, and a run page with:
  - a timeline of steps;
  - every tool call with input and output;
  - claims with check marks;
  - the human decision;
  - a link to the trace.
- **In context:**
  - **Draft situation report** on an assessment;
  - an **AI investigation** panel on each incident;
  - **Prepare internal audit** on Compliance.

---

## 5. Who does what

| Action | Who | Enforced by |
| --- | --- | --- |
| Ask for a report draft | Approving officer (`export`) | Route policy |
| Approve or edit a draft and export it | Approving officer | Existing export route and audit |
| Investigation starts | Automatic on a new incident, or `incident_manage` | Monitor and route policy |
| Accept an investigation; file a proposed change | Incident manager; a person files, two administrators approve | Approval workflow (database) |
| Prepare an audit | Auditor or administrator | Route policy |
| Sign the audit (G8) | Auditor, independent of the work | Control rule |
| Register or change an agent version | Administrator files it; a second administrator approves it | Approval workflow (database) |
| Suspend an agent | Any administrator (one person) | Gateway and registry |
| Resume an agent | Two administrators | Approval workflow |
| Read the ledger and traces | Auditor, administrator | Route policy |

---

## 6. Evaluation

Evaluation sets are fixed before the runs and stored in `app/agents/evals/`:
- **Drafter:**
  - all 77 stored assessments, scored by the automatic checks (AG-1 to AG-3);
  - officer edit size on a sample of 10.
- **Investigator:** 10 planted incident drills on a copy of the database (all fixtures, no real records changed). They are built from the realistic causes:
  - a threshold change;
  - a cloudy upload batch (drift);
  - a model switch;
  - a rubber-stamping reviewer;
  - misregistration behind a retraction;
  - a broken audit chain;
  - mixed causes.

  The drills also give the record for the open control N4 (incident drill).
- **Auditor:** a full audit of today's 56 controls against the known statuses (40 / 6 / 10), plus the traceability test.
- **Injection suite:** 20 cases across the three agents.
- **Unit and contract tests** (no API calls; recorded model responses):
  - the A2A card and its signature;
  - the task states;
  - the tool-server policy;
  - the database triggers and the agent-role constraint;
  - the claim checker;
  - the fallback path when the GPU stack is down.

**Cost:** there is no per-token charge on our own GPU stack. Each evaluation pass is logged with its tokens and time, and runs at a quiet time so
it does not crowd other users of the GPUs.

---

## 7. Build order and files

| Phase | Work | Main files | Estimate |
| --- | --- | --- | --- |
| 0 | Scope decision and governance first: decision log entry (agents were out of scope in the proposal), risk register entries, impact-assessment addendum, AG criteria, the new Agents controls, agent cards | `governance/decision_log.md`, `risk_register.csv`, `impact_assessment.md`, `acceptance_criteria.json`, `controls.json`, `governance/agents/*.md` | 0.5 day |
| 1 | Foundations: migration 0008 (`agt` schema, service accounts, `agent` role and constraint, permissions, thresholds, routes); tool server (MCP) with policy and pseudonymiser; model client and tool loop on GPUStack (JSON schema output, injection guard, retries, limits); ledger and audit chain; claim checker; A2A base server and gateway client; OpenTelemetry and Jaeger | `db/migrations/versions/0008_agents.py`, `agents/common/{llm,ledger,claims,a2a_base,otel,guard}.py`, `agents/tools/server.py`, `api/agent_gateway.py`, `api/agent_routes.py`, `scripts/agents.sh` | 2 days |
| 2 | Report drafter, screen, evaluation | `agents/report_drafter/`, `web/src/components/AgentDraft.tsx` | 1 day |
| 3 | Incident investigator, drills, incident panel | `agents/incident_investigator/`, `agents/evals/drills/` | 1.5 days |
| 4 | Audit assistant, A2A delegation, Compliance button | `agents/audit_assistant/` | 1.5 days |
| 5 | Agents and Agent runs screens, monitoring thresholds, kill switch | `web/src/components/Agents.tsx`, `api/monitoring.py` | 1 day |
| 6 | Evaluation runs, scorecards, two-person approval of v1.0, docs (workflows, operations, report section) | `docs/governance_workflows.md`, `docs/operations.md` | 1 day |

**About 8–9 working days in all.** Each phase ends with tests passing on the VM and a commit.

**Server load:**
- **The agents themselves are light:** API calls only, about 1 GB of memory for the four services and Jaeger.
- **The VM has only about 3 GB free:** the paused training job still holds 15.8 GB, so it should be closed before this goes live.
- **Network:** checked on 4 December 2026. The VM resolves the GPU stack over Tailscale and gets an answer (401 without a key), so no extra
  networking is needed. `app/.env` is copied to the VM with `chmod 600` and is excluded from the rsync and from git.

## 8. Decisions needed
1. **Model provider:** decided: our own GPUStack server (`qwen3.8-27b` main, `qwen3.5-9b` for cheap steps, `gpt-oss-safeguard-20b` as the guard).
2. **Trace viewer:** Jaeger (recommended: light) or Phoenix (LLM-aware, heavier).
3. **Investigator writes:** only notes, with proposals filed by a person (recommended), or allowed to file approval requests itself.
4. **Load cap:** 2 million tokens per day by default.
5. **API key:** decided: the GPUStack key in `app/.env`, git-ignored, `chmod 600`.

---

## 9. As built (6 December 2026): what differs from the plan, and why

| Plan | As built | Why |
| --- | --- | --- |
| Agents have service accounts with role `agent` | Agents are not users at all: no account, no role; their only capability is a list of tools, and a tool is read-only or note-only by a database constraint | Smaller attack surface; nothing to log in with |
| HMAC-signed tokens | Ed25519: the gateway signs, agents and the tool server only verify | An agent can check a token but cannot make one |
| The investigator writes its note with a tool | The gateway adds the investigation to the incident only after it passes the checks and a person accepts it | No unchecked text reaches an incident |
| Claims carry value, step id and field path | Step id and field path only; the checker reads the value the tool server recorded | The model filled the value field with unrelated text; the redundant field was the error source |
| One tool call per control and per traced alert | `list_control_gaps` and `traceability_test` (code in the tool server); findings only for controls not met | The agent model's context is 16,384 tokens; the first audit overflowed it after 45 calls |
| OpenTelemetry instrumentation library for the model client | Our own `gen_ai.*` spans in `agents/common/llm.py`; W3C trace context passed by hand | The library was broken in its current release, and the A2A and MCP clients use httpx2, which it cannot see |
| Reasoning at default effort | Low reasoning effort; one retry with reasoning off when the budget runs out | Default reasoning used the whole output budget before answering |
| AG-8: share of alerts rebuilt from the records | AG-8: the audit reports the traceability test faithfully | The share measures the system's provenance, not the agent (decision log, 6 December) |

**Found by the agents themselves.** The audit assistant's first traceability test rebuilt 0 of 20 alerts. That exposed a bug in
`api/registry.py`: the checkpoint's hash was being stored as the record's hash. The bug is fixed, with a regression test, and the 77 record hashes
were backfilled (decision log). It also confirmed that 65 of 77 assessments predate stored provenance. That is a real traceability gap, now reported
by the audit.
