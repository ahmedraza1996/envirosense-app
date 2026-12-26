"""Governance journeys: incidents are assigned and due, close in two steps when urgent, resolve themselves when their check recovers; risks get
proposals; thresholds show their origin and review; decisions show where they came from; idle accounts are disabled; overdue incidents escalate."""
import pytest
import sqlalchemy as sa
from sqlalchemy import exc

from app.api import auth, compliance, decisions, incident_register, monitoring, notify, risks, sensors
from app.db import engine as dbe
from app.db import semantic


def _top():
    return next(iter(auth.units()))


def _user(name, role):
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), role, _top(), "Passw0rd-long-1", "test", must_change=False)
    return auth.get_user(name) | {"username": name}


def test_a_reported_incident_is_assigned_by_rota_with_a_due_date_and_a_suggested_risk():
    a, b = _user("rota_officer_a", "officer"), _user("rota_officer_b", "officer")
    inc = incident_register.open_incident("wrong_alert", "medium", "Alert over an empty car park", "", "someone", "person", _top())
    assert inc["assignee"] in inc["handlers"] and {a["username"], b["username"]} <= set(inc["handlers"])
    assert inc["due_utc"] and inc["risk_id"] == "R02" and inc["state"] == "open"
    first = inc["assignee"]
    inc2 = incident_register.open_incident("security", "low", "Odd sign-in from a new place", "", "someone", "person", _top())
    assert inc2["assignee"] != first                                                  # fewest open incidents first
    acts = [e["action"] for e in inc["events"]]
    assert acts[:3] == ["opened", "assigned", "risk_linked"] and "next_step" in inc and first in inc["next_step"]
    passed = incident_register.decline(inc["id"], auth.get_user(first) | {"username": first}, "on leave this week")
    assert passed["assignee"] not in (None, first)
    with pytest.raises(incident_register.IncidentError):                             # only the assignee passes it on
        incident_register.decline(inc["id"], auth.get_user(first) | {"username": first}, "not mine any more")


def test_a_low_incident_closes_in_one_step_and_an_urgent_one_needs_a_second_person():
    a, b = _user("close_officer_a", "officer"), _user("close_officer_b", "officer")
    low = incident_register.open_incident("other", "low", "Typo in an export label", "", "someone", "person", _top())
    done = incident_register.resolve(low["id"], a, "label text out of date", "label corrected in the export template")
    assert done["state"] == "closed" and done["resolved_by"] == done["closed_by"] == a["username"]
    high = incident_register.open_incident("model_quality", "high", "Floods graded as no damage", "", "someone", "person", _top())
    incident_register.assess(high["id"], a, "confirmed on two events", risk_id="R01")
    assert incident_register.resolve(high["id"], a, "flood class under-trained", "flood alerts marked for review")["state"] == "resolved"
    with pytest.raises(incident_register.IncidentError):
        incident_register.close(high["id"], a)
    assert incident_register.close(high["id"], b)["state"] == "closed"
    other = incident_register.open_incident("security", "serious", "Unknown account exported alerts", "", "someone", "person", _top())
    incident_register.resolve(other["id"], a, "shared password", "account disabled and password policy enforced")
    with pytest.raises(exc.DBAPIError, match="urgent_closed_by_second_person"):     # the database holds the rule too
        with dbe.tx() as c:
            c.execute(sa.text("UPDATE gov.incidents SET state = 'closed', closed_by = resolved_by, closed_at = now() WHERE id = :i"), dict(i=other["id"]))


def test_a_check_incident_resolves_itself_when_the_check_has_passed_long_enough():
    inc = incident_register.open_incident("data_drift", "medium", "More uploaded images are unlike the training images", "", "system (monitoring)",
                                          "check", dedup_key="drift")
    drift = sensors.get("drift")
    assert sensors._record(drift, {"ok": False, "text": "6 of 10 unusual"}, inc["id"]) is False
    assert sensors._record(drift, {"ok": True, "text": "1 of 10 unusual"}, None) is False      # passing, but not for long enough
    with dbe.tx() as c:
        c.execute(sa.text("UPDATE gov.check_status SET passing_since = now() - interval '8 days' WHERE key = 'drift'"))
    assert sensors._record(drift, {"ok": True, "text": "1 of 10 unusual"}, None) is True
    out = incident_register.auto_resolve("drift", semantic.threshold("auto_resolve_days"), "system (monitoring)")
    assert out["state"] == "closed" and out["closed_by"] == "system (monitoring)"
    st = next(s for s in monitoring.statuses() if s["key"] == "drift")
    assert st["ok"] is True and st["incident_id"] == inc["id"] and st["incident_state"] == "closed" and st["thresholds"][0]["key"] == "drift_ratio"


def test_a_risk_that_keeps_getting_incidents_gets_a_proposal_a_person_accepts():
    old = risks.get("R05")
    for i in range(3):
        incident_register.open_incident("other", "low", f"Fast confirmation number {i}", "", "someone", "person", _top())
    with dbe.tx() as c:
        c.execute(sa.text("UPDATE gov.incidents SET risk_id = 'R05'"))
    ids = risks.propose_rescores()
    assert len(ids) == 1 and risks.propose_rescores() == []                          # one pending proposal per risk and level
    p = risks.proposals()[0]
    assert p["kind"] == "rescore" and p["proposal"] == {"likelihood": old["likelihood"] + 1} and p["proposed_by"] == risks.PROPOSER
    assert risks.get("R05")["likelihood"] == old["likelihood"]                       # nothing applied until a person accepts
    adm = _user("prop_admin", "admin")
    risks.decide(p["id"], adm, True)
    assert risks.get("R05")["likelihood"] == old["likelihood"] + 1 and risks.get("R05")["pending_proposals"] == 0
    risks.update("R05", {"likelihood": old["likelihood"]}, "t", "restore the seeded value for other tests")


def test_thresholds_show_origin_owner_and_review():
    t = next(x for x in semantic.thresholds() if x["key"] == "live_precision_floor")
    assert t["origin"] == "initial" and t["set_by"] == "Initial setup" and t["owner"] and t["rationale"] and t["used_by"] and t["needs_review"]
    with pytest.raises(ValueError):
        semantic.review_threshold("live_precision_floor", "adm", "ok")
    r = semantic.review_threshold("live_precision_floor", "adm", "still right after the last quarter's data")
    assert r["reviewed_by"] == "adm" and not r["needs_review"]
    with dbe.tx() as c:
        c.execute(sa.text("UPDATE sem.threshold_meta SET reviewed_by = NULL, reviewed_at = NULL, review_note = NULL WHERE key = 'live_precision_floor'"))


def test_decisions_say_where_they_came_from():
    decisions.record("threshold", "Threshold x changed from 1 to 2", "measured on validation", "a", "b", "approval request 7")
    decisions.record("imported", "An old decision", "kept in the old log", "Principal investigator")
    got = {d["kind"]: d for d in decisions.list_decisions()}
    assert got["threshold"]["origin"] == "app" and got["threshold"]["approval_id"] == 7 and got["imported"]["origin"] == "historical"


def test_an_idle_account_is_disabled_by_the_system():
    _user("idle_analyst", "analyst"), _user("busy_analyst", "analyst"), _user("idle_keeper", "admin")
    with dbe.tx() as c:
        c.execute(sa.text("UPDATE iam.users SET created_at = now() - interval '200 days', last_login_at = now() - interval '120 days' "
                          "WHERE username = 'idle_analyst'"))
    assert compliance.disable_idle_accounts() == ["idle_analyst"]
    assert not auth.get_user("idle_analyst")["active"] and auth.get_user("busy_analyst")["active"]


def test_an_overdue_incident_reaches_its_assignee_and_is_marked_escalated():
    _user("due_officer", "officer")
    inc = incident_register.open_incident("other", "medium", "Export failed for one unit", "", "someone", "person", _top())
    with dbe.tx() as c:
        c.execute(sa.text("UPDATE gov.incidents SET due_at = now() - interval '1 hour' WHERE id = :i"), dict(i=inc["id"]))
    assert incident_register.counts()["overdue"] == 1
    assert notify.reminders()["incident_overdue"] == 1 and notify.reminders()["incident_overdue"] == 0          # told once per step and due date
    assert [e["action"] for e in incident_register.get(inc["id"])["events"]][-1] == "escalated"


def test_a_high_risk_cannot_be_accepted():
    r = risks.get("R04")
    assert risks.band(r["score"]) == "high"                       # the band comes from the risk framework (configuration)
    with pytest.raises(risks.RiskError, match="cannot be accepted"):
        risks.update("R04", {"status": "accepted"}, "t", "we will live with this one")
