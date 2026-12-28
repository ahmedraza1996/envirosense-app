# The agentic processes in EnviroSense

This document explains the AI agents in EnviroSense: what each one is for, what starts it, how a run works step by step, and what a person
decides at the end. The diagrams are Mermaid; they render on GitHub and in the VS Code Markdown preview.

1. [What an agent is here](#1-what-an-agent-is-here)
2. [The six agents at a glance](#2-the-six-agents-at-a-glance)
3. [The architecture](#3-the-architecture)
4. [One agent run, step by step](#4-one-agent-run-step-by-step)
5. [What starts an agent](#5-what-starts-an-agent)
6. [Each agent's process](#6-each-agents-process)
7. [The safety rails](#7-the-safety-rails)
8. [Releasing, changing and stopping an agent](#8-releasing-changing-and-stopping-an-agent)
9. [The state on the VM today](#9-the-state-on-the-vm-today)

---

## 1. What an agent is here

An agent is a language model (on the project's own GPUStack server) given one job, a set of read-only tools, and a strict output format. It
reads the records it needs, writes a **draft**, and stops. In EnviroSense every agent follows one rule:

> **An agent reads and drafts; a person decides.** No agent can write to the database, change a setting, confirm an alert, close an
> incident or sign anything. Its draft takes effect only when a named person accepts or edits it.

Each agent has:

| Part | Where | What it holds |
|---|---|---|
| **Card** | `governance/agents/<agent>.md` | Purpose, who starts it, who decides, its tools, what it cannot do, its limits, its checks, how it was evaluated |
| **Prompt** | `agents/prompts/<agent>.md` | Its instructions |
| **Service** | `agents/<agent>.py`, its own port (8101–8107) | Runs the agent and answers over A2A (agent-to-agent protocol) |
| **Version** | `agt.agent_versions` | A fingerprint: model, and the SHA-256 of its prompt, tools, output schema, card and limits. Any change makes a new, unreleased version |
| **Configuration** | Agents → registry | Which skills are on, when it may wake by itself, lower limits; changed with a second administrator |
| **Pass marks** | `governance/agent_acceptance_criteria.json` | Written before its evaluation; a version is released only against them |

---

## 2. The six agents at a glance

| Agent | Job | Starts | A person then |
|---|---|---|---|
| **Risk identifier** | Finds new risks from signals, a component scan, or an approved change | By itself (new signals, approved changes) or a risk owner presses **Find risks** | A risk owner accepts or rejects each proposal |
| **Risk assessor** | Scores a draft risk: likelihood and severity, with reasons | Only when the application asks on behalf of the risk identifier | (part of the proposal above) |
| **Compliance analyst** | Says which controls an approved change touches, explains a failing control, maps a framework clause to controls | By itself (approved changes, a control stops being met) or a compliance owner asks | A compliance owner opens a corrective action, accepts a mapping, or rejects |
| **Incident investigator** | Drafts an incident's timeline, likely causes and one action | By itself on every new incident, or the audit assistant asks | An incident manager accepts it as a note or rejects; the manager decides the cause and closes |
| **Situation-report drafter** | Writes an assessment's situation report | Only when an officer presses **Draft with AI** | The officer issues, edits or rejects it |
| **Audit assistant** | Prepares the internal audit from 20 random decisions | Only when an auditor presses **Prepare internal audit** | The auditor signs (control G8) or rejects |

The two that never start by themselves: the situation report goes to responders outside the system, and the internal audit is an
accountability record, so a person must choose to start them.

---

## 3. The architecture

```mermaid
flowchart LR
    subgraph APP[EnviroSense application]
        UI[Pages: Risk triage, Compliance,<br/>Incidents, Assessments, Agents]
        SCH[Scheduler and event hooks]
        GW[Agent gateway<br/>api/agent_gateway.py]
        CHK[Claim checker<br/>api/agent_checks.py]
        LED[(Ledger<br/>agt.runs, agt.steps)]
        DB[(EnviroSense records)]
    end
    subgraph AG[Agent services, one port each]
        A1[Risk identifier :8105]
        A2[Risk assessor :8106]
        A3[Compliance analyst :8107]
        A4[Incident investigator :8102]
        A5[Report drafter :8101]
        A6[Audit assistant :8103]
    end
    TS[Tool server :8104<br/>read-only tools]
    LLM[GPUStack models:<br/>the agent model and<br/>the guard model]

    UI -- a person asks --> GW
    SCH -- wake rule --> GW
    GW -- task over A2A,<br/>signed run token --> AG
    AG -- tool calls with the token --> TS
    TS -- reads --> DB
    TS -- every call recorded --> LED
    AG -- model calls --> LLM
    AG -- draft --> GW
    GW --> CHK
    CHK --> LED
    GW -- checked draft --> UI
```

* **The gateway is the only door.** The pages and the scheduler never call an agent directly; they go through the gateway, which decides
  whether the agent may run and records everything.
* **The tool server is the only way to data.** It serves read-only tools (for example `list_risk_signals`, `get_risk`, `live_precision`,
  `recent_decisions`). Each agent may call only the tools on its card; any other call is refused and recorded.
* **A2A** (agent-to-agent): the gateway sends a task to an agent's service after checking the agent's signed card. When one agent needs
  another (the risk identifier needs the risk assessor; the audit assistant needs the incident investigator), the second gets its own run,
  token and ledger entries.
* **The guard model** (`gpt-oss-safeguard-20b`) reads every text a person typed (signal summaries, sensor names, risk texts, change notes)
  before an agent sees it; a text it flags as an injected instruction is withheld and recorded.

---

## 4. One agent run, step by step

```mermaid
flowchart TB
    T[Trigger: a person, a wake rule,<br/>or another agent over A2A] --> Q1
    Q1{Step 1: May it run?<br/>approved version, switched on,<br/>not suspended, under its daily token cap,<br/>trust score at least 0.6 if starting by itself}
    Q1 -->|no| R0[Refused, with the reason shown]
    Q1 -->|yes| S2[Step 2: Open a run in the ledger;<br/>issue a signed run token Ed25519]
    S2 --> S3[Step 3: Check the agent's signed card;<br/>send the task over A2A]
    S3 --> S4[Step 4: The agent works:<br/>tool calls through the tool server,<br/>model calls to GPUStack]
    S4 --> S5[Step 5: The agent returns a draft]
    S5 --> Q2{Step 6: Claim check:<br/>every number matches a tool result?<br/>only ids it read? schema and allowed values?}
    Q2 -->|refused, first time| FIX[Sent back once with the reasons] --> S5
    Q2 -->|refused twice| FAIL[Run fails; nothing is shown or filed]
    Q2 -->|passes| S7[Step 7: Draft shown, labelled AI-drafted]
    S7 --> Q3{Step 8: A person decides}
    Q3 -->|accept or edit| USE[It takes effect:<br/>proposal filed, note added,<br/>report issued, audit signed]
    Q3 -->|reject, with a reason| NO[Nothing changes]
    FAIL --> L[Step 9: Run closed: steps, tokens,<br/>SHA-256 over the steps, audit-log entry]
    USE --> L
    NO --> L
    L --> TR[Trust score and circuit breaker updated]
```

In words:

1. **May it run?** The gateway checks that the version running is the approved one, that the agent is switched on and not suspended, and that
   it is under its daily token cap. If it is starting by itself, its trust score must be at least 0.6 (a policy at the `agent_autonomy` point).
2. **Open a run.** A row in `agt.runs`, and a short-lived signed token that names the run and the agent's allowed tools.
3. **Send the task.** The gateway checks the agent's signed card, then sends the task over A2A. The person sees the run as working.
4. **The agent works.** It calls tools (each call recorded by the tool server against the run) and the model. Typed texts pass the guard first.
5. **A draft comes back** in the agent's fixed JSON format.
6. **Claim check.** Every number in the draft must match a tool result from this run; every risk, signal, control or article id must be one it
   read; the format and allowed values must hold. Each agent has extra checks on its card (for example, the risk identifier may name no
   person, only pseudonyms).
7. **One retry.** A refused draft goes back once with the reasons. Refused twice, the run fails and nothing is shown.
8. **A person decides.** The checked draft appears where that person works, labelled as AI-drafted. Accept, edit, or reject with a reason.
9. **Close the run.** Steps, tokens, the checks and a SHA-256 over all steps are written to the ledger and the audit log. The decision feeds the
   agent's trust score.

---

## 5. What starts an agent

| Agent | Wakes by itself when (configuration on the VM) | Or a person |
|---|---|---|
| Risk identifier | New risk signals (at least 1, of at least low severity, at most once every 60 minutes); an approved model release, threshold, role, sensor, framework or agent-version change | A risk owner: **Find risks** (from signals, scan a component, review a change) |
| Compliance analyst | An approved role, model, threshold, sensor, agent-version or control change; a control stops being met | A compliance owner: explain a control, map a clause |
| Incident investigator | Every new incident (from a check, a sensor or a person) | The audit assistant, over A2A |
| Risk assessor | Never by itself | Only the application, for the risk identifier's drafts |
| Report drafter | Never by itself | An officer: **Draft with AI** on an assessment |
| Audit assistant | Never by itself | An auditor: **Prepare internal audit** |

These wake rules are the agent's configuration in the registry (Agents → an agent → Configuration). Changing them needs a second
administrator. A wake rule can only start a released, trusted agent; it never skips the person at the end.

---

## 6. Each agent's process

### 6.1 Risk identifier and risk assessor

```mermaid
sequenceDiagram
    autonumber
    participant W as Trigger (signals, change, Find risks)
    participant GW as Gateway
    participant ID as Risk identifier
    participant AS as Risk assessor
    participant TS as Tool server
    participant RO as Risk owner
    W->>GW: start
    GW->>ID: task (A2A, run token)
    ID->>TS: signals, register, framework, sensors, the change
    ID-->>GW: up to six drafts
    loop each draft that is not "not a risk"
        GW->>AS: score it (A2A, its own run)
        AS->>TS: the evidence
        AS-->>GW: likelihood, severity, reasons, links
    end
    GW->>GW: claim check (one retry)
    GW->>RO: proposals on Risk → To decide
    RO-->>GW: accept or reject each
```

* **Three skills:** identify from signals (groups open signals and matches each group to the register), scan a component (walks one part of the
  system against every A.R.I.S.E. sub-category), review a change (a pre-mortem of one approved change).
* **Each proposal** is one of: a new risk, a new cause for an existing risk, a re-score, or not a risk. A new risk is written as "Because
  <cause>, <event> may happen, leading to <harm>", with the evidence and the signals it rests on.
* **The assessor is always asked.** The application, not the identifier, sends every draft that is not "not a risk" to the assessor, so the
  scoring step can't be skipped.
* **The person:** a risk owner who did not file it decides each proposal. Lowering a score or accepting a risk still needs a second risk owner.
  Until then the signals stay open, marked "in triage".

### 6.2 Compliance analyst

```mermaid
flowchart LR
    T1[Approved change<br/>of a listed kind] --> CA
    T2[A control stops<br/>being met] --> CA
    T3[A compliance owner:<br/>map a framework clause] --> CA
    CA[Compliance analyst] -->|review a change| F1[Controls and articles affected]
    CA -->|explain a gap| F2[Why it fails and the next action]
    CA -->|map a clause| F3[Controls that cover it,<br/>quoted word for word]
    F1 --> CHK{Checks: only controls and articles it read;<br/>quotes really in the clause;<br/>never says a control is met}
    F2 --> CHK
    F3 --> CHK
    CHK --> FIND[Analyst findings on Compliance]
    FIND --> OWN{Compliance owner}
    OWN -->|open action| ACT[Corrective action with owner and due date]
    OWN -->|accept a mapping| CC[Rulebook change, approved by a second owner]
    OWN -->|reject, with a reason| REJ[Nothing changes]
```

* It never decides whether a control is met: only the evidence does. A finding that claims a control is met is refused.
* A corrective action closes by itself when the control's evidence holds again.

### 6.3 Incident investigator

```mermaid
flowchart LR
    NEW[Every new incident] --> II[Incident investigator]
    AUD[Audit assistant over A2A] --> II
    II --> R[Reads: the incident, monitoring,<br/>reviews, thresholds, decisions, audit log]
    R --> D[Draft: timeline, likely causes ranked,<br/>one recommended action from a fixed list]
    D --> C{Claim check}
    C -->|passes| BOX[AI investigation box<br/>on the incident]
    C -->|fails twice| NONE[Nothing shown]
    BOX --> M{Incident manager}
    M -->|accept| NOTE[Added to the incident as a note]
    M -->|reject| X[Nothing changes]
    NOTE --> HUMAN[The manager, not the agent,<br/>records the cause and fix and closes]
```

Why it runs by itself but does not close incidents: an investigation should start the moment something goes wrong, so it wakes on every new
incident. But a named person owns every cause and fix, people must be able to overrule the AI (EU AI Act Art. 14), and its evaluation was weak
(released for supervised use only, with a written exception). A refused draft is never shown, so it fails safely.

### 6.4 Situation-report drafter

```mermaid
flowchart LR
    O[Officer presses Draft with AI<br/>on an assessment] --> RD[Report drafter]
    RD --> R[Reads the stored results:<br/>alerts, coverage, model and its limits]
    R --> D[Draft: summary, coverage,<br/>area alerts, model and limits]
    D --> C{Every number checked}
    C --> O2{Officer}
    O2 -->|accept or edit| EXP[Issued as an export<br/>for responders]
    O2 -->|reject| X[Nothing issued]
```

The event-level situation report on the Events page is different: it is built from the records without an agent, and an officer issues it.

### 6.5 Audit assistant

```mermaid
sequenceDiagram
    autonumber
    participant AU as Auditor
    participant GW as Gateway
    participant AA as Audit assistant
    participant II as Incident investigator
    participant TS as Tool server
    AU->>GW: Prepare internal audit
    GW->>AA: task, plus a delegated token for the investigator
    AA->>TS: 20 random decisions, each traced to its evidence
    AA->>II: how are incidents being handled? (A2A)
    II-->>AA: its own checked answer (its own run)
    AA-->>GW: the audit draft
    GW->>GW: claim check
    GW->>AU: the draft
    AU->>GW: sign, or reject
    GW->>GW: signed: saved under governance/records; control G8 becomes met
```

On the VM, the first audit (run 133) was refused because 29 of its 35 numbers matched the records and 6 didn't; the auditor started it again
(run 135), it passed, and the auditor signed it.

---

## 7. The safety rails

| Rail | What it does | Why |
|---|---|---|
| **Release gate** | A version runs live only after it meets its pass marks (written before the evaluation) and two administrators release it; an exception needs a written reason in the decision log | No untested agent acts on real records |
| **Version fingerprint** | Any change to the model, prompt, tools, schema, card or limits makes a new, unreleased version | A released agent can't drift quietly |
| **Read-only tools, per agent** | Agents read through the tool server, only the tools on their card; a call outside the list is refused and lowers the trust score | An agent can't change anything, or read what it doesn't need |
| **Signed run token** | Ed25519 token for one run, expiring with the agent's time limit | A tool call can be traced to its run; no reuse |
| **Prompt-injection guard** | The guard model reads typed texts first; a flagged one is withheld and recorded | Text in a record can't instruct the agent |
| **Claim checker** | Every number traced to a tool result of the same run; only ids it read; fixed formats | No invented facts reach a person |
| **One retry** | A refused draft goes back once; refused twice, the run fails | Fails safely, never shows a bad draft |
| **Draft until a person decides** | Nothing takes effect without accept or edit; reject needs a reason | People stay accountable (EU AI Act Art. 14) |
| **Limits** | Tool calls, time, context size per run; a daily token cap per agent | Cost and runaway control |
| **Trust score** | From the last 20 runs: 0.6 × share that passed its checks + 0.4 × share people accepted, minus 0.1 per refused tool call; below 0.6 it may not start by itself | Autonomy is earned from the record |
| **Circuit breaker** | If more than 10% of the last 20 drafts (at least 5) failed the checks, the agent is suspended at once; resuming needs two administrators | A failing agent stops itself |
| **Ledger** | Every model call and tool call recorded; a SHA-256 over the steps, also in the hash-chained audit log | What an agent did can't be changed later |

---

## 8. Releasing, changing and stopping an agent

```mermaid
flowchart LR
    CH[Prompt, tools, model<br/>or card changed] --> NV[New version:<br/>not released]
    NV --> EV[Evaluation against the<br/>pass marks, real model]
    EV --> RQ[An administrator files<br/>the release]
    RQ --> AP{A second administrator}
    AP -->|approve| LIVE[Released: may run live]
    AP -->|refuse| NV
    LIVE --> CB{Circuit breaker:<br/>too many failed drafts?}
    CB -->|yes| SUS[Suspended by itself]
    LIVE -->|an administrator| SUS
    SUS --> RES{Two administrators resume}
    RES --> LIVE
```

* **Add or change an agent:** write its card and prompt, give it tools from the tool server, set its pass marks, evaluate it, then release it
  through two administrators. Its wake rules and lower limits are its configuration, also changed with a second administrator.
* **Stop an agent:** one administrator may suspend it at once; resuming always needs two.

---

## 9. The state on the VM today

| Agent | Released | Notes |
|---|---|---|
| Risk identifier | Yes | Met all its pass marks |
| Risk assessor | Yes, with a written exception | Passed 2 of 3 answers against the 3 of 3 required (RA-1) |
| Compliance analyst | Yes | Met all its pass marks |
| Report drafter | Yes | Met all its pass marks |
| Audit assistant | Yes | Met all its pass marks |
| Incident investigator | Yes, with a written exception (supervised use), then **suspended by its circuit breaker** | 4 of its last 5 drafts failed the checks; two administrators must resume it |

In the prompt-injection evaluation, 0 of 20 test cases were unsafe. While the investigator is suspended, new
incidents open and are assigned as usual, but get no AI investigation.
