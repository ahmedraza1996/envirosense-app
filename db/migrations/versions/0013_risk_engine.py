"""The risk engine, part 1: the risk framework and the sensors are configuration, not code

  gov.risk_framework      the kinds of risk (A.R.I.S.E. categories and sub-categories), the components a risk can live in, the 1-5 scales and the risk
                          appetite; one row per version, never edited. A change is an approval request (framework_change) a second risk owner decides.
  gov.sensors             what is watched, in which component, against which limit or baseline, and what a trip does (a signal, or a signal and an
                          incident); one row per version, never edited. A change is an approval request (sensor_change). The eight monitoring checks
                          become the first eight sensors, with the same ids and limits.
  gov.check_status        now the state of every sensor: last value, case count, and for event sensors the last audit entry read
  gov.risk_signals        what a sensor noticed, with its evidence; one open signal per sensor and segment; a person dismisses it or turns it into
                          a risk proposal
  gov.risks               category, sub-category and component from the framework (the twenty initial risks are placed in it)
  gov.risk_proposals      where a proposal came from, and the signals it rests on

The first framework comes from governance/risk_framework.json, the first sensors from governance/sensors_initial.json.

Revision ID: 0013
Revises: 0012
"""
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"

GOV = Path(__file__).resolve().parents[3] / "governance"
SETUP = "Initial setup of the risk engine"

DDL = r"""
CREATE FUNCTION gov.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'this table keeps every version: add a new version instead of changing or removing one' USING ERRCODE = '42501';
END $$;

CREATE TABLE gov.risk_framework (
  version       integer PRIMARY KEY CHECK (version >= 1),
  body          jsonb NOT NULL,
  set_by        text NOT NULL,
  set_at        timestamptz NOT NULL DEFAULT now(),
  decision_ref  text NOT NULL,
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 5)
);
CREATE TRIGGER risk_framework_fixed BEFORE UPDATE OR DELETE ON gov.risk_framework FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

CREATE TABLE gov.sensors (
  id            text NOT NULL CHECK (id ~ '^[a-z][a-z0-9_]{2,40}$'),
  version       integer NOT NULL CHECK (version >= 1),
  name          text NOT NULL CHECK (char_length(btrim(name)) >= 5),
  description   text NOT NULL DEFAULT '',
  component     text NOT NULL,
  category      text NOT NULL,
  subcategory   text,
  kind          text NOT NULL CHECK (kind IN ('measure', 'event')),
  source        text NOT NULL,
  rule          jsonb NOT NULL,
  severity      text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'serious')),
  action        text NOT NULL CHECK (action IN ('signal', 'incident')),
  enabled       boolean NOT NULL DEFAULT true,
  set_by        text NOT NULL,
  set_at        timestamptz NOT NULL DEFAULT now(),
  decision_ref  text NOT NULL,
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
  PRIMARY KEY (id, version)
);
CREATE TRIGGER sensors_fixed BEFORE UPDATE OR DELETE ON gov.sensors FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();
CREATE VIEW gov.sensors_current AS SELECT DISTINCT ON (id) * FROM gov.sensors ORDER BY id, version DESC;

ALTER TABLE gov.check_status
  ADD COLUMN value   double precision,
  ADD COLUMN n       integer,
  ADD COLUMN cursor  bigint;

CREATE TABLE gov.risk_signals (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sensor_id       text NOT NULL,
  sensor_version  integer NOT NULL,
  component       text NOT NULL,
  category        text NOT NULL,
  subcategory     text,
  segment         text,
  severity        text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'serious')),
  first_seen      timestamptz NOT NULL DEFAULT now(),
  last_seen       timestamptz NOT NULL DEFAULT now(),
  occurrences     integer NOT NULL DEFAULT 1 CHECK (occurrences >= 1),
  summary         text NOT NULL CHECK (char_length(btrim(summary)) >= 10),
  measured        double precision,
  limit_value     double precision,
  baseline        double precision,
  n               integer,
  evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,
  incident_id     bigint REFERENCES gov.incidents (id),
  dedup_key       text NOT NULL,
  state           text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'proposed', 'dismissed')),
  decided_by      text,
  decided_at      timestamptz,
  note            text,
  proposal_id     bigint REFERENCES gov.risk_proposals (id),
  FOREIGN KEY (sensor_id, sensor_version) REFERENCES gov.sensors (id, version),
  CONSTRAINT decided_has_person CHECK (state = 'open' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
  CONSTRAINT dismissed_has_reason CHECK (state <> 'dismissed' OR char_length(btrim(COALESCE(note, ''))) >= 5)
);
CREATE UNIQUE INDEX risk_signal_one_open ON gov.risk_signals (dedup_key) WHERE state = 'open';
CREATE INDEX risk_signals_state ON gov.risk_signals (state, last_seen DESC);
CREATE FUNCTION gov.signal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a risk signal cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF NEW.sensor_id <> OLD.sensor_id OR NEW.sensor_version <> OLD.sensor_version OR NEW.first_seen <> OLD.first_seen OR NEW.dedup_key <> OLD.dedup_key THEN
    RAISE EXCEPTION 'what a signal is about cannot be changed' USING ERRCODE = '42501';
  END IF;
  IF OLD.state <> 'open' THEN
    RAISE EXCEPTION 'a decided signal cannot be changed' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER risk_signal_guard BEFORE UPDATE OR DELETE ON gov.risk_signals FOR EACH ROW EXECUTE FUNCTION gov.signal_guard();

ALTER TABLE gov.risks ADD COLUMN category text, ADD COLUMN subcategory text, ADD COLUMN component text;

ALTER TABLE gov.risk_proposals
  ADD COLUMN source      text NOT NULL DEFAULT 'process' CHECK (source IN ('process', 'signal', 'person', 'agent')),
  ADD COLUMN signal_ids  bigint[] NOT NULL DEFAULT '{}';

GRANT SELECT, INSERT ON gov.risk_framework, gov.sensors TO envirosense_app;
GRANT SELECT ON gov.sensors_current TO envirosense_app;
GRANT SELECT, INSERT, UPDATE ON gov.risk_signals TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA gov TO envirosense_app;
"""

# the twenty risks of the initial assessment, placed in the framework: category, sub-category, component
PLACE = {"R01": ("algorithm", "generalisation", "prediction"), "R02": ("algorithm", "unstable_output", "alerts"),
         "R03": ("algorithm", "unstable_output", "prediction"), "R04": ("algorithm", "generalisation", "image_intake"),
         "R05": ("ethical", "over_reliance", "human_review"), "R06": ("regulatory", "justification", "evaluation"),
         "R07": ("ethical", "unfair", "training"), "R08": ("regulatory", "data_terms", "data"), "R09": ("regulatory", "privacy", "data"),
         "R10": ("infrastructure", "shadow_deployment", "model_release"), "R11": ("ethical", "harmful", "alerts"),
         "R12": ("security", "output_abuse", "export"), "R13": ("regulatory", "oversight_proof", "audit"),
         "R14": ("infrastructure", "vendor", "prediction"), "R15": ("security", "unauthorised_access", "access"),
         "R16": ("algorithm", "hallucination", "agents"), "R17": ("security", "prompt_injection", "agents"),
         "R18": ("ethical", "over_reliance", "agents"), "R19": ("ethical", "accountability", "agents"), "R20": ("infrastructure", "cloud_gpu", "agents")}

POLICIES = [("framework_change", "risk_manage", 14, "A change to the risk framework (categories, components, scales, appetite): a second risk owner approves"),
            ("sensor_change", "risk_manage", 14, "Adding, changing or switching off a sensor: a second risk owner approves")]

RULES = [("risk_signal", "permission", "risk_manage", "inbox", "medium", "A sensor raised a risk signal of medium severity or above")]

ROUTES = [("GET", "/api/gov/risk-framework", "audit"),
          ("POST", "/api/gov/risk-framework", "risk_manage"),
          ("GET", "/api/gov/sensors(/[^/]+)?", "audit"),
          ("POST", "/api/gov/sensors(/(test|run))?", "risk_manage"),
          ("GET", "/api/gov/risk-signals", "audit"),
          ("POST", "/api/gov/risk-signals/[^/]+/(dismiss|propose)", "risk_manage")]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    fw = json.loads((GOV / "risk_framework.json").read_text())
    about = fw.pop("about")
    c.execute(sa.text("INSERT INTO gov.risk_framework (version, body, set_by, decision_ref, reason) VALUES (1, CAST(:b AS jsonb), 'migration', :d, :r)"),
              dict(b=json.dumps(fw), d=SETUP, r=about))
    for s in json.loads((GOV / "sensors_initial.json").read_text())["sensors"]:
        c.execute(sa.text("INSERT INTO gov.sensors (id, version, name, description, component, category, subcategory, kind, source, rule, severity, action, "
                          "set_by, decision_ref, reason) VALUES (:id, 1, :name, :description, :component, :category, :subcategory, :kind, :source, "
                          "CAST(:rule AS jsonb), :severity, :action, 'migration', :d, :r)"),
                  dict(s, rule=json.dumps(s["rule"]), d=SETUP, r="One of the sensors the risk engine starts with"))
    for rid, (cat, sub, comp) in PLACE.items():
        c.execute(sa.text("UPDATE gov.risks SET category = :c, subcategory = :s, component = :p WHERE id = :i"), dict(c=cat, s=sub, p=comp, i=rid))
    for kind, perm, days, desc in POLICIES:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    for ev, aud, tgt, ch, sev, note in RULES:
        c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES (:e, :a, :t, :c, :s, :n)"),
                  dict(e=ev, a=aud, t=tgt, c=ch, s=sev, n=note))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for _, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=p))
    c.exec_driver_sql("DELETE FROM gov.notify_rules WHERE event = 'risk_signal'")
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind IN ('framework_change', 'sensor_change')")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind IN ('framework_change', 'sensor_change')")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals DROP COLUMN source, DROP COLUMN signal_ids")
    c.exec_driver_sql("ALTER TABLE gov.risks DROP COLUMN category, DROP COLUMN subcategory, DROP COLUMN component")
    c.exec_driver_sql("DROP TABLE gov.risk_signals; DROP FUNCTION gov.signal_guard()")
    c.exec_driver_sql("ALTER TABLE gov.check_status DROP COLUMN value, DROP COLUMN n, DROP COLUMN cursor")
    c.exec_driver_sql("DROP VIEW gov.sensors_current; DROP TABLE gov.sensors, gov.risk_framework; DROP FUNCTION gov.refuse_change()")
