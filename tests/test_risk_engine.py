"""The risk engine, part 1: the risk framework and the sensors are configuration a second risk owner approves, not code; a sensor a person adds on
the Sensors page trips on what happens next and records a signal with its evidence; a person turns a signal into a risk proposal, or dismisses it."""
import copy

import pytest
import sqlalchemy as sa

from app.api import approvals, auth, monitoring, risk_framework, risks, sensors
from app.db import engine as dbe


def _top():
    return next(iter(auth.units()))


def _admin(name):
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), "admin", _top(), "Passw0rd-long-1", "test", must_change=False)
    return auth.get_user(name) | {"username": name}


FAST_APPROVAL = {"id": "approval_too_fast", "name": "Approval decided in under 30 seconds", "component": "approvals", "category": "regulatory",
                 "subcategory": "oversight_proof", "kind": "event", "source": "approval_decision", "severity": "medium", "action": "signal",
                 "rule": {"match": [{"field": "seconds_to_decide", "op": "<", "value": 30}, {"field": "decision", "op": "=", "value": "approved"}], "count": 1},
                 "description": "An approval given within half a minute of the request: was the change read?"}


def test_a_sensor_added_by_one_risk_owner_and_approved_by_another_trips_on_a_staged_approval():
    a, b = _admin("risk_owner_a"), _admin("risk_owner_b")
    res = sensors.propose(FAST_APPROVAL, "Approvals given in seconds cannot show the change was read", a)
    assert res["status"] == "pending"                                                  # nothing is watched until a second risk owner approves
    assert "approval_too_fast" not in {s["id"] for s in sensors.current()}
    assert any(p["id"] == "approval_too_fast" for p in sensors.listing()["proposed"])
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(res["id"], a, True)                                           # not by the person who asked
    approvals.decide(res["id"], b, True, "agreed")
    s = sensors.get("approval_too_fast")
    assert s["version"] == 1 and s["set_by"] == a["username"] and s["decision_ref"] == f"approval request {res['id']}"
    monitoring.check()                                                                 # the first pass starts reading after the sensor was set up
    staged = approvals.submit("threshold_change", "drift_ratio", {"value": 2.5, "reason": "a staged change to test the sensor"}, a)
    approvals.decide(staged["id"], b, True, "ok")                                      # decided within seconds of the request
    monitoring.check()
    sig = next(g for g in sensors.signals() if g["sensor_id"] == "approval_too_fast")
    assert sig["category"] == "regulatory" and sig["component"] == "approvals" and sig["state"] == "open"
    reqs = {e.get("kind") for e in sig["evidence"]["entries"]}
    assert "threshold_change" in reqs and all(e["seconds_to_decide"] < 30 for e in sig["evidence"]["entries"])
    with dbe.tx() as c:                                                                # the risk owners were told
        assert dbe.one(c, "SELECT count(*) AS n FROM gov.notifications WHERE event = 'risk_signal'")["n"] >= 1
    before = sig["occurrences"]
    monitoring.check()                                                                 # nothing new happened: the same signal, not a second one
    again = next(g for g in sensors.signals() if g["sensor_id"] == "approval_too_fast")
    assert again["id"] == sig["id"] and again["occurrences"] == before


def test_switching_a_sensor_off_is_a_new_version_and_it_stops_running():
    a, b = _admin("risk_owner_a"), _admin("risk_owner_b")
    off = {**sensors.get("disk_low"), "enabled": False}
    approvals.decide(sensors.propose(off, "Disk is monitored by the hosting provider", a)["id"], b, True)
    s = sensors.get("disk_low")
    assert s["version"] == 2 and s["enabled"] is False and [v["version"] for v in s["versions"]] == [2, 1]
    assert "disk_low" not in {x["id"] for x in sensors.current(enabled_only=True)}
    with pytest.raises(sa.exc.DBAPIError):                                             # every version is kept
        with dbe.tx() as c:
            c.execute(sa.text("UPDATE gov.sensors SET enabled = true WHERE id = 'disk_low'"))


def test_a_sensor_definition_is_checked_against_the_framework_and_the_catalogue():
    bad = [({**FAST_APPROVAL, "category": "weather"}, "unknown category"),
           ({**FAST_APPROVAL, "subcategory": "bias"}, "not a sub-category"),
           ({**FAST_APPROVAL, "rule": {"match": [{"field": "colour", "op": "=", "value": "x"}]}}, "has no field"),
           ({**FAST_APPROVAL, "rule": {"match": [{"field": "kind", "op": "<", "value": 3}]}}, "not a number"),
           ({**FAST_APPROVAL, "rule": {"match": [], "count": 3}}, "within how many minutes"),
           ({**sensors.get("drift"), "rule": {"op": "above", "compare": "fixed", "limit": {"threshold": "nonsense"}}}, "unknown threshold"),
           ({**sensors.get("drift"), "rule": {"op": "above", "compare": "rest", "segment": "hazard", "factor": 2}}, "no segments")]
    for defn, msg in bad:
        with pytest.raises(sensors.SensorError, match=msg):
            sensors.validate(defn)


def test_a_dry_run_shows_what_a_rule_would_raise_without_recording_anything():
    a = _admin("risk_owner_a")
    sensors.propose(FAST_APPROVAL, "first draft of the rule", a)                      # a pending request (not yet approved)
    r = sensors.dry_run({**sensors.get("disk_low"), "rule": {"op": "below", "compare": "fixed", "limit": 1.01, "min_n": 0}})
    assert r["ok"] is False and r["would_raise"] and r["period"] == "now"
    assert sensors.signals("all") == []


def test_a_person_turns_a_signal_into_a_risk_and_dismissing_needs_a_reason():
    a, b = _admin("risk_owner_a"), _admin("risk_owner_b")
    for _ in range(5):                                                                 # five failed sign-ins for one account in a few seconds
        from app.api import audit
        audit.log("login_failed", "visitor", username="nda.officer", reason="wrong password")
    with dbe.tx() as c:                                                                # the sensor is older than these entries
        c.execute(sa.text("INSERT INTO gov.check_status (key, label, last_run, ok, cursor) VALUES ('failed_signins', 'x', now(), true, 0)"))
    monitoring.check()
    sig = next(g for g in sensors.signals() if g["sensor_id"] == "failed_signins")
    assert sig["segment"] == "nda.officer" and sig["category"] == "security" and len(sig["evidence"]["entries"]) == 5
    with pytest.raises(sensors.SensorError, match="say why"):
        sensors.dismiss(sig["id"], a, "no")
    out = sensors.propose_risk([sig["id"]], a, {"risk": "Password guessing against officer accounts", "cause": "no lock-out after failed sign-ins",
                                                "category": "security", "subcategory": "unauthorised_access", "component": "access",
                                                "likelihood": 3, "severity": 4, "owner": "Administrator"}, "Seen on the officer account")
    assert sensors.signal(sig["id"])["state"] == "proposed"
    p = next(x for x in risks.proposals() if x["id"] == out["proposal"])
    assert p["source"] == "signal" and p["signal_ids"] == [sig["id"]]
    with pytest.raises(risks.RiskError, match="different risk owner"):
        risks.decide(out["proposal"], a, True, "my own proposal")
    risk = risks.decide(out["proposal"], b, True, "agreed")["risk"]
    assert risk["category"] == "security" and risk["component"] == "access" and risk["origin"] == "person"


def test_a_refused_self_approval_is_evidence_for_the_unauthorised_approval_sensor():
    a, b = _admin("risk_owner_a"), _admin("risk_owner_b")
    monitoring.check()
    req = approvals.submit("threshold_change", "drift_ratio", {"value": 2.5, "reason": "a change I then try to approve myself"}, a)
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(req["id"], a, True)
    monitoring.check()
    sig = next(g for g in sensors.signals() if g["sensor_id"] == "approval_refused")
    assert sig["evidence"]["entries"][-1]["reason"] == "own_request" and sig["evidence"]["entries"][-1]["actor"] == a["username"]


def test_the_framework_is_configuration_a_second_owner_approves_and_drives_the_register():
    a, b = _admin("risk_owner_a"), _admin("risk_owner_b")
    fw = risk_framework.current()
    assert [c["id"] for c in fw["categories"]] == ["algorithm", "regulatory", "infrastructure", "security", "ethical"]
    assert risks.band(16) == "high" and risks.get("R07")["category"] == "ethical"
    new = copy.deepcopy({k: fw[k] for k in ("categories", "components", "likelihood", "severity", "appetite")})
    new["appetite"] = [{**x, "min": 1, "max": 5} if x["band"] == "low" else {**x, "min": 6} if x["band"] == "medium" else x for x in new["appetite"]]
    new["components"].append({"id": "field_teams", "name": "Field teams"})
    res = risk_framework.propose(new, "Bring the medium band down to 6 and add field teams", a)
    assert res["status"] == "pending" and risks.band(6) == "low"
    approvals.decide(res["id"], b, True)
    assert risk_framework.current()["version"] == 2 and risks.band(6) == "medium"
    from app.api import decisions
    d = next(x for x in decisions.list_decisions() if x["kind"] == "framework")
    assert "component field_teams added" in d["decision"] and d["approved_by"] == b["username"]
    gone = copy.deepcopy(new)
    gone["categories"] = [c for c in gone["categories"] if c["id"] != "ethical"]        # a sensor and open risks still use it
    with pytest.raises(risk_framework.FrameworkError, match="still used"):
        risk_framework.propose(gone, "Drop the ethical category", a)
    broken = copy.deepcopy(new)
    broken["appetite"][-1]["may_accept"] = True
    with pytest.raises(risk_framework.FrameworkError, match="cannot allow accepting"):
        risk_framework.validate(broken)


def test_the_measured_gains_are_read_from_the_engines_own_records():
    from app.api import risk_gains
    g = risk_gains.gains()
    assert g["register"]["initial"] == 20 and set(g) >= {"register", "signals", "proposals", "speed", "policies", "agents"}
    assert g["proposals"]["share_accepted"] is None or 0 <= g["proposals"]["share_accepted"] <= 1
    assert g["agents"]["tokens_per_accepted_proposal"] is None or g["agents"]["tokens_per_accepted_proposal"] >= 0
