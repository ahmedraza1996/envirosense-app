# Agent card: situation-report drafter (v1.0, 4 December 2026)

Control AI6. Owner: principal investigator. Approved for use by: two administrators (Agents page), against `agent_acceptance_criteria.json`.

| | |
| --- | --- |
| **Purpose** | Drafts a situation report for one assessment from its stored results, for an approving officer to edit and approve. |
| **Who starts it** | An approving officer (export permission), from an assessment's alert panel ("Draft with AI"). |
| **Who decides** | The same officer: accept, edit then accept, or reject with a reason. Accepting issues the report and is recorded as an export. |
| **Model** | `qwen3.8-27b` on the project's own GPUStack server (no data leaves our infrastructure); reasoning effort low; final answer as strict JSON. |
| **Tools (read-only)** | `get_assessment_summary`, `list_alerts`, `get_limits_statement`, `get_model_card`, through the tool server, as the requesting officer (their units only). |
| **Limits** | 8 tool calls, 180 s, 9,000 tokens for the final answer, 16,384-token context (the conversation is compacted to fit). |
| **Output** | Four sections (summary; coverage and areas not assessed; area alerts; model and limits). Each sentence lists the claims behind its numbers. |

## Checks before a person sees a draft (api/agent_checks.py)
- Every number in a sentence equals the value the tool server recorded at one of that sentence's claims (to the precision written; a share may be a
  percentage). A claim on a model call, a failed call or another run's step does not count.
- The four sections are present; an area the system declined to assess is called "not assessed"; no excluded use (dispatch, casualties, population,
  safety, insurance, legal, road access) appears outside the limits section; a dismissed or retracted alert is not presented as damage.
- No account name or full name appears (agents see pseudonyms only).
- A refused draft goes back to the agent once with the reasons; if it fails again it is shown as "checks failed" and cannot be accepted.

## Excluded uses
Everything in `intended_use.md` section 4. The draft is never sent anywhere by the system.

## Known failure modes (seen in the first runs)
- Writing its sources into the sentences ("step 42, result...") instead of the claims list: refused by the checks; the prompt and the retry message now
  say so.
- Spending its whole token budget on reasoning before answering (finish reason "length"): the final answer is retried once with reasoning off.
- Awkward but checked wording (for example "1 is severe"): the officer edits; edit size and time are recorded.

## Evaluation
The scorecard of each version (Agents page) is written by `agents/evals/run_evals.py drafter` over the stored assessments.
