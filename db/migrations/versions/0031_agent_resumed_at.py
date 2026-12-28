"""The circuit breaker judges an agent only on the drafts it made since it was last resumed (agt.agents.resumed_at); before, the drafts that
tripped it would suspend it again at the next check, so a resume approved by two administrators could not take effect.

Revision ID: 0031
Revises: 0030
"""
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().exec_driver_sql("ALTER TABLE agt.agents ADD COLUMN resumed_at timestamptz")


def downgrade():
    op.get_bind().exec_driver_sql("ALTER TABLE agt.agents DROP COLUMN resumed_at")
