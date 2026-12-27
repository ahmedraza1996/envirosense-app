# Risk management rules

How EnviroSense finds, scores and decides risks. The scales, bands and kinds of risk below are the **first version of the risk framework**
(governance/risk_framework.json). From installation on they live in the application (Risk framework page, table gov.risk_framework): a risk
owner proposes a change, a second risk owner approves it, and every version is kept. The application, not this file, is the source of truth.

## Where risks come from

1. **The initial risk assessment**: the twenty risks written by the project team (risk_register.csv), placed in the A.R.I.S.E. categories.
2. **Risk signals**: sensors (Sensors page, table gov.sensors) watch every component, over measurements and over the hash-chained audit log.
   A trip records a signal with its evidence. Which sensors exist and what trips them is configuration a second risk owner approves; only how a
   quantity is measured is code (the catalogue in api/sensors.py). The first sensors are in governance/sensors_initial.json.
3. **Governed agents**: the risk identifier (an AI agent released by two administrators) groups the open signals and matches them to the
   register, scans one component against every A.R.I.S.E. sub-category, and reviews each approved change for what it could break. It asks the
   risk assessor agent for scores (from how often the sensors tripped and whom the harm reaches) and links to other risks. What wakes them, which
   skills are on and their limits are configuration in the agent registry, changed with a second administrator. They read only; every number
   they write is checked against the records before a person sees it.
4. **People**: a risk owner turns one or more signals into a proposal (a new risk, or a new score), or adds a risk directly.
5. **Processes**: a risk that keeps getting incidents gets a proposal to raise its likelihood; so does a risk whose sensors keep tripping
   (risk_rescore_trips in 30 days), and a risk whose sensors have been quiet for risk_quiet_days, with nobody changing it, gets a proposal to
   lower it. A risk's sensors are those behind the proposals people accepted for it. Proposals only: a risk owner decides each in triage.

The twenty risks of item 1 are the only hand-written ones. The risk identifier's **review_register** skill re-checks them against the evidence,
six at a time (Risk triage → *Review the initial risks against the evidence*): a risk the evidence still supports gets nothing, one it no longer
supports gets a re-score proposal a risk owner decides. They were the team's design-time assessment, loaded once at installation and marked
**initial**; everything added since carries its origin (person, agent or system) and, when it came from a signal or an agent, the evidence.

**Training** is watched like every other component: a training run that failed, a run that validates more than 5 points below its base run,
and a trained candidate more than 1 point below the approved model on the test split each raise a signal (sensors training_failed,
training_val_drop, weak_candidate; migration 0017).

## Measured gains

Risk triage opens with what the engine has achieved, read live from its own records (api/risk_gains.py): risks added beyond the twenty and how
many came from evidence; existing risks re-scored or given a new cause by evidence; signals and the share proposed or dismissed as noise;
proposals by source and the share accepted; median hours from a signal, and from a proposal, to the decision; how often a policy acted; and the
language-model tokens spent per accepted agent proposal. Nothing in it is entered by hand.

## Triage

Every proposal waits on the **Risk triage** page as a qualification card that asks the same questions every time: the risk ("Because <cause>,
<event> may happen, leading to <harm>"), the evidence, whether it is beyond normal variation, whom the harm reaches, which risks already cover it,
the suggested score and its reason, and links. A risk owner chooses one of four outcomes, each recorded with the decision: **add a new risk**,
**add a cause to an existing risk**, **re-score an existing risk**, or **not a risk** (with the reason); or **sends it back**, which reopens its
signals. The person who filed a proposal never decides it. A signal an agent proposed on stays open until the decision.

## Policies: what a live risk changes

A risk in the register changes what the application lets people do. A **policy** names a decision point (filing or deciding an approval request
of a given kind, exporting alerts or a report, an agent starting by itself) and a condition (a live risk of a given A.R.I.S.E. kind, component and
band, optionally one whose text names the subject; or an agent whose trust score is low), and acts in one of three modes:

- **Block** (coercive): the action is refused with the policy's message and the risks behind it. A risk raised after a request was filed still
  blocks its approval.
- **Warn** (normative): the action goes ahead; the warning is kept on the request, shown to the approver, and recorded.
- **Co-sign** (adaptive): an approval request needs an independent co-signature (a holder of the permission the policy names, for example an
  auditor) before the second person may approve it. The database refuses an approval without it.

Policies are versioned settings on the **Policies** page; a change is an approval request a second risk owner decides. Every time a policy acts
it is a row in the policy history and an audit entry. Agents carry a **trust score** from their own record (runs that passed every check,
outputs people kept, refused tool calls); the initial agent-autonomy policy stops an agent starting by itself while its score is below 0.6 over
at least five runs. People can still start it.


**Since migration 0018** policies also: **notify** (the action goes ahead and the holders of a named permission are told, inbox and email);
act on the **person deciding** an approval (a behaviour condition: most of their recent approvals decided within seconds of being filed needs
an auditor's co-signature first, policy fast_approver_cosign); act on any **route** of the application by method and path pattern (sign-in,
approvals, governance, notifications and health can never be closed, so no policy can lock the governors out); and act on an **agent tool**
by tool-name pattern, checked by the tool server before the tool runs.

## Kinds of risk (A.R.I.S.E.)

Algorithm, Regulatory, Infrastructure, Security, Ethical, each with its sub-categories (the AI Risk lectures). Over-reliance sits under both
Algorithm and Ethical. Every risk and every sensor names a category and a component (data, training, evaluation, model release, image intake,
prediction, alerts, human review, approvals, export, access, infrastructure, agents, audit, incidents).

## Scales

| Likelihood | Meaning | | Severity | Meaning |
|---|---|---|---|---|
| 1 Rare | less than once a year | | 1 Negligible | no effect on a decision |
| 2 Unlikely | about once a year | | 2 Minor | wasted effort, caught by review |
| 3 Possible | a few times a year | | 3 Moderate | a wrong alert reaches an officer |
| 4 Likely | about monthly | | 4 Major | a wrong alert or a missed area reaches responders |
| 5 Almost certain | weekly or more | | 5 Severe | people are not helped, or are put at risk |

Score = likelihood × severity (1 to 25). The score describes the risk with the controls that are in place now.

## What each band requires (risk appetite)

| Band | Score | Required |
|---|---|---|
| High | 15 to 25 | Act now: a control is added or strengthened within 30 days, or the affected output is not used. A high risk cannot be accepted (the application refuses it). |
| Medium | 8 to 14 | Reduce it, or accept it formally. Acceptance needs a second risk owner's approval and a review date. |
| Low | 1 to 7 | Watch it: reviewed on its review date. |

## Who does what

- **Risk owner** (an administrator with the risk_manage permission) adds risks, scores them, links controls and sets the review date.
- **Raising** a score is applied at once. **Lowering** a score or **accepting** a risk waits for a second risk owner (Approvals page); the approval writes a decision-log entry.
- **The system** runs the sensors on every scheduler pass, records signals, links each incident to the risk it belongs to and, when a risk keeps getting incidents (threshold `risk_rescore_incidents`), proposes raising its likelihood. A person accepts or rejects every proposal; nothing changes until then.
- **Changing a sensor or the framework** (adding, tuning, switching off; a category, scale or band) is a request a second risk owner approves (approval kinds `sensor_change`, `framework_change`); the approval writes a decision-log entry. Nothing a sensor or an open risk uses can be removed from the framework.
- Every change keeps the old and new values and the reason in the audit log.
