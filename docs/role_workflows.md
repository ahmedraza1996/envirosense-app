# EnviroSense: workflows by role, screen and module, with the governance applied

A presentation guide. It shows what each role does on each screen, which governance control applies at every step, and what the system refuses. Control IDs (I1, H1, R2…) are the ones on the **Compliance** page and in `governance/controls.json`; the full detail of each workflow is in `docs/governance_workflows.md`.

## 0. Before the demo

- **Link:** http://127.0.0.1:8766 (an SSH tunnel from the Mac to the app on the VM; start it with `ssh -f -N -L 127.0.0.1:8766:127.0.0.1:8000 EnviroSense`).
- **Accounts:** every demo account uses the password `abc12345`; they are listed on the sign-in page and one click fills the name in.

| Account | Role | Unit |
| --- | --- | --- |
| `karachi.analyst1`, `karachi.analyst2` | Analyst | Karachi district team |
| `nda.officer` (national), `sindh.officer`, `punjab.officer` | Approving officer | NDMA / Sindh / Punjab |
| `admin`, `nda.admin` | Administrator | NDMA |
| `nda.auditor` | Auditor | NDMA |

- **Units form a tree:** NDMA → Sindh → Karachi, and NDMA → Punjab. People see their own unit's work and the units below it (control E3).
- **Agents:** all agent versions are still *candidates*. To show an agent live, release the report drafter first (workflow 3.4); it takes two administrators.
- **Open incident:** one test incident is open (an "access" incident with placeholder text). Closing it as `nda.officer` is a good live demo of the incident workflow (2.5).

## 1. The governance framework in one slide

| Layer | What it is | Where it lives |
| --- | --- | --- |
| **Frameworks** (a yardstick, no certification claimed) | ISO/IEC 42001 as the management system (with 23894 for risk, 42005 for impact); NIST AI RMF 1.0 as the working loop; the EU AI Act high-risk requirements as a legal checklist; OECD AI Principles as values; DAMA-DMBOK and OCHA Data Responsibility for data; Pakistan's PECA 2016 and National AI Policy 2025 as the legal setting | `governance/frameworks.json`, Compliance page |
| **Controls** | 66 controls over 14 lifecycle stages, from training data to agents. Each has a rule, an owner, framework references and **evidence the system checks itself**: a passing test, a live database query, a required file or a dated record | `governance/controls.json`, Compliance page |
| **Policy** | Intended use (inspection triage only; not dispatch, safety, insurance or legal decisions), AI policy, roles, impact assessment, datasheet, model card, retention, incident procedure, oversight test | `governance/*.md` |
| **Gates** | Acceptance criteria fixed **before** evaluation: AC-1 to AC-8 for models, AG-1 to AG-11 for agents | `acceptance_criteria.json`, `agent_acceptance_criteria.json` |
| **Two people** | Releasing a model or agent, changing a threshold, changing a role's permissions and resuming an agent each need a second person. Confirming an alert needs a different person from the one who proposed it | `wf.approval_policy`, database rules |
| **Separation of duties** | The database refuses a role that both manages accounts and handles imagery, or that both audits and does the work being audited | `iam.permission_conflicts` |
| **Record** | A hash-chained audit log the app can only append to; a decision log; versioned thresholds; provenance on every result | `audit.log`, `gov.decisions`, `sem.thresholds` |

Three ideas to say out loud:
1. **Governance by design:** the rules are enforced in the software and the database, not only written in documents.
2. **Evidence, not claims:** the Compliance page scores each framework from controls whose evidence the system checks now. The latest self-assessment: 46 met, 9 partly met, 10 not met, 1 not measured.
3. **Honest abstention:** when the input or the model is not good enough, the system says "Not assessed: needs a person" instead of "no damage".

## 2. Who sees which screen

The menu is built from each role's permissions; the server checks the same permissions on every request (deny by default, control F4).

| Screen | Analyst | Officer | Administrator | Auditor |
| --- | :-: | :-: | :-: | :-: |
| Assessments, Events, Model check | ✓ | ✓ | – | – |
| Incidents | ✓ (report) | ✓ (handle) | ✓ (handle) | ✓ (read) |
| Monitoring | – | ✓ | ✓ | ✓ |
| Agent runs | – | ✓ | ✓ | ✓ |
| Compliance, Risk register, Data register, Decision log, Audit log | – | – | ✓ | ✓ |
| Model registry, Thresholds, Agents | – | – | ✓ | ✓ (read) |
| Approvals | – | – | ✓ | – |
| Users, Units, Roles, Access review | – | – | ✓ | – |

Why the administrator cannot see imagery and the auditor cannot do the work: separation of duties (F2), enforced by the database. Show this by signing in as `admin`: there is no Assessments screen.

## 3. Workflows by role

### 3.1 Analyst (`karachi.analyst1`): upload, check, assess, propose

| Step | Screen | What the analyst does | Governance applied | What the system refuses |
| --- | --- | --- | --- | --- |
| 1 | Assessments → **New assessment** | Picks an example (or adds their own before and after images), gives the location, hazard, date | Intended use stated in the dialog | – |
| 2 | Upload dialog, *Source and rights* | Gives the source and licence, ticks "I have the right to process these images" | **I1** rights and licence recorded with who confirmed | Upload without source, licence or the tick (400) |
| 3 | (automatic on save) | – | **I3** camera and device metadata removed (EXIF, XMP, IPTC); georeference kept; **I5** deleted after the retention period | – |
| 4 | (automatic) | – | **I2** input checks: location, resolution, capture order, overlap, blank or cloud, unusual image | A failed check makes the assessment abstain (step 6) |
| 5 | **Alignment check** | Compares the images (swipe, blink, overlay), fixes with tie points if needed, then **Looks right: run the assessment** | **I4** a person confirms the alignment before any assessment | No assessment until a person confirms |
| 6 | **Assessment result** | Reads the damage map (opacity slider), the structures, the alerts | **P1** abstention: "Not assessed: needs a person" when input fails or > 60% of structures are below 0.70 confidence; **P2** uncertain structures dashed; **P3** provenance stored: image hashes, model checkpoint hash, code commits, threshold versions; **P4** the approved model is the default; **A1** alerts are drafts | – |
| 7 | Result → alert → **Evidence** | Opens before and after crops of the alert's buildings | **H3** the time taken and whether evidence was opened are recorded | – |
| 8 | Review card | **Proposes** the alert, asks for more information, or **dismisses** it | **H1** four-eyes: only a proposal, never a confirmation; **H2** a reason is required to dismiss | Dismiss without a reason |
| 9 | Incidents → **Report an incident** | Reports anything wrong | **N1** incident register: anyone can report; it is logged and visible to the unit and the units above | The analyst cannot assess, change or close it |

Cannot do: confirm alerts, export, see other districts' work, see governance screens.

### 3.2 Approving officer (`nda.officer`): confirm, export, handle incidents

| Step | Screen | What the officer does | Governance applied | What the system refuses |
| --- | --- | --- | --- | --- |
| 1 | Assessments → result | Sees proposals from the analysts of their unit tree | **E3** own unit and below only | Other provinces' work is not visible |
| 2 | Review card | **Confirms** the proposal or **returns** it to draft with a reason | **H1** four-eyes, held by a database rule | Confirming an alert they proposed themselves; confirming without a proposal |
| 3 | Review card | **Retracts** a confirmed alert that turns out wrong | **N2** a retraction opens an incident automatically | Retracting without a reason |
| 4 | Result → export bar | Downloads GeoJSON, CSV or the **Situation report** | **E2**, **A3** every file is labelled: model version, input and model hashes, rule version, draft marker on unconfirmed alerts, and the limits text ("not for dispatch, safety or routing decisions"); **E1** only the export right may download, and each download is an audit row | Analysts and auditors cannot export (403, logged as denied) |
| 5 | **Incidents** | **Assess** (moves it to investigating, may change severity), **Add note**, **Close with cause** | Cause and resolution required to close; **N3** urgent incidents handled within 7 days; serious → supervisor within 24 h; nothing is deleted, only reopened with a note | Closing without cause and resolution |
| 6 | Result → **Draft with AI** | Asks the report drafter for a draft situation report, then accepts, edits or rejects it | **AI** every number checked against tool records; time and edit size recorded; the officer decides | Only works for a released agent version |
| 7 | **Monitoring** | Reads live precision, abstention, drift, review behaviour | **M1–M2** a crossed floor opens an incident | – |

### 3.3 Auditor (`nda.auditor`): read and verify, never take part

| Step | Screen | What the auditor does | Governance applied |
| --- | --- | --- | --- |
| 1 | **Compliance → Run checks** | Re-checks every control's evidence now; reads each framework's score from its controls | **G6**, **G8** evidence-based compliance; a report cannot claim more than the evidence shows |
| 2 | **Audit log → Verify chain** | Verifies the SHA-256 hash chain over every logged action (43 kinds, with who, role, unit and time) | **F3** the app's database account can only insert; the database refuses edits, deletes and truncation; a broken chain opens a *serious* incident |
| 3 | **Risk register** | Reads the 20 risks: likelihood × severity heat map, controls, owners, review dates | **G2**, **G7** a risk past its review date makes the control "not met" |
| 4 | **Data register**, **Decision log**, **Model registry**, **Thresholds** | Checks the lineage of data, the recorded decisions with both people, the approved model and every threshold version | **G4**, **R1–R4**, **A2** |
| 5 | Compliance → **Download technical file** | Gets the full file (intended use, scorecard, model card, controls and evidence, risks, decisions), generated from the records | EU AI Act Annex IV as a checklist |
| 6 | Compliance → **Prepare internal audit with AI** | The audit assistant drafts the quarterly audit; the auditor signs it | **G8** internal audit every 3 months; the agent drafts, a person signs |

The auditor has no imagery, no review, no export, no approvals: the database refuses any role that combines auditing with doing the work (F2).

### 3.4 Administrator (`admin`, with `nda.admin` as the second person): release, thresholds, access, risks

| Step | Screen | What the administrator does | Governance applied | What the system refuses |
| --- | --- | --- | --- | --- |
| 1 | **Model registry** | Selects a candidate, reads its scorecard against AC-1 to AC-8, **Requests approval** with a reason | **R1** release gate with criteria fixed before evaluation; a closed gate needs a written exception (≥ 20 characters) | Request without a reason; closed gate without an exception |
| 2 | **Approvals** (as `nda.admin`) | Approves or rejects (reason required) | **R2** two people; **R3** the approved file is the evaluated file (hash); **R4** the previous model stays for rollback; **G4** a decision row records both people | The requester approving their own request |
| 3 | **Thresholds** | Requests a change to a value (review confidence, alert rule, abstention, drift, rubber-stamp time…) with a reason | **A2** every value is versioned; the old value stays; every alert records the version it used | Value outside its allowed range; editing or deleting a version |
| 4 | **Agents** | Reads a version's release gate (AG-1 to AG-11), **Releases** it; a second administrator approves under Approvals. **Suspends** an agent alone; resuming needs two | **AI1** a version is fixed by the hashes of its model, prompt, tools, schema and card, and runs only once two administrators approved it; one switch turns all agents off | Releasing without a second person; a version that changed since evaluation |
| 5 | **Risk register** | Edits a risk's likelihood, severity, controls, owner, status, next review, with a reason | **G2** old and new values go to the audit log | Edit without a reason (≥ 10 characters) |
| 6 | **Users**, **Units**, **Roles** | Creates accounts in their unit tree with a role; temporary password; changes a custom role (needs a second admin) | **F1** individual accounts; **F2** the database refuses conflicting permissions | A role combining account management with imagery |
| 7 | **Access review** | Every 3 months, confirms each account is **still needed** or **disables** it | **F5** nobody reviews their own account; disabling ends sessions at once | Reviewing yourself |
| 8 | Account menu → **Two-step sign-in** | Turns on a 6-digit code for their own account | **F6** required for administrators and approving officers; 5 failed sign-ins lock the name for 5 minutes | – |

### 3.5 The system itself (automatic, no person)

| When | What happens | Control |
| --- | --- | --- |
| Every upload | Input checks; metadata stripped; abstention when input or confidence is poor | I2, I3, P1 |
| Every assessment | Provenance stored: input hashes, model checkpoint hash, code commits, threshold versions | P3 |
| Every result | Alerts raised by a versioned rule, always as drafts | A1, A2 |
| App start, Monitoring opened, Run checks | Live precision below its floor, drift, rubber-stamping, agent check failures, over-reliance on agent drafts, injected text withheld, token cap, broken audit chain → **an incident opens**, one per problem | M1, M2, N1 |
| Every action | One audit row, chained to the previous by SHA-256 | F3 |
| Agent run | Tool calls through the tool server only (read-only, allow-listed, unit-scoped); untrusted text screened by a guard model (AI5); every number checked against tool records; limits on calls, time and tokens; a failed agent never blocks the app (AI10) | AI1–AI10 |

## 4. Governance by module

| Module | Main risk it addresses | Controls | Enforced by | Record |
| --- | --- | --- | --- | --- |
| Training data | Data used outside its terms; unequal coverage | D1–D4 | Hash-checked archives; datasheet; licence recorded | `datasheet_xbd.md`, data register |
| Training | Unreproducible or unequal models | T1–T4 | Recorded configs, seeds, commits, checkpoint hashes | `runs/*/config.json`, model card |
| Evaluation | Over-claiming results | V1–V4 | Criteria fixed before evaluation; per-hazard and unseen-disaster scores | scorecard, acceptance criteria |
| Model release | A model goes live on a good feeling | R1–R4 | Release gate + two administrators in one transaction | `wf.approval_requests`, `gov.decisions` |
| Image intake | No right to use the image; personal metadata; bad input | I1–I5 | Required rights; metadata stripping; input checks; retention | `ingest.uploads`, audit |
| Prediction | Confident wrong answers | P1–P4 | Abstention; review confidence; provenance; approved-model flag | `core.assessments` |
| Area alerts | Alerts taken as instructions | A1–A3 | Drafts only; versioned rule; weak-evidence flag | `core.alerts` |
| Human review | Automation bias; one person deciding alone | H1–H4 | Four-eyes in the database; reasons and history; rubber-stamp measure; oversight test with planted false alerts (≥ 80% caught) | `wf.alert_review_events` (append-only) |
| Export | Output misused or leaked | E1–E3 | Export permission; limits text and provenance in every file; unit scope | audit `export` rows |
| Monitoring | Silent degradation after release | M1–M2 | Live floors that open incidents | Monitoring page |
| Incidents | Problems not followed up | N1–N4 | Anyone reports; a retraction opens one; urgent ones within 7 days; a rehearsed drill | `gov.incidents`, `gov.incident_events` |
| Governance | No one accountable | G1–G8 | Intended use (G1); risk register (G2); roles (G3); decision log (G4); AI policy (G5); technical file (G6); impact assessment (G7); internal audit (G8) | Compliance page |
| Every stage | Unauthorised access; no record | F1–F7 | Individual accounts; separation of duties; hash-chained log; deny-by-default routes; access review; two-step sign-in; no demo accounts in real use | `iam.*`, `audit.log` |
| Agents | Prompt injection, invented numbers, excessive agency, over-reliance | AI1–AI10 | Read-only tools; guard model; claim checker; release gate; human decision on every output | `agt.*` (frozen runs) |

## 5. Risk management

- **Classification of the system** (`impact_assessment.md`): under the EU AI Act, emergency dispatch is high-risk (Annex III 5(d)). EnviroSense excludes dispatch, but ranking areas for inspection is close to it, so it **follows the high-risk requirements as good practice**. The impact assessment also profiles the system with the OECD classification framework and lists six groups who can be harmed, each with the controls against it.
- **Risk register** (Risk register page, `gov.risks`): 20 risks by lifecycle stage. Each has a cause, **likelihood (1–5) × severity (1–5) = score**, which the database calculates itself, the controls in place and planned, an owner, a status (open, reduced, accepted, closed) and a review date. The highest: misaligned images (16), automation bias (16), unequal quality across hazards and regions (16), missed severe damage (15), output taken as an instruction (15).
- **Who:** the principal investigator identified and scored the risks; an administrator edits them with a reason (audited); the supervisor reviews quarterly.
- **Risk classified as it happens:** every structure has a confidence, every upload an unusual-image score, every alert a severity (high or medium), every incident a kind and a severity (serious → supervisor within 24 h).
- **Honest gaps:** the 1–5 scales have no written definitions, there is no risk-appetite table, scores are not split into before and after controls, and one administrator can change a score.

## 6. A 15-minute demo script

1. **`admin`** (1 min): no imagery screens. *"Separation of duties, held by the database."*
2. **`karachi.analyst1`** (4 min): New assessment → example *Santa Rosa wildfire* → show the rights tick (try to upload without it) → alignment check → result. Show the abstention banner if the model is unsure, the dashed uncertain buildings, the opacity slider. Propose one alert; dismiss another (it asks for a reason).
3. **`nda.officer`** (3 min): confirm the proposal. Then try to confirm an alert proposed by the same person: refused. Export the situation report and point at the limits text and hashes.
4. **`nda.auditor`** (3 min): Compliance → Run checks (framework scores from evidence); Audit log → Verify chain; the review you just did is in the log; Risk register heat map.
5. **`admin` + `nda.admin`** (3 min): Model registry gate; Agents → Release the report drafter → sign in as `nda.admin` → Approvals → approve. Then, as `nda.officer`, **Draft with AI** on the assessment; show the checked claims and accept with an edit.
6. **Close** (1 min): Incidents → assess and close the open test incident with a cause.

## 7. Limits to state honestly

- The frameworks are a yardstick; the EU AI Act does not apply in Pakistan and no compliance is claimed. The compliance score is a self-assessment, not an external audit.
- The audit chain lives in the same database; a database administrator could rewrite it. Keeping the latest hash outside the database is still manual.
- Monitoring runs only at start-up and when a page opens; nobody is notified outside the app.
- Only the agents are traced with OpenTelemetry; the main API is not.
- The incident investigator failed its pass marks and stays unreleased.
- The demo accounts with a published password make control F7 "not met"; they are off in real use (`ENVIROSENSE_DEMO_ACCOUNTS=0`).
