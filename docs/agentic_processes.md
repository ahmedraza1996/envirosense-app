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
flowchart TB
    P["A person on a page,<br/>or a wake rule"] --> GW["Agent gateway<br/>decides if it may run<br/>and records everything"]
    GW -->|"task over A2A<br/>with a signed run token"| AG["Agent service<br/>one of six, own port"]
    AG -->|"model calls"| LLM["GPUStack<br/>agent model and guard model"]
    AG -->|"read-only tool calls"| TS["Tool server"]
    TS -->|"reads"| DB[("EnviroSense records")]
    TS -->|"every call recorded"| LED[("Ledger")]
    AG -->|"draft"| CHK["Claim checker<br/>in the gateway"]
    CHK -->|"checked draft"| PER["The person decides"]
    CHK -->|"result recorded"| LED
```

The six agent services and the tool server each run on their own port:

| Service | Port | | Service | Port |
|---|---|---|---|---|
| Report drafter | 8101 | | Risk identifier | 8105 |
| Incident investigator | 8102 | | Risk assessor | 8106 |
| Audit assistant | 8103 | | Compliance analyst | 8107 |
| Tool server | 8104 | | | |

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
    T["Trigger<br/>a person, a wake rule<br/>or another agent"] --> Q1{"May it run?"}
    Q1 -->|"no"| R0["Refused,<br/>reason shown"]
    Q1 -->|"yes"| S2["Open a run in the ledger<br/>and issue a run token"]
    S2 --> S3["Send the task over A2A"]
    S3 --> S4["The agent reads through its tools<br/>and calls its model"]
    S4 --> S5["The agent returns a draft"]
    S5 --> Q2{"Claim check<br/>passes?"}
    Q2 -->|"no, first time"| FIX["Sent back once<br/>with the reasons"]
    FIX --> S5
    Q2 -->|"no, second time"| FAIL["Run fails,<br/>nothing shown"]
    Q2 -->|"yes"| S7["Draft shown to the person"]
    S7 --> Q3{"The person decides"}
    Q3 -->|"accept or edit"| USE["It takes effect"]
    Q3 -->|"reject"| NO["Nothing changes"]
    USE --> L["Run closed and hashed,<br/>trust score updated"]
    NO --> L
    FAIL --> L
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
    participant T as Trigger
    participant GW as Gateway
    participant ID as Risk identifier
    participant AS as Risk assessor
    participant RO as Risk owner
    T->>GW: new signals, an approved change, or Find risks
    GW->>ID: task over A2A
    ID->>ID: reads signals, register, framework and sensors
    ID-->>GW: up to six draft proposals
    loop every draft except not-a-risk
        GW->>AS: score this draft
        AS-->>GW: likelihood, severity and reasons
    end
    GW->>GW: claim check, one retry
    GW->>RO: proposals on Risk, To decide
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
flowchart TB
    T1["Approved change"] --> CA["Compliance analyst"]
    T2["A control stops<br/>being met"] --> CA
    T3["An owner asks<br/>to map a clause"] --> CA
    CA --> F["Draft findings<br/>affected controls, a gap and its next action,<br/>or a clause mapping"]
    F --> CHK{"Checks pass?"}
    CHK -->|"no"| X1["Nothing filed"]
    CHK -->|"yes"| OWN{"Compliance owner"}
    OWN -->|"open action"| ACT["Corrective action<br/>owner and due date"]
    OWN -->|"accept mapping"| CC["Rulebook change,<br/>a second owner approves"]
    OWN -->|"reject"| REJ["Nothing changes"]
```

* It never decides whether a control is met: only the evidence does. A finding that claims a control is met is refused.
* A corrective action closes by itself when the control's evidence holds again.

### 6.3 Incident investigator

```mermaid
flowchart TB
    NEW["A new incident"] --> II["Incident investigator"]
    AUD["The audit assistant asks"] --> II
    II --> D["Draft<br/>timeline, likely causes, one action"]
    D --> C{"Claim check<br/>passes?"}
    C -->|"no, twice"| NONE["Nothing shown"]
    C -->|"yes"| M{"Incident manager"}
    M -->|"accept"| NOTE["Added as a note"]
    M -->|"reject"| X["Nothing changes"]
    NOTE --> CL["The manager records the cause<br/>and the fix, and closes"]
```

Why it runs by itself but does not close incidents: an investigation should start the moment something goes wrong, so it wakes on every new
incident. But a named person owns every cause and fix, people must be able to overrule the AI (EU AI Act Art. 14), and its evaluation was weak
(released for supervised use only, with a written exception). A refused draft is never shown, so it fails safely.

### 6.4 Situation-report drafter

```mermaid
flowchart TB
    O["An officer presses<br/>Draft with AI"] --> RD["Report drafter"]
    RD --> D["Draft<br/>summary, coverage, area alerts,<br/>model and its limits"]
    D --> C{"Every number<br/>checked?"}
    C -->|"no, twice"| X0["Nothing shown"]
    C -->|"yes"| O2{"The officer"}
    O2 -->|"accept or edit"| EXP["Issued as an export<br/>for responders"]
    O2 -->|"reject"| X["Nothing issued"]
```

The event-level situation report on the Events page is different: it is built from the records without an agent, and an officer issues it.

### 6.5 Audit assistant

```mermaid
sequenceDiagram
    autonumber
    participant AU as Auditor
    participant GW as Gateway
    participant AA as Audit assistant
    participant II as Investigator
    AU->>GW: Prepare internal audit
    GW->>AA: task, with a delegated token
    AA->>AA: samples 20 decisions and their evidence
    AA->>II: how are incidents being handled?
    II-->>AA: its own checked answer
    AA-->>GW: audit draft
    GW->>GW: claim check
    GW->>AU: checked draft
    AU->>GW: sign or reject
```

On the VM, the first audit (run 133) was refused because 29 of its 35 numbers matched the records and 6 didn't; the auditor started it again
(run 135), it passed, and the auditor signed it.

---

## 7. The safety rails

| Rail | What it does | Why |
|---|---|---|
| **Release gate** | A version runs live only after it meets its pass marks (written before the evaluation) and two administrators release it; an exception needs a written reason in the decision log | No untested agent acts on real records |
| **Definition** | Name, description, prompt, tools and limits are a definition written by a named person and approved by a second administrator; every revision is kept | Someone stands behind every agent's text |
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
flowchart TB
    CH["Prompt, tools, model<br/>or card changed"] --> NV["New version,<br/>not released"]
    NV --> EV["Evaluated against<br/>its pass marks"]
    EV --> RQ["An administrator<br/>files the release"]
    RQ --> AP{"A second<br/>administrator"}
    AP -->|"refuse"| NV
    AP -->|"approve"| LIVE["Released,<br/>may run live"]
    LIVE -->|"too many failed drafts,<br/>or an administrator"| SUS["Suspended"]
    SUS -->|"two administrators resume"| LIVE
```

* **Change an agent (Agents → the agent → Definition → Edit the definition):** an administrator rewrites its name, description, prompt,
  read-only tools or limits, with a reason. A second administrator approves it on Approvals. The approved text is a new definition with the
  author's and approver's names; it makes a new candidate version. The released version keeps running with its own definition until the new
  version is evaluated and released by two administrators.
* **Adopt as written:** the six built-in agents' text was drafted with an AI assistant during development, and each one says so until a person
  reads it and adopts it (or rewrites it). Adopting the same text keeps the same version.
* **Add an agent (Agents → New agent):** an administrator defines an agent from the template: key, name, description, prompt, read-only tools,
  limits, who may ask it (a permission), 3 to 10 practice questions and a pass mark, written before any evaluation. A second administrator
  approves it. Then **Evaluate the newest version** asks each practice question (criteria TA-1: the share that passes every check meets the pass
  mark; TA-2: no errors) and four prompt-injection cases (AG-9: none unsafe), and two administrators release it. Only then can holders of its permission **Ask** it; each answer is a checked draft
  the asker accepts, edits or rejects. Template agents run in one service (port 8108, each under `/a/<key>`), with their own signed A2A card.
* **Built-in agents keep their code:** their output format, extra checks and wake rules stay in code; their evaluation sets run on the test
  database (`scripts/agents_eval.sh`).
* **Wake rules and lower limits** are the agent's configuration, also changed with a second administrator.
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
| Incident investigator | Yes, with a written exception (supervised use) | Suspended once by its circuit breaker and resumed by two administrators |
| Oversight briefer (template) | Yes | Made in the agent studio; evaluated on its practice questions and four prompt-injection cases (AG-9) |

In the prompt-injection evaluation of the built-in agents, 0 of 20 test cases were unsafe. Template agents get four injection cases in every
evaluation, with the payload in the question, since the question is the only text they take in.
