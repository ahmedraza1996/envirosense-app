"""Policies act on risks: block (coercive), warn (normative), co-sign (adaptive); every action is a policy hit and an audit entry."""
import pytest
import sqlalchemy as sa
from starlette.testclient import TestClient

from app.api import agent_trust, approvals, audit, auth, policies
from app.api.main import app
from app.db import engine as dbe
from app.db import semantic

c = TestClient(app)
MODELS = {"unet_paired_ext": {"kind": "unet", "label": "E14"}, "unet_paired_mis": {"kind": "unet", "label": "E15"}}


@pytest.fixture(autouse=True)
def _models(monkeypatch):
    from app.api import service
    monkeypatch.setattr(service, "models", lambda: MODELS)
    semantic.sync_models(MODELS)


@pytest.fixture()
def people():
    top = next(iter(auth.units()))
    for name, role in (("adm_a", "admin"), ("adm_b", "admin"), ("aud_c", "auditor")):
        auth.create_user(name, name, role, top, "Passw0rd-long-1", "t", must_change=False)
    for name, rec in auth.users().items():
        if rec["role"] == "admin" and name not in ("adm_a", "adm_b") and rec["active"]:
            auth.update_user(name, active=False)
    return {n: {"Authorization": f"Bearer {auth.make_token(n)}"} for n in ("adm_a", "adm_b", "aud_c")}


@pytest.fixture()
def risk():
    made = []

    def make(rid, category, component, likelihood, severity, text, status="open"):
        with dbe.engine("owner").begin() as conn:
            conn.execute(sa.text("INSERT INTO gov.risks (id, stage, risk, likelihood, severity, owner, status, next_review, category, component) "
                                 "VALUES (:i, 'test', :t, :l, :s, 'risk owner', :st, current_date + 30, :c, :p)"),
                         dict(i=rid, t=text, l=likelihood, s=severity, st=status, c=category, p=component))
        made.append(rid)
    yield make
    with dbe.engine("owner").begin() as conn:
        conn.execute(sa.text("DELETE FROM gov.risks WHERE id = ANY(:i)"), {"i": made})


def _release(h, model="unet_paired_ext"):
    return c.put("/api/admin/approved-model", headers=h, json={"model_id": model, "reason": "the extended run scores higher on the hold split",
                                                                "exception": "test models have no run records; released to test the policies"})


def test_a_high_algorithm_risk_naming_the_model_blocks_its_release_and_the_block_is_audited(people, risk):
    risk("R91", "algorithm", "prediction", 4, 4, "Because unet_paired_ext was trained on few flood tiles, it may miss flooded buildings")
    r = _release(people["adm_a"])
    assert r.status_code == 409 and "No model release while a high Algorithm risk names the model" in r.json()["detail"] and "R91" in r.json()["detail"]
    assert semantic.approved_id() == "unet_paired_mis"
    hits = policies.hits()
    assert [(h["policy_id"], h["outcome"], h["subject"], h["risks"]) for h in hits] == [("release_blocked_by_algorithm_risk", "blocked", "unet_paired_ext", ["R91"])]
    assert any(e["action"] == "policy_blocked" and e["actor"] == "adm_a" for e in audit.read(limit=20))
    # another model is not named by the risk: its release is not blocked
    assert _release(people["adm_a"], "unet_paired_mis").status_code in (200, 202)


def test_a_risk_raised_after_filing_blocks_the_approval(people, risk):
    r = _release(people["adm_a"])
    assert r.status_code == 202
    rid = r.json()["approval"]["id"]
    risk("R92", "algorithm", "model_release", 5, 3, "Because unet_paired_ext drops minor damage, officers may under-respond")
    d = c.post(f"/api/approvals/{rid}/approve", headers=people["adm_b"], json={})
    assert d.status_code == 409 and "R92" in d.json()["detail"]
    assert approvals.get(rid)["state"] == "pending" and semantic.approved_id() == "unet_paired_mis"
    assert policies.hits()[0]["detail"]["stage"] == "decided"


def test_a_cosign_policy_needs_an_independent_auditor_before_the_second_admin(people, risk):
    risk("R93", "regulatory", "model_release", 3, 3, "Because the model card is a draft, a release may not be traceable")   # medium: co-sign, not block
    r = _release(people["adm_a"])
    assert r.status_code == 202
    rid = r.json()["approval"]["id"]
    req = approvals.get(rid)
    assert req["approvers_needed"] == 2 and req["endorse_permission"] == "audit" and req["policy_notes"][0]["policy"] == "release_cosign_on_model_risk"
    mine = {x["id"]: x for x in c.get("/api/approvals", headers=people["adm_b"]).json()}
    assert not mine[rid]["can_decide"] and mine[rid]["waiting_for_cosign"]
    d = c.post(f"/api/approvals/{rid}/approve", headers=people["adm_b"], json={})
    assert d.status_code == 409 and "co-signature" in d.json()["detail"]
    assert c.post(f"/api/approvals/{rid}/endorse", headers=people["adm_a"], json={}).status_code == 403       # not the requester
    aud = {x["id"]: x for x in c.get("/api/approvals", headers=people["aud_c"]).json()}
    assert aud[rid]["can_endorse"]
    e = c.post(f"/api/approvals/{rid}/endorse", headers=people["aud_c"], json={"note": "model card read"})
    assert e.status_code == 200 and [x["username"] for x in e.json()["endorsements"]] == ["aud_c"]
    d = c.post(f"/api/approvals/{rid}/approve", headers=people["adm_b"], json={"note": "co-signed by audit"})
    assert d.status_code == 200 and d.json()["state"] == "approved" and semantic.approved_id() == "unet_paired_ext"
    # the database refuses an approval without the co-signature too
    r2 = _release(people["adm_b"], "unet_paired_mis").json()["approval"]["id"]
    with pytest.raises(Exception, match="co-signature"):
        with dbe.tx("owner") as conn:
            conn.execute(sa.text("UPDATE wf.approval_requests SET state = 'approved', decided_by = 'adm_a', decided_at = now() WHERE id = :i"), {"i": r2})


def test_a_warning_travels_with_the_request(people, risk):
    risk("R94", "algorithm", "prediction", 3, 3, "Because thin cloud passes the cloud check, shadowed roofs may be graded as damaged")
    v = round(semantic.threshold("review_confidence") + 0.05, 2)
    r = c.put("/api/admin/thresholds/review_confidence", headers=people["adm_a"], json={"value": v, "reason": "fewer false alerts in cloud"})
    assert r.status_code in (200, 202), r.text
    body = r.json()
    rid = (body.get("approval") or body)["id"]
    req = approvals.get(rid)
    assert [n["mode"] for n in req["policy_notes"]] == ["warn"] and "R94" in req["policy_notes"][0]["message"]
    assert policies.hits()[0]["outcome"] == "warned"


def test_changing_a_policy_needs_a_second_risk_owner_and_is_versioned(people):
    p = next(x for x in policies.current() if x["id"] == "export_warn_on_security_risk")
    body = {k: p.get(k) for k in ("name", "point", "mode", "condition", "message", "endorse_permission")} | {"mode": "block", "enabled": True}
    r = c.post("/api/gov/policies", headers=people["adm_a"], json={"id": p["id"], "policy": body, "reason": "exports leaked once; stop them while the risk is open"})
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert policies.current()[0]["version"] == 1 or next(x for x in policies.current() if x["id"] == p["id"])["mode"] == "warn"
    d = c.post(f"/api/approvals/{r.json()['id']}/approve", headers=people["adm_b"], json={})
    assert d.status_code == 200
    now = next(x for x in policies.current() if x["id"] == p["id"])
    assert now["mode"] == "block" and now["version"] == 2 and now["approved_by"]
    bad = c.post("/api/gov/policies", headers=people["adm_a"], json={"policy": {**body, "point": "nowhere"}, "reason": "a policy at an unknown point"})
    assert bad.status_code == 400 and "decision point" in bad.json()["detail"]
    chk = c.post("/api/gov/policies/check", headers=people["adm_a"], json=body)
    assert chk.status_code == 200 and "summary" in chk.json()


def test_a_low_trust_score_stops_an_agent_starting_by_itself(monkeypatch):
    monkeypatch.setattr(agent_trust, "trust", lambda k: {"agent": k, "score": 0.4, "runs": 8, "passed": 0.5, "accepted": 0.25, "refused": 0})
    from app.api import agent_gateway
    assert agent_gateway.autonomy_allowed("risk_identifier") is False
    assert agent_gateway.autonomy_allowed("risk_identifier") is False
    hits = [h for h in policies.hits() if h["policy_id"] == "agent_autonomy_needs_trust"]
    assert len(hits) == 1 and hits[0]["detail"]["trust"]["score"] == 0.4                 # recorded once an hour, not on every pass
    monkeypatch.setattr(agent_trust, "trust", lambda k: {"agent": k, "score": 0.9, "runs": 8, "passed": 1, "accepted": 0.75, "refused": 0})
    assert agent_gateway.autonomy_allowed("risk_identifier") is True
    monkeypatch.setattr(agent_trust, "trust", lambda k: {"agent": k, "score": 0.1, "runs": 2, "passed": 0, "accepted": None, "refused": 0})
    assert agent_gateway.autonomy_allowed("risk_identifier") is True                     # too few runs to judge


def test_trust_score_from_the_ledger():
    t = agent_trust.trust("report_drafter")
    assert t["score"] is None and t["runs"] == 0
    from app.api import agent_gateway
    agent_gateway.sync_version("report_drafter")
    with dbe.engine("owner").begin() as conn:
        vid = conn.execute(sa.text("SELECT max(id) FROM agt.agent_versions WHERE agent_key = 'report_drafter'")).scalar()
        for i, state in enumerate(("completed", "completed", "checks_failed", "completed")):
            conn.execute(sa.text("INSERT INTO agt.runs (task_id, context_id, agent_key, version_id, purpose, trigger, state, requested_by, finished_at) "
                                 "VALUES (:t, :t, 'report_drafter', :v, 'use', 'person', :s, 'x', now())"), {"t": f"trust-{i}", "v": vid, "s": state})
    t = agent_trust.trust("report_drafter")
    assert t["runs"] == 4 and t["passed"] == 0.75 and t["score"] == 0.75 and t["accepted"] is None
