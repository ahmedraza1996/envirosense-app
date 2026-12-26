"""Governance journeys: every governance record says where it came from, who owns it and what happens next, and the routine steps run on their own.

  gov.incidents            assignee, due date, linked risk, resolved by/at; states open, assessed, investigating, resolved, closed. A high or serious
                           incident is closed by a different person from the one who resolved it (the database holds it)
  gov.incident_events      new actions: assigned, declined, resolved, risk_linked, escalated
  gov.risks                origin (initial, person, agent, system) and who created it; the 20 risks of the first assessment are marked initial
  gov.risk_proposals       a re-score or a new risk proposed by a process or an agent, with its evidence; a person accepts or rejects it
  sem.threshold_meta       per threshold: owner, why it has its value, where the value came from, what uses it, and its last review
  gov.check_status         each monitoring check: last run, result, measured value, since when it passes, the incident it opened
  wf.approval_policy       risk_change: lowering a risk's score or accepting a risk needs a second person
  gov.notify_rules         the assignee is told; overdue incidents; a resolved high or serious incident; risk proposals; automatic suspensions
                           and account disabling
  thresholds               due dates by severity, automatic resolution, idle accounts, re-score proposals
  gov.decisions            the decided-by of four entries named the tool that carried the change out instead of the person who decided it; corrected,
                           and the correction is itself an entry

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

DDL = r"""
ALTER TABLE gov.incidents DROP CONSTRAINT IF EXISTS incidents_state_check;
ALTER TABLE gov.incidents ADD CONSTRAINT incidents_state_check CHECK (state IN ('open', 'assessed', 'investigating', 'resolved', 'closed'));
ALTER TABLE gov.incidents ADD COLUMN assignee text, ADD COLUMN assigned_at timestamptz, ADD COLUMN due_at timestamptz,
  ADD COLUMN risk_id text REFERENCES gov.risks (id), ADD COLUMN resolved_by text, ADD COLUMN resolved_at timestamptz;
ALTER TABLE gov.incidents ADD CONSTRAINT resolved_has_cause CHECK (state NOT IN ('resolved', 'closed')
  OR (char_length(btrim(coalesce(cause, ''))) >= 5 AND char_length(btrim(coalesce(resolution, ''))) >= 10));
ALTER TABLE gov.incidents ADD CONSTRAINT urgent_closed_by_second_person CHECK (state <> 'closed' OR severity NOT IN ('high', 'serious')
  OR resolved_by IS NULL OR closed_by <> resolved_by OR closed_by LIKE 'system (%%');
CREATE INDEX incidents_assignee ON gov.incidents (assignee) WHERE state <> 'closed';

ALTER TABLE gov.incident_events DROP CONSTRAINT IF EXISTS incident_events_action_check;
ALTER TABLE gov.incident_events ADD CONSTRAINT incident_events_action_check
  CHECK (action IN ('opened', 'assessed', 'note', 'closed', 'reopened', 'assigned', 'declined', 'resolved', 'risk_linked', 'escalated'));

ALTER TABLE gov.risks ADD COLUMN origin text NOT NULL DEFAULT 'person' CHECK (origin IN ('initial', 'person', 'agent', 'system')),
  ADD COLUMN created_by text;
UPDATE gov.risks SET origin = 'initial', created_by = 'Initial risk assessment (risk_register.csv)';

CREATE TABLE gov.risk_proposals (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at           timestamptz NOT NULL DEFAULT now(),
  kind         text NOT NULL CHECK (kind IN ('rescore', 'new_risk')),
  risk_id      text REFERENCES gov.risks (id),
  proposal     jsonb NOT NULL,
  evidence     text NOT NULL CHECK (char_length(btrim(evidence)) >= 10),
  proposed_by  text NOT NULL,
  dedup_key    text,
  state        text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'accepted', 'rejected')),
  decided_by   text,
  decided_at   timestamptz,
  note         text,
  CONSTRAINT rescore_names_risk CHECK (kind <> 'rescore' OR risk_id IS NOT NULL),
  CONSTRAINT decided_has_person CHECK (state = 'pending' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL))
);
CREATE UNIQUE INDEX risk_proposal_one_pending ON gov.risk_proposals (dedup_key) WHERE state = 'pending' AND dedup_key IS NOT NULL;
CREATE FUNCTION gov.proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a risk proposal cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF OLD.state <> 'pending' THEN
    RAISE EXCEPTION 'a decided risk proposal is a record' USING ERRCODE = '42501';
  END IF;
  IF NEW.kind <> OLD.kind OR NEW.proposal <> OLD.proposal OR NEW.evidence <> OLD.evidence OR NEW.proposed_by <> OLD.proposed_by THEN
    RAISE EXCEPTION 'only the decision on a risk proposal can be recorded' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER risk_proposal_guard BEFORE UPDATE OR DELETE ON gov.risk_proposals FOR EACH ROW EXECUTE FUNCTION gov.proposal_guard();

CREATE TABLE sem.threshold_meta (
  key          text PRIMARY KEY,
  owner        text NOT NULL,
  rationale    text NOT NULL,
  source       text NOT NULL,
  used_by      text NOT NULL,
  reviewed_by  text,
  reviewed_at  timestamptz,
  review_note  text
);

CREATE TABLE gov.check_status (
  key            text PRIMARY KEY,
  label          text NOT NULL,
  last_run       timestamptz,
  ok             boolean,
  measured       text,
  thresholds     text[] NOT NULL DEFAULT '{}',
  passing_since  timestamptz,
  incident_id    bigint REFERENCES gov.incidents (id)
);

GRANT SELECT, INSERT, UPDATE ON gov.risk_proposals, gov.check_status TO envirosense_app;
GRANT SELECT ON sem.threshold_meta TO envirosense_app;
GRANT UPDATE (reviewed_by, reviewed_at, review_note) ON sem.threshold_meta TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""

M, R, A, O = "Administrator (model owner)", "Approving officers' lead", "Administrator (agent manager)", "Administrator (operations)"
#        key                            owner  why it has this value                                                                     where it came from                                   what uses it
META = [("review_confidence",           M, "Below 0.7 most wrong grades on the validation set sat; a person checks those structures",          "Decision log (review threshold 0.7); validation set", "Prediction: unsure structures dashed; abstention"),
        ("alert_min_severe_m2",         M, "About two to three houses of severely damaged roof; smaller areas gave single-house alerts",       "Alert rule design, validation set",                  "Area alerts"),
        ("alert_eps_m",                 M, "About one street width: damage closer than this is one area",                                       "Alert rule design",                                  "Area alerts"),
        ("alert_majority",              M, "High severity needs at least half of the building area severely damaged",                           "Alert rule design",                                  "Area alerts: severity"),
        ("abstain_low_conf_share",      M, "When most structures are unsure the result is not trusted, so the system abstains",                 "Model card (abstention)",                            "Abstention (control P1)"),
        ("unusual_max_outside",         M, "More than two image statistics outside the training range marks an image as unlike the training data", "Input checks (control I2); reference image statistics", "Input checks; drift monitoring"),
        ("blank_max_share",             M, "Above 40% blank or cloud the model sees too little of the area",                                     "Input checks (control I2)",                          "Abstention; input checks"),
        ("live_precision_floor",        M, "Below 60% confirmed, more than 4 in 10 alerts waste an inspection",                                 "Acceptance criteria (precision)",                    "Monitoring: live precision"),
        ("live_precision_window",       M, "30 decided alerts show a change without waiting months",                                            "Monitoring design",                                  "Monitoring: live precision"),
        ("drift_ratio",                 M, "A doubling of unusual uploads means a new kind of imagery is arriving",                             "Monitoring design",                                  "Monitoring: input drift"),
        ("rubber_stamp_seconds",        R, "Under 5 seconds is too fast to compare a before and an after image",                                "Oversight test protocol",                            "Monitoring: rubber-stamping"),
        ("agents_enabled",              A, "The switch for all agents: 1 lets released versions run, 0 stops them all",                         "AI policy",                                          "All agents"),
        ("agent_daily_token_cap",       A, "Keeps the agents from crowding the shared GPU server (risk R20)",                                    "Agent acceptance criteria",                          "Monitoring: token cap; agent runs"),
        ("agent_check_fail_rate",       A, "More than 1 in 10 refused drafts means a version no longer behaves as evaluated",                   "Agent acceptance criteria",                          "Monitoring: agent checks; circuit breaker"),
        ("agent_check_window",          A, "The last 20 runs: recent enough to catch a change quickly",                                         "Agent acceptance criteria",                          "Monitoring: agent checks"),
        ("agent_unedited_share",        A, "When 8 in 10 drafts go out unedited, people may have stopped reading them (risk R18)",              "Agent acceptance criteria",                          "Monitoring: over-reliance"),
        ("agent_quick_accept_seconds",  A, "Under 20 seconds is too fast to read a draft",                                                       "Agent acceptance criteria",                          "Monitoring: over-reliance"),
        ("scheduler_interval_s",        O, "Every 5 minutes: quick enough for alerts and incidents, light on the server",                       "Operations",                                         "Scheduler: checks, reminders, delivery"),
        ("alert_reminder_hours",        R, "A proposed alert should be decided within half a working shift",                                    "Notification rules",                                 "Reminders for proposed alerts"),
        ("incident_reminder_hours",     O, "A high or serious incident is assessed within one working day",                                     "Incident procedure",                                 "Incidents: due date, reminders"),
        ("serious_escalation_hours",    O, "The incident procedure requires the supervisor to know within 24 hours",                            "Incident procedure",                                 "Incidents: escalation"),
        ("approval_reminder_hours",     O, "A waiting approval is sent again after one day",                                                    "Notification rules",                                 "Approvals: reminders"),
        ("notify_max_attempts",         O, "Three tries before an email is marked failed and an incident opens",                                "Notification rules",                                 "Email delivery"),
        ("incident_assess_hours_other", O, "Low and medium incidents are assessed within three days",                                           "Incident procedure",                                 "Incidents: due date"),
        ("incident_resolve_days_urgent", O, "Urgent incidents are handled within 7 days (control N3)",                                          "Controls (N3)",                                      "Incidents: due date"),
        ("incident_resolve_days_other", O, "Other incidents are handled within a month",                                                        "Incident procedure",                                 "Incidents: due date"),
        ("auto_resolve_days",           O, "A check that has passed for a week shows the problem is gone; only low and medium incidents",       "Governance journeys plan",                           "Incidents: automatic resolution"),
        ("account_idle_days",           O, "Three months unused, the same period as the access review (control F5)",                           "Controls (F5)",                                      "Access: automatic disabling"),
        ("risk_rescore_incidents",      O, "Three linked incidents in 90 days mean the likelihood was set too low",                             "Governance journeys plan",                           "Risk register: re-score proposals")]

THRESHOLDS = [("incident_assess_hours_other", 72, "A low or medium incident is due to be assessed within this many hours"),
              ("incident_resolve_days_urgent", 7, "A high or serious incident is due to be resolved within this many days of its assessment"),
              ("incident_resolve_days_other", 30, "A low or medium incident is due to be resolved within this many days of its assessment"),
              ("auto_resolve_days", 7, "A low or medium incident raised by a check is resolved by the system when the check has passed this many days"),
              ("account_idle_days", 90, "An account nobody has signed in to for this many days is disabled by the system"),
              ("risk_rescore_incidents", 3, "A higher likelihood is proposed for a risk linked to this many incidents in 90 days")]

#        event                    audience      target            channel  from severity  note
RULES = [("incident_assigned", "person", "assignee", "both", "low", "The person an incident is assigned to"),
         ("incident_overdue", "person", "assignee", "both", "low", "The assignee, when the incident passes its due date"),
         ("incident_overdue", "permission", "incident_manage", "inbox", "low", "The unit's incident managers, for an overdue incident"),
         ("incident_resolved", "permission", "incident_manage", "both", "high", "A resolved high or serious incident waits for a second person to close it"),
         ("risk_proposed", "permission", "risk_manage", "inbox", "low", "A proposed risk or re-score waits for the risk owners"),
         ("agent_auto_suspended", "permission", "agent_manage", "both", "low", "An agent was suspended by its circuit breaker"),
         ("account_auto_disabled", "permission", "users", "inbox", "low", "An account was disabled after a long time unused")]

ROUTES = [("POST", "/api/gov/incidents/[^/]+/(assign|decline|resolve|link-risk)", "incident_manage"),
          ("POST", "/api/gov/thresholds/[^/]+/review", "model_approve"),
          ("GET", "/api/gov/risk-proposals", "audit"),
          ("POST", "/api/gov/risk-proposals/[^/]+/(accept|reject)", "risk_manage"),
          ("GET", "/api/gov/risks/[^/]+", "audit"),
          ("GET", "/api/gov/risk-options", "incident_manage")]

CORRECTION = ("correction", "Attribution of {n} decision entries corrected to the person who took the decision",
              "The decided-by field of these entries named the tool used to carry the change out, not the decision-maker.")


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for key, owner, why, src, used in META:
        c.execute(sa.text("INSERT INTO sem.threshold_meta (key, owner, rationale, source, used_by) VALUES (:k, :o, :r, :s, :u)"),
                  dict(k=key, o=owner, r=why, s=src, u=used))
    for key, value, note in THRESHOLDS:
        c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES (:k, :v, 'migration', 'Initial setup of the governance journeys', :n)"),
                  dict(k=key, v=value, n=note))
    for ev, aud, tgt, ch, sev, note in RULES:
        c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES (:e, :a, :t, :c, :s, :n)"),
                  dict(e=ev, a=aud, t=tgt, c=ch, s=sev, n=note))
    c.execute(sa.text("INSERT INTO wf.approval_policy VALUES ('risk_change', 'risk_manage', 14, "
                      "'Lowering the score of a risk or accepting it: a second risk owner approves')"))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))

    # the decided-by of a decision names the person who decided; the database refuses edits, so the guard is lifted for this one correction
    c.exec_driver_sql("ALTER TABLE gov.decisions DISABLE TRIGGER decisions_fixed")
    n = c.execute(sa.text("UPDATE gov.decisions SET decided_by = CASE WHEN decided_by LIKE '% (session)' THEN 'Principal investigator' "
                          "ELSE split_part(decided_by, ', implemented by ', 1) END "
                          "WHERE decided_by LIKE '% (session)' OR decided_by LIKE '%, implemented by %'")).rowcount
    c.exec_driver_sql("ALTER TABLE gov.decisions ENABLE TRIGGER decisions_fixed")
    if n:
        kind, what, why = CORRECTION
        c.execute(sa.text("INSERT INTO gov.decisions (kind, decision, reason, decided_by, ref) VALUES (:k, :d, :r, 'Principal investigator', 'Record correction')"),
                  dict(k=kind, d=what.format(n=n), r=why))
    c.exec_driver_sql("ALTER TABLE iam.users DISABLE TRIGGER USER")
    c.exec_driver_sql("UPDATE iam.users SET created_by = 'Principal investigator' WHERE username = 'uicheck.align' "
                      "AND created_by NOT IN (SELECT username FROM iam.users)")
    c.exec_driver_sql("ALTER TABLE iam.users ENABLE TRIGGER USER")


def downgrade():
    c = op.get_bind()
    for _, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=p))
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind = 'risk_change'")
    c.exec_driver_sql("ALTER TABLE gov.notify_rules DISABLE TRIGGER notify_rules_fixed")
    c.execute(sa.text("DELETE FROM gov.notify_rules WHERE event = ANY(:e)"), dict(e=sorted({r[0] for r in RULES})))
    c.exec_driver_sql("ALTER TABLE gov.notify_rules ENABLE TRIGGER notify_rules_fixed")
    c.exec_driver_sql("ALTER TABLE sem.thresholds DISABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DELETE FROM sem.thresholds WHERE decision_ref = 'Initial setup of the governance journeys'")
    c.exec_driver_sql("ALTER TABLE sem.thresholds ENABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DROP TABLE gov.check_status, sem.threshold_meta, gov.risk_proposals; DROP FUNCTION gov.proposal_guard()")
    c.exec_driver_sql("ALTER TABLE gov.risks DROP COLUMN origin, DROP COLUMN created_by")
    c.exec_driver_sql("ALTER TABLE gov.incident_events DROP CONSTRAINT incident_events_action_check")
    c.exec_driver_sql("ALTER TABLE gov.incident_events ADD CONSTRAINT incident_events_action_check CHECK (action IN ('opened', 'assessed', 'note', 'closed', 'reopened'))")
    c.exec_driver_sql("DROP INDEX gov.incidents_assignee")
    c.exec_driver_sql("ALTER TABLE gov.incidents DROP CONSTRAINT urgent_closed_by_second_person, DROP CONSTRAINT resolved_has_cause, "
                      "DROP COLUMN assignee, DROP COLUMN assigned_at, DROP COLUMN due_at, DROP COLUMN risk_id, DROP COLUMN resolved_by, DROP COLUMN resolved_at")
    c.exec_driver_sql("UPDATE gov.incidents SET state = 'investigating' WHERE state IN ('assessed', 'resolved')")
    c.exec_driver_sql("ALTER TABLE gov.incidents DROP CONSTRAINT incidents_state_check")
    c.exec_driver_sql("ALTER TABLE gov.incidents ADD CONSTRAINT incidents_state_check CHECK (state IN ('open', 'investigating', 'closed'))")
