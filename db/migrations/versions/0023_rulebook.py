"""Compliance rulebook as approved data, and a daily status history

  gov.rulebook              the controls (with their evidence and their links to framework articles) and the frameworks, as versioned rows
                            that cannot be edited; the newest version of each part is the one in force (gov.rulebook_current)
  gov.compliance_history    one snapshot a day: each control's status and each framework's score, so a change has a date
  wf.approval_policy        control_change: adding, changing or retiring a control needs a second compliance owner (risk_manage)
  iam.route_policy          POST /api/gov/controls (risk_manage), GET /api/gov/compliance/history (audit)

Revision ID: 0023
Revises: 0022
"""
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
GOV = Path(__file__).resolve().parents[3] / "governance"
SETUP = "initial rulebook, loaded at installation"

DDL = """
CREATE TABLE gov.rulebook (
  part          text NOT NULL CHECK (part IN ('controls', 'frameworks')),
  version       integer NOT NULL CHECK (version >= 1),
  body          jsonb NOT NULL,
  set_by        text NOT NULL,
  set_at        timestamptz NOT NULL DEFAULT now(),
  decision_ref  text NOT NULL,
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
  PRIMARY KEY (part, version)
);
CREATE TRIGGER rulebook_fixed BEFORE UPDATE OR DELETE ON gov.rulebook FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();
CREATE VIEW gov.rulebook_current AS SELECT DISTINCT ON (part) * FROM gov.rulebook ORDER BY part, version DESC;

CREATE TABLE gov.compliance_history (
  day         date PRIMARY KEY,
  taken_at    timestamptz NOT NULL DEFAULT now(),
  rulebook    jsonb NOT NULL,
  counts      jsonb NOT NULL,
  controls    jsonb NOT NULL,
  frameworks  jsonb NOT NULL
);
CREATE TRIGGER compliance_history_fixed BEFORE UPDATE OR DELETE ON gov.compliance_history FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

GRANT SELECT, INSERT ON gov.rulebook, gov.compliance_history TO envirosense_app;
GRANT SELECT ON gov.rulebook_current TO envirosense_app;
"""
ROUTES = [("POST", "/api/gov/controls", "risk_manage"), ("GET", "/api/gov/compliance/history", "audit")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for part, f in (("controls", "controls.json"), ("frameworks", "frameworks.json")):
        c.execute(sa.text("INSERT INTO gov.rulebook (part, version, body, set_by, decision_ref, reason) VALUES (:p, 1, CAST(:b AS jsonb), 'system setup', :d, :r)"),
                  dict(p=part, b=(GOV / f).read_text(), d=SETUP, r=f"The {part} the project team wrote at design time (governance/{f})"))
    c.execute(sa.text("INSERT INTO wf.approval_policy VALUES ('control_change', 'risk_manage', 14, "
                      "'Adding, changing or retiring a compliance control or its links to framework articles: a second compliance owner approves')"))
    pos = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=pos + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind = 'control_change'")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind = 'control_change'")
    c.exec_driver_sql("DROP VIEW gov.rulebook_current; DROP TABLE gov.rulebook, gov.compliance_history")
