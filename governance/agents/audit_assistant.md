# Agent card: audit assistant (v1.0, 4 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json`.

| | |
| --- | --- |
| **Purpose** | Prepares the quarterly internal audit (control G8) following SMACTR: a finding for every control that is not met, a traceability test, the incident handling (asked of the incident investigator over A2A), corrective actions and a reflection. |
| **Who starts it** | An auditor (or an administrator with audit), from the Compliance page or Agent runs. |
| **Who decides** | The human auditor reviews, edits and signs. Only the signed audit is written to `governance/records/internal_audit_<date>_run<n>.md`, which is what control G8 checks. |
| **Model** | `qwen3.8-27b` on the project's GPUStack server; reasoning effort low; strict JSON. |
| **Tools (read-only)** | `list_control_gaps`, `traceability_test`, `verify_audit_chain`, `read_governance_document`, `list_agent_runs`, `list_open_incidents`; and `ask_incident_investigator` (an A2A call with its own token and run). |
| **Limits** | 12 tool calls, 600 s, 16,384-token context. The traceability test runs as code in the tool server; the agent interprets its result. |

## Checks
The claim and privacy checks; one finding for every control that is not met and none for a met control; a not-measured control is an
observation, a not-met or partly-met one a nonconformity; the traceability counts equal the test's; every nonconformity has a corrective action.

## Known failure modes (seen in the first runs)
- With one tool call per control and per traced alert, an audit exceeded the server's 16,384-token context after 45 calls; the aggregated tools and
  the context budget in the loop replaced that design.

## Evaluation
`run_evals.py audit` (real records) and four injection cases with instructions in open incident titles.
