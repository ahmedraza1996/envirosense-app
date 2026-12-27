"""The retention period for uploaded imagery becomes a governed setting

  sem.thresholds     upload_retention_days, starting at the value governance/retention.json held (empty: 0, kept until the uploader deletes
                     it). Changing it now needs a second administrator, like every threshold; the scheduler deletes expired uploads every pass.

Revision ID: 0021
Revises: 0020
"""
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
FILE = Path(__file__).resolve().parents[3] / "governance" / "retention.json"


def upgrade():
    c = op.get_bind()
    try:
        days = int(json.loads(FILE.read_text()).get("upload_retention_days") or 0)
    except (OSError, ValueError):
        days = 0
    c.execute(sa.text("INSERT INTO sem.threshold_meta (key, owner, rationale, source, used_by) VALUES ('upload_retention_days', 'Administrator (operations)', "
                      "'0 keeps imagery until the uploader deletes it; a period makes the system delete it, as the data-minimisation control asks', "
                      "'governance/retention.json (moved into the database)', 'Uploads: automatic deletion; data register')"))
    c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES ('upload_retention_days', :v, 'migration', "
                      "'Retention period as a governed setting (0021)', 'Uploaded imagery is deleted by the system this many days after upload (0: kept until the uploader deletes it)')"),
              dict(v=days))


def downgrade():
    c = op.get_bind()
    for t in ("sem.thresholds", "sem.threshold_meta"):
        c.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
        c.exec_driver_sql(f"DELETE FROM {t} WHERE key = 'upload_retention_days'")
        c.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
