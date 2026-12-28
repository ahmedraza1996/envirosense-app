"""Notifications: the right people are told (inbox and email), a message is a record, nothing is sent twice, nobody is silently left out,
and silence escalates. Delivery goes to a temporary outbox folder (conftest): a test never sends real email."""
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import exc

from app.api import approvals, auth, incident_register, notify
from app.api.main import app
from app.db import engine as dbe
from app.db.engine import rows, tx

c = TestClient(app)
DEMO = "demo@example.org"


def _sent(event=None):
    with tx() as conn:
        return rows(conn, "SELECT event, channel, recipient_username, recipient_email, status, transport, subject, body FROM gov.notifications "
                          + ("WHERE event = :e " if event else "") + "ORDER BY id", e=event)


def _top():
    return next(u for u, v in auth.units().items() if v["parent"] is None)


def test_incident_tells_incident_managers_by_inbox_and_email_and_a_serious_one_the_supervisor(monkeypatch):
    monkeypatch.setenv("ENVIROSENSE_NOTIFY_DEFAULT_EMAIL", DEMO)
    with tx() as conn:
        conn.execute(sa.text("INSERT INTO gov.distribution_lists (unit_id, kind, name) VALUES (:u, 'supervisor', 'Supervisor')"), dict(u=_top()))
    inc = incident_register.open_incident("other", "serious", "Audit chain looks wrong", "test", "system (test)", "check", None, dedup_key="t1")
    got = _sent("incident_opened")
    officer = [m for m in got if m["recipient_username"] == "test_officer"]
    assert {m["channel"] for m in officer} == {"inbox", "email"}                       # the officer holds incident_manage
    assert all(m["status"] in ("delivered", "queued") for m in officer)
    sup = [m for m in got if m["recipient_username"] is None]
    assert len(sup) == 1 and sup[0]["recipient_email"] == DEMO and "Intended for: Supervisor" in sup[0]["body"]
    assert f"#{inc['id']}" in got[0]["subject"] and "?section=incidents" in got[0]["body"]


def test_a_low_incident_does_not_reach_the_supervisor(monkeypatch):
    monkeypatch.setenv("ENVIROSENSE_NOTIFY_DEFAULT_EMAIL", DEMO)
    with tx() as conn:
        conn.execute(sa.text("INSERT INTO gov.distribution_lists (unit_id, kind, name) VALUES (:u, 'supervisor', 'Supervisor')"), dict(u=_top()))
    incident_register.open_incident("other", "low", "A small thing", "test", "system (test)", "check", None)
    assert not [m for m in _sent("incident_opened") if m["recipient_username"] is None]


def test_a_message_is_a_record_and_only_its_delivery_state_changes():
    incident_register.open_incident("other", "medium", "Something to record", "test", "system (test)", "check", None)
    with tx() as conn:
        nid = rows(conn, "SELECT id FROM gov.notifications LIMIT 1")[0]["id"]
        conn.execute(sa.text("UPDATE gov.notifications SET read_at = now() WHERE id = :i"), dict(i=nid))       # allowed
    with pytest.raises(exc.DBAPIError):
        with dbe.engine("owner").begin() as conn:
            conn.execute(sa.text("UPDATE gov.notifications SET subject = 'changed' WHERE id = :i"), dict(i=nid))
    with pytest.raises(exc.DBAPIError):
        with dbe.engine("owner").begin() as conn:
            conn.execute(sa.text("DELETE FROM gov.notifications WHERE id = :i"), dict(i=nid))


def test_the_same_event_is_not_sent_twice():
    for _ in range(2):
        notify.emit("incident_reminder", "high", None, "Reminder", "Still open", [], "incidents", {"incident": 1}, dedup="rem:1")
    got = _sent("incident_reminder")
    assert len(got) == len({(m["recipient_username"], m["channel"]) for m in got}) > 0


def test_without_any_address_the_email_is_kept_as_skipped_not_lost():
    incident_register.open_incident("other", "medium", "Nobody has an address", "test", "system (test)", "check", None)
    mails = [m for m in _sent("incident_opened") if m["channel"] == "email"]
    assert mails and all(m["status"] == "skipped" for m in mails)


def test_delivery_writes_the_email_to_the_outbox_folder_when_no_server_is_set(monkeypatch):
    monkeypatch.setenv("ENVIROSENSE_NOTIFY_DEFAULT_EMAIL", DEMO)
    incident_register.open_incident("other", "medium", "Deliver me", "test", "system (test)", "check", None)
    out = notify.deliver()
    assert out["sent"] >= 1 and out["failed"] == 0
    files = list(notify.OUTBOX_DIR.glob("*.eml"))
    assert files and "Deliver me" in files[0].read_text()
    assert all(m["transport"] == "file" for m in _sent("incident_opened") if m["channel"] == "email")


def test_a_confirmed_alert_goes_to_the_responders_and_the_proposer_learns_of_it(monkeypatch):
    monkeypatch.setenv("ENVIROSENSE_NOTIFY_DEFAULT_EMAIL", DEMO)
    auth.create_user("an_analyst", "An Analyst", "analyst", _top(), "Passw0rd-long-1", "test", must_change=False)
    with tx() as conn:
        conn.execute(sa.text("INSERT INTO gov.distribution_lists (unit_id, kind, name, emails) VALUES (:u, 'responders', 'Responders', "
                             "ARRAY['field@example.org'])"), dict(u=_top()))
    rec = {"name": "Test event", "alerts": [{"alert_id": "AL-1", "severity": "high", "severe_area_m2": 900, "severe": 5, "structures": 6,
                                              "centroid_lat": 24.86, "centroid_lon": 67.01}]}
    officer = auth.public_user("test_officer", auth.get_user("test_officer"))
    notify.on_review("scene_x", rec, "AL-1", "confirmed", officer, "checked", "an_analyst")
    got = _sent("alert_confirmed")
    assert [m["recipient_username"] for m in got if m["channel"] == "inbox"] == ["an_analyst"]
    sent = _sent("alert_dispatched")                     # the responders get it as a dispatch, with a link to report back (api/dispatch.py)
    assert [m["recipient_email"] for m in sent if m["channel"] == "email"] == ["field@example.org"]
    assert notify.LIMITS_TEXT in sent[0]["body"] and "24.86000, 67.01000" in sent[0]["body"] and "?field=" in sent[0]["body"]


def test_an_approval_request_tells_the_other_administrator_not_the_requester():
    top = _top()
    auth.create_user("adm_one", "Admin One", "admin", top, "Passw0rd-long-1", "test", must_change=False)
    auth.create_user("adm_two", "Admin Two", "admin", top, "Passw0rd-long-1", "test", must_change=False)
    for name, rec in auth.users().items():
        if rec["role"] == "admin" and name not in ("adm_one", "adm_two"):
            auth.update_user(name, active=False)
    me = auth.public_user("adm_one", auth.get_user("adm_one"))
    r = approvals.submit("threshold_change", "alert_reminder_hours", {"value": 3, "reason": "test: remind sooner"}, me)
    assert r["status"] == "pending"
    told = {m["recipient_username"] for m in _sent("approval_requested")}
    assert told == {"adm_two"}


def test_silence_escalates_once(monkeypatch):
    monkeypatch.setenv("ENVIROSENSE_NOTIFY_DEFAULT_EMAIL", DEMO)
    with tx() as conn:
        conn.execute(sa.text("INSERT INTO gov.distribution_lists (unit_id, kind, name) VALUES (:u, 'supervisor', 'Supervisor')"), dict(u=_top()))
    incident_register.open_incident("audit_chain", "serious", "Nobody looks at this", "test", "system (test)", "check", None)
    assert notify.reminders()["incident_escalated"] == 0                               # not yet past the 24 h
    first = notify.reminders(ahead_hours=25)
    second = notify.reminders(ahead_hours=25)
    assert first["incident_escalated"] == 1 and second["incident_escalated"] == 0
    assert any(m["recipient_email"] == DEMO for m in _sent("incident_escalated"))


def test_the_inbox_shows_my_messages_and_marks_them_read():
    incident_register.open_incident("other", "medium", "For the inbox", "test", "system (test)", "check", None)
    box = c.get("/api/notifications").json()
    assert box["unread"] >= 1 and box["items"][0]["channel"] == "inbox"
    assert c.post("/api/notifications/read-all").json()["read"] >= 1
    assert c.get("/api/notifications").json()["unread"] == 0


def test_the_outbox_is_for_governance_staff_only(login_as):
    assert c.get("/api/gov/notifications", headers=login_as("an_analyst2", "analyst")).status_code == 403
    r = c.get("/api/gov/notifications", headers=login_as("an_auditor", "auditor"))
    assert r.status_code == 200 and r.json()["transport"]["transport"] == "file"
