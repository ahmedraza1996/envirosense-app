"""Agent studio: what an agent is (its name, description, prompt, tools and limits) becomes a versioned definition that a person writes and a second
administrator approves, and administrators can add new agents from a template.

  agt.agent_specs      one row per approved definition (revision) of an agent; nothing is changed or deleted. Who wrote it, who approved it, and
                       whether the text was drafted with an AI assistant and not yet adopted by a person. Revision 1 of the six built-in agents is
                       written by the application from the code the first time it is needed, marked as drafted with an AI assistant.
  agt.agent_versions   gains spec_rev: the definition a version runs. A version is released as before (evaluation, two administrators); until a
                       new definition's version is released, the released one keeps running.
  agt.agents           gains kind (built_in or template), ask_permission (who may ask a template agent), created_by; port may be empty for a
                       template agent (they share one service).
  wf.approval_policy   agent_spec (change an agent's definition) and agent_create (add a template agent): a second administrator approves.
  iam.route_policy     the studio's routes.

Revision ID: 0030
Revises: 0029
"""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

SQL = """
CREATE TABLE agt.agent_specs (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  agent_key     text NOT NULL REFERENCES agt.agents (key),
  rev           integer NOT NULL CHECK (rev >= 1),
  label         text NOT NULL CHECK (char_length(btrim(label)) BETWEEN 3 AND 60),
  description   text NOT NULL CHECK (char_length(btrim(description)) BETWEEN 20 AND 600),
  prompt        text NOT NULL CHECK (char_length(btrim(prompt)) >= 50),
  tools         text[] NOT NULL,
  limits        jsonb NOT NULL DEFAULT '{}',
  extra         jsonb NOT NULL DEFAULT '{}',
  authored_by   text NOT NULL,
  ai_drafted    boolean NOT NULL DEFAULT false,
  approved_by   text,
  request_id    bigint,
  reason        text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_key, rev),
  CONSTRAINT person_approved CHECK (rev = 1 AND ai_drafted OR approved_by IS NOT NULL)
);
CREATE TRIGGER agent_specs_fixed BEFORE UPDATE OR DELETE ON agt.agent_specs FOR EACH ROW EXECUTE FUNCTION gov.no_change();
CREATE VIEW agt.agent_specs_current AS SELECT DISTINCT ON (agent_key) * FROM agt.agent_specs ORDER BY agent_key, rev DESC;

ALTER TABLE agt.agent_versions ADD COLUMN spec_rev integer;
ALTER TABLE agt.agents ADD COLUMN kind text NOT NULL DEFAULT 'built_in' CHECK (kind IN ('built_in', 'template'));
ALTER TABLE agt.agents ADD COLUMN ask_permission text REFERENCES iam.permissions (key);
ALTER TABLE agt.agents ADD COLUMN created_by text;
ALTER TABLE agt.agents ALTER COLUMN port DROP NOT NULL;
ALTER TABLE agt.agents ADD CONSTRAINT template_asked_by CHECK (kind = 'built_in' OR ask_permission IS NOT NULL);

GRANT SELECT, INSERT ON agt.agent_specs TO envirosense_app;
GRANT SELECT ON agt.agent_specs_current TO envirosense_app;
GRANT INSERT ON agt.agents TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA agt TO envirosense_app;
"""

POLICIES = [("agent_spec", "agent_manage", 14, "Change an agent's definition: name, description, prompt, tools or limits (a new version, released only after its evaluation)"),
            ("agent_create", "agent_manage", 14, "Add a new agent from the template: it can be used only after its evaluation and release")]
ROUTES = [("GET", "/api/agents/studio/tools", "agent_manage"), ("GET", "/api/agents/[^/]+/specs", "any"),
          ("POST", "/api/agents/[^/]+/spec", "agent_manage"), ("POST", "/api/agents/new", "agent_manage"),
          ("POST", "/api/agents/[^/]+/evaluate", "agent_manage"), ("POST", "/api/agents/[^/]+/ask", "any")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(SQL)
    for kind, perm, days, desc in POLICIES:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    # the studio's fixed paths must come before the general /api/agents/<key>/... rules
    for i, (m, p, perm) in enumerate(ROUTES, start=pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind IN ('agent_spec', 'agent_create')")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind IN ('agent_spec', 'agent_create')")
    c.exec_driver_sql("DROP VIEW agt.agent_specs_current; DROP TABLE agt.agent_specs")
    c.exec_driver_sql("ALTER TABLE agt.agents DROP CONSTRAINT template_asked_by")
    c.exec_driver_sql("DELETE FROM agt.agent_tools WHERE agent_key IN (SELECT key FROM agt.agents WHERE kind = 'template')")
    c.exec_driver_sql("DELETE FROM agt.agent_versions WHERE agent_key IN (SELECT key FROM agt.agents WHERE kind = 'template')")
    c.exec_driver_sql("DELETE FROM agt.agents WHERE kind = 'template'")
    c.exec_driver_sql("ALTER TABLE agt.agents ALTER COLUMN port SET NOT NULL")
    c.exec_driver_sql("ALTER TABLE agt.agents DROP COLUMN created_by, DROP COLUMN ask_permission, DROP COLUMN kind")
    c.exec_driver_sql("ALTER TABLE agt.agent_versions DROP COLUMN spec_rev")
