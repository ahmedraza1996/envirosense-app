"""Compliance, part 3: the compliance analyst proposes, people decide. Its checks refuse a control, framework or article it did not read, a mapping
quote that is not the clause's own words, and any finding that declares a control met; a passed run files findings that change nothing by themselves."""
import json

import pytest
import sqlalchemy as sa

from app.api import agent_gateway, compliance
from app.api.agent_checks import rules_compliance_analyst
from app.db import engine as dbe

CLAUSE = "High-risk AI systems shall technically allow for the automatic recording of events (logs) over the lifetime of the system."


def _st(text):
    return {"text": text, "claims": []}


def _steps():
    links = {"controls": [{"id": "F3", "owner": "Administrators", "articles": {"eu": ["Art. 12"]}},
                          {"id": "T1", "owner": "Principal investigator", "articles": {"eu": ["Art. 11", "Art. 12"]}}]}
    fw = {"framework": "eu", "articles": [{"article": "Art. 12"}, {"article": "Art. 14"}]}
    return [{"id": 1, "kind": "tool_call", "source": "tool_server", "ok": True, "name": "list_control_links", "output": links},
            {"id": 2, "kind": "tool_call", "source": "tool_server", "ok": True, "name": "get_framework", "output": fw}]


def test_a_mapping_must_quote_the_clause_and_name_only_what_it_read():
    req = {"subject": {"skill": "map_framework", "framework": "eu", "article": "Art. 12", "text": CLAUSE}}
    good = {"summary": _st("One control covers the logging duty."), "findings": [
        {"kind": "mapping", "control_ids": ["F3"], "framework": "eu", "article": "Art. 12", "quote": "automatic recording of events (logs)",
         "statement": _st("The tamper-evident audit log records every event."), "action": "", "owner": ""}]}
    assert rules_compliance_analyst(good, _steps(), req) == []
    bad = json.loads(json.dumps(good))
    bad["findings"][0].update(control_ids=["Z9"], article="Art. 99", quote="records everything forever")
    errs = rules_compliance_analyst(bad, _steps(), req)
    assert any("Z9 is not a control it read" in e for e in errs)
    assert any("no article Art. 99" in e for e in errs)
    assert any("word for word" in e for e in errs)
    worse = json.loads(json.dumps(good))
    worse["findings"][0]["statement"] = _st("Control F3 is fully met for this clause.")
    assert any("do not declare a control met" in e for e in rules_compliance_analyst(worse, _steps(), req))


def test_explaining_a_gap_needs_the_control_read_and_a_corrective_action():
    req = {"subject": {"skill": "explain_gap", "control_id": "T1"}}
    out = {"summary": _st("T1 lacks the split hash."), "findings": [
        {"kind": "control_affected", "control_ids": ["T1"], "framework": "", "article": "", "quote": "", "statement": _st("The run record lacks a field."),
         "action": "", "owner": ""}]}
    errs = rules_compliance_analyst(out, _steps(), req)
    assert any("control T1 was never read" in e for e in errs) and any("no corrective_action finding for T1" in e for e in errs)
    steps = _steps() + [{"id": 3, "kind": "tool_call", "source": "tool_server", "ok": True, "name": "get_control_evidence",
                         "output": {"id": "T1", "owner": "Principal investigator"}}]
    out["findings"][0].update(kind="corrective_action", action="Record the hash of the data splits in the run record", owner="Principal investigator")
    assert rules_compliance_analyst(out, steps, req) == []
    out["findings"][0].update(framework="eu", article="Art. 12")                    # its own links count as read
    steps[-1]["output"]["frameworks"] = {"eu": ["Art. 11", "Art. 12"]}
    assert rules_compliance_analyst(out, steps[2:], req) == []


def test_a_passed_run_files_findings_that_change_nothing_by_themselves():
    v0 = compliance.controls()["rulebook_version"]
    with dbe.engine("owner").begin() as c:
        vid = c.execute(sa.text("SELECT id FROM agt.agent_versions WHERE agent_key = 'compliance_analyst' ORDER BY id DESC LIMIT 1")).scalar()
        if vid is None:
            vid = agent_gateway.sync_version("compliance_analyst")["id"]
        out = {"insufficient_evidence": False, "summary": _st("x"), "findings": [
            {"kind": "corrective_action", "control_ids": ["T1"], "framework": "", "article": "", "quote": "",
             "statement": _st("The run record of the approved model lacks the hash of its data splits."),
             "action": "Record the hash of the data splits in the run record", "owner": "Principal investigator"}]}
        rid = c.execute(sa.text("INSERT INTO agt.runs (task_id, context_id, agent_key, version_id, purpose, trigger, requested_by, subject, state, output, finished_at) "
                                "VALUES ('t-ca', 'c-ca', 'compliance_analyst', :v, 'use', 'person', 'tester', CAST(:s AS jsonb), 'completed', CAST(:o AS jsonb), now()) "
                                "RETURNING id"), dict(v=vid, s=json.dumps({"skill": "explain_gap", "control_id": "T1"}), o=json.dumps(out))).scalar()
    filed = agent_gateway.file_compliance_findings(rid)
    assert len(filed) == 1 and agent_gateway.file_compliance_findings(rid) == []          # the same finding is not filed twice while open
    f = compliance.findings()[0]
    assert f["control_ids"] == ["T1"] and f["state"] == "open" and f["owner"] == "Principal investigator"
    assert compliance.controls()["rulebook_version"] == v0                                 # a finding changes nothing by itself
    with pytest.raises(sa.exc.DBAPIError):
        with dbe.tx() as c:
            c.execute(sa.text("DELETE FROM gov.compliance_findings"))


def test_the_analyst_has_a_card_and_wakes_only_when_released():
    assert compliance.LIVE["agent_cards_complete"]()[0] == "ok"
    assert agent_gateway.wake_compliance_on_change(1, "role_permissions") is None          # not released: nothing starts by itself
    assert agent_gateway.wake_compliance_on_gaps(["T1"]) == []


def _finding(kind, control_ids, **kw):
    with dbe.engine("owner").begin() as c:
        vid = c.execute(sa.text("SELECT id FROM agt.agent_versions WHERE agent_key = 'compliance_analyst' ORDER BY id DESC LIMIT 1")).scalar() \
            or agent_gateway.sync_version("compliance_analyst")["id"]
        rid = c.execute(sa.text("INSERT INTO agt.runs (task_id, context_id, agent_key, version_id, purpose, trigger, requested_by, subject, state, finished_at) "
                                "VALUES (:t, :t, 'compliance_analyst', :v, 'use', 'person', 'tester', '{}', 'completed', now()) RETURNING id"),
                        dict(t=f"t-{kind}-{','.join(control_ids)}", v=vid)).scalar()
        return c.execute(sa.text("INSERT INTO gov.compliance_findings (run_id, skill, kind, control_ids, framework, article, quote, statement, action, owner, dedup_key) "
                                 "VALUES (:r, :sk, :k, :ids, :fw, :a, :q, :st, :ac, :ow, :d) RETURNING id"),
                         dict(r=rid, sk=kw.get("skill", "explain_gap"), k=kind, ids=control_ids, fw=kw.get("framework"), a=kw.get("article"), q=kw.get("quote"),
                              st=kw.get("statement", "A finding drafted for the test."), ac=kw.get("action"), ow=kw.get("owner"), d=f"test:{kind}:{control_ids}")).scalar()


def _owner(name):
    from app.api import auth
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), "admin", next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    return auth.get_user(name) | {"username": name}


def test_a_finding_becomes_a_corrective_action_that_closes_when_the_evidence_holds(monkeypatch):
    a = _owner("compliance_a")
    fid = _finding("corrective_action", ["F3"], action="Investigate the audit chain and restore it from the backup", owner="Administrators")
    with pytest.raises(compliance.ControlError, match="reason"):
        compliance.decide_finding(fid, a, "reject", "")
    out = compliance.decide_finding(fid, a, "action")
    act = next(x for x in compliance.actions() if x["id"] == out["action"])
    assert act["control_id"] == "F3" and act["owner"] == "Administrators" and act["state"] == "open"
    with pytest.raises(compliance.ControlError, match="already"):
        compliance.decide_finding(fid, a, "accept")
    with pytest.raises(compliance.ControlError, match="already has an open corrective action"):
        compliance.open_action("F3", "A second action on the same control", a)
    real = compliance.register
    monkeypatch.setattr(compliance, "register", lambda: {**real(), "controls": [{**x, "status": "met"} if x["id"] == "F3" else x for x in real()["controls"]]})
    assert out["action"] in compliance.close_actions_by_evidence()               # F3 is met: the action closes itself
    assert compliance.actions("done")[0]["closed_by"] == "system (evidence)"


def test_accepting_a_mapping_files_a_control_change_for_a_second_owner():
    a = _owner("compliance_a")
    fid = _finding("mapping", ["F3"], skill="map_framework", framework="eu", article="Art. 14", quote="human oversight of the system")
    out = compliance.decide_finding(fid, a, "accept")
    assert len(out["control_change_requests"]) == 1
    from app.api import approvals
    req = approvals.get(out["control_change_requests"][0])
    assert req["kind"] == "control_change" and req["state"] == "pending" and "Art. 14" in req["payload"]["control"]["frameworks"]["eu"]
    assert "Art. 14" not in next(c for c in compliance.controls()["controls"] if c["id"] == "F3")["frameworks"]["eu"]   # not until approved


def test_an_overdue_action_and_a_control_that_stopped_being_met_raise_signals():
    from app.api import sensors
    a = _owner("compliance_a")
    aid = compliance.open_action("T1", "Record the hash of the data splits in the run record", a, due_days=1)["action"]
    with dbe.engine("owner").begin() as c:
        c.execute(sa.text("ALTER TABLE gov.corrective_actions DISABLE TRIGGER corrective_action_guard"))
        c.execute(sa.text("UPDATE gov.corrective_actions SET due_at = now() - interval '1 day' WHERE id = :i"), dict(i=aid))
        c.execute(sa.text("ALTER TABLE gov.corrective_actions ENABLE TRIGGER corrective_action_guard"))
        c.execute(sa.text("INSERT INTO gov.compliance_history (day, rulebook, counts, controls, frameworks) VALUES (current_date - 1, '{}', '{}', "
                          "CAST(:c AS jsonb), '{}') ON CONFLICT DO NOTHING"), dict(c=json.dumps({"T1": "met", "F3": "met"})))
    late = sensors.MEASURES["corrective_actions_overdue"].fn({}, {})
    assert late["value"] == 1 and late["evidence"]["actions"][0]["control"] == "T1"
    gone = sensors.MEASURES["controls_stopped_met"].fn({}, {})
    assert "T1" in [x["id"] for x in gone["evidence"]["controls"]]


def test_the_measured_gains_read_the_compliance_records():
    g = compliance.gains()
    assert g["evidence"]["live"] + g["evidence"]["tested"] + g["evidence"]["document_only"] <= g["evidence"]["controls"]
    assert g["evidence"]["document_only"] == sum(c["weak"] for c in compliance.register()["controls"])
    a = _owner("compliance_a")
    fid = _finding("coverage_gap", ["E1"], action="Log the purpose of every export in the audit entry", owner="Officers")
    compliance.decide_finding(fid, a, "action")
    g2 = compliance.gains()
    assert g2["findings"]["accepted_or_acted"] == g["findings"]["accepted_or_acted"] + 1 and g2["findings"]["gaps_confirmed"] >= 1
    assert g2["actions"]["opened"] == g["actions"]["opened"] + 1 and g2["findings"]["share_accepted"] is not None
