"""My work: every role lands on what is waiting for it

  iam.route_policy   GET /api/my-work (any signed-in user; each item counts only work the person may do, in their own units)

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"


def upgrade():
    c = op.get_bind()
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, 'GET', '/api/my-work', 'any')"), dict(i=pos + 1))


def downgrade():
    op.get_bind().exec_driver_sql("DELETE FROM iam.route_policy WHERE path = '/api/my-work'")
