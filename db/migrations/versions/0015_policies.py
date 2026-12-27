"""The risk engine, part 3: policies act on risks (governance as a service)

  gov.policies            what the application does when a live risk matches: block the action (coercive), let it through with a warning that
                          travels with it (normative), or ask for an independent co-signature (adaptive). Each policy names a decision point
                          (an approval kind, an export, an agent waking by itself) and a condition (the A.R.I.S.E. kind, component and band of a
                          live risk, whether the risk names the subject, or an agent's trust score). One row per version, never edited; a change
                          is an approval request (policy_change) a second risk owner decides
  gov.policy_hits         every time a policy acted: the point, the subject, the outcome, the risks behind it; never edited
  wf.approval_requests    how many people must agree (1 by default, 2 when a policy asks for a co-signature) and what the policies said
  wf.approval_endorsements co-signatures: by someone other than the requester, holding the permission the policy names; the database refuses an
                          approval that lacks them

Nothing here is a fixed rule in code: the policies are rows a risk owner can change with a second person, and the bands come from the risk framework.

Revision ID: 0015
Revises: 0014
"""
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"

INITIAL = Path(__file__).resolve().parents[3] / "governance" / "policies_initial.json"

POLICIES = [("policy_change", "risk_manage", 14, "Add, change or switch off a policy that acts on risks")]

ROUTES = [("GET", "/api/gov/policies", "audit"),
          ("POST", "/api/gov/policies", "risk_manage"),
          ("POST", "/api/gov/policies/check", "audit"),
          ("POST", "/api/approvals/[^/]+/endorse", "any")]

DDL = r"""
CREATE TABLE gov.policies (
  id            text NOT NULL CHECK (id ~ '^[a-z][a-z0-9_]{2,60}$'),
  version       integer NOT NULL CHECK (version >= 1),
  body          jsonb NOT NULL,
  set_by        text NOT NULL,
  approved_by   text,
  decision_ref  text,
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 10),
  set_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, version),
  CONSTRAINT body_shape CHECK (body ? 'point' AND body ? 'mode' AND body ? 'condition' AND body->>'mode' IN ('block', 'warn', 'cosign'))
);
CREATE TRIGGER policies_fixed BEFORE UPDATE OR DELETE ON gov.policies FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();
CREATE VIEW gov.policies_current AS SELECT DISTINCT ON (id) * FROM gov.policies ORDER BY id, version DESC;

CREATE TABLE gov.policy_hits (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  policy_id       text NOT NULL,
  policy_version  integer NOT NULL,
  point           text NOT NULL,
  subject         text NOT NULL,
  outcome         text NOT NULL CHECK (outcome IN ('blocked', 'warned', 'cosign_required')),
  actor           text NOT NULL,
  risks           text[] NOT NULL DEFAULT '{}',
  detail          jsonb NOT NULL DEFAULT '{}',
  at              timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (policy_id, policy_version) REFERENCES gov.policies (id, version)
);
CREATE INDEX policy_hits_recent ON gov.policy_hits (at DESC);
CREATE TRIGGER policy_hits_fixed BEFORE UPDATE OR DELETE ON gov.policy_hits FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

ALTER TABLE wf.approval_requests ADD COLUMN approvers_needed smallint NOT NULL DEFAULT 1 CHECK (approvers_needed BETWEEN 1 AND 3),
                                 ADD COLUMN endorse_permission text,
                                 ADD COLUMN policy_notes jsonb NOT NULL DEFAULT '[]';

CREATE TABLE wf.approval_endorsements (
  request_id   bigint NOT NULL REFERENCES wf.approval_requests (id),
  username     text NOT NULL,
  note         text NOT NULL DEFAULT '',
  at           timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (request_id, username)
);
CREATE TRIGGER endorsements_fixed BEFORE UPDATE OR DELETE ON wf.approval_endorsements FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

CREATE FUNCTION wf.endorsement_rules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.username = (SELECT requested_by FROM wf.approval_requests WHERE id = NEW.request_id) THEN
    RAISE EXCEPTION 'the person who filed a request cannot co-sign it';
  END IF;
  IF (SELECT state FROM wf.approval_requests WHERE id = NEW.request_id) <> 'pending' THEN
    RAISE EXCEPTION 'only a waiting request can be co-signed';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER endorsement_rules BEFORE INSERT ON wf.approval_endorsements FOR EACH ROW EXECUTE FUNCTION wf.endorsement_rules();

-- an approval needs the co-signatures a policy asked for, from people other than the one who approves
CREATE FUNCTION wf.cosign_rule() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.state = 'approved' AND NOT NEW.self_approved AND NEW.approvers_needed > 1 AND
     (SELECT count(*) FROM wf.approval_endorsements e WHERE e.request_id = NEW.id AND e.username <> NEW.decided_by) < NEW.approvers_needed - 1 THEN
    RAISE EXCEPTION 'this request needs %% co-signature(s) before it can be approved', NEW.approvers_needed - 1;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER cosign_rule BEFORE UPDATE ON wf.approval_requests FOR EACH ROW EXECUTE FUNCTION wf.cosign_rule();

GRANT SELECT, INSERT ON gov.policies, gov.policy_hits, wf.approval_endorsements TO envirosense_app;
GRANT SELECT ON gov.policies_current TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for p in json.loads(INITIAL.read_text())["policies"]:
        body = {k: v for k, v in p.items() if k != "id"}
        c.execute(sa.text("INSERT INTO gov.policies (id, version, body, set_by, decision_ref, reason) VALUES (:i, 1, CAST(:b AS jsonb), 'migration', "
                          "'Initial setup of the policies', 'The policy the application starts with')"), dict(i=p["id"], b=json.dumps(body)))
    for kind, perm, days, desc in POLICIES:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for _, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=p))
    c.exec_driver_sql("DROP TRIGGER cosign_rule ON wf.approval_requests; DROP FUNCTION wf.cosign_rule()")
    c.exec_driver_sql("DROP TABLE wf.approval_endorsements; DROP FUNCTION wf.endorsement_rules()")
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind = 'policy_change'")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind = 'policy_change'")
    c.exec_driver_sql("ALTER TABLE wf.approval_requests DROP COLUMN approvers_needed, DROP COLUMN endorse_permission, DROP COLUMN policy_notes")
    c.exec_driver_sql("DROP TABLE gov.policy_hits; DROP VIEW gov.policies_current; DROP TABLE gov.policies")
