"""Compliance, part 5: measured gains of compliance as a service

  iam.route_policy   GET /api/gov/compliance/gains (audit): the share of controls proven live, what the compliance analyst found and people
                     accepted, how fast changes were reviewed and gaps closed, and what it cost

Revision ID: 0026
Revises: 0025
"""
import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"


def upgrade():
    c = op.get_bind()
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, 'GET', '/api/gov/compliance/gains', 'audit')"), dict(i=pos + 1))


def downgrade():
    op.get_bind().exec_driver_sql("DELETE FROM iam.route_policy WHERE path = '/api/gov/compliance/gains'")
