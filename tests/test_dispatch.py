"""Dispatch: a confirmed alert reaches the responders with a response link; silence escalates; field results come back as ground truth."""
import re

import pytest
from fastapi.testclient import TestClient

from app.api import auth, dispatch, sensors
from app.api.main import app
from app.db import engine as dbe

c = TestClient(app)
REC = {"scene": {"name": "Korangi block 4"}, "alerts": [
    {"alert_id": "A1", "severity": "high", "centroid_lat": 24.83, "centroid_lon": 67.12, "severe_area_m2": 1800, "severe": 12, "structures": 30, "member_ids": ["s1"]},
    {"alert_id": "A2", "severity": "medium", "centroid_lat": 24.84, "centroid_lon": 67.13, "severe_area_m2": 400, "severe": 3, "structures": 20, "member_ids": ["s2"]}]}


@pytest.fixture(autouse=True)
def responders():
    """The top unit's responders list (the reset empties it) with one address, as an authority would have."""
    with dbe.tx() as conn:
        dbe.run(conn, "INSERT INTO gov.distribution_lists (unit_id, kind, name, emails) VALUES (:u, 'responders', 'National responders', "
                      "ARRAY['ops@example.org']) ON CONFLICT (unit_id, kind) DO UPDATE SET emails = EXCLUDED.emails", u=next(iter(auth.units())))


def _officer():
    return auth.public_user("test_officer", auth.get_user("test_officer")) | {"username": "test_officer", "unit": next(iter(auth.units()))}


def _dispatch(alert_id="A1", aid="area_test_1"):
    d = dispatch.on_confirmed(aid, REC, alert_id, _officer(), next(iter(auth.units())), "an_analyst")
    assert d is not None
    with dbe.tx() as conn:
        body = dbe.one(conn, "SELECT body FROM gov.notifications WHERE event = 'alert_dispatched' AND ref->>'dispatch' = :d", d=str(d["id"]))["body"]
    token = re.search(r"\?field=([A-Za-z0-9_-]+)", body).group(1)
    return d, token, body


def test_a_confirmed_alert_goes_to_the_responders_with_a_response_link():
    d, token, body = _dispatch()
    assert "Location: 24.83000, 67.12000" in body and "openstreetmap.org" in body and "Please acknowledge by" in body
    with dbe.tx() as conn:
        stored = dbe.one(conn, "SELECT token_sha256, status FROM wf.dispatches WHERE id = :i", i=d["id"])
    assert stored["status"] == "sent" and stored["token_sha256"] != token and token not in str(stored)      # only the hash is kept
    assert dispatch.on_confirmed("area_test_1", REC, "A1", _officer(), next(iter(auth.units())), None) is None   # one live dispatch per alert


def test_responders_report_back_through_the_link_without_signing_in():
    d, token, _ = _dispatch()
    v = c.get(f"/api/field/{token}", headers={"Authorization": "Bearer nonsense"}).json()
    assert v["open"] and v["status"] == "sent" and v["name"] == "Korangi block 4"
    r = c.post(f"/api/field/{token}", json={"action": "received", "who": "Rescue 1122 Korangi"})
    assert r.status_code == 200 and r.json()["status"] == "received"
    assert c.post(f"/api/field/{token}", json={"action": "not_as_described"}).status_code == 400          # needs a note
    r = c.post(f"/api/field/{token}", json={"action": "not_as_described", "note": "roofs intact, only debris on the road"})
    assert r.json()["status"] == "not_as_described" and not r.json()["open"]
    assert c.post(f"/api/field/{token}", json={"action": "confirmed_ground"}).status_code == 400            # a field result is final
    assert c.get("/api/field/not-a-real-token").status_code == 404
    fp = dispatch.field_precision()
    assert fp["results"] == 1 and fp["not_as_described"] == 1 and fp["precision"] == 0.0
    with dbe.tx() as conn:
        n = dbe.one(conn, "SELECT count(*) AS n FROM gov.notifications WHERE event = 'dispatch_response'")["n"]
    assert n >= 1                                                                                          # the officers were told


def test_silence_escalates_one_level_at_a_time_then_a_sensor_counts_it():
    d, token, _ = _dispatch("A2", "area_test_2")
    for level in (1, 2):
        with dbe.tx() as conn:
            dbe.run(conn, "UPDATE wf.dispatches SET ack_due_at = now() - interval '1 minute' WHERE id = :i", i=d["id"])
        assert dispatch.escalate()["escalated"] == 1
        with dbe.tx() as conn:
            assert dbe.one(conn, "SELECT level FROM wf.dispatches WHERE id = :i", i=d["id"])["level"] == level
    with dbe.tx() as conn:
        dbe.run(conn, "UPDATE wf.dispatches SET ack_due_at = now() - interval '1 minute' WHERE id = :i", i=d["id"])
        assert dbe.one(conn, "SELECT count(*) AS n FROM gov.notifications WHERE event = 'dispatch_escalated'")["n"] >= 2
    assert dispatch.escalate() == {"escalated": 0, "exhausted": 1}
    m = sensors.MEASURES["dispatches_unacknowledged"].fn({}, {})
    assert m["value"] == 1.0


def test_a_retraction_stands_the_dispatch_down_and_the_link_stops_taking_answers():
    d, token, _ = _dispatch()
    dispatch.stand_down("area_test_1", "A1", _officer(), "wrong image date")
    v = c.get(f"/api/field/{token}").json()
    assert v["status"] == "stood_down" and not v["open"]
    assert c.post(f"/api/field/{token}", json={"action": "received"}).status_code == 400


def test_a_dispatch_is_a_record():
    d, _, _ = _dispatch()
    with pytest.raises(Exception), dbe.tx() as conn:
        dbe.run(conn, "DELETE FROM wf.dispatches WHERE id = :i", i=d["id"])
    with pytest.raises(Exception), dbe.tx() as conn:
        dbe.run(conn, "UPDATE wf.dispatches SET facts = '{}' WHERE id = :i", i=d["id"])
    with pytest.raises(Exception), dbe.tx() as conn:
        dbe.run(conn, "DELETE FROM wf.dispatch_events WHERE dispatch_id = :i", i=d["id"])


def test_officers_see_the_board_and_record_a_phone_response(login_as):
    d, _, _ = _dispatch()
    assert c.get("/api/dispatch", headers=login_as("an_analyst", "analyst")).status_code == 403
    b = c.get("/api/dispatch").json()
    assert [x["id"] for x in b["dispatches"]] == [d["id"]] and b["counts"]["sent"] == 1
    r = c.post(f"/api/dispatch/{d['id']}/update", json={"action": "team_sent", "note": "by phone, team of 6"})
    assert r.status_code == 200 and r.json()["status"] == "team_sent" and r.json()["timeline"][-1]["via"] == "app"


def test_an_event_report_is_built_from_the_records_and_issued_by_an_officer(login_as, tmp_path, monkeypatch):
    from app.api import uploads
    monkeypatch.setattr(uploads, "UPLOADS", tmp_path / "uploads")
    ev = c.post("/api/events", json={"name": "Karachi urban flood", "disaster_type": "flooding", "source": "Maxar Open Data", "licence": "CC BY-NC 4.0",
                                     "rights_confirmed": True}).json()
    rep = c.get(f"/api/events/{ev['id']}/report").json()
    assert rep["body"].startswith("SITUATION REPORT: Karachi urban flood") and "No confirmed alerts yet." in rep["body"]
    assert c.post(f"/api/events/{ev['id']}/report", headers=login_as("an_analyst", "analyst")).status_code == 403
    r = c.post(f"/api/events/{ev['id']}/report")
    assert r.status_code == 200 and r.json()["issued"]
    with dbe.tx() as conn:
        assert dbe.one(conn, "SELECT count(*) AS n FROM wf.event_reports WHERE event_id = :e", e=ev["id"])["n"] == 1
