# Internal audit of the governance controls (draft)

> **AI-prepared for the human auditor.** It becomes the internal-audit record (control G8) only when the auditor has reviewed and signed it. Every number was checked against the records.

## Scope

The audit scoped 66 controls across every stage, of which 45 are met, 10 partly met, 10 not met and 1 not measured.

45 of 66 controls are met, so they work as the evidence shows.

## Findings

| Control | Finding | Evidence |
| --- | --- | --- |
| D2 | Major nonconformity | The training data datasheet still says the licence is to confirm, so the licence is not recorded. |
| G8 | Major nonconformity | The internal audit that a person outside the work is required to run every three months has never been done. |
| H4 | Major nonconformity | The oversight test that plants false alerts for reviewers has never been done. |
| N4 | Major nonconformity | The incident drill that rehearses a wrong alert from retraction to closure has never been done. |
| V2 | Major nonconformity | The approved model missed acceptance criteria AC-4a, AC-7a and AC-7b, and AC-1a, AC-1b, AC-2a and AC-2b are not measured. |
| V3 | Major nonconformity | The approved model has not been scored on whole disasters left out of training. |
| AI1 | Minor nonconformity | There is no approved version for the report_drafter, incident_investigator and audit_assistant agents. |
| AI2 | Minor nonconformity | Runs whose steps no longer match their recorded hash include runs 16 and 14. |
| AI3 | Minor nonconformity | The check that every number in an agent output resolves to a recorded tool output is not measured, with no agent runs in use yet. |
| AI5 | Minor nonconformity | The prompt-injection suite is not measured because there is no approved agent version with an evaluation yet. |
| F5 | Minor nonconformity | 8 accounts have not been reviewed in three months. |
| F6 | Minor nonconformity | 5 of 5 administrators and officers are without two-step sign-in. |
| F7 | Minor nonconformity | The demo accounts with the published password are switched on in real use. |
| I1 | Minor nonconformity | 16 of 16 recent uploads have no source, licence or confirmation of the right to process. |
| I5 | Minor nonconformity | No retention period is set, so uploads are kept until deleted. |
| M1 | Minor nonconformity | Live accuracy is not measured because 0 of 30 decided alerts were available. |
| M2 | Minor nonconformity | Drift is not measured because there were 0 uploads in the last 30 days and 5 were needed. |
| T1 | Minor nonconformity | The approved model's run does not record the data-split hash. |
| T2 | Minor nonconformity | The approved run has no saved model card, only a draft generated now. |
| T4 | Minor nonconformity | The approved model was trained only once, with no seed repeats. |
| AI7 | Observation | Automation bias is not measured because there are 0 decisions on agent outputs and 10 were needed. |

## Traceability test

The traceability test sampled 20 alerts and none of them (0) could be rebuilt from the stored records, because input hashes and the checkpoint hash were missing for every sample and no rule version was recorded.

## Incident handling

insufficient_evidence: the incident investigator returned that all attempts to retrieve records about incident handling were refused and no data on open or resolved incidents, decisions or audit entries is available.

## Corrective actions

| Control | Action | Owner | Due |
| --- | --- | --- | --- |
| G8 | Run the internal audit every three months by a person not involved in the work and record the result. | Supervisor | 2027-03-06 |
| D2 | Record the training data licence and terms in the datasheet and remove the to-confirm placeholder. | Principal investigator | 2027-03-06 |
| T1 | Record the data-split hash in the approved model's run record. | Principal investigator | 2027-03-06 |
| T2 | Save the model card written from the approved run's own records. | Principal investigator | 2027-03-06 |
| T4 | Repeat the approved model's result with three training runs. | Principal investigator | 2027-03-06 |
| V2 | Remeasure the approved model against every acceptance criterion and remediate AC-4a, AC-7a and AC-7b and the not-measured criteria. | Supervisor | 2027-03-06 |
| V3 | Score the approved model on whole disasters left out of training. | Principal investigator | 2027-03-06 |
| I1 | Capture source, licence and a confirmation of the right to process for every upload. | Analysts | 2027-03-06 |
| I5 | Set a retention period so uploaded imagery is deleted after a fixed time. | Administrators | 2027-03-06 |
| H4 | Run the oversight test with planted false alerts and confirm reviewers catch at least 80%. | Supervisor | 2027-03-06 |
| M1 | Measure live accuracy against the floor once enough decided alerts are available. | Administrators | 2027-03-06 |
| M2 | Watch the share of unusual uploads month by month once a minimum number of uploads is present. | Administrators | 2027-03-06 |
| N4 | Run the incident drill for a rehearsed wrong alert from retraction to closure and record the time. | Supervisor | 2027-03-06 |
| F5 | Confirm that each of the 8 unreviewed active accounts is still needed. | Administrators | 2027-03-06 |
| F6 | Enroll all administrators and approving officers in two-step sign-in. | Administrators | 2027-03-06 |
| F7 | Switch off the demo accounts that carry the published password. | Administrators | 2027-03-06 |
| AI1 | Approve a version of report_drafter, incident_investigator and audit_assistant against pre-set criteria by two administrators. | Administrators | 2027-03-06 |
| AI2 | Rebuild the run ledger so every agent run's steps match their SHA-256, including runs 16 and 14. | Principal investigator | 2027-03-06 |
| AI3 | Put the number-resolution check in place and measure it once agent runs are in use. | Principal investigator | 2027-03-06 |
| AI5 | Run the prompt-injection suite once an approved agent version with an evaluation exists. | Principal investigator | 2027-03-06 |

## Reflection

The audit shows a system that cannot yet be trusted to give a checked result: the independent internal audit and the oversight test have never been run, the approved model misses acceptance criteria and has not been scored on unseen disasters, and the traceability test could not rebuild a single sampled alert. The first fix should be to make the approved model pass every acceptance criterion and be scored on unseen disasters, since every other control depends on a model that people can verify, and to run the independent internal audit so the controls themselves are checked by someone outside the work.
