"""Events: an analyst records a disaster, uploads its image pairs as one ZIP, and every pair is queued for assessment at once."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import audit, auth, events, service, uploads
from app.api.main import app
from app.db import engine as dbe

c = TestClient(app)
EVENT = {"name": "Karachi urban flood", "disaster_type": "flooding", "event_date": "2026-08-20", "place": "Karachi",
         "source": "Maxar Open Data", "licence": "CC BY-NC 4.0", "rights_confirmed": True}
CORNERS = {"west": 67.0, "south": 24.8, "east": 67.01, "north": 24.81}


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (90, 120, 60)).save(buf, "JPEG")
    return buf.getvalue()


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, bytes) else json.dumps(data))
    return buf.getvalue()


@pytest.fixture()
def quiet(tmp_path, monkeypatch):
    """Uploads land in a temporary folder, the approved model is a stand-in, and no worker starts."""
    monkeypatch.setattr(uploads, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(uploads, "_ensure_worker", lambda: None)
    from app.api import engines
    monkeypatch.setattr(service, "models", lambda: {"unet_x": {"kind": "unet"}})
    monkeypatch.setattr(engines, "approved_default", lambda models: "unet_x")


def test_creating_an_event_needs_source_licence_and_rights(quiet):
    assert c.post("/api/events", json={**EVENT, "source": ""}).status_code == 400
    r = c.post("/api/events", json={**EVENT, "rights_confirmed": False})
    assert r.status_code == 400 and "right to process" in r.text
    r = c.post("/api/events", json=EVENT)
    assert r.status_code == 200, r.text
    ev = r.json()
    assert ev["id"].startswith("evt_") and ev["pairs"] == 0 and ev["rights_confirmed_by"] == "test_officer"
    assert audit.read()[-1]["action"] == "event_created"
    assert [e["id"] for e in c.get("/api/events").json()] == [ev["id"]]


def test_a_zip_of_pairs_is_queued_for_assessment_at_once(quiet):
    ev = c.post("/api/events", json=EVENT).json()
    data = _zip({"north/before.jpg": _jpeg(), "north/after.jpg": _jpeg(), "north/metadata.json": {"name": "North block", "after_corners": CORNERS},
                 "south/pre.jpg": _jpeg(), "south/post.jpg": _jpeg(), "south/metadata.json": {"after_corners": CORNERS},
                 "east/after.jpg": _jpeg(),                                                # a plain image without corners: skipped, with why
                 "west/photo.jpg": _jpeg(), "__MACOSX/._x": b"x"})
    r = c.post(f"/api/events/{ev['id']}/pairs", files={"archive": ("pairs.zip", data, "application/zip")})
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["added"]) == 2
    assert {s["pair"] for s in out["skipped"]} == {"east", "west"}
    with dbe.tx() as conn:
        jobs = dbe.rows(conn, "SELECT u.event_id, u.model_id, u.source, j.state FROM ingest.uploads u JOIN ingest.jobs j ON j.upload_id = u.id")
    assert len(jobs) == 2 and all(j["event_id"] == ev["id"] and j["model_id"] == "unet_x" and j["state"] == "queued" for j in jobs)
    assert all(j["source"] == "Maxar Open Data" for j in jobs)                     # the event's source and licence travel with every pair
    detail = c.get(f"/api/events/{ev['id']}").json()
    assert detail["pairs"] == 2 and detail["processing"] == 2 and {i["name"] for i in detail["items"]} == {"Karachi urban flood · North block", "Karachi urban flood · south"}


def test_only_the_events_own_unit_sees_it_and_adds_pairs(quiet, login_as):
    ev = c.post("/api/events", json=EVENT).json()
    other = auth.create_unit("Other province", next(iter(auth.units())), "test")["id"]   # a child unit does not see its parent's events
    h = login_as("other_analyst", "analyst", other)
    assert c.get(f"/api/events/{ev['id']}", headers=h).status_code == 404
    assert c.post(f"/api/events/{ev['id']}/pairs", headers=h, files={"archive": ("p.zip", _zip({"after.tif": b"x"}), "application/zip")}).status_code == 404


def test_zip_reading_refuses_paths_and_needs_named_images():
    pairs, _ = events.read_zip(_zip({"../../etc/before.jpg": _jpeg(), "../../etc/after.jpg": _jpeg(), "../../etc/metadata.json": {"after_corners": CORNERS}}))
    assert pairs == []                                                          # entries that climb out of the archive are ignored
    pairs, _ = events.read_zip(_zip({"area/block 1/after.jpg": _jpeg(), "area/block 1/metadata.json": {"after_corners": CORNERS}}))
    assert len(pairs) == 1 and pairs[0]["after"][0] == "after.jpg" and pairs[0]["before"] is None   # only file names are kept
    with pytest.raises(events.EventError):
        events.read_zip(b"not a zip")
    pairs, skipped = events.read_zip(_zip({"a/image1.jpg": _jpeg()}))
    assert not pairs and "before/pre or after/post" in skipped[0]["why"]


def test_an_analyst_can_create_an_event_but_an_auditor_cannot(quiet, login_as):
    assert c.post("/api/events", json=EVENT, headers=login_as("an_analyst", "analyst")).status_code == 200
    assert c.post("/api/events", json=EVENT, headers=login_as("an_auditor", "auditor")).status_code == 403
