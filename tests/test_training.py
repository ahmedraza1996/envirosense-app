"""Governed training: datasets are checked and approved by a second person, runs are recipes with checked parameters approved by a second person,
the runner starts them one at a time within the server's limits and records what they did, runs made before the application are imported.

Everything is real (database rules, approvals, audit log, runner, subprocess) except the training job: the smoke-test recipe stands in for
src/seg_benchmark.py, and the dataset is a tiny xBD-layout tree in a temporary folder.
"""
import json
import subprocess
import sys
import threading
import time

import pytest
import sqlalchemy as sa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import approvals, audit, auth, decisions, training, training_routes
from app.api.main import authenticate
from app.db import engine as dbe
from app.training import runner


@pytest.fixture(autouse=True)
def _training_state(tmp_path, monkeypatch):
    """Empty train.* tables, run folders and data roots in the test's own folder, a runner that looks quickly and sees enough memory."""
    with dbe.engine("owner").begin() as c:
        c.exec_driver_sql("TRUNCATE train.epochs, train.runs, train.datasets RESTART IDENTITY CASCADE")
    monkeypatch.setattr(training, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(training, "DATA_ROOTS", [tmp_path / "data"])
    monkeypatch.setattr(runner, "POLL", 0.05)
    monkeypatch.setattr(runner, "free_ram_gb", lambda: 8.0)
    monkeypatch.setattr(runner, "outside_training", lambda: [])
    (tmp_path / "runs").mkdir()
    (tmp_path / "data").mkdir()
    yield


def _user(name, role="admin"):
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), role, next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    return {"username": name, **auth.get_user(name)}


def fake_xbd(root, splits=(("train", 3), ("test", 1), ("hold", 1))):
    """A tiny xBD-layout dataset: <split>/images, labels, targets, every pair complete."""
    for split, n in splits:
        for sub in ("images", "labels", "targets"):
            (root / split / sub).mkdir(parents=True, exist_ok=True)
        for i in range(n):
            pid = f"test-flood_{split}{i:05d}"
            for phase in ("pre", "post"):
                (root / split / "images" / f"{pid}_{phase}_disaster.png").write_bytes(b"\x89PNG fake " + phase.encode() * (i + 1))
                (root / split / "labels" / f"{pid}_{phase}_disaster.json").write_text(json.dumps({"features": {"xy": []}, "metadata": {"img_name": pid}}))
                (root / split / "targets" / f"{pid}_{phase}_disaster_target.png").write_bytes(b"\x89PNG mask")
    return root


SHEET = {"composition": "Five tiny fake pairs made by the test", "collection": "Written by the test fixture itself", "uses": "Only the tests of the training module",
         "limits": "Not real imagery: no model can learn anything from it"}


def approved_dataset(tmp_path, a1, a2, did="flood_small"):
    fake_xbd(tmp_path / "data" / did)
    training.register_dataset(did, "Small flood set", str(tmp_path / "data" / did), "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    training.set_datasheet(did, SHEET, a1)
    req = training.request_dataset_approval(did, "the test needs an approved dataset", a1)
    approvals.decide(req["id"], a2, True, "checked the counts")
    return training.get_dataset(did)


def smoke_run(a1, a2, name="smoke_one", dataset="flood_small", **params):
    req = training.request_run("smoke_test", dataset, None, {"epochs": 3, "seconds_per_epoch": 0.05, **params}, name, "show the pipeline end to end", a1)
    assert req["status"] == "pending"
    approvals.decide(req["id"], a2, True, "fine")
    return training.get_run(name)


# ---- datasets ---------------------------------------------------------------------------------------------------------

def test_dataset_registration_checks_the_layout_and_hashes_the_files(tmp_path):
    a1 = _user("train_admin_one")
    root = fake_xbd(tmp_path / "data" / "xbd_small")
    d = training.register_dataset("xbd_small", "Small xBD", str(root), "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    assert d["state"] == "ready" and d["error"] is None and len(d["manifest_sha256"]) == 64
    assert d["counts"]["train"] == {"pairs": 3, "images": 6, "labels": 6, "targets": 6, "with_targets": 3}
    assert d["counts"]["test"]["pairs"] == 1 and d["files"] == 30 and d["path"] == str(root.resolve())
    assert training.check_dataset("xbd_small", a1)["manifest_sha256"] == d["manifest_sha256"]            # same files, same manifest
    (root / "train" / "labels" / "test-flood_train00000_post_disaster.json").write_text('{"features": {"xy": [1]}}')   # a label edited
    assert training.check_dataset("xbd_small", a1)["manifest_sha256"] != d["manifest_sha256"]
    assert "dataset_registered" in [e["action"] for e in audit.read()]


def test_a_broken_layout_or_a_folder_outside_the_data_roots_is_refused(tmp_path):
    a1 = _user("train_admin_one")
    root = fake_xbd(tmp_path / "data" / "broken")
    (root / "train" / "images" / "test-flood_train00001_post_disaster.png").unlink()                    # a before image without its after image
    (root / "train" / "labels" / "test-flood_train00002_pre_disaster.json").unlink()                     # a pair without both labels
    d = training.register_dataset("broken_set", "Broken", str(root), "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    assert d["state"] == "failed" and "without the matching before or after image" in d["error"] and "without both label files" in d["error"]
    with pytest.raises(training.TrainingError, match="only a dataset whose check passed"):
        training.request_dataset_approval("broken_set", "should not be possible at all", a1)
    (tmp_path / "data" / "flat").mkdir()
    assert "not the xBD layout" in training.register_dataset("flat_folder", "Flat", str(tmp_path / "data" / "flat"), "test", "CC BY 4.0",
                                                             "test data made by the test itself", a1)["error"]
    outside = fake_xbd(tmp_path / "elsewhere")
    with pytest.raises(training.TrainingError, match="must be inside"):
        training.register_dataset("outside_set", "Outside", str(outside), "test", "CC BY 4.0", "test data made by the test itself", a1)
    with pytest.raises(training.TrainingError, match="already registered"):
        training.register_dataset("again_set", "Again", str(root), "test", "CC BY 4.0", "test data made by the test itself", a1)


def test_a_dataset_is_usable_only_after_a_second_person_approves_it(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    fake_xbd(tmp_path / "data" / "flood_small")
    training.register_dataset("flood_small", "Small flood set", str(tmp_path / "data" / "flood_small"), "made for the test", "CC BY 4.0",
                              "test data made by the test itself", a1)
    training.set_datasheet("flood_small", SHEET, a1)
    req = training.request_dataset_approval("flood_small", "the test needs an approved dataset", a1)
    assert req["status"] == "pending" and training.get_dataset("flood_small")["pending_approval"]["id"] == req["id"]
    with pytest.raises(training.TrainingError, match="not approved"):                                    # not usable while it waits
        training.request_run("smoke_test", "flood_small", None, {}, "too_early", "the dataset is not approved yet", a1)
    with pytest.raises(approvals.ApprovalError, match="different person"):
        approvals.decide(req["id"], a1, True)
    approvals.decide(req["id"], a2, True, "checked the counts and the licence")
    d = training.get_dataset("flood_small")
    assert d["state"] == "approved" and d["approved_by"].startswith("train_admin_two") and d["approved_manifest"] == d["manifest_sha256"]
    assert d["approval_ref"] == f"approval request {req['id']}" and not d["self_approved"]
    assert any(x["kind"] == "training_data" and x["approved_by"] == "train_admin_two" for x in decisions.list_decisions())
    assert "dataset_approved" in [e["action"] for e in audit.read()]
    # the person who registered a dataset cannot be the one who approves it
    fake_xbd(tmp_path / "data" / "flood_two")
    training.register_dataset("flood_two", "Second set", str(tmp_path / "data" / "flood_two"), "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    training.set_datasheet("flood_two", SHEET, a1)
    req2 = training.request_dataset_approval("flood_two", "filed by someone else this time", a2)
    with pytest.raises(approvals.ApprovalError, match="registered a dataset cannot approve"):
        approvals.decide(req2["id"], a1, True)
    assert training.get_dataset("flood_two")["state"] == "ready"


def test_changed_files_take_an_approved_dataset_out_of_use(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    d = approved_dataset(tmp_path, a1, a2)
    label = tmp_path / "data" / "flood_small" / "train" / "labels" / "test-flood_train00000_pre_disaster.json"
    original = label.read_text()
    label.write_text('{"changed": true}')
    assert training.check_dataset("flood_small", a1)["state"] == "failed"
    label.write_text(original)                                                                           # the approved files again
    assert training.check_dataset("flood_small", a1)["state"] == "approved"
    with dbe.engine("owner").begin() as c, pytest.raises(sa.exc.DBAPIError, match="never deleted"):
        c.exec_driver_sql("DELETE FROM train.datasets")
    assert training.get_dataset("flood_small")["manifest_sha256"] == d["manifest_sha256"]


# ---- run requests -----------------------------------------------------------------------------------------------------

def test_run_requests_outside_the_recipe_or_on_an_unapproved_dataset_are_refused(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    approved_dataset(tmp_path, a1, a2)
    fake_xbd(tmp_path / "data" / "unapproved")
    training.register_dataset("unapproved", "Not approved", str(tmp_path / "data" / "unapproved"), "made for the test", "CC BY 4.0",
                              "test data made by the test itself", a1)
    why = "a reason that is long enough"
    cases = [
        (("smoke_test", "unapproved", None, {}, "r_unapproved"), "not approved"),
        (("no_such_recipe", "flood_small", None, {}, "r_recipe"), "unknown recipe"),
        (("smoke_test", "flood_small", None, {"epochs": 99}, "r_range"), "outside the allowed range"),
        (("smoke_test", "flood_small", None, {"epochs": "3; rm -rf /"}, "r_type"), "not a whole number"),
        (("smoke_test", "flood_small", None, {"shell": "rm -rf /"}, "r_extra"), "not a parameter of this recipe"),
        (("smoke_test", "flood_small", "S_r34_paired", {}, "r_base"), "does not continue"),
        (("unet_paired_finetune", "flood_small", None, {"lr": 0.01}, "r_lr"), "outside the allowed range"),
        (("unet_paired_finetune", "flood_small", None, {"crop": 300}, "r_crop"), "is not one of"),
        (("unet_paired_finetune", "flood_small", None, {"aug": "none --gpu-mem-frac 1.0"}, "r_aug"), "is not one of"),
        (("unet_paired_finetune", "flood_small", None, {}, "r_splits"), "pair-to-split file"),      # the fake pairs are not in configs/pair_splits.csv
        (("smoke_test", "flood_small", None, {}, "bad name!"), "run name"),
    ]
    for args, err in cases:
        with pytest.raises(training.TrainingError, match=err):
            training.request_run(*args, why, a1)
    with pytest.raises(training.TrainingError, match="reason"):
        training.request_run("smoke_test", "flood_small", None, {}, "r_reason", "short", a1)
    analyst = _user("train_analyst", "analyst")
    with pytest.raises(training.TrainingError, match="may not"):
        training.request_run("smoke_test", "flood_small", None, {}, "r_perm", why, analyst)
    with dbe.tx() as c:
        assert dbe.one(c, "SELECT count(*) AS n FROM train.runs")["n"] == 0
        assert dbe.one(c, "SELECT count(*) AS n FROM wf.approval_requests WHERE kind = 'training_run'")["n"] == 0


def test_the_command_is_a_list_of_arguments_from_the_recipe(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    d = approved_dataset(tmp_path, a1, a2)
    argv = training.build_argv("unet_paired_finetune", "new_run", d, training.check_params(training.recipe("unet_paired_finetune"), {"epochs": 5}), None)
    assert argv[0] == "src/seg_benchmark.py" and argv[argv.index("--gpu-mem-frac") + 1] == "0.6" and "--eval-test" in argv
    assert argv[argv.index("--data-root") + 1] == d["path"] and argv[argv.index("--epochs") + 1] == "5" and argv[argv.index("--mode") + 1] == "paired"
    assert all(isinstance(a, str) for a in argv)


# ---- the runner -------------------------------------------------------------------------------------------------------

def test_an_approved_smoke_run_is_started_watched_and_recorded_by_the_runner(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    d = approved_dataset(tmp_path, a1, a2)
    r = smoke_run(a1, a2)
    assert r["state"] == "queued" and r["approved_by"].startswith("train_admin_two") and r["requested_by"] == "train_admin_one"
    res = runner.run_once()
    assert res["started"] == r["id"] and res["finished"]["state"] == "completed", res
    r = training.get_run(r["id"])
    assert r["state"] == "completed" and r["exit_code"] == 0 and r["error"] is None
    assert [e["epoch"] for e in r["epochs"]] == [0, 1, 2] and r["val_best"] == max(e["val"]["score"] for e in r["epochs"])
    assert r["test_score"] == pytest.approx(r["val_best"] - 0.02) and r["config"]["data_manifest_sha256"] == d["manifest_sha256"]
    assert any("SMOKE TEST" in line for line in r["log_tail"]) and r["candidate"]["id"] == "trained_smoke_one"
    cands = training.candidates()
    assert [c["id"] for c in cands] == ["trained_smoke_one"] and cands[0]["kind"] == "unet" and cands[0]["smoke_test"]
    assert (cands[0]["run_dir"] / "best.pt").is_file() and cands[0]["test_score"] == r["test_score"]
    actions = [e["action"] for e in audit.read()]
    assert {"training_queued", "training_started", "training_finished"} <= set(actions)
    assert any(x["kind"] == "training" for x in decisions.list_decisions())
    assert runner.run_once() == {"stale": []}                                                            # nothing else queued
    with dbe.engine("owner").begin() as c, pytest.raises(sa.exc.DBAPIError, match="does not change"):
        c.exec_driver_sql("UPDATE train.runs SET params = '{\"epochs\": 50}'")                          # what was approved stays as approved


def test_a_failing_run_is_recorded_as_failed_and_not_retried(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    approved_dataset(tmp_path, a1, a2)
    r = smoke_run(a1, a2, "smoke_fails", fail_at_epoch=1)
    assert runner.run_once()["finished"]["state"] == "failed"
    r = training.get_run(r["id"])
    assert r["state"] == "failed" and r["exit_code"] == 3 and "exit code 3" in r["error"] and len(r["epochs"]) == 1 and r["candidate"] is None
    assert runner.run_once() == {"stale": []} and training.candidates() == []


def test_the_runner_waits_when_the_server_has_no_room(tmp_path, monkeypatch):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    approved_dataset(tmp_path, a1, a2)
    r = smoke_run(a1, a2)
    monkeypatch.setattr(runner, "free_ram_gb", lambda: 0.5)
    assert runner.run_once()["result"]["state"] == "queued"
    r = training.get_run(r["id"])
    assert r["state"] == "queued" and "0.5 GB" in r["note"] and r["pid"] is None
    monkeypatch.setattr(runner, "free_ram_gb", lambda: 8.0)
    monkeypatch.setattr(runner, "outside_training", lambda: [4242])
    assert "outside the application" in runner.run_once()["result"]["note"]
    monkeypatch.setattr(runner, "outside_training", lambda: [])
    monkeypatch.setattr(runner, "gpus", lambda: None)                                                    # a GPU recipe on a host without a GPU
    assert runner.room_for({"recipe": "unet_paired_finetune"})[0].startswith("waiting: this recipe needs a GPU")
    monkeypatch.setattr(runner, "gpus", lambda: [(0, 24000, 9000), (1, 24000, 12000)])
    assert "at least 60%" in runner.room_for({"recipe": "unet_paired_finetune"})[0]
    monkeypatch.setattr(runner, "gpus", lambda: [(0, 24000, 9000), (1, 24000, 23000)])
    assert runner.room_for({"recipe": "unet_paired_finetune"}) == (None, ["--gpu", "1"])
    # the dataset changed after approval: the run is refused, not started
    (tmp_path / "data" / "flood_small" / "train" / "labels" / "test-flood_train00000_pre_disaster.json").write_text("{}")
    res = runner.run_once()["result"]
    assert res["state"] == "failed" and "no longer match" in res["error"]


def test_only_one_run_at_a_time_and_a_dead_run_is_marked_failed(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    approved_dataset(tmp_path, a1, a2)
    one, two = smoke_run(a1, a2, "smoke_a"), smoke_run(a1, a2, "smoke_b")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    with dbe.tx() as c:
        dbe.run(c, "UPDATE train.runs SET state = 'running', pid = :p, host = :h, started_at = now() - interval '1 hour', "
                   "heartbeat_at = now() - interval '11 minutes', log_path = NULL WHERE id = :i", p=dead.pid, h=runner.HOST, i=one["id"])
    with dbe.tx() as c, pytest.raises(sa.exc.IntegrityError):
        dbe.run(c, "UPDATE train.runs SET state = 'running' WHERE id = :i", i=two["id"])                 # the database refuses a second running run
    res = runner.run_once()
    assert res["stale"][0]["state"] == "failed" and "no heartbeat" in res["stale"][0]["error"]
    assert res["finished"]["state"] == "completed" and res["started"] == two["id"]


def test_a_run_is_cancelled_by_its_requester_or_an_approver(tmp_path):
    a1, a2 = _user("train_admin_one"), _user("train_admin_two")
    approved_dataset(tmp_path, a1, a2)
    queued = smoke_run(a1, a2, "smoke_queued")
    officer = _user("train_officer", "officer")
    with pytest.raises(training.TrainingError, match="only the person who asked"):
        training.cancel_run(queued["id"], officer)
    assert training.cancel_run(queued["id"], a1, "not needed after all")["state"] == "cancelled"
    with pytest.raises(training.TrainingError, match="only a queued or running run"):
        training.cancel_run(queued["id"], a1)
    long = smoke_run(a1, a2, "smoke_long", epochs=10, seconds_per_epoch=1.0)
    out = {}
    t = threading.Thread(target=lambda: out.update(runner.run_once()))
    t.start()
    for _ in range(100):
        if training.get_run(long["id"])["state"] == "running" and training.get_run(long["id"])["pid"]:
            break
        time.sleep(0.05)
    assert training.cancel_run(long["id"], a2, "stop it")["cancel_requested_by"] == "train_admin_two"    # an approver who did not ask for it
    t.join(30)
    assert not t.is_alive() and out["finished"]["state"] == "cancelled"
    r = training.get_run(long["id"])
    assert r["state"] == "cancelled" and len(r["epochs"]) < 10 and r["candidate"] is None
    assert {"training_cancelled", "training_cancel_requested"} <= {e["action"] for e in audit.read()}


# ---- history ----------------------------------------------------------------------------------------------------------

def test_runs_made_before_the_application_are_imported_once(tmp_path):
    old = training.RUNS / "S_old_paired"
    old.mkdir()
    (old / "config.json").write_text(json.dumps({"name": "S_old_paired", "mode": "paired", "encoder": "resnet34", "epochs": 3,
                                                 "command": "src/seg_benchmark.py --name S_old_paired --mode paired", "started_utc": "2026-10-29 13:57:14"}))
    (old / "log.jsonl").write_text("\n".join(json.dumps(x) for x in [
        {"epoch": 0, "loss": 2.5, "lr": 2e-4, "train_min": 12.8, "gpu_peak_gb": 7.4},
        {"epoch": 1, "loss": 2.3, "lr": 1.9e-4, "train_min": 14.3, "gpu_peak_gb": 7.4, "val": {"score": 0.19, "loc_f1": 0.63}},
        {"epoch": 2, "loss": 2.2, "lr": 1e-4, "train_min": 14.0, "gpu_peak_gb": 9.3, "val": {"score": 0.25, "loc_f1": 0.70}}]) + "\n")
    (old / "test_metrics.json").write_text(json.dumps({"test": {"score": 0.52}}))
    (old / "best.pt").write_bytes(b"x")
    clf = training.RUNS / "A_old_classifier"
    clf.mkdir()
    (clf / "config.json").write_text(json.dumps({"name": "A_old_classifier", "arch": "resnet18"}))
    (clf / "log.jsonl").write_text(json.dumps({"epoch": 0, "train_loss": 0.69, "train_s": 147, "val": {"macro_f1": 0.30}}) + "\n")
    (training.RUNS / "ablation").mkdir()                                                                 # no config or log: not a run
    first = training.import_history()
    assert sorted(first["imported"]) == ["A_old_classifier", "S_old_paired"]
    again = training.import_history()
    assert again == {"imported": [], "already": 2}
    r = training.get_run("S_old_paired")
    assert r["state"] == "historical" and r["origin"] == "historical" and r["requested_by"] == training.HISTORICAL and r["recipe"] == "seg_benchmark"
    assert [e["epoch"] for e in r["epochs"]] == [0, 1, 2] and r["val_best"] == 0.25 and r["test_score"] == 0.52 and r["started_utc"] == "2026-10-29 13:57:14"
    c = training.get_run("A_old_classifier")
    assert c["recipe"] == "crop_classifier" and c["epochs"][0]["loss"] == 0.69 and c["epochs"][0]["minutes"] == pytest.approx(2.45)
    assert training.candidates() == []                                                                   # history is not a new candidate
    assert len(training.list_runs()["runs"]) == 2


# ---- routes -----------------------------------------------------------------------------------------------------------

def test_routes_need_their_permission(tmp_path, login_as):
    app = FastAPI(dependencies=[Depends(authenticate)])
    app.include_router(training_routes.router)
    missing = [(m, r.path) for r in app.routes if getattr(r, "path", "").startswith("/api") for m in r.methods - {"HEAD", "OPTIONS"}
               if auth.required(m, r.path.replace("{", "x").replace("}", "")) is None]
    assert missing == []
    cl = TestClient(app)
    adm, adm2, aud, ana = login_as("train_adm", "admin"), login_as("train_adm2", "admin"), login_as("train_aud", "auditor"), login_as("train_ana", "analyst")
    fake_xbd(tmp_path / "data" / "via_api")
    body = {"id": "via_api", "name": "Via the API", "path": str(tmp_path / "data" / "via_api"), "source": "made for the test", "licence": "CC BY 4.0",
            "rights_note": "test data made by the test itself"}
    assert cl.post("/api/training/datasets", json=body, headers=aud).status_code == 403
    r = cl.post("/api/training/datasets", json=body, headers=adm)
    assert r.status_code == 200 and r.json()["state"] == "ready"
    assert cl.post("/api/training/datasets", json=body, headers=adm).status_code == 409
    assert cl.get("/api/training/datasets", headers=ana).status_code == 403
    assert [d["id"] for d in cl.get("/api/training/datasets", headers=aud).json()] == ["via_api"]
    ov = cl.get("/api/training/overview", headers=adm).json()
    assert ov["can_request"] and "smoke_test" in ov["recipes"] and ov["caps"]["gpu_mem_frac"] == 0.6 and not ov["runner"]["active"]
    assert cl.get("/api/training/overview", headers=aud).json()["can_request"] is False
    assert cl.post("/api/training/datasets/via_api/request-approval", json={"reason": "approve it for the route test"}, headers=adm).status_code == 409   # no datasheet yet
    assert cl.post("/api/training/datasets/via_api/datasheet", json={"datasheet": SHEET}, headers=adm).status_code == 200
    a = cl.post("/api/training/datasets/via_api/request-approval", json={"reason": "approve it for the route test"}, headers=adm).json()["approval"]
    assert a["status"] == "pending"
    assert adm2 and approvals.decide(a["id"], {"username": "train_adm2", **auth.get_user("train_adm2")}, True, "ok")["state"] == "approved"
    bad = cl.post("/api/training/runs", json={"recipe": "smoke_test", "dataset_id": "via_api", "name": "api_run", "reason": "from the route test",
                                              "params": {"epochs": 500}}, headers=adm)
    assert bad.status_code == 400 and "outside the allowed range" in bad.json()["detail"]
    ok = cl.post("/api/training/runs", json={"recipe": "smoke_test", "dataset_id": "via_api", "name": "api_run", "reason": "from the route test",
                                             "params": {"epochs": 2, "seconds_per_epoch": 0}}, headers=adm)
    assert ok.status_code == 200 and ok.json()["approval"]["status"] == "pending"
    assert cl.get("/api/training/runs", headers=aud).json()["pending"][0]["name"] == "api_run"
    assert cl.get("/api/training/runs/nope", headers=aud).status_code == 404
    assert cl.post("/api/training/import-history", headers=adm).status_code == 200


# ---- datasheets, uploaded archives, feedback datasets, training sensors ---------------------------------------------------

def test_a_dataset_needs_its_datasheet_before_approval_and_it_is_fixed_after(tmp_path):
    a1, a2 = _user("sheet_one"), _user("sheet_two")
    fake_xbd(tmp_path / "data" / "sheet_set")
    training.register_dataset("sheet_set", "Sheet set", str(tmp_path / "data" / "sheet_set"), "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    with pytest.raises(training.TrainingError, match="datasheet first"):
        training.request_dataset_approval("sheet_set", "the test needs an approved dataset", a1)
    with pytest.raises(training.TrainingError, match="at least a sentence"):
        training.set_datasheet("sheet_set", {"composition": "short"}, a1)
    training.set_datasheet("sheet_set", SHEET, a1)
    req = training.request_dataset_approval("sheet_set", "the test needs an approved dataset", a1)
    assert approvals.get(req["id"])["payload"]["datasheet"]["limits"] == SHEET["limits"]
    approvals.decide(req["id"], a2, True, "read the datasheet")
    with pytest.raises(training.TrainingError, match="fixed"):
        training.set_datasheet("sheet_set", SHEET, a1)


def test_an_uploaded_archive_is_unpacked_safely_and_registered(tmp_path, monkeypatch):
    import tarfile
    import zipfile
    monkeypatch.setattr(training, "UPLOADS", tmp_path / "data" / "uploads")
    a1 = _user("upload_one")
    src = fake_xbd(tmp_path / "src" / "flood_zip")
    z = tmp_path / "flood.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in src.rglob("*"):
            if f.is_file():
                zf.write(f, f.relative_to(src.parent).as_posix())
    d = training.register_upload("flood_zip", "Zipped flood set", z, "flood.zip", "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    assert d["state"] == "ready" and d["path"].endswith("uploads/flood_zip/flood_zip") and d["counts"]["train"]["pairs"] == 3
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as t:
        info = tarfile.TarInfo("../outside.txt"); data = b"x"; info.size = 1
        import io
        t.addfile(info, io.BytesIO(data))
    with pytest.raises(training.TrainingError, match="unsafe path"):
        training.register_upload("evil_set", "Evil", evil, "evil.tar.gz", "made for the test", "CC BY 4.0", "test data made by the test itself", a1)
    assert not (tmp_path / "data" / "outside.txt").exists() and not (tmp_path / "data" / "uploads" / "evil_set").exists()
    with pytest.raises(training.TrainingError, match=".zip, .tar"):
        training.register_upload("rar_set", "Rar", z, "flood.rar", "made for the test", "CC BY 4.0", "test data made by the test itself", a1)


def test_a_feedback_dataset_needs_reviews_and_cannot_train(tmp_path, monkeypatch):
    monkeypatch.setattr(training, "FEEDBACK", tmp_path / "data" / "feedback")
    a1 = _user("feedback_one")
    with pytest.raises(training.TrainingError, match="no alert has been"):
        training.build_feedback_dataset("fb_none", "No reviews yet", a1)
    root = tmp_path / "data" / "feedback" / "fb_hand"
    root.mkdir(parents=True)
    (root / "labels.csv").write_text("assessment_id,alert_id,outcome\na1,A1,confirmed\na1,A2,dismissed\na2,A1,confirmed\n")
    (root / "alerts.geojson").write_text('{"type": "FeatureCollection", "features": []}')
    res = training.scan_feedback(root)
    assert res["ok"] and res["counts"]["feedback"] == {"confirmed": 2, "dismissed": 1} and res["manifest_sha256"]
    with dbe.engine("owner").begin() as c:
        c.exec_driver_sql(f"INSERT INTO train.datasets (id, name, path, layout, source, licence, rights_note, registered_by, state, manifest_sha256, files, checked_at) VALUES "
                          f"('fb_hand', 'Feedback', '{root}', 'feedback', 'reviews', 'internal', 'derived from reviews made in the test', 'feedback_one', 'ready', "
                          f"'{res['manifest_sha256']}', 2, now())")
    with pytest.raises(training.TrainingError, match="not for training"):
        training.request_run("smoke_test", "fb_hand", None, {}, "fb_run", "training on feedback must be refused", a1)


def test_training_sensors_flag_a_validation_drop_and_a_weak_candidate(tmp_path, monkeypatch):
    from app.api import sensors, service
    from app.db import semantic
    with dbe.engine("owner").begin() as c:
        c.exec_driver_sql(f"INSERT INTO train.runs (name, recipe, params, reason, requested_by, state, val_best, test_score, run_dir) VALUES "
                          f"('base_run', 'unet_paired_finetune', '{{}}', 'the base of the sensor test', 'x', 'historical', 0.62, 0.64, '{tmp_path}')")
    assert sensors._training_runs() == []                                          # a historical run is not one the application trained
    assert sensors._training_val_change({}, {})["value"] is None
    monkeypatch.setattr(sensors, "_training_runs", lambda: [{"id": 9, "name": "new_run", "recipe": "unet_paired_finetune", "base_run": "base_run",
                                                            "val_best": 0.55, "test_score": 0.60}])
    v = sensors._training_val_change({}, {})
    assert round(v["value"], 3) == -0.07 and v["evidence"]["compared_with"] == "base_run"
    monkeypatch.setattr(semantic, "approved_id", lambda: "m")
    monkeypatch.setattr(service, "models", lambda: {"m": {"test_score": 0.625}})
    assert round(sensors._candidate_vs_approved({}, {})["value"], 3) == -0.025
    ids = {x["id"] for x in sensors.current()}
    assert {"training_failed", "training_val_drop", "weak_candidate"} <= ids
