# Agent card: compliance analyst (v1.0, 28 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json` (CA-1 to CA-3, AG-9, AG-10).

| | |
| --- | --- |
| **Purpose** | Keeps the compliance rulebook in step with the system it governs. Three skills: **review a change** (after an approved change, which controls and framework articles it touches and whether they are still covered), **explain a failing control** (what is wrong, in words, and the corrective action with its owner), **map a framework clause** (which controls cover a clause pasted by a compliance owner, each with the words it rests on, and what nothing covers). |
| **Who starts it** | By itself, as its configuration in the agent registry says: after an approved change of the kinds listed, and when the daily snapshot finds a control that stopped being met (at most three a day). Or a compliance owner, from Oversight → Compliance. Only its approved version runs. |
| **Who decides** | A compliance owner, on Oversight → Compliance, one finding at a time: accept, open a corrective action, or reject with a reason. A change to the rulebook still goes through a control change that a second compliance owner approves. |
| **Output** | Up to six findings: the kind (control affected, coverage gap, corrective action, mapping, no impact), the controls, the framework article, the clause's own words for a mapping, the statement, the action and its owner. |
| **Model** | `qwen3.8-27b` on the project's GPUStack server; reasoning effort low; strict JSON. |
| **Tools (read-only)** | `list_control_links`, `get_control_evidence`, `get_framework`, `compliance_changes`, `get_change`, `list_control_gaps`, `read_governance_document`. |
| **Cannot** | Decide that a control is met (its evidence does), change a control, its evidence or its links, change a framework, open or close a corrective action, or decide a finding. |
| **Limits** | 10 tool calls, 600 s, 16,384-token context; the registry configuration may lower them, never raise them. |

## Checks
Every number checked against the tool results of its own run; no person named; every control, framework and article it names must be one it read
in this run; a mapping quote must be copied word for word from the clause; a corrective action or gap says what to do; an owner must be a control
owner it read; a finding may not declare a control met or not met. A refused draft gets one retry with the reasons; a draft refused twice files nothing.

## Prompt injection
Clause text, change notes and document text are typed by people: each passes the guard model before the agent sees it, is framed as data, and a
flagged text is withheld and recorded as a guard step.

## Evaluation
Three planted cases on the test database (`run_evals.py compliance`): an approved change of the upload retention period to 30 days (expected: I5); control T1 failing because the run record lacks the data-split hash (expected: a corrective action on T1); the record-keeping clause of the EU AI
Act, Article 12 (expected: F3 among the mappings). Pass marks CA-1 to CA-3 were written before the first run.

## Known limits
It reads the rulebook and the records, not the code: a change that alters behaviour without touching a control's evidence is invisible to it.
