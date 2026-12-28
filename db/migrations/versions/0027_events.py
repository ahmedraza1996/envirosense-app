"""Events: a disaster an analyst records, with the before/after image pairs uploaded for it in one go

  ingest.events        one row per event: name, hazard, date, the unit it belongs to, who created it, and the source, licence and rights
                       confirmation that every pair uploaded for it carries (control I1)
  ingest.uploads       event_id: the event a pair was uploaded for (none for a single upload)
  iam.route_policy     POST /api/events (upload: create an event), POST /api/events/<id>/pairs (upload: add pairs; each is assessed at once).
                       The old benchmark-event batch route (POST /api/events/<disaster>/assess) goes: benchmark tiles are tried on Model check.

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"

SQL = """
CREATE TABLE ingest.events (
  id                  text PRIMARY KEY CHECK (id ~ '^evt_[0-9a-f]{8}$'),
  unit_id             text NOT NULL REFERENCES iam.units (id),
  created_by          text NOT NULL,
  name                text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 3 AND 80),
  disaster_type       text NOT NULL,
  event_date          date,
  place               text NOT NULL DEFAULT '' CHECK (char_length(place) <= 120),
  source              text NOT NULL CHECK (char_length(btrim(source)) >= 3),
  licence             text NOT NULL CHECK (char_length(btrim(licence)) >= 2),
  rights_confirmed_by text NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_unit ON ingest.events (unit_id, created_at DESC);
ALTER TABLE ingest.uploads ADD COLUMN event_id text REFERENCES ingest.events (id) ON DELETE SET NULL;
CREATE INDEX uploads_event ON ingest.uploads (event_id);
GRANT SELECT, INSERT, UPDATE ON ingest.events TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(SQL)
    c.exec_driver_sql("DELETE FROM iam.route_policy WHERE method = 'POST' AND path = '/api/events/[^/]+/assess'")
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate([("POST", "/api/events", "upload"), ("POST", "/api/events/[^/]+/pairs", "upload")], pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    c.exec_driver_sql("DELETE FROM iam.route_policy WHERE method = 'POST' AND path IN ('/api/events', '/api/events/[^/]+/pairs')")
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, 'POST', '/api/events/[^/]+/assess', 'assess')"), dict(i=pos + 1))
    c.exec_driver_sql("DROP INDEX ingest.uploads_event; ALTER TABLE ingest.uploads DROP COLUMN event_id; DROP TABLE ingest.events")
