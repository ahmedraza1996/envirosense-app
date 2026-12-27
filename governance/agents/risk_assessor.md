# Agent card: risk assessor (v1.0, 27 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json` (RA-1, AG-9, AG-10).

| | |
| --- | --- |
| **Purpose** | Suggests a likelihood and a severity on the risk framework's written scales for each draft risk the risk identifier sends it (**score a risk**), and proposes links to existing risks (**link related risks**). |
| **Who starts it** | Only the risk identifier, over A2A, once per identification run, with a delegated token and its own ledger run. No person starts it and nothing wakes it. |
| **Who decides** | Nobody decides its output directly: its scores and links appear on the qualification card next to the identifier's, and the risk owner chooses the final score in triage. |
| **How it scores** | Likelihood from how often the draft's sensors tripped in 7, 30 and 90 days and the incidents they opened (`signal_history`), matched to the framework's likelihood steps; severity from whom the harm reaches (nobody, an analyst, an officer, responders, the people affected), matched to the severity steps. |
| **Model** | `qwen3.8-27b` on the project's GPUStack server; reasoning effort low; strict JSON. |
| **Tools (read-only)** | `list_risks`, `get_risk`, `get_risk_framework`, `signal_history`, `list_open_incidents`, `list_risk_signals`. |
| **Cannot** | Read a component's inventory or a change, write anything, or score a draft it was not sent. |
| **Limits** | 10 tool calls, 300 s; the registry configuration may lower them. |

## Checks
Claims and privacy as for every agent; one score per draft it was sent, on the 1 to 5 scales; links only to risks it read; it must have read the
framework's scales. Its answer is checked when the identifier's run ends, and recorded as its own run.

## Evaluation
Every identification run in `run_evals.py risks` delegates to it; RA-1 counts its answers that pass every check.
