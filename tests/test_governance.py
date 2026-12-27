"""Governance controls that can be tested without a GPU: the approved default model."""
import json

from fastapi.testclient import TestClient

from app.api import engines
from app.api.main import app
from app.db import semantic


def test_default_model_is_the_approved_one():
    models = {"unet_a": {}, "unet_b": {}}
    assert engines.approved_default(models) is None                       # the approved model is not among these: no silent default
    semantic.sync_models({"unet_a": {"kind": "unet"}, "unet_b": {"kind": "unet"}})
    semantic.approve_model("unet_b", "t", "test approval of b")
    assert engines.approved_default(models) == "unet_b"
    semantic.approve_model("unet_a", "t", "test approval of a")
    assert engines.approved_default(models) == "unet_a" and semantic.approved_model()["previous"] == "unet_b"
    assert engines.approved_default({"unet_b": {}}) is None               # approved model not available here


def test_models_endpoint_marks_exactly_one_approved_default():
    models = TestClient(app).get("/api/models").json()
    flagged = [m["id"] for m in models if m["approved_default"]]
    assert flagged == [semantic.approved_id()]


# ---- audit log, review history, gates, provenance -------------------------------------------------------------

import pytest

from app.api import audit, auth, gates, provenance, reviews


def _owner(sql):
    """What someone with the owner's rights on the database server can do (the application's own role cannot)."""
    from app.db import engine as dbe
    with dbe.engine("owner").begin() as c:
        c.exec_driver_sql(sql)


def test_audit_chain_detects_tampering():
    audit.verify()
    _owner("ALTER TABLE audit.log DISABLE TRIGGER USER; TRUNCATE audit.log; ALTER TABLE audit.log ENABLE TRIGGER USER")
    assert audit.verify()["ok"] and audit.verify()["entries"] == 0
    audit.log("assess", "A. Analyst", "aid1", model="m")
    audit.log("review", "A. Analyst", "aid1", status="confirmed")
    audit.log("export", None, "aid1", kind="alerts.csv")
    assert audit.verify() == {"ok": True, "entries": 3, "first_bad_line": None, "reason": ""}
    assert [r["actor"] for r in audit.read("aid1")] == ["A. Analyst", "A. Analyst", "unknown"]
    _owner("ALTER TABLE audit.log DISABLE TRIGGER USER; "
           "UPDATE audit.log SET detail = replace(detail::text, 'confirmed', 'dismissed')::json WHERE seq = 2; "
           "ALTER TABLE audit.log ENABLE TRIGGER USER")                                                            # edit an entry
    assert audit.verify()["ok"] is False and audit.verify()["first_bad_line"] == 2
    _owner("ALTER TABLE audit.log DISABLE TRIGGER USER; DELETE FROM audit.log WHERE seq = 2; ALTER TABLE audit.log ENABLE TRIGGER USER")   # remove one
    assert audit.verify()["ok"] is False


def test_the_database_itself_refuses_to_change_or_break_the_audit_chain():
    import sqlalchemy as sa
    from sqlalchemy import exc
    from app.db import engine as dbe
    audit.log("assess", "a", "x")
    audit.log("review", "a", "x")
    for sql in ("UPDATE audit.log SET actor = 'someone else'", "DELETE FROM audit.log", "TRUNCATE audit.log"):
        with pytest.raises(exc.DBAPIError, match="append-only|permission denied"):
            with dbe.tx() as c:                                                                  # the application's role
                c.execute(sa.text(sql))
    with pytest.raises(exc.DBAPIError, match="does not follow the last one"):
        with dbe.tx() as c:
            c.execute(sa.text("INSERT INTO audit.log (seq, utc, action, actor, prev, hash) VALUES (7, now(), 'x', 'y', repeat('0', 64), repeat('1', 64))"))
    assert audit.verify() == {"ok": True, "entries": 2, "first_bad_line": None, "reason": ""}


def _rec():
    return {"id": "a", "pair_id": "p", "scene": {"disaster": "d", "pair_id": "p"}, "model": {"id": "unet_paired_mis", "label": "m"},
            "alerts": [_alert("AL-1"), _alert("AL-2")], "created_utc": "2026-11-02 00:00:00"}


REC = {"alerts": [{"alert_id": "AL-1"}, {"alert_id": "AL-2"}]}      # only the ids matter for counts()


def test_review_needs_name_and_reason_and_keeps_history():
    off = lambda status, note, by: reviews.set_review("a", _rec(), "AL-1", status, note, by, "officer", "u_top")
    with pytest.raises(reviews.ReviewError):
        off("proposed", "ok", "")                                                          # no reviewer
    with pytest.raises(reviews.ReviewError):
        off("dismissed", "", "R1")                                                         # no reason
    with pytest.raises(reviews.ReviewError):
        off("retracted", "wrong", "R1")                                                    # only a confirmed alert is retracted
    with pytest.raises(reviews.ReviewError):
        off("confirmed", "ok", "R1")                                                       # nothing was proposed
    off("proposed", "checked with the fire brigade", "R1")
    with pytest.raises(reviews.ReviewError):
        off("confirmed", "ok", "R1")                                                       # nobody confirms their own proposal
    off("needs_info", "second look", "R2")
    off("proposed", "verified on site", "R2")
    off("confirmed", "agreed", "R3")
    with pytest.raises(PermissionError):
        reviews.set_review("a", _rec(), "AL-1", "retracted", "x", "A1", "analyst", "u_top")  # an analyst cannot retract
    e = off("retracted", "site visit found no damage", "R3")
    assert e["status"] == "retracted" and e["reviewed_by"] == "R3"
    assert [(h["status"], h["by"]) for h in e["history"]] == [("proposed", "R1"), ("needs_info", "R2"), ("proposed", "R2"), ("confirmed", "R3"), ("retracted", "R3")]
    assert reviews.counts(REC, reviews.load("a"))["retracted"] == 1
    # retracted alerts leave the default export, like dismissed ones
    rec = {**_scene_rec(), "alerts": [_alert("AL-1"), _alert("AL-2")]}
    shown = reviews.alerts_geojson(rec, reviews.load("a"))["features"]
    assert [f["id"] for f in shown] == ["AL-2"]
    gj = reviews.alerts_geojson(rec, reviews.load("a"))
    assert "DRAFT" in gj["properties"]["note"] and gj["properties"]["gates"] == rec["gates"]


def _scene_rec():
    return {"id": "x", "scene": {"disaster": "d", "pair_id": "p"}, "model": {"label": "m", "id": "m"}, "created_utc": "2026-11-02 00:00:00",
            "alert_rule": "r", "gates": [{"code": "DRAFT_ONLY", "level": "info", "message": ""}],
            "provenance": {"checkpoint": {"sha256": "ab" * 32}}}


def _alert(i):
    return {"alert_id": i, "severity": "high", "hull_lonlat": [[0, 0], [1, 0], [1, 1]], "severe_area_m2": 300.0, "building_area_m2": 400.0,
            "severe_share": 0.75, "structures": 4, "severe": 3, "area_m2": 900.0, "centroid_lat": 1.0, "centroid_lon": 2.0, "priority": 5.0}


def test_gates_flag_what_the_analyst_must_know():
    scene = {"source": "upload", "pixel_size_m": 2.0,
             "before": {"kind": "archive", "coverage": 0.3, "method": "phase correlation", "corrected": False, "response": 0.01}}
    codes = {g["code"] for g in gates.evaluate(scene, "unet_a", "unet_b")}
    assert {"LOW_BEFORE_COVERAGE", "REGISTRATION_SHIFT_ONLY", "ALIGNMENT_UNMEASURED", "COARSE_IMAGERY",
            "MODEL_NOT_APPROVED_DEFAULT", "POSITION_AS_FILED", "DRAFT_ONLY"} <= codes
    clean = {"source": "upload", "pixel_size_m": 0.5, "geo_offset_m": {"east": 3.0, "north": -2.0, "method": "manual"},
             "before": {"kind": "upload", "coverage": 0.99, "method": "disk+lightglue", "corrected": True, "rms_px": 1.2}}
    ok = gates.evaluate(clean, "unet_b", "unet_b")
    assert not [g for g in ok if g["level"] == "warn"] and "POSITION_ADJUSTED" in {g["code"] for g in ok}


def test_provenance_hashes_inputs_and_checkpoint(tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "best.pt").write_bytes(b"weights")
    img = tmp_path / "post.png"
    img.write_bytes(b"pixels")
    p = provenance.build({"after": img, "before": "archive: 2 tiles"}, tmp_path / "run", {"review_confidence": 0.6})
    import hashlib
    assert p["inputs"]["after"]["sha256"] == hashlib.sha256(b"pixels").hexdigest()
    assert p["inputs"]["before"] == {"source": "archive: 2 tiles"}
    assert p["checkpoint"]["sha256"] == hashlib.sha256(b"weights").hexdigest() and p["thresholds"]["review_confidence"] == 0.6
    assert p["software"]["python"]


def test_review_endpoint_logs_nothing_for_an_unknown_assessment(login_as):
    from app.api import audit as _audit
    from app.api import service
    c = TestClient(app)
    # unknown assessment: 404, and nothing is logged for it
    r = c.put("/api/assessments/nope/alerts/AL-1/review", json={"status": "proposed"})
    assert r.status_code == 404 and _audit.read() == []
    assert c.get("/api/audit/verify", headers=login_as("an_auditor", "auditor")).json()["ok"] is True


def test_retention_rule_deletes_only_expired_uploads(tmp_path, monkeypatch, make_upload):
    from app.api import uploads
    monkeypatch.setattr(uploads, "RETENTION", tmp_path / "retention.json")
    top = next(iter(auth.units()))
    old, recent, busy = (make_upload(top, "t", "old", 40), make_upload(top, "t", "recent", 5), make_upload(top, "t", "busy", 40, job="running"))
    assert uploads.expired(None) == []                                                # no rule: nothing is ever deleted
    assert set(uploads.expired(30)) == {old}                                          # an old upload that is still being processed is left alone
    from app.db import semantic
    real = semantic.threshold
    monkeypatch.setattr(semantic, "threshold", lambda k: 30.0 if k == "upload_retention_days" else real(k))    # the governed period (0021)
    assert set(uploads.purge_expired()) == {old}
    assert not make_upload.folder(old).exists() and make_upload.folder(recent).exists() and make_upload.folder(busy).exists()   # the recent and busy ones stay
    last = audit.read()[-1]
    assert last["action"] == "delete_upload" and last["actor"].startswith("system")


def test_policy_endpoint_gives_the_upload_notice():
    p = TestClient(app).get("/api/policy").json()
    assert "kept until you delete" in p["notice"] and p["upload_retention_days"] is None


# ---- traceability, documentation completeness, incident candidates (controls A3, X2, I1) ----------------------------

def test_exported_alert_traces_to_its_inputs_and_checkpoint():
    rec = {**_scene_rec(), "alerts": [_alert("AL-1")],
           "provenance": {"checkpoint": {"sha256": "ab" * 32}, "inputs": {"after": {"sha256": "cd" * 32}, "before": {"sha256": "ef" * 32}},
                          "thresholds": {"review_confidence": 0.7}}}
    p = reviews.alerts_geojson(rec, {"alerts": {}})["features"][0]["properties"]
    assert (p["checkpoint_sha256"], p["after_sha256"], p["before_sha256"], p["review_confidence"]) == ("ab" * 32, "cd" * 32, "ef" * 32, 0.7)
    row = reviews.alerts_csv(rec, {"alerts": {}}).splitlines()
    assert {"after_sha256", "before_sha256", "review_confidence"} <= set(row[0].split(",")) and "cd" * 32 in row[1]


def test_every_control_in_place_names_evidence_that_exists():
    """Documentation completeness: every control in governance/controls.json names evidence that exists (a test function, a file, a live check), and
    every framework requirement is carried by at least one control."""
    from pathlib import Path
    from app.api import compliance
    app_dir = Path(__file__).resolve().parents[1]
    missing = []
    for c in compliance.controls()["controls"]:
        for e in c["evidence"]:
            if e["type"] == "test":
                path, _, name = e["ref"].partition("::")
                f = app_dir / path
                if not f.exists() or f"def {name}(" not in f.read_text():
                    missing.append(f"{c['id']}: {e['ref']}")
            elif e["type"] in ("file", "file_contains") and not (app_dir / e["ref"]).resolve().exists():
                missing.append(f"{c['id']}: {e['ref']}")
            elif e["type"] == "live" and e["check"] not in compliance.LIVE:
                missing.append(f"{c['id']}: live check {e['check']}")
    assert missing == []
    tags = {(k, t) for c in compliance.controls()["controls"] for k, v in c["frameworks"].items() for t in v}
    assert all((f["key"], r["id"]) in tags for f in compliance.frameworks()["frameworks"] for r in f["requirements"])
    for name in ("acceptance_criteria.md", "acceptance_criteria.json", "incident_procedure.md", "oversight_test_protocol.md", "intended_use.md", "roles.md",
                 "ai_policy.md", "impact_assessment.md"):
        assert (app_dir / "governance" / name).exists(), name


def test_incident_report_lists_retractions_denied_actions_and_failed_sign_ins():
    from app.api import incidents
    rec = {**_rec(), "id": "asm1"}
    off = lambda status, note, by: reviews.set_review("asm1", rec, "AL-1", status, note, by, "officer", "u_top")
    off("proposed", "ok", "R1")
    off("confirmed", "agreed", "R2")
    off("retracted", "field visit found no damage", "R2")
    audit.log("denied", "ana", None, method="GET", path="/api/assessments/x/export.csv", needed="export")
    for _ in range(2):
        audit.log("login_failed", "kim", None, username="kim", reason="wrong username or password")
    audit.log("model_approval", "adm", None, previous="a", model="b", reason="ablation result")
    c = incidents.collect()
    assert [r["reason"] for r in c["retractions"]] == ["field visit found no damage"] and len(c["denied"]) == 1
    assert c["failed_by_user"] == {"kim": 2} and c["chain"]["ok"] and len(c["model_approvals"]) == 1
    text = incidents.markdown(c)
    assert "asm1 / AL-1: field visit found no damage" in text and "kim: 2" in text and "export.csv" in text


def test_compliance_says_in_words_what_is_wrong_and_what_to_do():
    from app.api import compliance
    reg = compliance.register()
    for c in reg["controls"]:
        assert all(e["how"] for e in c["evidence"])
        if c["status"] == "met":
            assert c["problem"] is None and c["next_action"] is None
        else:
            assert c["problem"] and c["next_action"]
    assert any(c["weak"] for c in reg["controls"])


def test_a_skipped_test_reads_not_run_not_failed(monkeypatch, tmp_path):
    from app.api import compliance
    ev = {"type": "test", "ref": "tests/test_governance.py::test_a_skipped_test_reads_not_run_not_failed"}
    out = compliance._check(ev, {"finished_utc": "2026-12-27 10:00:00", "tests": {"test_a_skipped_test_reads_not_run_not_failed": "skipped"}})
    assert out["status"] == compliance.UNKNOWN and "not run" in out["detail"]
