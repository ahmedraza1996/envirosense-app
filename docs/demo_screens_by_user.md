# EnviroSense: what each account does on each screen

A second way to read the demo. For each account: the screens in its left menu, in menu order, and for each screen **what you see**, **what you do**, **what you can't do** and the **governance** point. The flow-by-flow version is in `demo_user_flows.md`.

- **Link:** http://127.0.0.1:8766 · **Password for every demo account:** `abc12345`
- The menu is built from the role's permissions; the server checks the same permissions on every request, so a hidden screen is also a refused one.

**On every account, top right:**
- **Bell:** unread messages (an alert proposed or confirmed, an incident opened, an approval waiting, a reminder). Click one to open what it's about.
- **Account menu** (your name): **Change password**, **Two-step sign-in**, **Email for notifications**, **Sign out**.

| Menu entry (tabs) | Analyst | Officer | Administrator | Auditor |
| --- | :-: | :-: | :-: | :-: |
| My work (To do, Approvals) | To do | To do | ✓ | ✓, co-sign |
| Assessments, Events | ✓ | ✓ | – | – |
| Model check | – | ✓ | – | – |
| Incidents | report | report, handle | report, handle | report, read |
| Oversight (Compliance, Monitoring, Settings) | – | Monitoring | ✓ | ✓ (read) |
| Risk (Register, To decide, Signals, Policies, Sensors, Framework) | – | – | ✓ | ✓ (read) |
| Models (Registry, Training) | – | – | ✓ | ✓ (read) |
| Agents (Agents, Runs) | – | Runs | ✓ | ✓ (read) |
| Records (Decisions, Audit log, Data, Emails) | – | – | ✓ | ✓ (read) |
| People (Users, Units, Roles, Access review) | – | – | ✓ | – |

Every account lands on **My work**: what is waiting for that person now (most urgent first, each with one button to the page that handles it), and under it the few jobs the role exists for.

---

## 1. `karachi.analyst1`: Analyst, Karachi district team

Uploads images, runs assessments, and proposes or dismisses alerts. Can't confirm, export or see other districts.

**Menu:** Assessments · Events · Incidents

### My work

- **You see:** Alerts to review and alerts sent back for more information in your units; assessments still processing.
- **You do:** press the button on an item to open the page that handles it.
- **Governance:** the list counts only work this person may do, in their own units; nothing on it can be approved from here.

### Assessments
- **You see:** the list of Karachi's assessments: name, hazard, event date, status, who uploaded it, how many alerts.
- **You do:**
  - **New assessment** → pick an example or add your own before and after images → source, licence and the rights tick → **Check alignment** → **Looks right: run the assessment**.
  - Open an assessment → the damage map (the **Colour** slider fades the colours), the buildings (dashed = unsure), the alerts on the right.
  - Click an alert → look at the before and after evidence → **Propose for confirmation**, **Needs information**, or **Dismiss** with a note.
  - Click a building → its before and after crops, the model's grade and its confidence.
- **You can't:** confirm or retract an alert, export, or see another district's assessments.
- **Governance:** rights and licence required (I1); camera metadata removed (I3); input checks (I2); a person confirms alignment (I4); the system abstains when unsure (P1); alerts start as drafts (A1); proposing is not confirming (H1); a reason to dismiss (H2).

### Events
- **You see:** the disasters your unit recorded: pairs uploaded, how many are still being assessed, alerts, and how many wait for review or are confirmed.
- **You do:**
  - **New event** → name, hazard, date, place, source, licence, the rights tick → **Create event**.
  - **Add image pairs** → a ZIP with one folder per before/after pair (or a sample event) → **Upload and assess**. Every pair is assessed automatically; nothing to start.
  - Click a ready pair → review its alerts exactly as in Assessments → **Back to the event**.
- **You can't:** add pairs to another unit's event, or use a model that isn't approved.
- **Governance:** source, licence and rights recorded once for the whole event (I1); camera metadata removed from every image (I3); only the approved model runs (P4); alerts start as drafts and need a different officer (A1, H1).

### Incidents
- **You see:** incidents in your unit and the units above.
- **You do:** **Report incident** → **Kind**, **Severity**, **What happened** → submit. Then follow its status.
- **You can't:** assess, change or close an incident.
- **Governance:** anyone can report a problem; nothing is deleted (N1).

---

## 2. `karachi.analyst2`: Analyst, Karachi district team

**Same screens and rights as `karachi.analyst1`.** What to show here:
- **Assessments:** analyst 1's uploads are in the list too; the **Uploaded by** column names who did it. Open one and review the remaining alerts.
- On an alert analyst 1 proposed, there is still no **Confirm**: two analysts together still can't confirm.

---

## 3. `nda.officer`: Approving officer, National

Everything an analyst does, plus confirms other people's proposals, retracts, exports and handles incidents. Sees every unit.

**Menu:** Assessments · Events · Model check · Dispatch · Monitoring · Incidents · Agent runs

### My work

- **You see:** Alerts waiting for your confirmation (never your own), incidents assigned to you or nobody.
- **You do:** press the button on an item to open the page that handles it.
- **Governance:** the list counts only work this person may do, in their own units; nothing on it can be approved from here.

### Assessments
- **You see:** every unit's assessments (national, Punjab, Sindh, Karachi). Proposed alerts are waiting for you; the bell tells you when one arrives.
- **You do:**
  - Everything an analyst does (upload, assess, propose, dismiss).
  - On a proposed alert: **Confirm**, or **Return to draft** with a note.
  - On a confirmed alert: **Retract** with a reason; responders are told to stand down and an incident opens.
  - **Export alerts** (GeoJSON, CSV, Markdown) or **Situation report**.
  - **Draft with AI**: the report drafter writes a report; you **Accept as drafted**, **Edit, then accept** or **Reject**. (Works once the agent is released.)
- **You can't:** confirm an alert you proposed yourself.
- **Governance:** two different people per confirmed alert (H1); every export carries the model version, hashes and limits text, and is logged (E1, E2, A3); a retraction opens an incident (N2); AI numbers are checked and a person decides (AI1–AI10).

### Events
- Same as the analyst, for every unit's events.

### Model check
- **You see:** the model's result next to the xBD answer key for a test tile it was never trained on: **Agreement with xBD labels** and **Accuracy**.
- **You do:** pick a **Disaster** and a tile → see where the model is weak (for example flooding) before trusting its alerts of that kind.
- **Governance:** the people who confirm alerts can see how often the model is right; weak spots are visible, not hidden. Analysts don't get this page: their job is reviewing real events.


### Dispatch
- **You see:** every confirmed alert sent to the responders: **Waiting for acknowledgement**, **Received**, **Team sent**, **Confirmed on the ground**, **Not as described**, **Stood down**; overdue ones in red with how often they were escalated; the median time to acknowledge and the **Field precision**.
- **You do:** open a row → the timeline → **Record** what responders said by phone or radio. On an event: **Situation report** → **Issue to responders**.
- **Governance:** a confirmed alert reaches the responders with a response link; silence escalates one unit up; a retraction stands them down; field results are ground truth for live accuracy; every dispatch and report is a permanent record.

### Oversight → Monitoring
- **You see:** **Live precision**, **Abstained (30 days)**, unusual uploads, **Possible rubber stamps** (confirmations made too fast or without opening the evidence, per reviewer), open incidents.
- **You do:** check that the model and the reviewers are behaving; open any incident it raised.
- **Governance:** a crossed floor opens an incident automatically (M1, M2, H3).

### Incidents
- **You see:** incidents in your unit tree.
- **You do:** open one → **Assess** (set the severity; it moves to investigating) → **Add note** → **Close with cause** (cause and resolution required). **Reopen** if needed.
- **Governance:** every incident ends with a cause and a fix; urgent ones within 7 days; serious ones go to the supervisor within 24 hours (N3).

### Agents → Runs
- **You see:** the AI runs you can see: who asked, which agent, its steps, tool calls, checked numbers, tokens and the decision.
- **You do:** open a run to see why a draft was accepted or refused.
- **Governance:** every AI output is traceable to its inputs and to the person who decided.

---

## 4. `sindh.officer`: Approving officer, Sindh province

**Same screens and rights as `nda.officer`, limited to Sindh and Karachi.** What to show here:
- **Assessments:** Karachi's work is listed, because Karachi is under Sindh; confirm a Karachi alert.
- **Bell:** a Karachi proposal left undecided for 4 hours is sent here, the officers one unit up.

---

## 5. `punjab.officer`: Approving officer, Punjab province

**Same screens and rights as `nda.officer`, limited to Punjab.** What to show here:
- **Assessments:** the Karachi assessment is **not** in the list. Each unit sees only its own work and the units below it (E3).

---

## 6. `admin`: System administrator, National

Runs the system: people, units, roles, releases, thresholds, agents and the governance records. **No imagery or alerts** (separation of duties, F2).

**Menu:** Compliance · Model registry · Training · Thresholds · Monitoring · Incidents · Data register · Decision log · Approvals · Notifications · Audit log · Risk register · Risk triage · Signals · Policies · Sensors · Risk framework · Agents · Agent runs · Users · Units · Roles · Access review

### My work

- **You see:** Requests waiting for your approval, your own requests waiting for someone else, risk proposals and signals, accounts due for the access review, settings still at their initial value.
- **You do:** press the button on an item to open the page that handles it.
- **Governance:** the list counts only work this person may do, in their own units; nothing on it can be approved from here.

### Oversight → Compliance
- **You see:** the 66 controls, each **met**, **partly met** or **not met** with its evidence; each framework's score built from its controls.
- **You do:** **Run checks** to re-check the evidence now; click a framework or a control to see why; download the **Technical file**.
- **Governance:** compliance from evidence, not claims (G6, G8).

### Models → Registry
- **You see:** every trained model with its scores, hash and status (candidate, approved); its **Release gate** against AC-1 to AC-8.
- **You do:** **Request approval** for a candidate with a reason (a closed gate also needs a written exception).
- **You can't:** approve your own request; it goes to a second administrator.
- **Governance:** criteria fixed before evaluation; two people; the released file is the evaluated file (R1–R4).

### Oversight → Settings
- **You see:** every setting (review confidence, alert rule, abstention, drift, rubber-stamp time, reminder hours…) with its value, allowed range, version and who set it.
- **You do:** **Change** → **New value** → **Reason for the change** → **Submit change**; it waits for approval.
- **Governance:** every version kept; every alert records the version it used (A2).

### Oversight → Monitoring
- Same as the officer: the live checks and what they raised.

### Incidents
- Same as the officer: **Assess**, **Add note**, **Close with cause**. You're also notified when one opens.

### Models → Training
- **You see:** **Datasets** (with the folder layout the training script expects), **Training runs** with epoch curves and logs, and the runner's state.
- **You do:** register a dataset (server folder or archive upload), write its datasheet, **Request approval**; **Request a run** (recipe, dataset, base model, epochs); **Build from reviewed alerts**.
- **You can't:** approve your own dataset or run; train on a feedback dataset; use more than 60% of a GPU.
- **Governance:** no data and no training without a second person; a finished run is scored and becomes a candidate, never the default (A1, A2).

### Risk → Register
- **You see:** the risk matrix (likelihood by severity, coloured by the appetite bands) and per risk its origin, A.R.I.S.E. kind, component, score, controls, owner, status, next review and linked incidents.
- **You do:** **Add risk**; **Edit** a risk with a reason. Lowering a score, or accepting a high one, needs a second risk owner.
- **Governance:** risks are scored on written scales, owned and reviewed by date; every change is in the audit log (G2).

### Risk → To decide
- **You see:** **Measured gains of the risk engine**; proposals waiting, each as a qualification card (statement, evidence, beyond normal variation, whom it reaches, risks already covering it, scores).
- **You do:** **Find risks in the open signals**, **Scan** a component, **Review the initial risks against the evidence** (runs the risk identifier); **Decide** a proposal (new risk, new cause, re-score, not a risk) or **Send back**.
- **You can't:** decide a proposal you filed.
- **Governance:** agents and sensors propose, a person decides, with the same questions every time.

### Risk → Signals
- **You see:** every sensor trip, with its reading against the limit, first and last seen, and how often.
- **You do:** **Evidence**; **Propose risk** (a new risk, or a cause or new score of an existing one) or **Not a risk** with a reason; **Run sensors now**.
- **Governance:** risks are found from what the system measures.

### Risk → Policies
- **You see:** each policy (block, warn, co-sign, notify), its point (model release, export, any approval, an action, an agent tool), its condition and versions, and **When policies acted**.
- **You do:** **Change** a policy, check **What would it act on now?**, **Request approval**.
- **Governance:** a live risk, or an approver's behaviour, changes what people may do; policies change only with two people.

### Risk → Sensors · Framework
- **Sensors:** what each one measures, its limit, the kind of risk and component it points to; add, change or switch off one (an approval request).
- **Risk framework:** the A.R.I.S.E. kinds and sub-categories, the components, the 1 to 5 scales and the appetite bands, versioned; a change needs a second risk owner.
- **Governance:** how risk is found, classified and scored is configuration, not code.

### Records → Data
- **You see:** every upload's source and licence, who confirmed the right to use it, whether metadata was removed, and when it will be deleted. (Not the images themselves.)
- **Governance:** data lineage and retention (I1, I3, I5).

### Records → Decisions
- **You see:** every approved or rejected change with **Decided by** and **Approved by**: model releases, threshold changes, role changes, agent releases.
- **Governance:** each decision names both people (G4).

### My work → Approvals
- **You see:** requests waiting for a second administrator, and past ones.
- **You do:** **Approve** → **Approve and apply**, or **Reject** with a reason; **Withdraw** your own.
- **You can't:** approve a request you filed (**Not yours to decide**).
- **Governance:** four-eyes for every release and setting change, held by the database (R2).

### Records → Emails
- **You see:** **Sent emails** (to whom, when, delivered or not), **Who is told what** (the rules), **Distribution lists**.
- **You do:** **Run checks now** to run monitoring and reminders immediately; **Send a test**.
- **Governance:** alerts and escalations are themselves recorded.

### Records → Audit log
- **You see:** every action: who, role, unit, time and detail.
- **You do:** search it; **Verify chain** to check that no entry was changed.
- **Governance:** append-only, hash-chained log; a broken chain opens a serious incident (F3).

### Agents
- **You see:** the three agents: their **Agent card**, **Tools it may call**, **Prompt**, versions and **Release gate** (AG-1 to AG-11).
- **You do:** **Release** a version (a second administrator approves); **Suspend** an agent at once; **Resume** (needs two).
- **Governance:** an agent version is fixed by hashes and runs only after two approvals (AI1).

### Agents → Runs
- Same as the officer, for every run.

### People → Users
- **You see:** all accounts in your unit tree: role, unit, status, last sign-in.
- **You do:** **Add user** (username, full name, role, unit → **Create user**; a temporary password is shown once); **Edit** role or unit; **Reset password**; disable an account.
- **Governance:** individual named accounts (F1).

### People → Units
- **You see:** the organisation tree (NDMA → Sindh → Karachi, NDMA → Punjab).
- **You do:** **Add unit** → **Name**, **Reports to**.
- **Governance:** the tree decides who sees whose work (E3).

### People → Roles
- **You see:** the four built-in roles (fixed) and any custom roles with their permissions.
- **You do:** **Create role** (name, key, based on, description, permissions); change a custom role's permissions with a reason (needs a second administrator).
- **You can't:** create a role that both manages users and sees imagery, or audits and does the work.
- **Governance:** separation of duties, refused by the database (F2).

### People → Access review
- **You see:** every account with its last sign-in and last review.
- **You do:** **Still needed** or **Disable**, every 3 months.
- **You can't:** review your own account.
- **Governance:** unused access is removed on a schedule (F5).

---

## 7. `nda.admin`: System administrator, National (the second administrator)

**Same screens and rights as `admin`.** What to show here:
- **Approvals:** the request `admin` filed is waiting → **Approve** → **Approve and apply**. The **Records → Decisions** then names both administrators.

---

## 8. `nda.auditor`: Auditor, National

Reads everything about how the system is governed. Changes nothing, sees no imagery, can't export or approve.

**Menu:** Compliance · Model registry · Training · Thresholds · Monitoring · Incidents · Data register · Decision log · Approvals (co-sign only) · Notifications · Audit log · Risk register · Risk triage · Signals · Policies · Sensors · Risk framework · Agents · Agent runs

### My work

- **You see:** Requests waiting for your co-signature; under it, links to compliance, the records and the risks.
- **You do:** press the button on an item to open the page that handles it.
- **Governance:** the list counts only work this person may do, in their own units; nothing on it can be approved from here.

### Oversight → Compliance
- Same as the administrator: **Run checks**, controls with evidence, framework scores, **Technical file**.
- **Prepare internal audit with AI**: the audit assistant drafts the quarterly audit; the auditor signs. (Works once the agent is released.)
- **Governance:** internal audit every 3 months; the agent drafts, a person signs (G8).

### Models → Registry · Oversight → Settings · Agents
- **Read only:** see the approved model, every threshold version and each agent's card and release gate. No requests, changes or releases.

### Oversight → Monitoring · Incidents
- Read the live checks and the incidents (and report one). Can't assess or close incidents.

### Risk → Register · Records → Data · Records → Decisions
- Read only: the risks and their scores, the data lineage, every decision with both people.

### Risk → To decide · Signals · Policies · Sensors · Framework · Models → Training
- Read only: **Measured gains**, proposals and how they were decided, every signal, every policy and when it acted, the sensors, the framework versions, datasets and training runs.
- **Approvals → Co-sign:** when a policy asks for an auditor's co-signature (a medium model-release risk, or an approver who decides too fast), the auditor co-signs; an administrator still makes the decision.

### Records → Emails
- Every email sent and the rules; **Run checks now**.

### Records → Audit log
- Find every action from the earlier demo steps; **Verify chain**.

### Agents → Runs
- Every AI run, its steps, checks and the human decision.

**Governance for the whole role:** the auditor can't take part in the work being audited; the database refuses a role that combines the two (F2).
