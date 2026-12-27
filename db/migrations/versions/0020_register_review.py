"""The risk identifier's fourth skill: review the risks already in the register against the evidence

  agt.agent_config   version 2 of the risk identifier's configuration: skills_on adds review_register (the rest unchanged). As with every
                     configuration, later changes need a second administrator.
  iam.route_policy   GET /api/agents/register-review (audit): which risks were reviewed in the last 30 days and the next batch;
                     starting a review is POST /api/agents/risk-scans with skill review_register (risk_manage, as before)

Revision ID: 0020
Revises: 0019
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"


def upgrade():
    c = op.get_bind()
    cur = c.execute(sa.text("SELECT version, config FROM agt.agent_config WHERE agent_key = 'risk_identifier' ORDER BY version DESC LIMIT 1")).first()
    if cur:
        cfg = cur[1] if isinstance(cur[1], dict) else json.loads(cur[1])
        on = list(cfg.get("skills_on") or [])
        if "review_register" not in on:
            cfg["skills_on"] = on + ["review_register"]
            c.execute(sa.text("INSERT INTO agt.agent_config (agent_key, version, config, set_by, decision_ref, reason) VALUES ('risk_identifier', :v, "
                              "CAST(:c AS jsonb), 'migration', 'Register review skill (0020)', 'The new review_register skill is switched on')"),
                      dict(v=cur[0] + 1, c=json.dumps(cfg)))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, 'GET', '/api/agents/register-review', 'audit')"), dict(i=start + 1))


def downgrade():
    c = op.get_bind()
    c.exec_driver_sql("DELETE FROM iam.route_policy WHERE path = '/api/agents/register-review'")
    c.exec_driver_sql("ALTER TABLE agt.agent_config DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM agt.agent_config WHERE agent_key = 'risk_identifier' AND decision_ref = 'Register review skill (0020)'")
    c.exec_driver_sql("ALTER TABLE agt.agent_config ENABLE TRIGGER USER")
