"""Sensors on training, datasheets for training data, and the measured gains of the risk engine

  gov.sensors       three sensors on the training pipeline, added like any other sensor (a risk owner can tune or switch them off with a second
                    person): a training run that failed, a run whose best validation score fell against its base run (or the run before), and a
                    trained candidate that scores below the approved model on the test split
  train.datasets    a datasheet per dataset (what it contains, how it was collected and processed, what it may be used for, known limits); a
                    dataset is sent for approval only with its datasheet. Feedback datasets (reviewed alerts exported for checking and
                    calibration, not for training) get their own layout

Revision ID: 0017
Revises: 0016
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"

SENSORS = [
    {"id": "training_failed", "name": "A training run failed", "component": "training", "category": "infrastructure", "subcategory": "pipelines",
     "kind": "event", "source": "training_finished", "severity": "low", "action": "signal",
     "rule": {"match": [{"field": "state", "op": "=", "value": "failed"}], "count": 1},
     "description": "A training run started from the application ended as failed"},
    {"id": "training_val_drop", "name": "Training run validates worse than its base", "component": "training", "category": "algorithm",
     "subcategory": "training_assumptions", "kind": "measure", "source": "training_val_change", "severity": "medium", "action": "signal",
     "rule": {"op": "below", "compare": "fixed", "limit": -0.05, "min_n": 1},
     "description": "The best validation score of the latest training run is more than 5 points below its base run (or the run before it)"},
    {"id": "weak_candidate", "name": "Trained candidate below the approved model", "component": "evaluation", "category": "algorithm",
     "subcategory": "generalisation", "kind": "measure", "source": "candidate_vs_approved", "severity": "medium", "action": "signal",
     "rule": {"op": "below", "compare": "fixed", "limit": -0.01, "min_n": 1},
     "description": "The latest model trained in the application scores more than 1 point below the approved model on the test split"},
]


ROUTES = [("POST", "/api/training/datasets/[^/]+/datasheet", "model_approve"),
          ("POST", "/api/training/datasets/feedback", "model_approve"),
          ("POST", "/api/training/datasets/upload", "model_approve"),
          ("GET", "/api/training/layout", "audit"),
          ("GET", "/api/gov/risk-gains", "audit")]


def upgrade():
    c = op.get_bind()
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, path, perm) in enumerate(ROUTES, start=start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=path, x=perm))
    for s in SENSORS:
        c.execute(sa.text("INSERT INTO gov.sensors (id, version, name, description, component, category, subcategory, kind, source, rule, severity, action, "
                          "set_by, decision_ref, reason) VALUES (:id, 1, :name, :description, :component, :category, :subcategory, :kind, :source, "
                          "CAST(:rule AS jsonb), :severity, :action, 'migration', 'Training sensors (0017)', 'A sensor on the training pipeline') "
                          "ON CONFLICT DO NOTHING"), dict(s, rule=json.dumps(s["rule"])))
    c.exec_driver_sql("ALTER TABLE train.datasets ADD COLUMN datasheet jsonb NOT NULL DEFAULT '{}'")
    c.exec_driver_sql("ALTER TABLE train.datasets DROP CONSTRAINT IF EXISTS datasets_layout_check")
    c.exec_driver_sql("ALTER TABLE train.datasets ADD CONSTRAINT datasets_layout_check CHECK (layout IN ('xbd', 'feedback'))")


def downgrade():
    c = op.get_bind()
    for _, path, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=path))
    for t in ("train.datasets", "gov.risk_signals", "gov.sensors"):
        c.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
    c.exec_driver_sql("DELETE FROM train.datasets WHERE layout = 'feedback'")
    c.exec_driver_sql("DELETE FROM gov.risk_signals WHERE sensor_id IN ('training_failed', 'training_val_drop', 'weak_candidate')")
    c.exec_driver_sql("ALTER TABLE train.datasets DROP CONSTRAINT IF EXISTS datasets_layout_check")
    c.exec_driver_sql("ALTER TABLE train.datasets DROP COLUMN datasheet")
    c.exec_driver_sql("DELETE FROM gov.sensors WHERE id IN ('training_failed', 'training_val_drop', 'weak_candidate')")
    c.exec_driver_sql("ALTER TABLE train.datasets ADD CONSTRAINT datasets_layout_check CHECK (layout IN ('xbd'))")
    for t in ("train.datasets", "gov.risk_signals", "gov.sensors"):
        c.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
