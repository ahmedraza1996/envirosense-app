"""Example before/after pairs offered in the upload dialog (api/examples.py)."""
import json

from fastapi.testclient import TestClient

from app.api import examples
from app.api.main import app

client = TestClient(app)


def _example(root, name, files, **meta):
    d = root / name
    d.mkdir()
    (d / "metadata.json").write_text(json.dumps({"name": name.title(), "disaster_type": "fire", "event_date": "2020-01-02",
                                                 "source": "test source", "licence": "CC BY 4.0", **meta}))
    for f in files:
        (d / f).write_bytes(b"image " + f.encode())


def test_examples_list_only_complete_pairs_and_serve_only_their_own_files(tmp_path, monkeypatch, login_as):
    _example(tmp_path, "jpeg_pair", ["post.jpg", "pre.jpg", "post.tif", "pre.tif"])    # both: the JPEG pair is offered
    _example(tmp_path, "tif_only", ["post.tif"])                                          # no before image: offered without one
    _example(tmp_path, "no_images", [])                                                   # nothing to upload: not offered
    (tmp_path / "secret.txt").write_text("not an example")
    monkeypatch.setattr(examples, "EXAMPLES", tmp_path)

    ex = {e["id"]: e for e in examples.list_examples()}
    assert set(ex) == {"jpeg_pair", "tif_only"}
    assert (ex["jpeg_pair"]["after"], ex["jpeg_pair"]["before"]) == ("post.jpg", "pre.jpg") and ex["jpeg_pair"]["licence"] == "CC BY 4.0"
    assert (ex["tif_only"]["after"], ex["tif_only"]["before"]) == ("post.tif", None)

    analyst = login_as("ex_analyst", "analyst")
    assert [e["id"] for e in client.get("/api/examples", headers=analyst).json()] == ["jpeg_pair", "tif_only"]
    assert client.get("/api/examples/jpeg_pair/post.jpg", headers=analyst).content == b"image post.jpg"
    assert client.get("/api/examples/jpeg_pair/metadata.json", headers=analyst).json()["source"] == "test source"
    for bad in ("jpeg_pair/post.tif", "jpeg_pair/..%2Fsecret.txt", "..%2Fsecret.txt/metadata.json", "no_images/metadata.json"):
        assert client.get(f"/api/examples/{bad}", headers=analyst).status_code == 404, bad

    # only those who may upload fetch examples (the auditor has no upload right)
    assert client.get("/api/examples", headers=login_as("ex_auditor", "auditor")).status_code == 403


def test_no_examples_folder_means_no_examples(tmp_path, monkeypatch):
    monkeypatch.setattr(examples, "EXAMPLES", tmp_path / "missing")
    assert examples.list_examples() == []
