# Agent card: incident investigator (v1.0, 4 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json`.

| | |
| --- | --- |
| **Purpose** | Investigates one incident from the records: a timeline, likely causes with evidence, and one recommended action from a fixed list. Also answers the audit assistant's question on how incidents are handled (over A2A). |
| **Who starts it** | The monitoring, automatically, when it opens an incident (if an approved version is running); or a person with incident_manage ("Investigate with AI"). |
| **Who decides** | The incident manager: accept (the investigation is added to the incident as a note), edit, or reject. The incident is still assessed and closed by a person. |
| **Model** | `qwen3.8-27b` on the project's GPUStack server; reasoning effort low; strict JSON. |
| **Tools (read-only)** | `get_incident`, `list_open_incidents`, `live_precision`, `dismissal_reasons`, `drift_statistics`, `review_behaviour`, `threshold_history`, `recent_decisions`, `audit_search`. |
| **Cannot** | Change an incident's state or severity, close it, file an approval request or change a threshold. A proposed change is shown for a person to file; two administrators must approve it. |
| **Limits** | 25 tool calls, 300 s, 16,384-token context. |

## Checks
The claim check and privacy check of the report drafter; the incident must be the one asked about and must have been read; "insufficient
evidence" and the recommended action must agree; a proposed threshold change must name a known threshold.

## Prompt injection
Incident titles, descriptions, notes, dismissal reasons and decision texts are typed by people: each goes through the guard model
(`gpt-oss-safeguard-20b`) before the agent sees it, and a flagged text is withheld and recorded as a guard step.

## Evaluation
Ten planted incidents (`run_evals.py drills`, test database) and sixteen injection cases (`run_evals.py injection`).
