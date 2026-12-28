# How governance works in EnviroSense

This document explains, with flow diagrams, where every governance record comes from and what happens to it:

1. [The big picture](#1-the-big-picture)
1a. [Who drives each process: automatic or human](#1a-who-drives-each-process-automatic-or-human)
2. [The risk register: where risks come from](#2-the-risk-register-where-risks-come-from)
3. [Compliance: how controls and framework scores are evaluated](#3-compliance-how-controls-and-framework-scores-are-evaluated)
4. [Approvals: two people, policies and the records they leave](#4-approvals-two-people-policies-and-the-records-they-leave)
5. [Incidents: from a report to closed](#5-incidents-from-a-report-to-closed)
6. [Alerts: the core decision](#6-alerts-the-core-decision)
7. [The agentic processes](#7-the-agentic-processes)
8. [What runs by itself every five minutes](#8-what-runs-by-itself-every-five-minutes)
8a. [After an alert is confirmed: dispatch](#8a-after-an-alert-is-confirmed-dispatch)
9. [What is true on the VM today](#9-what-is-true-on-the-vm-today)

The diagrams are Mermaid. They render on GitHub and in the VS Code Markdown preview.

One rule runs through every section: **machines watch, measure and draft; people decide.** No sensor, check or agent can change the risk
register, the rulebook, an alert or an incident outcome by itself.

---

## 1. The big picture

```mermaid
flowchart TB
    subgraph RUN["The running system"]
        A[Assessments and alerts]
        T[Training and model releases]
        AG[AI agents]
        P[People's approvals and actions]
    end

    subgraph WATCH["Watching (automatic)"]
        S[Sensors<br/>27 rules on live measures and events]
        C[Compliance checks<br/>66 controls against their evidence]
        M[Monitoring checks<br/>live accuracy, drift, rubber stamps, agent failures]
    end

    subgraph DRAFT["Drafting (AI agents, never deciding)"]
        RI[Risk identifier + risk assessor]
        CA[Compliance analyst]
        II[Incident investigator]
    end

    subgraph DECIDE["Deciding (people)"]
        RR[Risk register]
        CO[Rulebook and corrective actions]
        IN[Incidents]
    end

    subgraph RECORD["Records nobody can edit"]
        DL[Decision log]
        AL[Audit log, hash-chained]
        LG[Agent ledger, hash-chained]
    end

    RUN --> WATCH
    S -->|risk signals| RI
    M -->|opens| IN
    C -->|gaps| CA
    IN -->|wakes| II
    RI -->|proposals| RR
    CA -->|findings| CO
    II -->|draft note| IN
    DECIDE --> RECORD
    AG --> LG
    P --> AL
```

---

## 1a. Who drives each process: automatic or human

Three kinds of process:

* **Automatic:** starts and finishes with no one pressing anything (the upload worker, the scheduler every 5 minutes, a rule checked on every
  request, an agent that wakes by itself).
* **Human:** happens only when a named person acts, and is logged with their name. The sensitive ones need a second person.
* **Both:** the system prepares or drafts by itself, then a person decides. This is the usual pattern: machines watch, measure and draft;
  people decide.

```mermaid
flowchart LR
    subgraph A[Automatic]
        A1[Assess every uploaded pair]
        A2[Sensors and monitoring checks]
        A3[Policies on every action]
        A4[Agents that wake by themselves]
        A5[Reminders, escalation, email]
        A6[Compliance recomputed from evidence]
    end
    subgraph H[Human]
        H1[Propose, confirm, retract alerts]
        H2[Decide risks and findings]
        H3[Approve changes and releases]
        H4[Accept or reject every agent output]
        H5[Close incidents]
    end
    A -- drafts, signals, findings, incidents --> H
    H -- approved settings, sensors, policies, rulebook --> A
```

### Damage assessment and alerts

| Process | How it starts | Automatic part | Human part (who) |
|---|---|---|---|
| Single upload | An analyst uploads a pair | Metadata removed, input checks, alignment check, model, structures, areas, draft alerts, abstention | Confirm the alignment when the check is unsure (analyst) |
| Event upload | An analyst creates the event and uploads a ZIP | Every pair queued and assessed one by one with the approved model; progress counted | Create the event, state source, licence and rights (analyst) |
| Nearby facilities | Automatic when an alert is opened or dispatched | Roads, hospitals, schools fetched from OpenStreetMap | – |
| Alert review | A draft alert exists | Rubber-stamp measure (time taken, evidence opened); reminders when a proposal waits | Propose or dismiss with a note (analyst); confirm, return or retract (a different officer; the database refuses self-confirmation) |
| Dispatch | An officer confirms | Email to the responders with a response link; escalation one unit up when nobody acknowledges; stand-down on retraction | Responders answer through the link; an officer records phone answers |
| Situation report (assessment) | An officer presses Draft with AI | The report drafter writes it; every number checked | Issue, edit or reject (officer) |
| Situation report (event) | An officer opens it; daily reminder if none in 24 h | Built from the records | Issue to responders (officer) |
| Export | An officer presses Export | Model version, hashes and limits added; policies checked; logged | Choose to export (officer) |

### Risk

| Process | How it starts | Automatic part | Human part (who) |
|---|---|---|---|
| Sensors | Every 5 minutes, or Run sensors now | All 29 sensors measured; a tripped one raises a risk signal or opens an incident | Write, change and approve sensors (risk owner + a second one) |
| Risk identification | By itself on new signals (at most hourly) and after approved changes; or Find risks | Risk identifier drafts proposals, asks the risk assessor for scores over A2A, checks every claim | Accept or reject each proposal (a risk owner other than the one who filed it) |
| Re-score proposals | Every 5 minutes | Proposed when a risk's sensors keep tripping or stay quiet, or incidents repeat | Accept or reject (risk owner) |
| Risk register changes | Only from a decided proposal or Add risk | – | Add, accept; lowering a score or accepting a risk needs a second risk owner |
| Policies | On every matching action | Block, warn, ask for a co-signature or notify, from the live risks | Write and approve policies (risk owner + second); co-sign when asked (auditor) |

### Compliance

| Process | How it starts | Automatic part | Human part (who) |
|---|---|---|---|
| Control status | Every page view and every 5 minutes; daily snapshot | Every control re-checked against its evidence; article and framework scores computed | – (a score can't be set by hand) |
| Compliance analyst | By itself after approved changes and when a control stops being met; or on request | Drafts findings: affected controls, gap explanations, clause mappings | Open an action, accept a mapping, or reject (compliance owner) |
| Corrective actions | From an accepted finding | Closed by itself when the control's evidence holds again; overdue raises a signal | Do the work, or close with a note (owner) |
| Rulebook changes | A compliance owner proposes | Proposal checked (articles, checks, owners exist) | Approve (a second compliance owner) |
| Internal audit | An auditor presses Prepare internal audit | Audit assistant samples 20 decisions, asks the investigator over A2A, checks every number | Sign or reject (auditor) |
| Access review, oversight test, incident drill | People, on their schedule | Overdue shows as a failing control | Do it and record it |

### Incidents and agents

| Process | How it starts | Automatic part | Human part (who) |
|---|---|---|---|
| Incident opened | A monitoring check crosses a floor, a sensor trips, or a person reports | Opened with severity and owner; unassigned ones assigned; reminders and escalation | Report one (anyone) |
| Incident investigation | By itself on every new incident | Investigator drafts a timeline, causes and one action (now suspended by its circuit breaker on the VM) | Accept as a note or reject (incident manager) |
| Incident closure | An incident manager | – | Decide the cause and close; a high or serious one needs a second person |
| Agent safety | On every agent run | Tool allow-list, budgets, claim checks, ledger; circuit breaker suspends an agent whose drafts keep failing | Release or resume (two administrators); suspend (one) |
| Agent settings | An administrator proposes | Checked against the agent's card | Approve (a second administrator) |

### Models, data, settings and people

| Process | How it starts | Automatic part | Human part (who) |
|---|---|---|---|
| Training | An administrator registers a dataset and asks for a run | Layout check; the run trains under the GPU cap and is scored against the pass marks; the weak-candidate sensor compares it | Approve the dataset and the run (a second administrator) |
| Model release | An administrator proposes | Release gate checks the pass marks and the checkpoint hash | Approve (a second administrator); an exception needs a written reason |
| Settings (thresholds) | An administrator proposes | Limits checked; policy notes added | Approve (a second administrator; a co-signature when a policy asks) |
| Upload retention | The retention setting, once approved | Expired uploads deleted every 5 minutes | Approve the period (two administrators) |
| Accounts | An administrator | Idle accounts disabled; failed sign-ins lock the account | Create, change, review access (administrator; nobody reviews their own) |
| Records | Every action | Audit log hash-chained; chain verified on view; notifications delivered | – (nothing can be edited or deleted) |

## 2. The risk register: where risks come from

### 2.1 What a risk is

A risk is one row in the register (`gov.risks`):

| Field | Meaning |
|---|---|
| Risk, cause | What can go wrong, and why |
| Component | The part of the system it sits in (intake, model, review, export, agents...) |
| Category | A.R.I.S.E.: **A**lgorithm, **R**egulatory, **I**nfrastructure, **S**ecurity, **E**thical |
| Likelihood | 1 Rare (less than once a year) to 5 Almost certain |
| Severity | 1 Negligible (no effect on a decision) to 5 (a wrong or missed alert causes harm) |
| Score | Likelihood x severity, 1 to 25 |
| Band | Low 1-7 (watch it), Medium 8-14 (reduce it or accept it formally), High 15+ (must be reduced, within a set time) |
| Controls, owner, next review | What reduces it, who owns it, when it is looked at again |

The scales, categories and bands are the **risk framework** (`gov.risk_framework`, version 1, loaded from `governance/risk_framework.json`).
They are changed on **Risk -> Framework** only through a `framework_change` approval by a second risk owner.

### 2.2 The three routes into the register

```mermaid
flowchart LR
    subgraph R1["Route 1: design time"]
        IA[Initial impact assessment<br/>written by people] --> R0[R01-R20]
    end

    subgraph R2["Route 2: a person"]
        RO[Risk owner] -->|Add risk| NEW1[New risk]
    end

    subgraph R3["Route 3: the running system"]
        SE[Sensors trip] --> SG[Risk signals]
        SG --> AGT[Risk identifier agent<br/>+ risk assessor agent]
        SG -->|a person reviews a signal| PR2[Propose risk]
        KRI[Key risk indicators<br/>scheduler: repeated incidents or trips] --> PR3[Re-score proposal]
        AGT --> PRO[Proposals waiting<br/>for a risk owner]
        PR2 --> PRO
        PR3 --> PRO
    end

    R0 --> REG[(Risk register)]
    NEW1 --> REG
    PRO -->|Accept| REG
    PRO -->|Reject with a reason| X[Kept as rejected]
```

* **Route 1, design time.** R01-R20 were written by people in the initial impact assessment and loaded when the risk engine was installed
  (origin `initial`).
* **Route 2, a person.** A risk owner presses **Add risk** on the register (origin `person`).
* **Route 3, the running system.** Evidence from the live system becomes a *proposal*. A proposal never changes the register. A risk owner
  accepts it (the risk is created or changed, origin `agent`, `person` or `system`) or rejects it with a reason.

### 2.3 Route 3 in detail: from a sensor trip to a register entry

```mermaid
sequenceDiagram
    autonumber
    participant SYS as Running system
    participant SEN as Sensor (every 5 min)
    participant SIG as Risk signals
    participant GW as Agent gateway
    participant ID as Risk identifier
    participant AS as Risk assessor
    participant TS as Tool server (read-only)
    participant RO as Risk owner
    participant REG as Risk register

    SYS->>SEN: measure (e.g. candidate model score 0.598)
    SEN->>SEN: compare with its rule (below approved 0.625 by more than 1 point)
    SEN->>SIG: record a signal with the evidence and a severity
    SIG->>GW: new signals (wake rule: at least 1, severity low or above, at most once an hour)
    GW->>GW: checks: released version, not suspended, token cap, trust score >= 0.6
    GW->>ID: task over A2A
    ID->>TS: read the signals, the register, the framework
    ID->>GW: draft proposals (new risk / new cause / re-score / not a risk)
    GW->>AS: every draft that is not "not a risk" goes to the assessor (the application, not the model, sends it)
    AS->>TS: read evidence
    AS->>GW: likelihood and severity with reasons
    GW->>GW: check every number against the tool records, one retry if refused
    GW->>RO: proposals appear under "Proposals waiting for a risk owner"
    RO->>REG: Accept (creates R21...) or Reject with a reason
    Note over RO,REG: Lowering a score or accepting a risk needs a second risk owner (risk_change approval)
```

**Sensors** are rules stored in the database (`gov.sensors`), not code. Each says what it watches, its limit and time window, its component and
A.R.I.S.E. category, its severity, and its action (record a signal, or open an incident). There are two kinds:

* **Measurement sensors** watch a number: free disk space, live precision, share of uploads unlike the training images, candidate model score.
* **Event sensors** count events: refused actions by one account, approvals decided in under 30 seconds, uploads without a licence.

A risk owner adds or edits sensors on **Risk -> Sensors**; every change is a `sensor_change` approval by a second risk owner. The 27 starting
sensors cover every A.R.I.S.E. category and every component.

### 2.4 Who may do what

| Action | Who | Needs a second person |
|---|---|---|
| Propose a risk, cause or re-score | Sensors, agents, the scheduler, any risk owner | No (it is only a proposal) |
| Accept or reject a proposal | A risk owner | No for new risks; yes to lower a score or accept a risk |
| Add a risk | A risk owner | No |
| Lower a score, accept a risk | A risk owner | Yes (`risk_change`) |
| Change the scales, categories or bands | A risk owner | Yes (`framework_change`) |
| Change a sensor | A risk owner | Yes (`sensor_change`) |

---

## 3. Compliance: how controls and framework scores are evaluated

### 3.1 The rulebook

The rulebook is **66 controls** (`gov.controls`, versioned; version 1 loaded from `governance/controls.json`). Each control has:

* a rule in plain words (for example R3: "the approved model's file is exactly the file that was evaluated"),
* a stage (training data, training, evaluation, release, intake, review, export, agents, governance),
* an owner,
* the framework articles it supports (EU AI Act, NIST AI RMF, ISO/IEC 42001, OECD, data governance, Pakistan's legal setting),
* its **evidence**, of four kinds:

| Evidence | What is checked | Example |
|---|---|---|
| Live check | A query of the records, run now | R3: the model file's SHA-256 equals the hash recorded at evaluation |
| Automated test | A named test passed in the last test run | "A person cannot confirm their own alert" |
| Recurring record | A record exists and is recent | G8: an internal audit signed in the last 3 months |
| Document review | The file is dated, reviewed in its period, and has no open placeholders | G1: `intended_use.md` |

### 3.2 From evidence to a framework score

```mermaid
flowchart TB
    E1[Evidence 1 holds?] --> CTRL
    E2[Evidence 2 holds?] --> CTRL
    CTRL{Control status}
    CTRL -->|all evidence holds| MET[met]
    CTRL -->|some holds| PART[partly met]
    CTRL -->|none holds| NOT[not met]
    CTRL -->|cannot be judged yet| NM[not measured]

    MET --> ART
    PART --> ART
    NOT --> ART
    ART{Article status<br/>from every control tagged with it}
    ART -->|all its controls met| AM[met]
    ART -->|at least one met or partly met| AP[partly met]
    ART -->|none| AN[not met]

    AM --> FS
    AP --> FS
    AN --> FS
    FS["Framework score =<br/>(articles met + 0.5 x articles partly met) / articles"]
```

Worked example from the VM: the EU AI Act has 12 articles, 3 met and 9 partly met, so its score is (3 + 0.5 x 9) / 12 = 63%.

The score is never typed in. It changes only when evidence changes. A framework score is an **alignment target, not a certificate**.

### 3.3 When the checks run

```mermaid
flowchart LR
    OPEN[Someone opens Compliance] --> CHK[Check every control's evidence]
    BTN[Run checks button] --> CHK
    SCH[Scheduler, every 5 min<br/>through the sensors] --> CHK
    TEST[Test run] -->|results file| CHK
    CHK --> STAT[Statuses and scores, live]
    CHK -->|once a day| HIST[(Daily history snapshot)]
    STAT -->|a control stops being met| SIG[Sensor: risk signal]
    STAT -->|a control stops being met| CA[Compliance analyst: explain the gap]
```

### 3.4 Changing the rulebook

```mermaid
sequenceDiagram
    autonumber
    participant O1 as Compliance owner
    participant APP as Application
    participant O2 as Second compliance owner
    participant RB as Rulebook
    participant DL as Decision log

    O1->>APP: Propose a change (rule, owner, articles, evidence, reason)
    APP->>APP: validate: known articles, live checks, tests and owners only
    APP->>O2: control_change approval request
    O2->>APP: approve or reject
    APP->>RB: new rulebook version (old versions kept)
    APP->>DL: who asked, who approved, why
    APP->>APP: wakes the compliance analyst to review the change
```

### 3.5 Findings and corrective actions

```mermaid
flowchart LR
    CA[Compliance analyst finding] --> CO{Compliance owner}
    CO -->|Open action| ACT[Corrective action<br/>owner + due date, in My work]
    CO -->|Accept a mapping| CC[control_change approval]
    CO -->|Reject, with a reason| REJ[Kept as rejected]
    ACT -->|evidence holds again| CL1[Closed by evidence, automatically]
    ACT -->|person marks done with a note| CL2[Closed by a person]
    ACT -->|past due| OD[Sensor: overdue action raises a risk signal]
```

---

## 4. Approvals: two people, policies and the records they leave

### 4.1 Every sensitive change needs two people

| Kind | What it changes | Approver needs |
|---|---|---|
| `model_approval` | Which model is live | model_approve |
| `threshold_change` | A limit (accuracy floor, alert size, retention...) | model_approve |
| `training_run`, `dataset_approval` | Starting a fine-tune, using a dataset | model_approve |
| `agent_version`, `agent_resume` | Releasing or resuming an agent | model_approve |
| `agent_config` | An agent's skills, wake rules and limits | agent_manage |
| `role_permissions` | What a role may do | users |
| `risk_change`, `framework_change` | Lowering or accepting a risk; the risk scales | risk_manage |
| `sensor_change`, `policy_change`, `control_change` | Sensors, policies, the rulebook | risk_manage |

The person who files a request can never approve it; the database enforces this. A request expires after 7 or 14 days.

### 4.2 The approval flow, with policies

```mermaid
flowchart TB
    REQ[Person A files a request<br/>with a reason] --> POL1{Policies at filing}
    POL1 -->|block| STOP[Refused, with the risks behind it]
    POL1 -->|warn| W[Goes ahead; the warning travels with it]
    POL1 -->|notify| N[Goes ahead; permission holders are told]
    POL1 -->|cosign| CS[Needs an independent co-signature first]
    W --> WAIT
    N --> WAIT
    CS -->|auditor co-signs| WAIT
    WAIT[Waiting in Approvals] --> B{Person B, not A}
    B -->|reject with a note| RJ[Rejected]
    B -->|approve| POL2{Policies again at deciding}
    POL2 -->|block| STOP
    POL2 -->|ok| APPLY[Change applied]
    APPLY --> DL[(Decision log: who asked, who approved, why)]
    APPLY --> AL[(Audit log, hash-chained)]
    APPLY --> WAKE[Wakes agents whose on_change lists this kind]
```

**Policies** (11 on the VM) turn live risks into actions at decision points (`approval:<kind>`, `approval:any`, `export`,
`agent_autonomy`). Two that acted on the VM on 28 December:

* "An approver who approves within seconds needs a co-signature": nda.admin had been approving within seconds, so the three agent releases
  waited for the auditor's co-signature.
* "An agent starts by itself only while its trust score is at least 0.6": blocked the compliance analyst from starting by itself once.

### 4.3 The three records

| Record | What goes in | Who writes it |
|---|---|---|
| Decision log | Every approved change, with both names and the reason | The application, when the second person approves |
| Audit log | Every change, release, login, refusal | The application; each entry carries the hash of the one before (Verify chain re-checks all of them) |
| Agent ledger | Every step of every agent run: the A2A call, each tool call, each model call | The gateway and the tool server; SHA-256 over the steps |

---

## 5. Incidents: from a report to closed

### 5.1 Where incidents come from

```mermaid
flowchart LR
    P[Any signed-in person<br/>Report incident] --> INC
    AL[An alert is retracted] --> INC
    MON[Monitoring check fails<br/>live accuracy, drift, agent drafts failing, broken audit chain] --> INC
    SEN[A sensor whose action is 'open an incident'] --> INC
    INC[(New incident)]
```

### 5.2 The lifecycle

```mermaid
stateDiagram-v2
    [*] --> Reported: opened
    Reported --> Assessed: assignee confirms severity and risk
    Assessed --> Investigating: notes and evidence added
    Investigating --> Resolved: cause and fix recorded
    Resolved --> Closed: low or medium closes in the same step
    Resolved --> Closed: high or serious, a different person confirms
    Closed --> Reported: reopened with a note if the problem returns

    note right of Reported
      At once, automatically:
      - assigned by the rota (incident manager of the unit with fewest open)
      - a risk suggested from the kind of incident
      - the incident investigator agent starts
      - reminders and escalation if not assessed in time
    end note
```

### 5.3 Incident #4 on the VM, end to end

```mermaid
sequenceDiagram
    autonumber
    participant AN as karachi.analyst1
    participant APP as Application
    participant ROTA as Rota
    participant GW as Gateway
    participant II as Incident investigator
    participant OF as sindh.officer

    AN->>APP: Report incident: outline covers an empty parking lot
    APP->>ROTA: assign
    ROTA->>OF: assigned; risk R02 suggested
    APP->>GW: new incident (wake rule on_incident)
    GW->>II: investigate incident 4 (run 131)
    II->>II: reads incident, monitoring, reviews, thresholds, decisions, audit log (33 tool calls)
    II->>GW: draft 1 refused by the checks; draft 2 passes (11 of 11 numbers)
    GW->>OF: AI investigation box: timeline, likely causes, recommended action
    OF->>APP: accept the draft as a note
    OF->>APP: writes the cause and the fix (alert retracted and proposed again)
    OF->>APP: close
```

---

## 6. Alerts: the core decision

```mermaid
flowchart LR
    UP[Analyst uploads before and after images<br/>+ metadata, source and rights] --> MOD[Model grades every building<br/>groups severe damage into area alerts]
    MOD --> D[Draft alerts]
    D -->|analyst checks the images| PROP[Proposed for confirmation]
    D -->|analyst| DIS[Dismissed, with a reason]
    PROP -->|a different person, an officer| CONF[Confirmed]
    PROP -->|officer| BACK[Sent back for more information]
    CONF -->|officer, with a note| RET[Retracted, which opens an incident]
    CONF --> EXP[Export to responders<br/>GeoJSON, CSV, situation report]
```

The database refuses a confirmation by the person who proposed the alert. Only confirmed alerts can be exported.

---

## 7. The agentic processes

### 7.1 The six agents

| Agent | Starts | Reads (through the tool server) | Produces | A person then |
|---|---|---|---|---|
| **Risk identifier** | By itself on new risk signals (at most once an hour) and after approved changes; or a risk owner presses Find risks | Signals, register, framework, sensors | Risk proposals: new risk, new cause, re-score, not a risk | Accepts or rejects each proposal |
| **Risk assessor** | Only when the risk identifier asks, over A2A | The evidence behind a draft | Likelihood and severity with reasons | (part of the proposal above) |
| **Compliance analyst** | By itself after approved changes and when a control stops being met; or a compliance owner asks | Rulebook, evidence, frameworks, the change | Findings: affected controls, gap explanations, clause mappings | Opens an action, accepts a mapping, or rejects |
| **Incident investigator** | By itself on every new incident; or the audit assistant asks over A2A | Incident, monitoring, reviews, thresholds, decisions, audit log | Timeline, likely causes, one action from a fixed list | Accepts it as a note or rejects; decides cause and closes |
| **Situation-report drafter** | Only when an officer presses Draft with AI | The assessment's stored results | A situation report | Issues, edits or rejects it |
| **Audit assistant** | Only when an auditor presses Prepare internal audit | 20 random decisions and their evidence; asks the investigator over A2A | An internal audit draft | Signs it (it becomes control G8's record) or rejects |

Why two of them never start by themselves: the situation report goes to responders outside the system, and the internal audit is an
accountability record, so a person must choose to start them.

### 7.2 The pipeline every agent run goes through

```mermaid
flowchart TB
    TRIG[Trigger: a person, a wake rule, or another agent over A2A] --> G1
    subgraph GW["Agent gateway"]
        G1{May it run?<br/>approved version, switched on,<br/>not suspended, under the daily token cap,<br/>trust score >= 0.6 if starting by itself}
        G1 -->|no| REF[Refused with the reason]
        G1 -->|yes| G2[Open a run in the ledger<br/>issue a signed run token Ed25519]
        G2 --> G3[Verify the agent's signed card<br/>send the task over A2A]
    end
    G3 --> AGENT[Agent: its own model on GPUStack]
    AGENT <-->|read-only tool calls, each recorded| TS[Tool server]
    AGENT --> DRAFT[Draft]
    DRAFT --> G4{Claim checker:<br/>every number traced to a tool record?<br/>schema and allowed values?}
    G4 -->|refused, first time| FIX[Asked once to fix it] --> G4
    G4 -->|refused twice| FAIL[Run fails; nothing is shown or used]
    G4 -->|passes| HOLD[Draft shown to the person,<br/>labelled AI-drafted]
    HOLD --> HUM{Person}
    HUM -->|accept| USE[Report issued, note added,<br/>proposal filed or audit signed]
    HUM -->|edit| USE
    HUM -->|reject| NOUSE[Nothing changes]
    FAIL --> LEDGER[(Ledger: steps, tokens, SHA-256)]
    USE --> LEDGER
    NOUSE --> LEDGER
    LEDGER --> TRUST[Trust score and circuit breaker]
```

The safety rails around every agent:

| Rail | What it does |
|---|---|
| Release gate | A version runs live only after it passes its pre-set pass marks and two administrators release it (exceptions are written into the decision log) |
| Read-only tools | Agents can read records through the tool server; they cannot write anything |
| Claim checker | Every number in a draft must match a tool result; a refused draft is never shown |
| One retry | A refused draft gets one fix attempt, then the run fails |
| Draft until a person decides | Nothing an agent writes takes effect without a person |
| Trust score | Built from the ledger (share of drafts that passed and were accepted); below 0.6 an agent may not start by itself |
| Circuit breaker | If more than 10% of an agent's last 20 drafts (at least 5) failed the checks, it is suspended at once; resuming needs two administrators |
| Daily token cap | Each agent stops for the day at its cap |
| Ledger | Every step hash-chained, so what an agent did cannot be changed afterwards |

### 7.3 Risk identifier and risk assessor

```mermaid
sequenceDiagram
    autonumber
    participant W as Wake: new signals / approved change / Find risks
    participant GW as Gateway
    participant ID as Risk identifier
    participant AS as Risk assessor
    participant TS as Tool server
    participant RO as Risk owner
    W->>GW: start
    GW->>ID: task (A2A)
    ID->>TS: signals, register, framework, sensors
    ID-->>GW: drafts
    loop each draft that is not "not a risk"
        GW->>AS: assess (A2A, sent by the application)
        AS->>TS: evidence
        AS-->>GW: likelihood, severity, reasons
    end
    GW->>GW: claim check
    GW->>RO: proposals in the register and on To decide
    RO-->>GW: accept / reject
```

### 7.4 Compliance analyst

```mermaid
flowchart LR
    T1[Approved change of a listed kind] --> CA
    T2[A control stops being met] --> CA
    T3[Owner asks: map a framework clause] --> CA
    CA[Compliance analyst] -->|review a change| F1[Controls and articles affected]
    CA -->|explain a gap| F2[Why it fails + next action]
    CA -->|map a clause| F3[Controls that cover it, quoted word for word]
    F1 --> CHK{Checks: only controls and articles it read,<br/>quotes really in the clause,<br/>never says a control is met}
    F2 --> CHK
    F3 --> CHK
    CHK --> FIND[Analyst findings on Compliance] --> OWN{Compliance owner}
    OWN --> ACT[Corrective action]
    OWN --> CC[control_change request]
    OWN --> REJ[Rejected with a reason]
```

### 7.5 Incident investigator

```mermaid
flowchart LR
    NEW[Every new incident] --> II[Incident investigator]
    AUD[Audit assistant over A2A] --> II
    II --> R[Reads: incident, monitoring, reviews,<br/>thresholds, decisions, audit log]
    R --> D[Draft: timeline, likely causes ranked,<br/>one recommended action from a fixed list]
    D --> C{Claim check}
    C -->|passes| BOX[AI investigation box on the incident]
    C -->|fails twice| NONE[Nothing shown]
    BOX --> M{Incident manager}
    M -->|accept| NOTE[Added as a note]
    M -->|reject| X[Nothing changes]
    NOTE --> HUMAN[The manager, not the agent,<br/>records cause and fix and closes]
```

Why it does not close incidents itself: a named person owns every cause and fix; people must be able to overrule the AI (EU AI Act
Art. 14); its evaluation is weak (2 of 10 practice incidents passed, released for supervised use with a written exception); and it fails
safely, because a refused draft is never shown.

### 7.6 Situation-report drafter

```mermaid
flowchart LR
    O[Officer presses Draft with AI<br/>on an assessment] --> RD[Report drafter]
    RD --> R[Reads the stored results:<br/>alerts, coverage, model limits]
    R --> D[Draft: summary, coverage, area alerts, model and limits]
    D --> C{Every number checked}
    C --> O2{Officer}
    O2 -->|accept| EXP[Issued as an export for responders]
    O2 -->|edit| EXP
    O2 -->|reject| X[Nothing issued]
```

### 7.7 Audit assistant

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
    AA-->>GW: audit draft
    GW->>GW: claim check (run 133: 29 of 35 numbers, refused)
    AU->>GW: start again (run 135: passed)
    AU->>GW: sign
    GW->>GW: governance/records/internal_audit_...md; control G8 becomes met
```

---

## 8. What runs by itself every five minutes

The scheduler (`api/notify.py`, `run_once`, every `scheduler_interval_s` = 300 s, one process at a time):

```mermaid
flowchart TB
    TICK[Every 5 minutes] --> M[Monitoring checks: run all sensors,<br/>open incidents, circuit breaker]
    TICK --> REM[Reminders and escalations:<br/>incidents, alerts, approvals waiting too long]
    TICK --> ASG[Assign unassigned incidents]
    TICK --> RP[Risk proposals: re-scores from repeated<br/>incidents and sensor trips]
    TICK --> IDLE[Disable idle accounts]
    TICK --> RET[Delete expired uploads<br/>under the retention setting]
    TICK --> HIS[Compliance history, once a day]
    TICK --> CAC[Close corrective actions<br/>whose evidence holds again]
    TICK --> DSP[Escalate dispatched alerts<br/>nobody acknowledged]
    TICK --> REP[Remind officers of a due<br/>event situation report]
    TICK --> DEL[Deliver notifications: inbox and email]
```

Every one of these only records, reminds, proposes or enforces a rule people approved. None decides a risk, an alert or an incident.

---

## 8a. After an alert is confirmed: dispatch

```mermaid
flowchart LR
    C[Officer confirms<br/>an alert] --> D[Dispatch email to<br/>the unit's responders<br/>with a response link]
    D --> R{Acknowledged<br/>in time?}
    R -- yes --> F[Received / Team sent]
    F --> G[Damage confirmed<br/>on the ground]
    F --> N[Not as described]
    R -- no --> E[Scheduler escalates:<br/>responders one unit up<br/>and the officers]
    E --> R
    E -- after the last level --> S1[Sensor: dispatches<br/>nobody acknowledged]
    G --> P[Field precision<br/>on Monitoring]
    N --> P
    N --> S2[Sensor: false alarms]
    X[Officer retracts] --> SD[Stand down:<br/>link stops working]
```

* **Who acts:** the officer confirms; the responders answer through the link (they have no account, the link only reports, and only its SHA-256 is stored); an officer can record an answer given by phone; the scheduler escalates.
* **Settings, changed with a second administrator:** `dispatch_ack_minutes_high` (30), `dispatch_ack_minutes_medium` (120), `dispatch_max_escalations` (2), `dispatch_link_days` (7).
* **Records:** `wf.dispatches`, `wf.dispatch_events` and `wf.event_reports` can't be deleted; what was sent and a final result can't be changed.
* **An event's situation report** is built from the records and issued by an officer; the officers are reminded when an event with confirmed alerts has none from the last 24 hours.

## 9. What is true on the VM today

As of 29 December 2026.

* **Risk register:** all 20 risks are from the initial assessment. 9 proposals from the risk identifier are waiting for a risk owner
  (2 new risks, 4 new causes, 2 re-scores, 1 not a risk). Accepting some during a demo shows route 3 filling the register.
* **Compliance:** 55 of 66 controls met, 4 partly met, 6 not met, 1 not measured. EU AI Act 79%, NIST AI RMF 60%, ISO/IEC 42001 83%,
  OECD 70%, data governance 75%, Pakistan's legal setting 67%.
* **Agents:** all six released. The incident investigator is **suspended by its circuit breaker** (4 of its last 5 drafts failed the checks);
  two administrators must resume it on the Agents page before new incidents get an automatic investigation again.

What is still open, and why:

| Control | Why it is not met | What closes it |
|---|---|---|
| T4, V2, V3 | No seed repeats and no event-held-out result yet; V2 also misses AC-4a (calibration error above 0.05) | Seed runs 1 and 2 and the fold-0 run are training on the VM (about a day); their results are then written next to the approved run. AC-4a needs a better-calibrated model |
| I5 | The 90-day retention change (request #10) waits for an independent co-signature, because the approving administrator has been approving within seconds | The national auditor co-signs on Approvals, then nda.admin approves |
| H4, N4 | The 3-monthly oversight test and the 6-monthly incident drill have never been run | People run them (`governance/oversight_test_protocol.md`, `incident_procedure.md`) and record the result |
| F6 | Administrators and officers have not set up two-step sign-in | Each person sets it up with their own authenticator app |
| F7 | The demo accounts with the published password are on | Intended for the demo; set `ENVIROSENSE_DEMO_ACCOUNTS=0` for real use |
| M1, AI7 | Not enough real use yet (1 of 30 decided alerts; 3 of 10 decisions on agent drafts) | Real use |
| AI2 | Runs 134, 136 and 139 had refusal steps written after they ended (a fault fixed on 28 December) | They leave the 50-run window as new runs are made |

Fixed on 28 December 2026: the Monitoring page error (circuit-breaker import); delegated runs hashed with a decimal run id; the tool server
writing into ended runs; open placeholders in the intended-use, roles, datasheet and model-card documents; the approved run's split hash and
saved model card; source and licence of 16 early xBD test uploads; the quarterly access review of all 8 accounts.
