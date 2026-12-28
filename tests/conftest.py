import os
import re

os.environ["ENVIROSENSE_TEST_DB"] = "1"          # before anything opens a connection: the suite runs on envirosense_test, never on the real database

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from starlette.testclient import TestClient

from app.api import approvals, auth, engines, notify, uploads
from app.db import engine as dbe
from app.db import semantic

APP = Path(__file__).resolve().parents[1]
RESET = ("audit.log, iam.sessions, iam.login_throttle, iam.users, iam.units, ingest.job_steps, ingest.jobs, ingest.uploads, ingest.events, "
         "core.alerts, core.assessments, wf.alert_review_events, wf.alert_reviews, wf.approval_requests, sem.model_versions, "
         "gov.check_status, gov.risk_links, gov.risk_signals, gov.risk_proposals, gov.incident_events, gov.incidents, gov.decisions, gov.access_reviews, gov.notifications, agt.output_decisions, agt.claims, agt.steps, agt.runs, "
         "agt.agent_versions, gov.policy_hits, wf.approval_endorsements, wf.dispatch_events, wf.dispatches, wf.event_reports")


# ---- tests that compare against the xBD benchmark tiles: skipped, with the reason, where the dataset is not installed -------------
NEEDS_XBD = {"test_engines.py": None, "test_report.py": None, "test_uploads.py": None,          # None: every test in the file
             "test_api.py": {"test_scene_list_and_detail", "test_assess_summary_and_crop"},
             "test_features.py": {"test_streaming_inference_matches_whole_image_inference", "test_events_list_and_detail"}}


def pytest_collection_modifyitems(config, items):
    from app.api.scenes import dataset_present
    if dataset_present():
        return
    skip = pytest.mark.skip(reason="needs the xBD dataset in data/ (envirosense-ai README: Train and evaluate)")
    for item in items:
        names = NEEDS_XBD.get(item.path.name, False)
        if names is None or (names and item.originalname in names):
            item.add_marker(skip)


# ---- the result of every test, as evidence for the compliance page (api/compliance.py reads runs/app/test_results.json) ----------
_RESULTS: dict = {}


def pytest_runtest_logreport(report):
    name = report.nodeid.split("::")[-1].split("[")[0]
    if report.when == "call" or report.outcome != "passed":
        if _RESULTS.get(name) != "failed":
            _RESULTS[name] = report.outcome


def pytest_sessionfinish(session, exitstatus):
    if not _RESULTS:
        return
    from app.api.compliance import TEST_RESULTS
    try:
        old = json.loads(TEST_RESULTS.read_text()).get("tests", {})
    except (OSError, ValueError):
        old = {}
    TEST_RESULTS.parent.mkdir(parents=True, exist_ok=True)
    TEST_RESULTS.write_text(json.dumps({"finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "tests": {**old, **_RESULTS}}, indent=1))


def migrate(target="head"):
    cfg = Config(str(APP / "alembic.ini"))
    cfg.set_main_option("script_location", str(APP / "db" / "migrations"))
    return command.upgrade(cfg, target) if target == "head" else command.downgrade(cfg, target)


def _drop_test_schemas():
    """Drop every schema the owner role created, and the migration record, in the TEST database only."""
    eng = dbe.engine("owner")
    if not re.search(r"_test[0-9]?$", eng.url.database or ""):          # envirosense_test, or a parallel copy envirosense_test2
        raise RuntimeError(f"refusing to drop schemas in {eng.url.database!r}: not a test database")
    with eng.begin() as c:
        names = [r[0] for r in c.exec_driver_sql("SELECT nspname FROM pg_namespace WHERE nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
                                                 "AND nspname <> 'public' AND nspname !~ '^pg_'")]
        for n in names:
            c.exec_driver_sql(f'DROP SCHEMA "{n}" CASCADE')
        c.exec_driver_sql("DROP TABLE IF EXISTS public.alembic_version")
    dbe.dispose()


@pytest.fixture(scope="session", autouse=True)
def _database():
    """The real schema from the migrations, built from scratch once per run (this also proves they go down and up again)."""
    try:                       # rows an interrupted run left behind (a user holding a custom role) would stop the migrations going down
        reset_database()
    except Exception:          # noqa: BLE001  (an empty or partly built test database has nothing to clear)
        pass
    try:
        migrate("base")
    except Exception:          # noqa: BLE001  an interrupted run left the test database part-way down: rebuild it from nothing
        _drop_test_schemas()
    migrate("head")
    yield
    dbe.dispose()


def reset_database():
    with dbe.engine("owner").begin() as c:
        c.exec_driver_sql("ALTER TABLE audit.log DISABLE TRIGGER USER")        # the audit log refuses truncation; only the owner clears it, between tests
        c.exec_driver_sql(f"TRUNCATE {RESET} RESTART IDENTITY CASCADE")
        c.exec_driver_sql("ALTER TABLE audit.log ENABLE TRIGGER USER")
        c.exec_driver_sql("ALTER TABLE sem.thresholds DISABLE TRIGGER USER")       # thresholds are never edited; only the owner removes test values
        c.exec_driver_sql("DELETE FROM sem.thresholds WHERE set_by <> 'migration'")
        c.exec_driver_sql("ALTER TABLE sem.thresholds ENABLE TRIGGER USER")
        for t in ("gov.sensors", "gov.risk_framework", "agt.agent_config", "gov.policies"):   # these keep every version; tests remove theirs
            c.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
            c.exec_driver_sql(f"DELETE FROM {t} WHERE set_by <> 'migration'")
            c.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
        c.exec_driver_sql("ALTER TABLE agt.agent_specs DISABLE TRIGGER USER")      # agent definitions keep every revision; tests remove theirs
        c.exec_driver_sql("DELETE FROM agt.agent_specs")
        c.exec_driver_sql("ALTER TABLE agt.agent_specs ENABLE TRIGGER USER")
        c.exec_driver_sql("DELETE FROM agt.agents WHERE kind = 'template'")
        c.exec_driver_sql("DELETE FROM iam.roles WHERE NOT builtin")
        c.exec_driver_sql("UPDATE agt.agents SET suspended = false, suspended_by = NULL, suspended_at = NULL, suspend_reason = NULL, resumed_at = NULL")
    semantic._threshold_cache.clear()
    auth.invalidate_roles()
    from app.api import agent_config, policies, risk_framework, sensors
    risk_framework.invalidate()
    policies.invalidate()
    agent_config.invalidate()
    sensors._slow.clear()


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    """Every test starts from an empty database (reference data kept), never touches the real approved-model seed or decision log,
    and signs in as a test officer (a request that carries its own Authorization header is left alone)."""
    reset_database()
    monkeypatch.setattr(auth, "DIR", tmp_path / "auth")
    for k in ("ENVIROSENSE_SMTP_HOST", "ENVIROSENSE_NOTIFY_DEFAULT_EMAIL"):     # a test never sends real email, nor writes to the real outbox
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(notify, "OUTBOX_DIR", tmp_path / "outbox")
    monkeypatch.setattr(notify, "kick", lambda: None)                            # delivery runs only when a test calls it
    approved = tmp_path / "approved_model.json"
    approved.write_text('{"default_model": "unet_paired_mis", "approved_by": "seed (test)", "reason": "test seed"}')
    monkeypatch.setattr(engines, "APPROVED", approved)
    monkeypatch.setattr(approvals, "DECISION_LOG", tmp_path / "decision_log.md")
    models = engines.discover_models()
    models.setdefault("unet_paired_mis", {"label": "Paired U-Net (misalignment)", "kind": "unet"})
    semantic.sync_models(models, approved)
    auth.bootstrap()
    top = next(iter(auth.units()))
    auth.create_user("test_officer", "Test Officer", "officer", top, "Officer-pass-1", "test", must_change=False)
    token = auth.make_token("test_officer")
    real = TestClient.request

    def request(self, method, url, **kw):
        if "Authorization" not in (kw.get("headers") or {}) and "authorization" not in (kw.get("headers") or {}):
            kw["headers"] = {**(kw.get("headers") or {}), "Authorization": f"Bearer {token}"}
        return real(self, method, url, **kw)
    monkeypatch.setattr(TestClient, "request", request)


def only_admin(username):
    """Make `username` the one active administrator, so a sensitive change is made at once (nobody else could approve it)."""
    for name, rec in auth.users().items():
        if rec["role"] == "admin" and name != username and rec["active"]:
            auth.update_user(name, active=False)


@pytest.fixture()
def login_as():
    """login_as(username, role, unit=None) -> Authorization headers for a (new) user; unit defaults to the top unit."""
    def make(username, role="analyst", unit=None):
        if auth.get_user(username) is None:
            auth.create_user(username, username.replace("_", " ").title(), role, unit or next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
        return {"Authorization": f"Bearer {auth.make_token(username)}"}
    return make


@pytest.fixture()
def make_upload(tmp_path, monkeypatch):
    """make_upload(unit, by, name, age_days=0, job=None, **meta) -> upload id: the folder on disk and the rows in the database.
    job is None (no job), or the state of the job: queued, running, succeeded, failed."""
    monkeypatch.setattr(uploads, "UPLOADS", tmp_path / "uploads")

    def make(unit, by="test", name="upload", age_days=0, job="succeeded", **meta):
        uid, d = uploads.new_folder()
        created = (datetime.now(timezone.utc) - timedelta(days=age_days)).strftime("%Y-%m-%d %H:%M:%S+00")
        uploads.register(uid, {"name": name, "disaster_type": "fire", "event_date": None, "model_id": "m", "after_file": "after_input.jpg",
                               "created_utc": created, **meta}, unit, by, queue=False)
        if job:
            with dbe.tx() as c:
                dbe.run(c, "INSERT INTO ingest.jobs (upload_id, state, step, heartbeat_at, finished_at) VALUES (:u, :s, 'x', now(), CASE WHEN :s IN ('succeeded','failed') THEN now() END)", u=uid, s=job)
        return uid
    make.folder = lambda uid: uploads.UPLOADS / uid
    return make
