"""Compliance, part 4: findings become decisions and corrective actions; a failing control raises a risk signal

  gov.corrective_actions  what must be done to make a control hold again: the control, the action, who acts, the due date; it closes by itself when
                          the control's evidence holds again (or a person closes it with a note). Never deleted
  gov.sensors             two sensors on compliance: a control stopped being met since the last daily snapshot; a corrective action is overdue
  iam.route_policy        POST /api/gov/compliance/findings/{id}/decide (risk_manage), GET /api/gov/compliance/actions (audit),
                          POST /api/gov/compliance/actions/{id}/close (risk_manage)

Revision ID: 0025
Revises: 0024
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"

DDL = """
CREATE TABLE gov.corrective_actions (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  control_id   text NOT NULL,
  finding_id   bigint REFERENCES gov.compliance_findings (id),
  action       text NOT NULL CHECK (char_length(btrim(action)) >= 10),
  owner        text NOT NULL,
  assigned_to  text,
  due_at       timestamptz NOT NULL,
  state        text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done')),
  created_by   text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  closed_by    text,
  closed_at    timestamptz,
  note         text,
  CONSTRAINT done_has_closer CHECK (state = 'open' OR (closed_by IS NOT NULL AND closed_at IS NOT NULL))
);
CREATE UNIQUE INDEX corrective_action_one_open ON gov.corrective_actions (control_id) WHERE state = 'open';
CREATE FUNCTION gov.action_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a corrective action cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF OLD.state <> 'open' THEN
    RAISE EXCEPTION 'a closed corrective action cannot be changed' USING ERRCODE = '42501';
  END IF;
  IF NEW.control_id <> OLD.control_id OR NEW.action <> OLD.action OR NEW.created_by <> OLD.created_by THEN
    RAISE EXCEPTION 'what a corrective action is cannot be changed' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER corrective_action_guard BEFORE UPDATE OR DELETE ON gov.corrective_actions FOR EACH ROW EXECUTE FUNCTION gov.action_guard();
GRANT SELECT, INSERT, UPDATE ON gov.corrective_actions TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""
SENSORS = [
    {"id": "control_stopped_met", "name": "A compliance control stopped being met", "component": "audit", "category": "regulatory",
     "subcategory": "oversight_proof", "kind": "measure", "source": "controls_stopped_met", "severity": "medium", "action": "signal",
     "rule": {"op": "above", "compare": "fixed", "limit": 0, "min_n": 0},
     "description": "Controls that were met in the last daily snapshot and are not met now: the evidence behind them stopped holding"},
    {"id": "corrective_action_overdue", "name": "A corrective action is overdue", "component": "audit", "category": "regulatory",
     "subcategory": "oversight_proof", "kind": "measure", "source": "corrective_actions_overdue", "severity": "medium", "action": "signal",
     "rule": {"op": "above", "compare": "fixed", "limit": 0, "min_n": 0},
     "description": "Open corrective actions past their due date: a known compliance gap is not being closed"},
]
ROUTES = [("POST", "/api/gov/compliance/findings/[0-9]+/decide", "risk_manage"), ("GET", "/api/gov/compliance/actions", "audit"),
          ("POST", "/api/gov/compliance/actions/[0-9]+/close", "risk_manage")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for s in SENSORS:
        c.execute(sa.text("INSERT INTO gov.sensors (id, version, name, description, component, category, subcategory, kind, source, rule, severity, action, "
                          "set_by, decision_ref, reason) VALUES (:id, 1, :name, :description, :component, :category, :subcategory, :kind, :source, "
                          "CAST(:rule AS jsonb), :severity, :action, 'system setup', 'Compliance sensors (0025)', 'A sensor on the compliance controls') "
                          "ON CONFLICT DO NOTHING"), dict(s, rule=json.dumps(s["rule"])))
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("DROP TABLE gov.corrective_actions; DROP FUNCTION gov.action_guard()")
