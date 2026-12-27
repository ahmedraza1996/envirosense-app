"""My work: every role lands on what is waiting for it; an item counts only work this person may do."""
from fastapi.testclient import TestClient

from app.api import approvals, auth
from app.api.main import app

c = TestClient(app)


def _titles(h):
    r = c.get("/api/my-work", headers=h)
    assert r.status_code == 200, r.text
    return r.json(), {i["key"]: i for i in r.json()["items"]}


def test_a_request_shows_as_waiting_for_the_approver_and_as_pending_for_the_filer(login_as):
    a, b, an = login_as("mw_admin_a", "admin"), login_as("mw_admin_b", "admin"), login_as("mw_analyst", "analyst")
    req = approvals.submit("threshold_change", "alert_reminder_hours", {"value": 5, "reason": "test: my work shows this"}, auth.get_user("mw_admin_a"))
    try:
        _, mine = _titles(a)
        assert mine["mine_pending"]["count"] >= 1 and "approvals" not in mine          # you cannot approve your own request
        body, theirs = _titles(b)
        assert theirs["approvals"]["count"] >= 1 and theirs["approvals"]["section"] == "approvals"
        assert body["role_line"].startswith("You run the system")
        assert [i["tone"] for i in body["items"]] == sorted((i["tone"] for i in body["items"]), key=["red", "amber", "neutral"].index)   # most urgent first
        body, items = _titles(an)
        assert "approvals" not in items and "access_due" not in items and "proposals" not in items   # an analyst never sees administrators' work
        assert body["role_line"].startswith("You assess imagery")
    finally:
        approvals.withdraw(req["id"], auth.get_user("mw_admin_a"))


def test_my_work_needs_a_signed_in_user():
    assert c.get("/api/my-work", headers={"Authorization": "Bearer nonsense"}).status_code == 401
