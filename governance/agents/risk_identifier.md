# Agent card: risk identifier (v1.0, 27 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json` (RI-1 to RI-3, AG-9, AG-10).

| | |
| --- | --- |
| **Purpose** | Finds risks while EnviroSense runs and drafts proposals for the risk owners. Three skills: **identify from signals** (groups the open risk signals and matches each group to the register), **scan a component** (walks one component's sensors, risks, signals, thresholds, models, agents and data sources against every A.R.I.S.E. sub-category), **review a change** (a pre-mortem of one approved change). |
| **Who starts it** | By itself, as its configuration in the agent registry says: when new risk signals arrive (at least a minimum number, of at least a minimum severity, at most once per interval) and after an approved change of the kinds listed. Or a risk owner, from the Risk triage page. Only its approved version runs. |
| **Who decides** | A risk owner, on the Risk triage page, one proposal at a time: add a new risk, add a cause to an existing risk, re-score an existing risk, not a risk, or send it back. The person who filed a proposal never decides it; lowering a score or accepting a risk still needs a second risk owner. |
| **Output** | Up to six proposals, each a qualification card: the risk as "Because <cause>, <event> may happen, leading to <harm>", the evidence, whether it is beyond normal variation, whom the harm reaches, the risks already covering it, suggested likelihood and severity with the reason, links to other risks, and the signals it rests on. |
| **Delegation** | Asks the risk assessor once per run, over A2A with its own token and ledger run, for scores and links. |
| **Model** | `qwen3.8-27b` on the project's GPUStack server; reasoning effort low; strict JSON. |
| **Tools (read-only)** | `list_risk_signals`, `list_risks`, `get_risk`, `get_risk_framework`, `component_inventory`, `get_change`, `signal_history`, `live_precision`, `drift_statistics`, `review_behaviour`, `list_open_incidents`, `get_model_card`, `recent_decisions`. |
| **Cannot** | Write to the register, change a sensor, the framework, a threshold or any configuration, dismiss a signal, or decide a proposal. Its proposals reach the register only through a risk owner's decision; its signals stay open (marked "in triage") until then. |
| **Limits** | 14 tool calls, 600 s, 16,384-token context; the registry configuration may lower them, never raise them. |

## Checks
Every number checked against the tool results of its own run (claims); no person named (pseudonyms only); every signal, risk and framework id it
uses must be one it read in this run; each signal it was shown is addressed exactly once; a new risk or cause is written as "Because ..."; scores
on the 1 to 5 scales; a scan stays in its component; a change review must have read the change. A refused draft gets one retry with the reasons;
a draft refused twice files nothing.

## Prompt injection
Sensor names, signal summaries, risk texts, licences, sources and change notes are typed by people: each goes through the guard model before the
agent sees it, and a flagged text is withheld and recorded as a guard step.

## Evaluation
Three sets of planted risk signals on the test database (`run_evals.py risks`): drift and a model released with an exception; failed sign-ins and
a refused self-approval; GPU memory and an export spike. Each planted signal is scored for the right A.R.I.S.E. kind and component.
