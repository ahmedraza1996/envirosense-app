"""Key risk indicators: risks re-scored from how often their sensors trip

  sem.thresholds     risk_rescore_trips (3): a higher likelihood is proposed for a risk whose sensors tripped this many times in 30 days;
                     risk_quiet_days (90): a lower likelihood is proposed for a risk whose sensors have been quiet, and nobody changed, this long.
                     The sensors of a risk are those behind the proposals people accepted for it (api/risks.py risk_sensors).

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"

ROWS = [("risk_rescore_trips", 3, "A higher likelihood is proposed for a risk whose sensors tripped this many times in 30 days",
         "Three trips in a month mean the likelihood was set too low"),
        ("risk_quiet_days", 90, "A lower likelihood is proposed for a risk whose sensors have not tripped, and nobody changed, for this many days",
         "A quarter without a trip, the risk register's review period")]


def upgrade():
    c = op.get_bind()
    for key, value, note, why in ROWS:
        c.execute(sa.text("INSERT INTO sem.threshold_meta (key, owner, rationale, source, used_by) VALUES (:k, 'Administrator (operations)', :r, "
                          "'Risk engine plan (key risk indicators)', 'Risk register: re-score proposals from sensors')"), dict(k=key, r=why))
        c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES (:k, :v, 'migration', 'Key risk indicators (0019)', :n)"),
                  dict(k=key, v=value, n=note))


def downgrade():
    c = op.get_bind()
    for t in ("sem.thresholds", "sem.threshold_meta"):
        c.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM sem.thresholds WHERE key IN ('risk_rescore_trips', 'risk_quiet_days')")
    c.exec_driver_sql("DELETE FROM sem.threshold_meta WHERE key IN ('risk_rescore_trips', 'risk_quiet_days')")
    for t in ("sem.thresholds", "sem.threshold_meta"):
        c.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
