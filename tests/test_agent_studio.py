"""Agent studio: an agent's definition is written by a person and approved by a second administrator; a new definition becomes a candidate version
while the released one keeps running; administrators can add agents from the template, which must be evaluated and released before use."""
import pytest

from app.agents.common.a2a_base import version_fingerprint
from app.api import agent_gateway, agent_ledger, agent_specs, approvals, auth
from app.db import engine as dbe


def _user(name, role="admin"):
    if name not in auth.users():
        auth.create_user(name, name.title(), role, next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    return auth.public_user(name, auth.get_user(name))


def _body(spec, **kw):
    b = {k: spec[k] for k in ("label", "description", "prompt", "tools", "limits")}
    b.update(kw)
    return b


def _release_current(key, a1, a2):
    req = agent_gateway.release(key, a1, "release for the studio test", exception="studio test: the evaluation is not part of this test")
    approvals.decide(req["id"], a2, True, "checked")


def test_the_code_text_is_revision_one_marked_as_ai_drafted_and_keeps_the_version_the_same():
    s = agent_specs.current("report_drafter")
    assert s["rev"] == 1 and s["ai_drafted"] and s["authored_by"] == agent_specs.AI_AUTHOR
    code = agent_gateway._agent("report_drafter")
    assert s["prompt"] == code.system_prompt() and s["tools"] == list(code.tools)
    fp_code = version_fingerprint(code, [t for t in agent_gateway._tool_specs() if t["function"]["name"] in code.tools])
    assert agent_gateway.fingerprint("report_drafter") == fp_code          # a version released before definitions existed stays the same version


def test_a_changed_definition_needs_a_second_administrator_becomes_a_candidate_and_the_released_one_keeps_running():
    a1, a2 = _user("studio_admin_one"), _user("studio_admin_two")
    _release_current("report_drafter", a1, a2)
    released = agent_gateway._version_for("report_drafter", "use")
    old = agent_specs.current("report_drafter")
    body = _body(old, description=old["description"] + " Written for the national authority's officers.", reason="clearer purpose for officers")
    req = agent_specs.propose_change("report_drafter", body, body.pop("reason"), a1)
    assert req["status"] == "pending"
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(req["id"], a1, True, "my own")                    # not the person who wrote it
    approvals.decide(req["id"], a2, True, "read it")
    new = agent_specs.current("report_drafter")
    assert new["rev"] == 2 and new["authored_by"] == "studio_admin_one" and new["approved_by"] == "studio_admin_two" and not new["ai_drafted"]
    cand = agent_gateway.sync_version("report_drafter")
    assert cand["status"] == "candidate" and cand["spec_rev"] == 2
    still = agent_gateway._version_for("report_drafter", "use")
    assert still["id"] == released["id"] and still["_spec"]["rev"] == 1   # use runs keep the released definition until the new one is released
    assert agent_gateway._version_for("report_drafter", "evaluation")["_spec"]["rev"] == 2
    with pytest.raises(agent_specs.SpecError, match="nothing changes"):
        b = _body(new)
        agent_specs.propose_change("report_drafter", b, "no change at all here", a1)


def test_adopting_the_ai_drafted_text_puts_a_persons_name_on_it():
    a1, a2 = _user("studio_admin_one"), _user("studio_admin_two")
    s = agent_specs.current("risk_assessor")
    req = agent_specs.propose_change("risk_assessor", _body(s), "read and adopted as our own text", a1)
    approvals.decide(req["id"], a2, True, "ok")
    s2 = agent_specs.current("risk_assessor")
    assert s2["rev"] == 2 and not s2["ai_drafted"] and s2["prompt"] == s["prompt"]
    assert agent_gateway.fingerprint("risk_assessor") == agent_gateway.fingerprint("risk_assessor", s)   # same text: still the same version


def test_a_new_template_agent_is_approved_evaluated_and_released_before_anyone_can_ask_it():
    a1, a2 = _user("studio_admin_one"), _user("studio_admin_two")
    analyst = _user("studio_analyst", "analyst")
    body = {"key": "flood_briefer", "label": "Flood briefer", "ask_permission": "approve",
            "description": "Summarises the confirmed flood alerts of one unit for an approving officer's morning briefing.",
            "prompt": "You write a short morning briefing on confirmed flood alerts for an approving officer. Read the alerts and the assessments.",
            "tools": ["list_alerts", "get_assessment_summary"], "limits": {"max_tool_calls": 6, "max_seconds": 120},
            "practice": ["What flood alerts were confirmed this week?", "Which assessment has the most severe damage?", "How many alerts are still drafts?"],
            "pass_mark": 0.8}
    with pytest.raises(agent_specs.SpecError, match="read-only"):
        agent_specs.propose_new({**body, "tools": ["add_incident_note"]}, "a reason that is long", a1)
    with pytest.raises(agent_specs.SpecError, match="practice"):
        agent_specs.propose_new({**body, "practice": ["one question here"]}, "a reason that is long", a1)
    req = agent_specs.propose_new(body, "officers asked for a morning briefing", a1)
    approvals.decide(req["id"], a2, True, "fine")
    with dbe.tx() as c:
        row = dbe.one(c, "SELECT kind, ask_permission, created_by, port FROM agt.agents WHERE key = 'flood_briefer'")
    assert row == {"kind": "template", "ask_permission": "approve", "created_by": "studio_admin_one", "port": None}
    ag = agent_gateway._agent("flood_briefer")
    assert ag.label == "Flood briefer" and "House rules" in ag.system_prompt() and ag.tools == ["get_assessment_summary", "list_alerts"]
    card = agent_specs.governance_card("flood_briefer")
    assert "approve" in card and "3 practice questions" in card and "studio_admin_one" in card
    with pytest.raises(agent_gateway.AgentError) as e:
        agent_gateway.ask("flood_briefer", "What flood alerts are confirmed?", analyst)     # an analyst lacks 'approve'
    assert e.value.status == 403
    officer = _user("studio_officer", "officer")
    with pytest.raises(agent_gateway.AgentError, match="not the approved version"):
        agent_gateway.ask("flood_briefer", "What flood alerts are confirmed?", officer)    # not released yet
    v = agent_gateway.sync_version("flood_briefer")
    r = agent_gateway._open_run("flood_briefer", v["id"], "evaluation", "person", a1, {"question": "q"})
    assert agent_ledger.allowed_tools("flood_briefer", r["id"]) == {"get_assessment_summary", "list_alerts"}   # the definition's tools, read-only


def test_the_studio_routes_are_for_administrators():
    from fastapi.testclient import TestClient
    from app.api.main import app
    _user("studio_admin_one")
    _user("studio_analyst", "analyst")
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": "studio_analyst", "password": "Passw0rd-long-1"})
    assert c.get("/api/agents/studio/tools").status_code == 403
    assert c.post("/api/agents/new", json={}).status_code in (403, 422)
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": "studio_admin_one", "password": "Passw0rd-long-1"})
    tools = c.get("/api/agents/studio/tools").json()
    assert tools and all("name" in t for t in tools)
    assert c.get("/api/agents/report_drafter/specs").json()[0]["rev"] == 1
