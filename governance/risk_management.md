# Risk management rules

How EnviroSense finds, scores and decides risks. The scales, bands and kinds of risk below are the **first version of the risk framework**
(governance/risk_framework.json). From installation on they live in the application (Risk framework page, table gov.risk_framework): a risk
owner proposes a change, a second risk owner approves it, and every version is kept. The application, not this file, is the source of truth.

## Where risks come from

1. **The initial risk assessment**: the twenty risks written by the project team (risk_register.csv), placed in the A.R.I.S.E. categories.
2. **Risk signals**: sensors (Sensors page, table gov.sensors) watch every component, over measurements and over the hash-chained audit log.
   A trip records a signal with its evidence. Which sensors exist and what trips them is configuration a second risk owner approves; only how a
   quantity is measured is code (the catalogue in api/sensors.py). The first sensors are in governance/sensors_initial.json.
3. **People**: a risk owner turns one or more signals into a proposal (a new risk, or a new score), or adds a risk directly.
4. **Processes**: a risk that keeps getting incidents gets a proposal to raise its likelihood.

A proposal changes nothing until a different risk owner accepts it. A dismissed signal keeps its reason.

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
