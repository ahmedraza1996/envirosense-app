"""Two aggregated read-only tools for the audit assistant (list_control_gaps, traceability_test), so an audit fits the GPU server's 16k-token context:
the traceability test runs as code in the tool server, and the gaps come in one call instead of one call per control

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TOOLS = [
    ("list_control_gaps", "read", "Counts of all controls by status and every control that is not met, with its failing evidence"),
    ("traceability_test", "read", "Samples alerts reproducibly and rebuilds each from the records alone; returns how many were rebuilt"),
]
AUDIT_TOOLS = ["list_control_gaps", "traceability_test"]


def upgrade():
    c = op.get_bind()
    for name, effect, desc in TOOLS:
        c.execute(sa.text("INSERT INTO agt.tools VALUES (:n, :e, :d)"), dict(n=name, e=effect, d=desc))
    for t in AUDIT_TOOLS:
        c.execute(sa.text("INSERT INTO agt.agent_tools VALUES ('audit_assistant', :t)"), dict(t=t))


def downgrade():
    c = op.get_bind()
    c.exec_driver_sql("ALTER TABLE agt.agent_tools DISABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.agent_tools WHERE tool_name IN ('list_control_gaps', 'traceability_test')")
    c.exec_driver_sql("ALTER TABLE agt.agent_tools ENABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("ALTER TABLE agt.tools DISABLE TRIGGER tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.tools WHERE name IN ('list_control_gaps', 'traceability_test')")
    c.exec_driver_sql("ALTER TABLE agt.tools ENABLE TRIGGER tools_fixed")
