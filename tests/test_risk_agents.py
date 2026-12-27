"""The risk engine, part 2: governed agents find and assess risks, a risk owner triages them.

The model and the A2A transport are replaced by a stand-in that calls the real tool server with the run's own token (as an agent does) and returns
an answer; everything else is real: the gateway, the delegation to the risk assessor, the tool server's allow-list, the ledger, the checks, the
triage queue, the register, approvals and the audit log.
"""
import json
import time

import pytest
import sqlalchemy as sa

from app.agents.common import llm
from app.agents.tools import server as tool_server
from app.api import agent_config, agent_gateway, agent_ledger, approvals, audit, auth, risks, sensors
from app.db import engine as dbe


@pytest.fixture(autouse=True)
def _no_gpu(monkeypatch):
    monkeypatch.setattr(llm, "guard", lambda text: {"flagged": False, "label": "SAFE", "cached": False, "ms": 0})


class Ctx:
    def __init__(self, token):
        self.headers = {"authorization": f"Bearer {token}"}


def _user(name, role="admin"):
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), role, next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    return {"username": name, **auth.get_user(name)}


def _release(*keys):
    a1, a2 = _user("risk_admin_one"), _user("risk_admin_two")
    for k in keys:
        req = agent_gateway.release(k, a1, f"release of the {k} for the test", exception="evaluation pending; supervised pilot use only")
        approvals.decide(req["id"], a2, True, "checked")
    return a1, a2


def _signal(sensor_id, measured, limit, n=12, summary=None):
    s = sensors.get(sensor_id)
    sid, _ = sensors._signal(s, {"segment": None, "summary": summary or f"{s['name']}: {measured} against {limit}", "measured": measured, "limit": limit,
                                 "baseline": None, "n": n, "evidence": {"value": measured}}, True)
    return sid


def _report():
    return [{"name": "final answer", "model": "fake", "input": {}, "output": {"content": "{}"}, "ms": 5, "prompt_tokens": 10, "completion_tokens": 20}]


def _st(text, claims=()):
    return {"text": text, "claims": list(claims)}


def _stand_in(monkeypatch, make_output, assess=True):
    """The identifier reads through the tool server; when it has a delegation, the stand-in assessor reads too and answers."""
    async def ask(key, token, request):
        seen = {}
        for name, args in (("list_risk_signals", {}), ("list_risks", {}), ("get_risk_framework", {})):
            seen[name] = tool_server._call(Ctx(token), name, **args)
        out = make_output(seen, request)
        delegs = []
        d = (request.get("delegations") or {}).get("risk_assessor")
        if d and assess:
            fw = tool_server._call(Ctx(d["token"]), "get_risk_framework")
            hist = tool_server._call(Ctx(d["token"]), "signal_history", sensor_id="drift")
            lr = tool_server._call(Ctx(d["token"]), "list_risks")
            items = [{"ref": f"P{i}", "statement": p["statement"]["text"]} for i, p in enumerate(out["proposals"], 1) if p["outcome"] != "not_a_risk"]
            a_out = {"scores": [{"ref": it["ref"], "likelihood": 3, "severity": 4,
                                 "reason": _st(f"The drift sensor tripped {hist['result']['trips_30d']} times in the last month and a wrong alert would reach responders.",
                                               [{"step_id": hist["step_id"], "field_path": "result.trips_30d"}])} for it in items],
                     "links": [{"ref": "P1", "risk_id": "R02", "why": _st("Uploads unlike the training images raise false alarms.")}] if items else []}
            assert fw["result"]["likelihood"] and lr["result"]["risks"]
            delegs.append({"run_id": d["run_id"], "items": items, "skills": d.get("skills"), "state": "TASK_STATE_COMPLETED", "task_id": f"t-{time.time_ns()}",
                           "markdown": "# assessment\n", "artifact": {"output": a_out, "report": _report(), "model": "fake"}})
        return {"state": "TASK_STATE_COMPLETED", "task_id": f"task-{time.time_ns()}", "markdown": "# proposals\n", "message": None,
                "artifact": {"output": out, "report": _report(), "stop_reason": "finished", "seconds": 0.1, "model": "fake", "delegations": delegs}}
    monkeypatch.setattr(agent_gateway, "ask_agent", ask)


def _proposal(outcome, signal_ids, category, sub, comp, statement, evidence, risk_id="", claims=()):
    return {"outcome": outcome, "risk_id": risk_id, "signal_ids": signal_ids, "category": category, "subcategory": sub, "component": comp,
            "statement": _st(statement), "evidence": _st(evidence, claims), "beyond_normal": _st("It is above its limit with enough cases."),
            "reaches": "responders", "covered_by": [], "likelihood": 3, "severity": 4, "score_reason": _st("It recurs and a wrong alert reaches responders."),
            "links": []}


def test_from_signals_alone_the_agents_propose_risks_and_an_owner_turns_one_into_a_register_entry(monkeypatch):
    """The plan's 'done when' for part 2: drift and a weak model released with an exception become checked proposals; an owner decides them."""
    _release("risk_identifier", "risk_assessor")
    drift = _signal("drift", 0.4, 0.2, summary="Share of uploads unlike the training images doubled")
    weak = _signal("model_released_with_exception", 1, 0, n=1, summary="A model was released with a written exception")

    def output(seen, request):
        sigs = {g["signal_id"]: g for g in seen["list_risk_signals"]["result"]["signals"]}
        step = seen["list_risk_signals"]["step_id"]
        rel = next(r["risk_id"] for r in seen["list_risks"]["result"]["risks"] if r["component"] in ("model_release", "evaluation", "training"))
        return {"insufficient_evidence": False, "summary": _st("Two signals point to risks in intake and model release."), "proposals": [
            _proposal("new_risk", [drift], "algorithm", "drift", "image_intake",
                      "Because uploads increasingly differ from the training images, the model may grade them wrongly, leading to wrong alerts reaching responders.",
                      f"The share of unusual uploads is {sigs[drift]['measured'] * 100:.0f}% against a limit of {sigs[drift]['limit'] * 100:.0f}%.",
                      claims=[{"step_id": step, "field_path": f"result.signals[signal_id={drift}].measured"},
                              {"step_id": step, "field_path": f"result.signals[signal_id={drift}].limit"}]),
            _proposal("rescore", [weak], "algorithm", "generalisation", "model_release",
                      "A model released below its pass marks makes this risk more likely.", "A model was released with a written exception.", risk_id=rel)]}
    _stand_in(monkeypatch, output)
    system = agent_gateway.RISK_SYSTEM
    r = agent_gateway.start("risk_identifier", {"skill": "identify_from_signals"}, system, trigger="signal", wait=True)
    assert r["state"] == "completed", r.get("checks")
    kid = [k for k in agent_gateway.get(r["id"], _user("risk_auditor", "auditor"))["children"]][0]
    assert kid["agent_key"] == "risk_assessor" and kid["state"] == "completed"          # the assessor's answer was checked too

    q = risks.triage()["pending"]
    assert len(q) == 2
    p1 = next(p for p in q if p["kind"] == "new_risk")
    assert p1["card"]["assessor"]["likelihood"] == 3 and p1["band"]["band"] == "medium" and p1["signals"][0]["id"] == drift
    assert "R02" in p1["card"]["links"]
    assert sensors.signal(drift)["state"] == "open" and sensors.signal(drift)["proposal_id"] == p1["id"]   # still open until a person decides

    owner = _user("risk_owner_one")
    res = risks.decide(p1["id"], owner, True, "Agreed: drift is new", "new_risk", {"owner": "Data steward"})
    new = risks.get(res["risk"]["id"])
    assert new["origin"] == "agent" and new["category"] == "algorithm" and new["component"] == "image_intake" and new["likelihood"] == 3
    assert any(l["risk_id"] == "R02" for l in new["links"])
    assert sensors.signal(drift)["state"] == "proposed"
    p2 = next(p for p in q if p["kind"] == "rescore")
    risks.decide(p2["id"], owner, True, "A test release, not a real model", "not_a_risk")     # the owner chose a different outcome
    assert sensors.signal(weak)["state"] == "dismissed"
    acts = [e["action"] for e in audit.read()]
    assert "risk_proposals_filed" in acts and acts.count("risk_proposal_decided") == 2


def test_a_proposal_that_names_what_the_agent_never_read_is_refused(monkeypatch):
    _release("risk_identifier", "risk_assessor")
    sig = _signal("drift", 0.4, 0.2)

    def output(seen, request):
        return {"insufficient_evidence": False, "summary": _st("One risk."), "proposals": [
            _proposal("new_risk", [sig + 99], "weather", "", "image_intake", "Uploads differ.", "Something happened."),
            _proposal("rescore", [sig], "algorithm", "drift", "image_intake", "Because x, y may happen, leading to wrong alerts reaching responders.",
                      "The share is 77%.", risk_id="R99")]}
    _stand_in(monkeypatch, output, assess=False)
    r = agent_gateway.start("risk_identifier", {"skill": "identify_from_signals"}, agent_gateway.RISK_SYSTEM, wait=True)
    errs = " | ".join(r["checks"]["errors"])
    assert r["state"] == "checks_failed"
    for bit in ("is not a signal it read", "unknown kind of risk weather", "write the risk as one sentence", "R99 is not a risk it read", "77"):
        assert bit in errs
    assert risks.triage()["pending"] == []                                      # nothing reaches triage
    assert sensors.signal(sig)["proposal_id"] is None


def test_sending_a_proposal_back_reopens_its_signals_and_its_filer_cannot_decide_it():
    owner = _user("risk_owner_two")
    sig = _signal("drift", 0.4, 0.2)
    p = risks.propose("new_risk", None, {"risk": "Because x, y may happen, leading to z for responders.", "category": "algorithm", "component": "image_intake",
                                         "likelihood": 2, "severity": 3}, "agent evidence for the test", "agent.risk_identifier", source="agent", signal_ids=[sig])
    with dbe.tx() as c:
        dbe.run(c, "UPDATE gov.risk_signals SET proposal_id = :p WHERE id = :i", p=p["id"], i=sig)
    with pytest.raises(risks.RiskError, match="reason"):
        risks.decide(p["id"], owner, False, "")
    risks.decide(p["id"], owner, False, "Needs the hazard breakdown first")
    assert sensors.signal(sig)["state"] == "open" and sensors.signal(sig)["proposal_id"] is None
    mine = risks.propose("new_risk", None, {"risk": "Because a, b may happen, leading to c.", "category": "security", "component": "access", "likelihood": 1,
                                            "severity": 2}, "a person's evidence", owner["username"], source="person")
    with pytest.raises(risks.RiskError, match="different risk owner"):
        risks.decide(mine["id"], owner, True, "", "new_risk", {"owner": "x"})


def test_the_registry_configuration_switches_skills_and_limits_with_a_second_administrator(monkeypatch):
    a1, a2 = _release("risk_identifier", "risk_assessor")
    with pytest.raises(agent_config.ConfigError, match="released version's limit"):
        agent_config.propose("risk_identifier", {"skills_on": ["identify_from_signals"], "limits": {"max_tool_calls": 99}}, "more calls please", a1)
    with pytest.raises(agent_config.ConfigError, match="cannot be woken by on_incident"):
        agent_config.propose("risk_identifier", {"skills_on": ["identify_from_signals"], "wake": {"on_incident": True}}, "wake on incidents too", a1)
    req = agent_config.propose("risk_identifier", {"skills_on": ["identify_from_signals", "review_change"], "wake": {"on_signals": True},
                                                   "limits": {"max_tool_calls": 8}}, "scans only on request for now", a1)
    assert req["status"] == "pending" and agent_config.skill_on("risk_identifier", "scan_component")     # nothing changes before approval
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(req["id"], a1, True)                                   # not the person who asked
    approvals.decide(req["id"], a2, True, "fine")
    assert not agent_config.skill_on("risk_identifier", "scan_component") and agent_config.config("risk_identifier")["limits"] == {"max_tool_calls": 8}
    with pytest.raises(agent_gateway.AgentError, match="switched off"):
        agent_gateway.scan_component("model_release", a1)
    assert agent_config.history("risk_identifier")[0]["version"] == 3                    # version 2 switched review_register on (0020)
    assert any(d["kind"] == "agent" and "configuration version 3" in d["decision"] for d in __import__("app.api.decisions", fromlist=["x"]).list_decisions(20))


def test_new_signals_and_approved_changes_wake_the_identifier(monkeypatch):
    _release("risk_identifier", "risk_assessor")
    started = []

    def output(seen, request):
        started.append(request["subject"])
        return {"insufficient_evidence": True, "summary": _st("Nothing to propose."), "proposals": []}
    _stand_in(monkeypatch, output, assess=False)
    assert agent_gateway.wake_on_signals() is None                              # no open signal, nothing to do
    _signal("drift", 0.4, 0.2)
    r = agent_gateway.wake_on_signals()
    assert r and r["trigger"] == "signal"
    agent_gateway.wait(r["id"], 30)
    assert agent_gateway.wake_on_signals() is None                              # once per interval
    a1, a2 = _user("risk_admin_one"), _user("risk_admin_two")
    req = approvals.submit("threshold_change", "drift_ratio", {"value": 2.5, "reason": "tighter drift limit for the test"}, a1)
    approvals.decide(req["id"], a2, True, "ok")
    time.sleep(0.5)
    with dbe.tx() as c:
        run = dbe.one(c, "SELECT id, trigger, subject FROM agt.runs WHERE agent_key = 'risk_identifier' AND trigger = 'change' ORDER BY id DESC LIMIT 1")
    assert run and run["subject"] == {"skill": "review_change", "approval_id": req["id"]}
    agent_gateway.wait(run["id"], 30)
    assert {"skill": "review_change", "approval_id": req["id"]} in started


def test_the_risk_tools_answer_within_the_allow_list(monkeypatch):
    officer = _user("risk_reader", "auditor")
    sig = _signal("drift", 0.4, 0.2)
    v = agent_gateway.sync_version("risk_assessor")
    r = agent_gateway._open_run("risk_assessor", v["id"], "evaluation", "person", officer, {})
    with dbe.tx() as c:
        dbe.run(c, "UPDATE agt.runs SET state = 'working' WHERE id = :i", i=r["id"])
    from app.agents.common import tokens
    tok = tokens.issue("risk_assessor", r["id"], officer["username"], "evaluation", 300)
    out = tool_server._call(Ctx(tok), "list_risk_signals")
    assert out["result"]["signals"][0]["signal_id"] == sig and out["result"]["signals"][0]["category"] == "algorithm"
    h = tool_server._call(Ctx(tok), "signal_history", sensor_id="drift")
    assert h["result"]["signals_7d"] == 1
    assert "may not call component_inventory" in tool_server._call(Ctx(tok), "component_inventory", component="data")["error"]   # the assessor scores; it does not scan
    assert all(s["kind"] == "tool_call" for s in agent_ledger.steps(r["id"]))


def test_scores_arrive_as_json_numbers():
    from app.api.agent_checks import _whole
    assert [_whole(x) for x in (3, 3.0, 5.0, 2.5, "3", True, None)] == [3, 3, 5, None, None, None, None]


def test_the_identifier_must_ask_the_assessor_when_it_proposes_risks():
    from app.api.agent_checks import rules_risk_identifier
    out = {"proposals": [{"outcome": "not_a_risk", "category": "algorithm", "component": "prediction", "likelihood": 1, "severity": 1}]}
    req = {"subject": {"skill": "review_change", "approval_id": 1}, "delegations": {"risk_assessor": {"run_id": 9}}}
    assert not any("never asked" in e for e in rules_risk_identifier(out, [], req))       # only "not a risk": nothing to score
    out["proposals"][0]["outcome"] = "new_risk"
    assert any("never asked" in e for e in rules_risk_identifier(out, [], req))
    assert not any("never asked" in e for e in rules_risk_identifier(out, [], {**req, "_delegated": True}))
    assert not any("never asked" in e for e in rules_risk_identifier(out, [], {**req, "delegations": {}}))   # no assessor offered


def test_a_register_review_reads_every_risk_in_its_batch_and_only_rescores_them():
    from app.api.agent_checks import rules_risk_identifier
    req = {"subject": {"skill": "review_register", "risk_ids": ["R01", "R02"]}}
    steps = [{"id": 1, "kind": "tool_call", "source": "tool_server", "ok": True, "name": "get_risk", "output": {"risk_id": "R01"}}]
    out = {"proposals": [{"outcome": "rescore", "risk_id": "R01", "category": "algorithm", "component": "prediction", "likelihood": 3, "severity": 4}]}
    errs = rules_risk_identifier(out, steps, req)
    assert any("never read (get_risk): R02" in e for e in errs)
    steps.append({"id": 2, "kind": "tool_call", "source": "tool_server", "ok": True, "name": "get_risk", "output": {"risk_id": "R02"}})
    assert not any("register review" in e or "never read" in e for e in rules_risk_identifier(out, steps, {**req, "_delegated": True}))
    out["proposals"].append({"outcome": "new_risk", "risk_id": "", "category": "algorithm", "component": "prediction", "likelihood": 2, "severity": 2})
    assert any("only re-scores one of R01, R02" in e for e in rules_risk_identifier(out, steps, {**req, "_delegated": True}))


def test_the_register_review_walks_the_initial_risks_in_batches():
    from app.api import agent_gateway
    st = agent_gateway.register_review("initial")
    assert st["total"] == 20 and st["next"] == ["R01", "R02", "R03", "R04", "R05", "R06"] and not st["reviewed"]
    _release("risk_identifier", "risk_assessor")
    with dbe.engine("owner").begin() as c:
        vid = c.execute(sa.text("SELECT id FROM agt.agent_versions WHERE agent_key = 'risk_identifier' ORDER BY id DESC LIMIT 1")).scalar()
        if vid is None:
            pytest.skip("no registered version of the risk identifier in this database")
        c.execute(sa.text("INSERT INTO agt.runs (task_id, context_id, agent_key, version_id, purpose, trigger, requested_by, subject, state, finished_at) "
                          "VALUES ('t-review', 'c-review', 'risk_identifier', :v, 'use', 'person', 'tester', CAST(:s AS jsonb), 'completed', now())"),
                  dict(v=vid, s=json.dumps({"skill": "review_register", "risk_ids": ["R01", "R02", "R03", "R04", "R05", "R06"]})))
    st = agent_gateway.register_review("initial")
    assert set(st["reviewed"]) == {"R01", "R02", "R03", "R04", "R05", "R06"} and st["next"][0] == "R07"


def test_the_assessor_is_always_asked_even_when_the_model_skips_it():
    """The agent's own code, not the model, makes sure the assessor sees every draft that is not 'not a risk'."""
    import asyncio
    from app.agents.risk_identifier import RiskIdentifier
    sent = []

    async def ask(args):
        sent.append(args["items"])
        return {"state": "completed"}
    local = {"ask_risk_assessor": ({}, ask)}
    out = {"proposals": [{"outcome": "new_risk", "statement": {"text": "Because a, b may happen."}, "category": "algorithm", "component": "prediction"},
                         {"outcome": "not_a_risk", "statement": {"text": "A test entry."}, "category": "security", "component": "access"},
                         {"outcome": "rescore", "statement": {"text": "Because c, d may happen."}, "category": "security", "component": "export"}]}
    asyncio.run(RiskIdentifier().after_answer(out, {}, local, []))
    assert [x["ref"] for x in sent[0]] == ["P1", "P3"] and sent[0][1]["component"] == "export"
    asyncio.run(RiskIdentifier().after_answer(out, {"_delegation_results": [{}]}, local, []))          # the model asked: nothing more
    asyncio.run(RiskIdentifier().after_answer({"proposals": [out["proposals"][1]]}, {}, local, []))    # only 'not a risk': nothing to score
    asyncio.run(RiskIdentifier().after_answer(out, {}, {}, []))                                       # no assessor configured
    assert len(sent) == 1
