"""Governed model training: registered datasets, approved training runs, their epochs

  train.datasets   a dataset on disk (xBD layout) with its source, licence and rights note, the counts per split and a manifest hash (every
                   file's relative path and size, plus the content of every label file). Registering checks the layout; it becomes usable
                   for training only when a second person approves it (dataset_approval). The path, who registered it and, once approved,
                   the approved manifest never change; a dataset is retired, never deleted
  train.runs       one training run: a recipe from governance/training_recipes.json (never a free command), its parameters, the dataset and
                   the run it continues from, who asked and why, the approval it came from (training_run), and what happened (queued,
                   running, completed, failed, cancelled; 'historical' for runs made by hand before the application). At most one runs at a
                   time (the database refuses a second); what was asked never changes after the request
  train.epochs     one row per epoch read from the run's log.jsonl (loss, learning rate, validation scores, GPU memory, minutes); never edited

Revision ID: 0016
Revises: 0015
"""
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"

POLICIES = [("dataset_approval", "model_approve", 14, "Approve a registered dataset (its files as checked, source, licence and rights) for training"),
            ("training_run", "model_approve", 7, "Start a training run: a recipe with its parameters on an approved dataset")]

ROUTES = [("GET", "/api/training/(overview|datasets|runs)", "audit"),
          ("GET", "/api/training/(datasets|runs)/[^/]+", "audit"),
          ("POST", "/api/training/datasets", "model_approve"),
          ("POST", "/api/training/datasets/[^/]+/(check|request-approval|retire)", "model_approve"),
          ("POST", "/api/training/runs", "model_approve"),
          ("POST", "/api/training/runs/[^/]+/cancel", "model_approve"),
          ("POST", "/api/training/import-history", "model_approve")]

DDL = r"""
CREATE SCHEMA train;

CREATE TABLE train.datasets (
  id               text PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_]{2,60}$'),
  name             text NOT NULL CHECK (char_length(btrim(name)) >= 3),
  path             text NOT NULL,
  layout           text NOT NULL DEFAULT 'xbd' CHECK (layout IN ('xbd')),
  source           text NOT NULL CHECK (char_length(btrim(source)) >= 3),
  licence          text NOT NULL CHECK (char_length(btrim(licence)) >= 2),
  rights_note      text NOT NULL CHECK (char_length(btrim(rights_note)) >= 10),
  splits_file      text,
  registered_by    text NOT NULL,
  registered_at    timestamptz NOT NULL DEFAULT now(),
  state            text NOT NULL DEFAULT 'checking' CHECK (state IN ('checking', 'ready', 'failed', 'approved', 'retired')),
  counts           jsonb NOT NULL DEFAULT '{}',
  notes            jsonb NOT NULL DEFAULT '[]',
  files            integer,
  manifest_sha256  text CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  checked_at       timestamptz,
  error            text,
  approved_by      text,
  approved_at      timestamptz,
  approval_ref     text,
  approved_manifest text,
  self_approved    boolean NOT NULL DEFAULT false,
  CONSTRAINT approved_complete CHECK (state <> 'approved' OR (approved_by IS NOT NULL AND approved_manifest IS NOT NULL AND manifest_sha256 = approved_manifest)),
  CONSTRAINT ready_has_manifest CHECK (state NOT IN ('ready', 'approved') OR manifest_sha256 IS NOT NULL)
);
CREATE UNIQUE INDEX datasets_one_path ON train.datasets (path) WHERE state <> 'retired';

CREATE FUNCTION train.dataset_rules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a dataset is never deleted: retire it' USING ERRCODE = '42501';
  END IF;
  IF NEW.id <> OLD.id OR NEW.path <> OLD.path OR NEW.layout <> OLD.layout OR NEW.registered_by <> OLD.registered_by OR NEW.registered_at <> OLD.registered_at
     OR NEW.source <> OLD.source OR NEW.licence <> OLD.licence OR NEW.rights_note <> OLD.rights_note THEN
    RAISE EXCEPTION 'what was registered does not change: register the dataset again under a new id' USING ERRCODE = '42501';
  END IF;
  IF OLD.state = 'retired' THEN
    RAISE EXCEPTION 'a retired dataset does not change' USING ERRCODE = '42501';
  END IF;
  -- approved: from a passed check, or again when a re-check finds exactly the approved files after a change
  IF NEW.state = 'approved' AND OLD.state NOT IN ('ready', 'approved') AND NOT (OLD.approved_manifest IS NOT NULL AND NEW.manifest_sha256 = OLD.approved_manifest) THEN
    RAISE EXCEPTION 'only a dataset whose check passed can be approved' USING ERRCODE = '23514';
  END IF;
  IF OLD.approved_manifest IS NOT NULL AND NEW.approved_manifest IS DISTINCT FROM OLD.approved_manifest THEN
    RAISE EXCEPTION 'the approved manifest of a dataset never changes' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER dataset_rules BEFORE UPDATE OR DELETE ON train.datasets FOR EACH ROW EXECUTE FUNCTION train.dataset_rules();

CREATE TABLE train.runs (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name          text NOT NULL UNIQUE CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$'),
  recipe        text NOT NULL,
  dataset_id    text REFERENCES train.datasets (id),
  base_run      text,
  params        jsonb NOT NULL DEFAULT '{}',
  argv          jsonb NOT NULL DEFAULT '[]',
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 10),
  requested_by  text NOT NULL,
  approved_by   text,
  approval_id   bigint REFERENCES wf.approval_requests (id),
  self_approved boolean NOT NULL DEFAULT false,
  state         text NOT NULL CHECK (state IN ('historical', 'queued', 'running', 'completed', 'failed', 'cancelled')),
  queued_at     timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  heartbeat_at  timestamptz,
  pid           integer,
  host          text,
  log_path      text,
  run_dir       text,
  exit_code     integer,
  error         text,
  note          text,
  cancel_requested_by text,
  cancel_requested_at timestamptz,
  val_best      double precision,
  test_score    double precision,
  candidate     jsonb,
  CONSTRAINT app_run_is_approved CHECK (state = 'historical' OR (approval_id IS NOT NULL AND dataset_id IS NOT NULL AND approved_by IS NOT NULL)),
  CONSTRAINT historical_has_folder CHECK (state <> 'historical' OR run_dir IS NOT NULL)
);
CREATE UNIQUE INDEX runs_one_running ON train.runs (state) WHERE state = 'running';
CREATE INDEX runs_queue ON train.runs (queued_at, id) WHERE state = 'queued';

CREATE FUNCTION train.run_rules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'a training run is never deleted' USING ERRCODE = '42501';
  END IF;
  IF NEW.name <> OLD.name OR NEW.recipe <> OLD.recipe OR NEW.dataset_id IS DISTINCT FROM OLD.dataset_id OR NEW.base_run IS DISTINCT FROM OLD.base_run
     OR NEW.params <> OLD.params OR NEW.argv <> OLD.argv OR NEW.reason <> OLD.reason OR NEW.requested_by <> OLD.requested_by
     OR NEW.approved_by IS DISTINCT FROM OLD.approved_by OR NEW.approval_id IS DISTINCT FROM OLD.approval_id THEN
    RAISE EXCEPTION 'what was requested and approved for a run does not change' USING ERRCODE = '42501';
  END IF;
  IF OLD.state IN ('historical', 'completed', 'failed', 'cancelled') AND NEW.state <> OLD.state THEN
    RAISE EXCEPTION 'a finished run does not change state' USING ERRCODE = '42501';
  END IF;
  IF OLD.state = 'queued' AND NEW.state NOT IN ('queued', 'running', 'failed', 'cancelled') THEN
    RAISE EXCEPTION 'a queued run can only start, fail or be cancelled' USING ERRCODE = '23514';
  END IF;
  IF OLD.state = 'running' AND NEW.state NOT IN ('running', 'completed', 'failed', 'cancelled') THEN
    RAISE EXCEPTION 'a running run can only finish, fail or be cancelled' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER run_rules BEFORE UPDATE OR DELETE ON train.runs FOR EACH ROW EXECUTE FUNCTION train.run_rules();

CREATE TABLE train.epochs (
  run_id       bigint NOT NULL REFERENCES train.runs (id),
  epoch        integer NOT NULL CHECK (epoch >= 0),
  loss         double precision,
  lr           double precision,
  val          jsonb,
  gpu_peak_gb  double precision,
  minutes      double precision,
  recorded_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, epoch)
);
CREATE TRIGGER epochs_fixed BEFORE UPDATE OR DELETE ON train.epochs FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

GRANT USAGE ON SCHEMA train TO envirosense_app;
GRANT SELECT, INSERT, UPDATE ON train.datasets, train.runs TO envirosense_app;
GRANT SELECT, INSERT ON train.epochs TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA train TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for kind, perm, days, desc in POLICIES:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for m, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE method = :m AND path = :p"), dict(m=m, p=p))
    c.exec_driver_sql("DROP SCHEMA train CASCADE")
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind IN ('dataset_approval', 'training_run')")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind IN ('dataset_approval', 'training_run')")
