"""Compliance, part 3: a governed AI compliance analyst and the findings it files

  agt.agents             the compliance analyst over A2A (:8107): reviews an approved change for the controls and articles it touches, explains a
                         failing control and drafts its corrective action, maps a framework clause to the controls that cover it
  agt.tools              three read-only tools: list_control_links, get_framework, compliance_changes
  agt.agent_config       starts with all three skills on; it wakes after an approved change of the listed kinds and when a control stops being met
  gov.compliance_findings  what the analyst proposes, waiting for a compliance owner: accepted, rejected (with a reason) or turned into a corrective
                         action. A finding never changes the rulebook or a control's status by itself
  iam.route_policy       GET /api/gov/compliance/findings (audit); POST /api/gov/compliance/analyst (risk_manage) to ask the analyst

Revision ID: 0024
Revises: 0023
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"

LABEL = "Compliance analyst"
DESCRIPTION = ("Keeps the compliance rulebook in step with the system: reviews each approved change for the controls and framework articles it "
               "touches, explains a failing control and drafts the corrective action, and maps a framework clause to the controls that cover it. "
               "Its findings wait for a compliance owner; it never decides that a control is met and never changes the rulebook.")
TOOLS = [("list_control_links", "read", "Every control in short: rule, owner, live status, kinds of evidence and its framework articles"),
         ("get_framework", "read", "One framework: each article with its title, the controls linked to it and its status"),
         ("compliance_changes", "read", "How compliance moved: daily counts, controls whose status changed and when, the latest rulebook versions")]
ALLOW = ["list_control_links", "get_control_evidence", "get_framework", "compliance_changes", "get_change", "list_control_gaps", "read_governance_document"]
CONFIG = {"skills_on": ["review_change", "explain_gap", "map_framework"],
          "wake": {"on_change": ["role_permissions", "model_approval", "threshold_change", "sensor_change", "agent_version", "control_change"], "on_gap": True},
          "limits": {}}
ROUTES = [("GET", "/api/gov/compliance/findings", "audit"), ("POST", "/api/gov/compliance/analyst", "risk_manage")]

DDL = """
CREATE TABLE gov.compliance_findings (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id       bigint NOT NULL REFERENCES agt.runs (id),
  skill        text NOT NULL CHECK (skill IN ('review_change', 'explain_gap', 'map_framework')),
  kind         text NOT NULL CHECK (kind IN ('control_affected', 'coverage_gap', 'corrective_action', 'mapping', 'no_impact')),
  control_ids  text[] NOT NULL DEFAULT '{}',
  framework    text,
  article      text,
  quote        text,
  statement    text NOT NULL CHECK (char_length(btrim(statement)) >= 10),
  action       text,
  owner        text,
  subject      jsonb NOT NULL DEFAULT '{}',
  dedup_key    text NOT NULL,
  state        text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'rejected', 'action')),
  decided_by   text,
  decided_at   timestamptz,
  note         text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT decided_has_person CHECK (state = 'open' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
  CONSTRAINT rejected_has_reason CHECK (state <> 'rejected' OR char_length(btrim(COALESCE(note, ''))) >= 5)
);
CREATE UNIQUE INDEX compliance_finding_one_open ON gov.compliance_findings (dedup_key) WHERE state = 'open';
CREATE FUNCTION gov.finding_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a compliance finding cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF OLD.state <> 'open' THEN
    RAISE EXCEPTION 'a decided finding cannot be changed' USING ERRCODE = '42501';
  END IF;
  IF NEW.run_id <> OLD.run_id OR NEW.statement <> OLD.statement OR NEW.kind <> OLD.kind OR NEW.control_ids <> OLD.control_ids THEN
    RAISE EXCEPTION 'what a finding says cannot be changed' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER compliance_finding_guard BEFORE UPDATE OR DELETE ON gov.compliance_findings FOR EACH ROW EXECUTE FUNCTION gov.finding_guard();
GRANT SELECT, INSERT, UPDATE ON gov.compliance_findings TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.execute(sa.text("INSERT INTO agt.agents (key, label, description, port) VALUES ('compliance_analyst', :l, :d, 8107)"), dict(l=LABEL, d=DESCRIPTION))
    for name, effect, desc in TOOLS:
        c.execute(sa.text("INSERT INTO agt.tools VALUES (:n, :e, :d)"), dict(n=name, e=effect, d=desc))
    for t in ALLOW:
        c.execute(sa.text("INSERT INTO agt.agent_tools VALUES ('compliance_analyst', :t)"), dict(t=t))
    c.execute(sa.text("INSERT INTO agt.agent_config (agent_key, version, config, set_by, decision_ref, reason) "
                      "VALUES ('compliance_analyst', 1, CAST(:c AS jsonb), 'system setup', 'initial setup of the compliance analyst', :r)"),
              dict(c=json.dumps(CONFIG), r="The configuration the compliance analyst starts with"))
    c.exec_driver_sql(DDL)
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("DROP TABLE gov.compliance_findings; DROP FUNCTION gov.finding_guard()")
    c.exec_driver_sql("ALTER TABLE agt.agent_config DISABLE TRIGGER agent_config_fixed")
    c.exec_driver_sql("DELETE FROM agt.agent_config WHERE agent_key = 'compliance_analyst'")
    c.exec_driver_sql("ALTER TABLE agt.agent_config ENABLE TRIGGER agent_config_fixed")
    c.exec_driver_sql("ALTER TABLE agt.agent_tools DISABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.agent_tools WHERE agent_key = 'compliance_analyst'")
    c.exec_driver_sql("ALTER TABLE agt.agent_tools ENABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("ALTER TABLE agt.tools DISABLE TRIGGER tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.tools WHERE name IN ('list_control_links', 'get_framework', 'compliance_changes')")
    c.exec_driver_sql("ALTER TABLE agt.tools ENABLE TRIGGER tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.agents WHERE key = 'compliance_analyst'")
