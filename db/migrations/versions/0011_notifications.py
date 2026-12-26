"""Notifications: who is told what, by email and in the application, with reminders and escalation when nobody acts.

  iam.users.email          an address per account (optional; without one, ENVIROSENSE_NOTIFY_DEFAULT_EMAIL is used, if set)
  gov.notify_rules         which audience hears of which event, on which channel, from which severity. Read-only for the application:
                           a change is a migration, so who is told what cannot be switched off from a screen
  gov.distribution_lists   the responders and the supervisor of a unit (addresses outside the application); the nearest list up the
                           unit tree is used
  gov.notifications        the outbox and the in-app inbox: one row per message and recipient. Never deleted; only its delivery state
                           (status, attempts, error, sent, read) changes
  thresholds               the scheduler interval, the reminder and escalation times, the delivery attempts

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

DDL = r"""
ALTER TABLE iam.users ADD COLUMN email text CHECK (email IS NULL OR email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$');

CREATE TABLE gov.notify_rules (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  event        text NOT NULL,
  audience     text NOT NULL CHECK (audience IN ('permission', 'list', 'approvers', 'person')),
  target       text NOT NULL DEFAULT '',
  channel      text NOT NULL CHECK (channel IN ('inbox', 'email', 'both')),
  min_severity text NOT NULL DEFAULT 'low' CHECK (min_severity IN ('low', 'medium', 'high', 'serious')),
  note         text NOT NULL DEFAULT '',
  set_by       text NOT NULL DEFAULT 'migration',
  set_at       timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER notify_rules_fixed BEFORE UPDATE OR DELETE ON gov.notify_rules FOR EACH ROW EXECUTE FUNCTION gov.no_change();

CREATE TABLE gov.distribution_lists (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  unit_id      text NOT NULL REFERENCES iam.units (id),
  kind         text NOT NULL CHECK (kind IN ('responders', 'supervisor')),
  name         text NOT NULL,
  emails       text[] NOT NULL DEFAULT '{}',
  set_by       text NOT NULL DEFAULT 'migration',
  set_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (unit_id, kind)
);

CREATE TABLE gov.notifications (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  event              text NOT NULL,
  severity           text NOT NULL DEFAULT 'low',
  unit_id            text,
  ref                jsonb NOT NULL DEFAULT '{}',
  recipient_username text,
  recipient_email    text,
  channel            text NOT NULL CHECK (channel IN ('inbox', 'email')),
  subject            text NOT NULL,
  body               text NOT NULL,
  link               text,
  dedup_key          text,
  status             text NOT NULL CHECK (status IN ('queued', 'sent', 'failed', 'skipped', 'delivered')),
  transport          text,
  attempts           smallint NOT NULL DEFAULT 0,
  error              text,
  created_at         timestamptz NOT NULL DEFAULT now(),
  sent_at            timestamptz,
  read_at            timestamptz,
  CONSTRAINT has_recipient CHECK (recipient_username IS NOT NULL OR recipient_email IS NOT NULL)
);
CREATE INDEX notifications_inbox ON gov.notifications (recipient_username, created_at DESC) WHERE channel = 'inbox';
CREATE INDEX notifications_queue ON gov.notifications (created_at) WHERE status = 'queued';
CREATE UNIQUE INDEX notifications_once ON gov.notifications (dedup_key, channel, COALESCE(recipient_username, ''), COALESCE(recipient_email, ''))
  WHERE dedup_key IS NOT NULL;

-- a message is a record: never deleted, and only its delivery state may change
CREATE FUNCTION gov.notification_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a notification is a record and cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF (NEW.event, NEW.severity, NEW.unit_id, NEW.ref, NEW.recipient_username, NEW.recipient_email, NEW.channel, NEW.subject, NEW.body,
      NEW.link, NEW.dedup_key, NEW.created_at)
     IS DISTINCT FROM
     (OLD.event, OLD.severity, OLD.unit_id, OLD.ref, OLD.recipient_username, OLD.recipient_email, OLD.channel, OLD.subject, OLD.body,
      OLD.link, OLD.dedup_key, OLD.created_at) THEN
    RAISE EXCEPTION 'only the delivery state of a notification can change' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER notification_guard BEFORE UPDATE OR DELETE ON gov.notifications FOR EACH ROW EXECUTE FUNCTION gov.notification_guard();

GRANT SELECT ON gov.notify_rules TO envirosense_app;
GRANT SELECT, INSERT, UPDATE ON gov.distribution_lists, gov.notifications TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""

#        event                 audience      target             channel  from severity  note
RULES = [("alert_proposed", "permission", "approve", "both", "low", "An analyst proposed an alert: the approving officers who can see the unit"),
         ("alert_reminder", "permission", "approve", "both", "low", "A proposal waited too long: the officers one unit up"),
         ("alert_confirmed", "list", "responders", "email", "low", "A confirmed alert goes to the unit's responders (counts as an export)"),
         ("alert_confirmed", "person", "proposer", "inbox", "low", "The analyst who proposed it learns it was confirmed"),
         ("alert_retracted", "list", "responders", "email", "low", "A retraction reaches the same responders"),
         ("incident_opened", "permission", "incident_manage", "both", "low", "Whoever may assess incidents in the unit"),
         ("incident_opened", "list", "supervisor", "email", "serious", "A serious incident reaches the supervisor at once"),
         ("incident_reminder", "permission", "incident_manage", "both", "low", "An incident still open after the reminder time"),
         ("incident_escalated", "list", "supervisor", "email", "low", "A serious incident not assessed within 24 hours"),
         ("incident_escalated", "permission", "incident_manage", "both", "low", "The same escalation, to the incident managers"),
         ("approval_requested", "approvers", "", "both", "low", "The other people who may decide the request"),
         ("approval_reminder", "approvers", "", "both", "low", "A request still waiting after the reminder time"),
         ("notify_test", "person", "self", "both", "low", "A test message to the person who asked for it")]

#             key                         default  note (limits in db/semantic.py)
THRESHOLDS = [("scheduler_interval_s", 300, "Seconds between scheduled runs of the monitoring checks, reminders, escalation and delivery"),
              ("alert_reminder_hours", 4, "A proposed alert not decided after this many hours goes to the officers one unit up"),
              ("incident_reminder_hours", 8, "An open high or serious incident not yet assessed after this many hours is sent again"),
              ("serious_escalation_hours", 24, "A serious incident not assessed after this many hours goes to the supervisor"),
              ("approval_reminder_hours", 24, "A request still waiting after this many hours is sent again to the approvers"),
              ("notify_max_attempts", 3, "Delivery attempts for one email before it is marked failed")]

RULES_ROUTES = [("GET", "/api/notifications", "any"),
                ("POST", "/api/notifications/([^/]+/read|read-all|test)", "any"),
                ("PUT", "/api/auth/email", "any"),
                ("GET", "/api/gov/notifications", "audit"),
                ("POST", "/api/gov/scheduler/run", "audit")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for ev, aud, tgt, ch, sev, note in RULES:
        c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES (:e, :a, :t, :c, :s, :n)"),
                  dict(e=ev, a=aud, t=tgt, c=ch, s=sev, n=note))
    root = c.execute(sa.text("SELECT id FROM iam.units WHERE parent_id IS NULL")).scalar()
    if root:                                     # empty lists on the top unit: messages fall back to ENVIROSENSE_NOTIFY_DEFAULT_EMAIL
        c.execute(sa.text("INSERT INTO gov.distribution_lists (unit_id, kind, name) VALUES (:u, 'responders', 'National responders'), "
                          "(:u, 'supervisor', 'Supervisor')"), dict(u=root))
    for key, value, note in THRESHOLDS:
        c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES (:k, :v, 'migration', 'migration 0011', :n)"),
                  dict(k=key, v=value, n=note))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(RULES_ROUTES, start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for _, p, _ in RULES_ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=p))
    c.exec_driver_sql("ALTER TABLE sem.thresholds DISABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DELETE FROM sem.thresholds WHERE decision_ref = 'migration 0011'")
    c.exec_driver_sql("ALTER TABLE sem.thresholds ENABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DROP TABLE gov.notifications, gov.distribution_lists, gov.notify_rules; DROP FUNCTION gov.notification_guard()")
    c.exec_driver_sql("ALTER TABLE iam.users DROP COLUMN email")
