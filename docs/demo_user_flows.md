# EnviroSense: screen-by-screen flows for each demo account

A demo script. For each of the eight demo accounts: what the account is for, then its flows, one screen at a time. Each flow ends with **Governance shown:** the point to say out loud.

- **Link:** http://127.0.0.1:8766 (the app on the VM, through the tunnel from the Mac).
- **Password for every demo account:** `abc12345`. The accounts are listed on the sign-in page; clicking one fills in the username.
- **To switch account:** account menu (your name, top right) → **Sign out**, then pick the next account.
- The menu on the left is built from each account's permissions, so each account sees different screens.
- **Every account lands on My work:** what is waiting for that person now, most urgent first, each with one button to the page that handles it, and under it the few jobs the role exists for. Start each account's demo there.
- **The menu is grouped by job:** My work, Assessments, Events, Model check (officers), Incidents, then Oversight, Risk, Models, Agents, Records and People. Pages that belong together are tabs at the top of one entry, written here as *Entry → Tab* (for example **Risk → To decide**).
- Each page has one line saying what you do there; **+ How this works** under it opens the detail.

---

## 1. `karachi.analyst1`: Analyst, Karachi district team

This is where a disaster starts. The analyst uploads before-and-after satellite images, confirms they have the right to use them, checks that the two pictures line up, and runs the assessment. The model marks damaged buildings and turns them into alerts. The analyst opens each alert, compares the before and after evidence, and either **proposes it for confirmation** or **dismisses it with a reason**. They can't confirm an alert themselves; an officer has to. They only see Karachi's work. They can also upload a whole disaster at once on **Events** (every image pair is assessed automatically; they only review the results) and report a problem on **Incidents**. When an officer confirms one of their alerts, the bell tells them.

### Flow 1.1: Run a damage assessment from a ready-made example

The quickest way to show the whole pipeline: every field is filled in from a real xBD disaster.

1. **Sign-in page** → click `karachi.analyst1` → **Sign in**.
2. **Assessments** (left menu) → **New assessment** (top right).
3. **New assessment dialog**, at the top → **Try an example** → pick **Santa Rosa wildfire**. The before and after images, name, disaster type, event date, location, source and licence fill in.
4. Same dialog, **Source and rights** → read the source and licence → tick **"I have the right to process these images"**.
   - To show the rule: untick it and press **Check alignment**. The upload is refused.
5. Press **Check alignment**. The images upload. Camera and device details are removed from them; the location is kept.
6. **Check the alignment screen** → compare the two images with the **Comparison** control (swipe, blink or overlay) and the **Before image opacity** slider. Read the **Input checks** box: location, resolution, dates, overlap, cloud, unusual image.
   - If the images don't line up: **Correct with tie points**, or move the before image with the arrows.
7. Press **Looks right: run the assessment**.
8. **Assessment result screen**:
   - the **damage map**: coloured buildings. Use the **Colour** slider in the legend to fade the colours and see the roofs.
   - **dashed outlines** are buildings the model is unsure about;
   - the **alerts** list on the right: areas with severe damage, each marked high or medium.
   - If the input or the model isn't good enough, a banner says **"Not assessed: needs a person"** instead of showing a result.

**Governance shown:** rights and licence recorded with who confirmed them (I1); personal metadata removed (I3); automatic input checks (I2); a person confirms the alignment before anything runs (I4); the system abstains rather than guess (P1); every alert starts as a draft (A1).

### Flow 1.2: Assess your own images

For a pair of images that isn't one of the examples.

1. **Assessments** → **New assessment**.
2. **Images** → **Choose a file** for the after image (required) and the before image (optional).
   - A **GeoTIFF** carries its own location: nothing to type.
   - A **JPEG or PNG** needs its location: paste the box (west, south, east, north), paste the `metadata.json`, or press **Pick on map** and click the two corners. **Copy from the after image** reuses the same box for the before image.
3. **Details** → name, **Disaster type**, **Event date**.
4. **Source and rights** → the **Source**, the **Licence or agreement**, and the rights tick.
5. **Check alignment** → then continue as in Flow 1.1 from step 6.

**Governance shown:** nothing is processed without a named source, a licence and a person confirming the right to use it.

### Flow 1.3: Review an alert and propose it for confirmation

1. **Assessments** → open the assessment from Flow 1.1.
2. **Result screen** → click an alert in the list on the right. The map zooms to it.
3. **Alert card** → open the evidence: the **Before image** and after image of the damaged buildings, the number of severe structures, the area covered and the location.
4. Press **Propose for confirmation**. The alert moves from *draft* to *proposed*.
5. The officers for Karachi (`nda.officer` and `sindh.officer`) are notified: a bell message, and an email.

**Governance shown:** the analyst can only propose; confirming needs a second person (H1). How long they took and whether they opened the evidence are recorded (H3).

### Flow 1.4: Dismiss a false alert

1. **Result screen** → click another alert.
2. **Alert card** → press **Dismiss** without writing anything: it is refused.
3. Type a reason in **Note (required to dismiss or retract)**, for example "cloud shadow, roofs intact in the after image" → **Dismiss**.
4. **Needs information** is the third choice: it asks for more evidence instead of deciding.

**Governance shown:** every decision needs a reason, and the alert keeps its full history (H2).

### Flow 1.5: Report an incident

1. **Incidents** (left menu) → **Report incident**.
2. Fill in **Kind** (for example "model": a wrong result), **Severity** and **What happened**.
3. Submit. The incident appears in the list as **Open**, and the incident managers are notified.
4. Open it: the analyst can read it, but can't **Assess** or **Close** it.

**Governance shown:** anyone can report a problem; only an officer or administrator handles it; nothing is ever deleted (N1).

### Flow 1.6: Upload a whole event and review what the model found

1. **Events** (left menu) → **New event** → name (for example "Hurricane Michael (xBD sample)"), hazard, date, place, source, licence, tick **My unit has the right to process this imagery** → **Create event**. To try it, the form can be filled from a sample event.
2. **Add image pairs** opens by itself → choose a ZIP (one folder per pair, see "How to lay out the ZIP") or **Or use a sample event on the server** → **Upload and assess**.
3. The event page shows **Pairs assessed 0 of 6** and each pair **Queued**, then **Assessing**, then **Ready**. Nothing has to be started: the approved model assesses every pair in the background.
4. Click a ready pair → the same map and alerts as any assessment → **Propose for confirmation**, **Needs information** or **Dismiss** with a note → **Back to the event**. The event's **To review**, **Proposed** and **Confirmed** counts follow.

**Governance shown:** the event's source, licence and rights confirmation are recorded once and travel with every pair (I1); camera metadata is removed from every image (I3); only the approved model runs (P4); every alert is still a draft that a different officer confirms (A1, H1); the event and each pair are in the audit log.

### Flow 1.7: Notifications

1. The **bell** (top right) shows a red count of unread messages. Click it to see them, for example "Alert confirmed" after an officer confirms one of yours.
2. Account menu → **Email for notifications** → enter or change your email → **Save** → **Send a test**.

**Governance shown:** decisions reach the people who need to act on them, and every message is recorded.

---

## 2. `karachi.analyst2`: Analyst, Karachi district team

The same role and rights as analyst 1, in the same team. Use it to show two analysts working side by side: both see Karachi's uploads, and either can review the other's alerts. Like analyst 1, they can propose or dismiss but never confirm.

### Flow 2.1: Pick up a colleague's assessment

1. Sign in as `karachi.analyst2` → **Assessments**.
2. The list shows the assessment `karachi.analyst1` uploaded; the **Uploaded by** column names them.
3. Open it → click a draft alert → open the evidence → **Propose for confirmation** or **Dismiss** with a note.
4. Open an alert that analyst 1 already handled: its history shows who did what, and when.

**Governance shown:** the work belongs to the team (unit), not to one person, and every step has a name on it (E3, H2).

### Flow 2.2: Show that an analyst can't confirm

1. Open an alert that analyst 1 proposed.
2. The card offers no **Confirm** button: only an officer has the confirm permission.

**Governance shown:** separation of duties: the person doing the work can't also approve it (H1).

---

## 3. `nda.officer`: Approving officer, National

The person who signs off. When an analyst proposes an alert, the bell rings for this officer. They open it, check the evidence, and **Confirm** it or **Return it to draft**. On confirmation, the responders are emailed the location, the damaged area, the number of buildings and the limits of use. The system refuses if the person who proposed the alert tries to confirm it. As the national officer, they see every unit's work: national, Punjab, Sindh and Karachi. They can also export a **Situation report**, ask the AI for a report draft with **Draft with AI** (once an administrator has released the agent), retract a confirmed alert, handle incidents, and watch **Oversight → Monitoring**.

### Flow 3.1: Confirm a proposed alert

1. Sign in as `nda.officer`. The **bell** shows "Alert proposed". Click the message: it opens the assessment.
2. **Result screen** → click the proposed alert → open the before and after evidence.
3. Press **Confirm**.
4. The alert becomes *confirmed*. The **National responders** list is emailed the location, the damaged area, the number of buildings and the limits of use. The analyst who proposed it gets a bell message.

**Governance shown:** two different people for every alert that leaves the system (H1); the message always carries the limits ("not for dispatch, safety or routing decisions").

### Flow 3.2: Send an alert back

1. Click another proposed alert → write a note → **Return to draft**.
2. The alert is a draft again, and the analyst is told why.

**Governance shown:** the officer can disagree, and the reason is recorded.

### Flow 3.3: Retract a confirmed alert

1. Click a confirmed alert → write a reason → **Retract**.
2. The responders are emailed to stand down, and an **incident opens automatically**.

**Governance shown:** a mistake that already went out is corrected in the open and followed up (N2).

### Flow 3.4: Export for responders

1. **Result screen** → **Export alerts** → **GeoJSON**, **CSV** or **Markdown**; or **Situation report**.
2. Open the file: every export carries the model version, the input and model hashes, the rule version, a draft marker on unconfirmed alerts, and the limits text.

**Governance shown:** only the export permission may download (analysts and auditors can't), and every download is an audit-log entry (E1, E2, A3).

### Flow 3.5: Draft the situation report with AI

Needs the report drafter released first (Flow 6.3 and 7.1).

1. **Result screen** → **Draft with AI** (top of the right-hand panel).
2. The report drafter writes a report using Qwen on GPUStack. Every number in it is checked against the app's records; a number that doesn't match is refused.
3. Read it, then choose **Accept as drafted**, **Edit, then accept** (then **Accept my edited version**), or **Reject** with a reason.

**Governance shown:** the AI drafts, the person decides. The draft, the checks, the decision and the time taken are all recorded (AI1–AI10).

### Flow 3.6: Handle an incident

1. **Incidents** → open an **Open** incident.
2. **Assess** → set **Severity after assessment** → the incident moves to *investigating*.
3. **Add note** to record what was found.
4. **Close with cause** → fill **Cause** and **Resolution** (both required) → save. **Reopen** brings it back with a note.

**Governance shown:** every incident ends with a cause and a fix; urgent ones within 7 days, serious ones go to the supervisor within 24 hours (N3).

### Flow 3.7: Watch the model in use

1. **Oversight → Monitoring** (left menu) → **Live precision**, **Abstained (30 days)**, unusual uploads and **Possible rubber stamps**.
2. **Possible rubber stamps** lists confirmations made in under a few seconds or without opening the evidence, per reviewer. When at least 10 confirmations are measured and more than half look like this, an incident opens.

**Governance shown:** the system watches its own use after release, including over-trusting reviewers (M1, M2, H3).

### Flow 3.8: After confirming: the responders, their answer, and escalation

1. Confirm a proposed alert (Flow 3.1). The unit's responders (Records → Emails, distribution list "responders") get an email with the place, coordinates, a map link, the damage, what is nearby, the time to acknowledge by, and a **report back** link. Responders need no account.
2. **Dispatch** (left menu) shows the alert as **Waiting for acknowledgement**.
3. Open the link from the email (on a demo, from the outbox file in `runs/outbox/`): a one-page form with the before/after crop → enter a name such as "Rescue 1122 Korangi" → **Received**, later **Team sent**, then **Damage confirmed on the ground** or **Not as described on the ground** (a note is required). The officers get an in-app notice at each answer.
4. Back on **Dispatch**: the status, the minutes to acknowledge, and the timeline (who said what, through the link or recorded by an officer). An answer given by phone: open the row → **Record**.
5. Nobody answers: after 30 minutes (high) or 2 hours (medium) the scheduler sends it again to the responders one unit up and to the officers, at most twice. Still nobody: the sensor "Dispatched alerts nobody acknowledged" raises a risk signal.
6. Retract the alert instead: the responders are told to stand down, and the link stops taking answers.
7. On an event: **Situation report** → the report built from the records (every confirmed alert with its place and the responders' status) → **Issue to responders**. Without one in 24 hours, the officers are reminded.

**Governance shown:** a decision reaches the people who act on it, and silence escalates; the link can only report, never approve, and only its hash is stored; field results are ground truth, giving the **Field precision** on Monitoring and feeding the false-alarm sensor; dispatches, their timelines and issued reports can't be changed or deleted.

---

## 4. `sindh.officer`: Approving officer, Sindh province

The same rights as the national officer, but only for Sindh and the units below it, which includes Karachi. They can confirm Karachi's alerts, and they're also the officer a waiting proposal escalates to if nobody acts on it in time. Use this account to show that access follows the organisation chart: a provincial officer manages their own province and nothing else.

### Flow 4.1: Confirm a Karachi alert as the provincial officer

1. Sign in as `sindh.officer` → **Assessments**: Karachi's assessments are listed, because Karachi is under Sindh.
2. Open one → click a proposed alert → **Confirm** (as in Flow 3.1).

**Governance shown:** access follows the organisation tree (E3).

### Flow 4.2: Receive an escalation

1. When a Karachi proposal waits more than 4 hours without a decision, the scheduler sends it to the officers one unit up: Sindh.
2. **Bell** → the reminder → open the assessment and decide.

**Governance shown:** nothing waits forever; the deadlines are versioned settings on **Oversight → Settings**, not hidden in code.

---

## 5. `punjab.officer`: Approving officer, Punjab province

The same role, for Punjab. Its point in the demo is what it **can't** see: sign in after the Karachi upload and the assessment list doesn't show it, because Karachi isn't in Punjab. This is the clearest way to show that each team sees only its own area.

### Flow 5.1: Show what a provincial officer can't see

1. Sign in as `punjab.officer` → **Assessments**.
2. The Karachi assessment isn't in the list.

**Governance shown:** each unit sees only its own work and the units below it, enforced by the server, not just hidden in the menu (E3, F4).

---

## 6. `admin`: System administrator, National

Runs the system, but has **no access to imagery or alerts**. That separation of duties is enforced by the database. The administrator manages people, units, roles and the access review; files changes that need a second person (approving a new model version, changing a threshold, releasing an AI agent); watches the governance screens; and runs, suspends and inspects the agents.

### Flow 6.1: Show what the administrator can't see

1. Sign in as `admin`. The menu has no **Assessments**, **Events** or **Model check**.

**Governance shown:** the person who controls accounts can't see or touch the imagery (F2).

### Flow 6.2: Add a team and a person

1. **People → Units** → **Add unit** → **Name** "Hyderabad team", **Reports to** "Sindh" → save.
2. **People → Users** → **Add user** → **Username**, **Full name**, **Role** "Analyst", **Unit** "Hyderabad team" → **Create user**.
3. The **Temporary password** is shown once. The new person must choose their own password at first sign-in.
4. Same page: search the user, **Edit** to change role or unit, **Reset password**, or untick **Account is active** to disable them.

**Governance shown:** individual named accounts only (F1); a new person starts with only their unit's work.

### Flow 6.3: Create a custom role

1. **People → Roles** → **Create role** → **Name**, **Key**, **Based on** (an existing role, or **Nothing (start empty)**), **Description** → tick the permissions → **Create role**.
2. Try a role that both manages users and sees imagery: the message "A role cannot hold both…" refuses it.
3. To change a custom role's permissions later: **Set the permissions of role …** → **Reason for the change** → **Submit change**. It waits on **My work → Approvals** for `nda.admin`.

**Governance shown:** the four built-in roles are fixed; conflicting permissions are refused by the database (F2); permission changes need a second administrator.

### Flow 6.4: Request a model release

1. **Models → Registry** → select a candidate → read its **Release gate**: each criterion, its pass mark and the measured value.
2. **Request approval** → **Reason (required)** → submit. If the gate is closed, a **Written exception** of at least 20 characters is also required.
3. The request waits on **My work → Approvals** for a second administrator. `nda.admin` is notified.

**Governance shown:** a model goes live only against criteria fixed before evaluation, and only with two people (R1, R2).

### Flow 6.5: Change a threshold

1. **Oversight → Settings** → pick a setting (for example the precision floor or the reminder hours) → **Change**.
2. **New value** (must be inside its allowed range) → **Reason for the change** → **Submit change**.
3. It waits on **My work → Approvals**. The old value stays in the history; every alert records which version it used.

**Governance shown:** no setting is changed quietly; every version is kept (A2).

### Flow 6.6: Release or suspend an AI agent

1. **Agents** → **Report drafter** → read its **Agent card**, **Tools it may call**, **Prompt** and **Release gate**.
2. **Release …** → reason → submit. The message says "Release filed: a second administrator…".
3. **Suspend** stops an agent at once, by one person. **Resume** needs two.

**Governance shown:** an agent version is fixed by the hashes of its model, prompt and tools, and runs only after two administrators approve it (AI1).

### Flow 6.7: Quarterly access review

1. **People → Access review** → for each account: **Still needed** or **Disable**.
2. Try to review your own account: it's refused ("someone else must review your own account").

**Governance shown:** unused access is removed on a schedule (F5).

### Flow 6.8: Edit a risk

1. **Risk → Register** → click a risk → **Edit** → change **Likelihood (1 to 5)**, **Severity (1 to 5)**, **Owner**, **Status** or **Next review** → **Reason** (required) → **Save**.
2. The score (likelihood × severity) is calculated by the database; the old and new values go to the audit log.

**Governance shown:** risks are owned, scored and reviewed by date (G2).

### Flow 6.9: Add a sensor that finds a new kind of risk

Risks are found while the system runs, not only written by hand: a sensor watches part of the system, and what it watches is configuration.

1. **Risk → Sensors** → **Add sensor**. Name: "Approval decided in under 30 seconds". What it watches: **An event in the audit log** → **An approval request was decided**.
2. **Add a condition**: `seconds_to_decide` under `30`. Kind: **Regulatory**, **Cannot prove human oversight**. Component: **My work → Approvals**.
3. Read the **In plain words** line, press **Test this rule** (it records nothing), give a reason → **Request approval**.
4. Sign in as `nda.admin` → **My work → Approvals** → approve the sensor. Only now does it run.
5. Stage a quick approval (one administrator requests a threshold change, the other approves it within half a minute), then **Risk → Signals** → **Run sensors now**.
6. A **medium Regulatory signal** appears with its evidence: the audit entry, who asked, who approved, how many seconds it took.

**Governance shown:** what counts as a risk is configuration a second risk owner approves (no code change); every trip is evidence from the hash-chained audit log.

### Flow 6.10: Turn a signal into a risk, or dismiss it

1. **Risk → Signals** → open signal → **Evidence**.
2. **Propose risk** → write the risk ("Because of …, … may happen, leading to …"), choose likelihood and severity (the score band and what it requires show at once) → **File the proposal**. Or **Not a risk** with a reason.
3. **Risk → Register** → the proposal waits under **Proposals waiting for a risk owner**, marked "from signal #N". You cannot accept your own proposal: `nda.admin` accepts it, and the risk enters the register with its A.R.I.S.E. category and component.

**Governance shown:** a signal becomes a risk only by a person's decision, decided by a second risk owner; a dismissal keeps its reason.

### Flow 6.11: Change the risk framework

1. **Risk → Framework**: the A.R.I.S.E. kinds of risk with their sub-categories, the components, the 1 to 5 scales and the appetite bands, with how many risks and sensors use each.
2. **Propose a change** → for example add a component, or move the medium band to start at 6 → reason → **Request approval**.
3. `nda.admin` approves it; the **Versions** table shows version 2, and the risk matrix and its legend follow the new bands. Removing a category a sensor still uses is refused.

**Governance shown:** how risk is classified and scored is versioned configuration, never edited in place.

### Flow 6.12: Let the AI agents find risks, and triage what they propose

The risk identifier agent reads the open signals, the register and the framework, asks the risk assessor agent for scores over A2A, and drafts proposals. It runs by itself on new signals and after approved changes (once two administrators have released it), or on request.

1. **Risk → To decide** → **Find risks in the open signals** (or choose a component → **Scan**). The agent run opens on **Agents → Runs**: every tool call, the delegated assessor run, every number checked against the records.
2. Back on **Risk → To decide**, each proposal is a **qualification card**: the risk ("Because …, … may happen, leading to …"), the evidence, beyond normal variation?, whom the harm reaches, risks already covering it, the identifier's and the assessor's scores, links.
3. **Decide** → choose **Add a new risk**, **Add a cause to an existing risk**, **Re-score an existing risk** or **Not a risk**, adjust the fields, add a note → **Decide**. Or **Send back** with a reason: the signals reopen.
4. **Risk → Register** → the new risk shows origin "agent", its A.R.I.S.E. kind, component and links.

**Governance shown:** an AI agent finds and argues for risks with checked evidence; it can never write to the register. A person decides each proposal, and never one they filed themselves.

### Flow 6.13: Configure an agent in the registry

1. **Agents** → an agent's card → **Configuration**: which skills are on, what starts it without a person, its limits.
2. **Change** → for example switch off **Scan a component**, or wake the identifier only on high signals → reason → **Request approval**.
3. `nda.admin` approves it on **My work → Approvals** (worded "Change the configuration of agent …" with the list of changes). A switched-off skill is then refused, and the decision log has the entry.

**Governance shown:** what an agent may do is configuration with two-person control; raising its limits or changing its instructions is a new version that must be evaluated and released.

### Flow 6.14: A live risk blocks a model release (policies)

1. **Risk → Register** → **Add risk**: kind **Algorithm**, likelihood 4, severity 4 (High), and name the model in the text, for example "Because `unet_paired_ext` was trained on few flood tiles, it may miss flooded buildings". A second risk owner accepts it.
2. **Models → Registry** → ask to make `unet_paired_ext` the default. It is refused: "Refused by policy ‘No model release while a high Algorithm risk names the model’ … R…".
3. **Risk → Policies** → **When policies acted** shows the block with the risk behind it; **Records → Audit log** has `policy_blocked`.
4. Re-score the risk to Medium in triage (or close it) and ask again: now the release goes through, and while a medium model-release risk is open the request asks for an auditor's **co-signature**: sign in as `nda.auditor` → **My work → Approvals** → **Co-sign**, then `nda.admin` approves.
5. **Risk → Policies** → **Change** a policy (for example make the export warning a block) → **What would it act on now?** → reason → **Request approval**; a second risk owner approves it.

**Governance shown:** risk is not just recorded, it changes what people may do: block, warn or co-sign, configured as versioned policies with two-person control, every action recorded. Agents earn their autonomy through a trust score.

---

### Flow 6.15: Bring in training data and train a model (two people)

1. **Models → Training** → **Datasets**: read **How to organise a dataset** (the folder layout the training script reads; also in `app/docs/training_data.md`).
2. **Register dataset**: a folder inside `data/` on the server (for example `data/xbd`) or **Upload an archive** (.zip / .tar.gz). The files are checked against the layout and fingerprinted (manifest).
3. **Write datasheet** (composition, collection, uses, limits), then **Request approval**. Sign in as `nda.admin` → **My work → Approvals** → approve. The person who registered it cannot.
4. **Training runs** → **Request a run**: recipe *Siamese U-Net*, the approved dataset, base run `S_r34_paired_mis`, **Epochs** 2, **Steps per epoch** 300 (a short run on a subset). `nda.admin` approves.
5. The **runner** starts it when a GPU has room (at most 60% of one); open the run for its epoch curves and log. When it finishes it is scored on test and hold and appears in the **Models → Registry** as a candidate; releasing it is a separate two-person approval.
6. **Build from reviewed alerts** exports every confirmed, dismissed or retracted alert as a feedback dataset: for checking the model, refused for training.

**Governance shown:** no data and no training without a second person; the data's rights and datasheet travel with the approval; a changed file takes a dataset out of use; training is capped and logged; the training sensors watch for a failed run, a validation drop or a weak candidate.

### Flow 6.16: Handle the live signals (weak candidate, disk space)

The VM already has real signals the sensors raised by themselves: **Weak candidate** (the 2-epoch demo model scores 0.598 against the approved model's 0.625) and **Disk low** (the server's disk is over 90% full).

1. **Risk → Signals** → each open signal shows the sensor, the reading against its limit, when it was first and last seen and how often.
2. On **Weak candidate**: **Evidence** shows the readings; **Propose risk** → a new risk (kind **Algorithm**, component **Model release**) with its statement ("Because a newly trained model can score below the approved one, it may be released by mistake, leading to worse alerts") and owner → **File the proposal**.
3. Sign in as `nda.admin` → **Risk → To decide** → the proposal's qualification card → **Decide** → **Add a new risk** (or **Add a cause** to an existing model-release risk) → note → **Decide**. `admin` cannot decide it, because `admin` filed it.
4. **Risk → Register** → the new risk shows origin "signal" and links back to the signal. **Disk low** can be handled the same way as an Infrastructure risk, or closed with **Not a risk** and a reason.

**Governance shown:** risks come from what the system measures, not only from a list written at design time; the person who raises a risk never decides it.

### Flow 6.17: Let the agents find risks, live

Needs the risk identifier and risk assessor released (Flows 6.6 and 7.1, once for each agent).

1. **Risk → To decide** → **Find risks in the open signals**. The run opens on **Agents → Runs**: the tools the identifier called, the risk assessor run it asked over A2A (the application always asks it, even if the model forgets), and every number checked against the records.
2. When its checks pass, its proposals appear in triage with both agents' scores. Decide one as in Flow 6.16.

**Governance shown:** AI agents look for risks and argue them with checked evidence; they cannot write to the register, and a person decides every proposal.

### Flow 6.18: Review the hand-written risks against the evidence

The 20 risks of the initial assessment were written by hand at design time. The risk identifier re-checks them, six at a time.

1. **Risk → To decide** → **Review the initial risks against the evidence (R01 … R06)**. Next to it: how many of the 20 were reviewed in the last 30 days.
2. The identifier reads each risk and the evidence that bears on it (its sensors, incidents, live precision, drift). A risk the evidence still supports gets nothing; one it no longer supports gets a **re-score** proposal in triage.
3. Press again for the next six. A risk owner decides each proposal.

**Governance shown:** the design-time list is not taken on trust; it is tested against what the system has measured since.

### Flow 6.19: Risks re-scored from how often their sensors trip

Nothing to press: every 5 minutes the scheduler checks each risk's sensors (the sensors behind the proposals people accepted for it).

1. A risk whose sensors tripped **3 times in 30 days** gets a proposal to **raise** its likelihood; one whose sensors were quiet for **90 days**, with nobody changing it, gets a proposal to **lower** it. Both limits are on **Oversight → Settings** (`risk_rescore_trips`, `risk_quiet_days`) and change only with a second administrator.
2. The proposals appear in **Risk → To decide** from "system (risk watch)"; a risk owner accepts or rejects each.

**Governance shown:** key risk indicators keep the register current; the system proposes, a person decides.

### Flow 6.20: Policies that tell, close and watch behaviour

1. **Risk → Policies** → the four new kinds, each with **What would it act on now?**:
   - **Notify**: a training run requested while a medium Algorithm risk on training is open goes ahead, and the risk owners are told (bell and email).
   - **Close an action**: uploads pause while a high Infrastructure risk on image intake is live (for example storage failing). Sign-in, approvals, governance and notifications can never be closed, so no policy can lock out the administrators.
   - **Agent tools**: the tools that read people's decisions close for every agent while a high Security risk on the agents is live.
   - **Approver behaviour**: an approver who decided at least 5 requests in 30 days, most of them within 30 seconds of filing, needs an auditor's co-signature on the next one.
2. To show the last one live: as `nda.admin`, approve five quick requests (for example threshold changes `admin` files), each within 30 seconds. The sixth says it waits for a co-signature; sign in as `nda.auditor` → **My work → Approvals** → **Co-sign**, then `nda.admin` approves.
3. **Risk → Policies** → **When policies acted** lists every block, warning, co-signature and notice, with the risk or behaviour behind it.

**Governance shown:** governance reacts to risk and to how people behave, not only to who they are; every policy is versioned and changed by two people.

### Flow 6.21: Compliance shows what needs action

1. **Oversight → Compliance** opens on **Needs attention**: each control that is not met, what is wrong in words, the next action and its owner. Example: *D2, "The datasheet still says [to confirm]" → "Confirm the xBD licence terms and fill in section 6 of the datasheet".*
2. One line lists the controls that only wait for real use (live precision, drift); another counts the controls proven only by a document.
3. **Show all 66** opens the full rulebook with search; each control reads "Checked now: …", "Automated test: …" or "Document …: dated …, no open placeholders".

**Governance shown:** evidence checked now, in plain words; a document only counts when it is dated, reviewed and has no open placeholders.

### Flow 6.22: Change the rulebook with a second owner

1. Open a control → **Propose a change** (or **Add a control** above the full list). Change the rule, the owner, the framework articles (`eu: Art. 12, Art. 14`) or the evidence; give the reason → **Send for approval**.
2. Sign in as `nda.admin` → **My work → Approvals** → the request reads "Set control …" → **Approve**.
3. Back on Compliance: the facts line shows the new **rulebook version**; **Records → Decisions** has the entry; the articles the control links to are re-scored at once.

**Governance shown:** the frameworks, controls and their mapping are data changed by approval, not files edited by a developer; each day's status is kept.

### Flow 6.23: The compliance analyst (AI) proposes, a person decides

1. **Map a framework clause**: pick EU AI Act, Art. 12, paste the clause → **Map with AI**. The analyst returns which controls cover it, each with the clause's own words, and what nothing covers.
2. On a control that is not met → **Explain with AI**: the analyst explains what is wrong and drafts the corrective action with its owner.
3. After any approved change (a threshold, a sensor, a model, a control), the analyst reviews it by itself, once released.
4. Its findings appear under **Analyst findings** on Compliance. Its checks refuse any control or article it did not read, a quote that is not the clause's words, and any finding that says a control is met: only evidence decides that.

**Governance shown:** AI keeps the mapping current and finds gaps; it never decides compliance and never changes the rulebook. It is released, like every agent, only by two administrators against pass marks written first (CA-1 to CA-3).

### Flow 6.24: Findings become decisions and corrective actions

1. Under **Analyst findings**, decide each one: **Open action** (a corrective action on its control, with owner and due date), **Accept** (a mapping becomes a control change that a second owner approves), or **Reject** with a reason.
2. **Corrective actions** lists what is open, its owner and its due date; **My work** shows them to compliance owners, red when overdue.
3. An action closes **by itself** when its control is met again (the evidence is the proof), or a person marks it done with a note.
4. Two sensors watch compliance: **a control stopped being met** and **a corrective action is overdue**. Each raises a risk signal on **Risk → Signals**, so compliance gaps also reach the risk register.

**Governance shown:** compliance gaps are owned, dated and closed by evidence; a lapse in compliance is also a risk.

### Flow 6.25: Measured gains of compliance as a service

**Oversight → Compliance → Measured gains**, read live from the records: controls proven live (38 of 66, against 29 before; document-only from 9 to 3), the share of analyst findings people accepted, gaps confirmed, hours from an approved change to its review, hours from a finding to a decision, corrective actions open, closed by evidence or overdue, days to close, and tokens per useful finding.

**Governance shown:** the compliance layer has to show it helps, not only add process; no target is set before enough real use.

---

### Flow 6.26: Agent studio: adopt, change or add an agent

1. **Agents** → click an agent → **Definition**: who wrote its text, who approved it, its history. The built-in agents say "drafted with an AI
   assistant": read the text, then **Adopt as written** or **Edit the definition** (name, description, prompt, tools from the read-only
   catalogue, limits, reason) → filed for a second administrator.
2. Sign in as `nda.admin` → **Approvals** → read the definition → **Approve**. The new definition becomes a candidate version; the released
   version keeps running until the new one is evaluated and released.
3. **New agent** → key, name, description, prompt, tools, who may ask it, 3 to 10 practice questions and a pass mark → filed → approved by
   `nda.admin` → **Evaluate the newest version** (asks every practice question) → **Release** (two administrators) → people with its permission
   use **Ask**; each answer is a checked draft they accept, edit or reject.

**Governance shown:** a named person writes and a second person approves every agent's text, prompt and tools; AI-drafted text is labelled
until adopted; pass marks are fixed before the evaluation; nothing runs before release; tools stay read-only.

## 7. `nda.admin`: System administrator, National (the second administrator)

The second administrator, and the four-eyes rule in action. Whatever `admin` files arrives here as **Approval needed**, in the bell and by email. They open **My work → Approvals** and approve or reject it. The database refuses if the person who filed a request tries to approve it, so a release, a threshold change or a role change always takes two different people. Otherwise it has the same rights as `admin`.

### Flow 7.1: Approve a request

1. Sign in as `nda.admin`. **Bell** → "Approval needed".
2. **My work → Approvals** → the request is listed as **Waiting**, with who asked and why → **Approve** → optional **Note** → **Approve and apply**.
3. The change takes effect; a decision record names both people.

**Governance shown:** two people for every release and setting change (R2, G4).

### Flow 7.2: Show that you can't approve your own request

1. As `admin`, open **My work → Approvals**: your own waiting request shows **Not yours to decide**.
2. You can only **Withdraw** it.

**Governance shown:** the rule is held by the database, not only by the screen.

### Flow 7.3: Reject a request

1. **My work → Approvals** → **Reject** → **Reason (required)** → confirm.
2. The requester is told, and nothing changes.

**Governance shown:** a rejection is recorded with its reason, just like an approval.

---

## 8. `nda.auditor`: Auditor, National

The independent checker. Can read everything about how the system is governed, but can't change anything or see imagery. Use it last, to show that everything the other accounts did was recorded.

### Flow 8.1: Check compliance from evidence

1. Sign in as `nda.auditor` → **Oversight → Compliance** → **Run checks**.
2. Each of the 66 controls shows **met**, **partly met** or **not met**, with its evidence: a test, a live database check, a document or a dated record.
3. Click a framework (EU AI Act, NIST AI RMF, ISO/IEC 42001…) to see the controls that carry it.
4. **Technical file** downloads the full file, generated from the records.

**Governance shown:** compliance is measured from evidence the system checks now, not claimed (G6, G8).

### Flow 8.2: Verify the audit log

1. **Records → Audit log** → find the review, confirmation and approval from the earlier flows, each with who, role, unit and time.
2. **Verify chain** → the hash chain is intact. A broken chain would show **Chain broken** and open a serious incident.

**Governance shown:** a record nobody can edit or delete, not even the app itself (F3).

### Flow 8.3: Review the registers

1. **Risk → Register** → the risk matrix (likelihood across, severity up, coloured by the appetite bands), each risk's origin (initial, signal, agent, person, system), controls, owner and next review.
2. **Records → Data** → each upload's **Source and licence**, **Right confirmed by**, **Metadata removed** and **Delete after**.
3. **Records → Decisions** → every approval with **Decided by** and **Approved by**.
4. **Models → Registry** and **Oversight → Settings** → the approved model and every threshold version.

**Governance shown:** risks, data, decisions and settings are all on the record (G2, G4, R1, A2).

### Flow 8.4: Review AI agent runs

1. **Agents → Runs** → open a run → its steps, the tools called, the **Numbers checked**, the tokens and the person's decision.

**Governance shown:** every AI output can be traced to its inputs and to the person who accepted it.

### Flow 8.5: Check notifications and run monitoring

1. **Records → Emails** → **Sent emails**: every email, to whom and when. **Who is told what** lists the rules.
2. **Run checks now** forces the monitoring check; any problem found opens an incident and notifies its managers.

**Governance shown:** the alerts and escalations are themselves recorded and can be checked.

### Flow 8.6: Prepare the internal audit with AI

Needs the audit assistant released first (as in Flow 6.6 and 7.1).

1. **Oversight → Compliance** → **Prepare internal audit with AI**.
2. The audit assistant drafts the quarterly audit from the controls and records; the auditor reads it and signs.

**Governance shown:** internal audit every 3 months; the agent drafts, a person signs (G8).

### Flow 8.7: Read the risk engine and its measured gains

1. **Risk → To decide** → **Measured gains of the risk engine**: risks found beyond the initial 20, signals and how many became proposals, share of proposals accepted, hours from a signal to a decision, how often a policy acted, tokens per accepted agent proposal. All read live from the records.
2. **Risk → Signals**, **Risk → Sensors**, **Risk → Policies** and **Risk → Framework**: read only. Each sensor shows what it measures, its limit and when it last tripped; each policy its versions and every time it acted.
3. **My work → Approvals** → **Co-sign** a request a policy sent for an auditor's co-signature (Flow 6.20).

**Governance shown:** whether the governance layer earns its cost is measured, not claimed; the auditor can co-sign but never decide alone.

---

## Suggested demo order (about 15 minutes)

1. `admin`: no imagery screens (Flow 6.1).
2. `karachi.analyst1`: example assessment, propose one alert, dismiss one (Flows 1.1, 1.3, 1.4).
3. `punjab.officer`: can't see it (Flow 5.1).
4. `nda.officer`: confirm, export (Flows 3.1, 3.4).
5. `admin`: release the report drafter (Flow 6.6).
6. `nda.admin`: approve it (Flow 7.1).
7. `nda.officer`: **Draft with AI** (Flow 3.5).
8. `nda.auditor`: compliance, audit log, notifications (Flows 8.1, 8.2, 8.5).

**Risk engine add-on (about 8 minutes):**

9. `admin`: **Risk → Signals** → turn the weak-candidate signal into a proposal (Flow 6.16).
10. `nda.admin`: decide it in **Risk → To decide**; show that `admin` couldn't (Flow 6.16).
11. `admin`: **Risk → Policies** → **What would it act on now?** on the release block and the fast-approver policy (Flows 6.14, 6.20).
12. `admin`: **Review the initial risks against the evidence**, or **Find risks in the open signals** if the risk agents are released (Flows 6.18, 6.17).
13. `nda.auditor`: **Measured gains** (Flow 8.7).
