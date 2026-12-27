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
