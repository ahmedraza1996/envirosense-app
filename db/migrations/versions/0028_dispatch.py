"""Dispatch: a confirmed alert goes to the responders with a link to report back; silence escalates; field results come back

  wf.dispatches         one per confirmed alert: whom it went to, its state (sent, received, team sent, damage confirmed on the ground, not as
                        described, stood down), when an acknowledgement is due, the escalation level, and the SHA-256 of the response link's
                        token (the token itself is only in the email)
  wf.dispatch_events    the append-only timeline of a dispatch: sent, each response (by link or recorded by an officer), each escalation
  wf.event_reports      situation reports of an event an officer issued to the responders (append-only)
  gov.notify_rules      a confirmed alert reaches the responders as alert_dispatched (with the link) instead of alert_confirmed; new events
                        dispatch_escalated, dispatch_response, event_report, event_report_due
  sem.thresholds        dispatch_ack_minutes_high/medium, dispatch_max_escalations, dispatch_link_days (changed with a second administrator)
  gov.sensors           confirmed alerts not found on the ground (false alarms); dispatches nobody acknowledged
  iam.route_policy      GET /api/dispatch (approve), POST /api/dispatch/<id>/update (approve), the public response link /api/field/<token>,
                        POST /api/events/<id>/report (export)

Revision ID: 0028
Revises: 0027
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"

DDL = """
CREATE TABLE wf.dispatches (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  assessment_id     text NOT NULL,
  alert_id          text NOT NULL,
  unit_id           text NOT NULL REFERENCES iam.units (id),
  event_id          text,
  severity          text NOT NULL CHECK (severity IN ('high', 'medium')),
  name              text NOT NULL,
  lat               double precision,
  lon               double precision,
  sent_by           text NOT NULL,
  sent_at           timestamptz NOT NULL DEFAULT now(),
  status            text NOT NULL DEFAULT 'sent'
                    CHECK (status IN ('sent', 'received', 'team_sent', 'confirmed_ground', 'not_as_described', 'stood_down')),
  level             smallint NOT NULL DEFAULT 0,
  ack_due_at        timestamptz NOT NULL,
  acknowledged_at   timestamptz,
  outcome_at        timestamptz,
  token_sha256      text NOT NULL UNIQUE,
  link_expires_at   timestamptz NOT NULL,
  facts             jsonb NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX dispatch_one_live ON wf.dispatches (assessment_id, alert_id) WHERE status <> 'stood_down';
CREATE INDEX dispatch_due ON wf.dispatches (ack_due_at) WHERE acknowledged_at IS NULL AND status = 'sent';

CREATE TABLE wf.dispatch_events (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  dispatch_id  bigint NOT NULL REFERENCES wf.dispatches (id),
  at           timestamptz NOT NULL DEFAULT now(),
  actor        text NOT NULL,
  via          text NOT NULL CHECK (via IN ('link', 'app', 'system')),
  action       text NOT NULL CHECK (action IN ('sent', 'received', 'team_sent', 'confirmed_ground', 'not_as_described', 'escalated', 'stood_down', 'note')),
  note         text NOT NULL DEFAULT '' CHECK (char_length(note) <= 500)
);
CREATE INDEX dispatch_events_of ON wf.dispatch_events (dispatch_id, at);

CREATE TABLE wf.event_reports (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  event_id     text NOT NULL REFERENCES ingest.events (id),
  issued_by    text NOT NULL,
  issued_at    timestamptz NOT NULL DEFAULT now(),
  body         text NOT NULL,
  sha256       text NOT NULL,
  emails       integer NOT NULL DEFAULT 0
);

-- a dispatch is a record: never deleted, and what was sent never changes; its timeline and the issued reports are append-only
CREATE FUNCTION wf.dispatch_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a dispatch is a record and cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF (NEW.assessment_id, NEW.alert_id, NEW.unit_id, NEW.severity, NEW.sent_by, NEW.sent_at, NEW.token_sha256, NEW.facts)
     IS DISTINCT FROM (OLD.assessment_id, OLD.alert_id, OLD.unit_id, OLD.severity, OLD.sent_by, OLD.sent_at, OLD.token_sha256, OLD.facts) THEN
    RAISE EXCEPTION 'what was dispatched cannot be changed' USING ERRCODE = '42501';
  END IF;
  IF OLD.status IN ('stood_down', 'confirmed_ground', 'not_as_described') AND NEW.status <> OLD.status THEN
    RAISE EXCEPTION 'a dispatch with a field result or a stand-down is final' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER dispatch_guard BEFORE UPDATE OR DELETE ON wf.dispatches FOR EACH ROW EXECUTE FUNCTION wf.dispatch_guard();
CREATE FUNCTION wf.append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '%% is append-only', TG_TABLE_NAME USING ERRCODE = '42501';
END $$;
CREATE TRIGGER dispatch_events_append_only BEFORE UPDATE OR DELETE ON wf.dispatch_events FOR EACH ROW EXECUTE FUNCTION wf.append_only();
CREATE TRIGGER event_reports_append_only BEFORE UPDATE OR DELETE ON wf.event_reports FOR EACH ROW EXECUTE FUNCTION wf.append_only();

GRANT SELECT, INSERT, UPDATE ON wf.dispatches TO envirosense_app;
GRANT SELECT, INSERT ON wf.dispatch_events, wf.event_reports TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA wf TO envirosense_app;
"""

RULES = [("alert_dispatched", "list", "responders", "email", "low", "A confirmed alert goes to the unit's responders, with a link to report back"),
         ("dispatch_escalated", "list", "responders", "email", "low", "Nobody acknowledged in time: the responders one unit up"),
         ("dispatch_escalated", "permission", "approve", "both", "low", "The same escalation, to the officers who can see the unit"),
         ("dispatch_response", "permission", "approve", "inbox", "low", "Responders reported back on a dispatched alert"),
         ("event_report", "list", "responders", "email", "low", "An officer issued an event's situation report to the responders"),
         ("event_report_due", "permission", "export", "inbox", "low", "An event with confirmed alerts has no situation report in the last 24 hours")]

THRESHOLDS = [("dispatch_ack_minutes_high", 30, "A high-severity alert not acknowledged by the responders within this many minutes is escalated"),
              ("dispatch_ack_minutes_medium", 120, "A medium-severity alert not acknowledged within this many minutes is escalated"),
              ("dispatch_max_escalations", 2, "How many times an unacknowledged alert is escalated, one unit up each time"),
              ("dispatch_link_days", 7, "Days the responders' response link keeps working")]

SENSORS = [
    {"id": "field_false_alarms", "name": "Confirmed alerts not found on the ground", "component": "alerts", "category": "algorithm",
     "subcategory": "generalisation", "kind": "measure", "source": "field_false_alarm_share", "severity": "high", "action": "signal",
     "rule": {"op": "above", "compare": "fixed", "limit": 0.3, "min_n": 5, "window": 20},
     "description": "Share of the latest field results where responders found the damage not as described: the model and the review "
                    "together are raising false alarms"},
    {"id": "dispatch_unacknowledged", "name": "Dispatched alerts nobody acknowledged", "component": "alerts", "category": "ethical",
     "subcategory": "harmful", "kind": "measure", "source": "dispatches_unacknowledged", "severity": "high", "action": "signal",
     "rule": {"op": "above", "compare": "fixed", "limit": 0, "min_n": 0},
     "description": "Confirmed alerts escalated as far as they go and still not acknowledged by any responder: an area may be left without help"},
]

ROUTES = [("GET", "/api/dispatch", "approve"), ("GET", "/api/dispatch/[^/]+", "approve"), ("POST", "/api/dispatch/[^/]+/update", "approve"),
          ("GET", "/api/field/[A-Za-z0-9_-]+", "public"), ("POST", "/api/field/[A-Za-z0-9_-]+", "public"),
          ("GET", "/api/field/[A-Za-z0-9_-]+/crop/[^/]+", "public"), ("POST", "/api/events/[^/]+/report", "export")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    c.exec_driver_sql("ALTER TABLE gov.notify_rules DISABLE TRIGGER USER")       # the rules change only here, in a migration
    c.exec_driver_sql("DELETE FROM gov.notify_rules WHERE event = 'alert_confirmed' AND audience = 'list' AND target = 'responders'")
    c.exec_driver_sql("ALTER TABLE gov.notify_rules ENABLE TRIGGER USER")
    for ev, aud, tgt, ch, sev, note in RULES:
        c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES (:e, :a, :t, :c, :s, :n)"),
                  dict(e=ev, a=aud, t=tgt, c=ch, s=sev, n=note))
    for key, value, note in THRESHOLDS:
        c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES (:k, :v, 'migration', 'migration 0028', :n)"),
                  dict(k=key, v=value, n=note))
    for s in SENSORS:
        c.execute(sa.text("INSERT INTO gov.sensors (id, version, name, description, component, category, subcategory, kind, source, rule, severity, action, "
                          "set_by, decision_ref, reason) VALUES (:id, 1, :name, :description, :component, :category, :subcategory, :kind, :source, "
                          "CAST(:rule AS jsonb), :severity, :action, 'migration', 'Dispatch sensors (0028)', 'A sensor on what happens after an alert is confirmed') "
                          "ON CONFLICT DO NOTHING"), dict(s, rule=json.dumps(s["rule"])))
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("ALTER TABLE gov.sensors DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM gov.sensors WHERE id IN ('field_false_alarms', 'dispatch_unacknowledged')")
    c.exec_driver_sql("ALTER TABLE gov.sensors ENABLE TRIGGER USER")
    c.exec_driver_sql("ALTER TABLE sem.thresholds DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM sem.thresholds WHERE key LIKE 'dispatch_%'")
    c.exec_driver_sql("ALTER TABLE sem.thresholds ENABLE TRIGGER USER")
    c.exec_driver_sql("ALTER TABLE gov.notify_rules DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM gov.notify_rules WHERE event IN ('alert_dispatched', 'dispatch_escalated', 'dispatch_response', 'event_report', 'event_report_due')")
    c.exec_driver_sql("ALTER TABLE gov.notify_rules ENABLE TRIGGER USER")
    c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES ('alert_confirmed', 'list', 'responders', "
                      "'email', 'low', 'A confirmed alert goes to the unit''s responders (counts as an export)')"))
    c.exec_driver_sql("DROP TABLE wf.event_reports, wf.dispatch_events, wf.dispatches; DROP FUNCTION wf.dispatch_guard(); DROP FUNCTION wf.append_only()")
