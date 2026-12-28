"""Routes of the agents: the registry, runs, starting a run, deciding on an output, suspending, releasing and resuming an agent.
Who may call each is a row of iam.route_policy (migration 0008); who may see or decide a particular run is checked in api/agent_gateway.py."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import agent_config, agent_gateway, approvals, auth, incident_register

router = APIRouter()


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (agent_gateway.AgentError, approvals.ApprovalError) as e:
        raise HTTPException(e.status, str(e))
    except agent_config.ConfigError as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(404, f"not found: {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))


class ReportDraft(BaseModel):
    assessment_id: str


class Investigation(BaseModel):
    incident_id: int


class AuditPrep(BaseModel):
    traceability_sample: int = 20


class Decision(BaseModel):
    decision: str
    reason: str = ""
    edited_md: str | None = None
    seconds: float | None = None


class AgentChange(BaseModel):
    reason: str = ""
    exception: str = ""


@router.get("/api/agents")
def get_agents():
    return _call(agent_gateway.registry)


class SpecBody(BaseModel):
    label: str
    description: str
    prompt: str
    tools: list[str]
    limits: dict
    reason: str
    practice: list[str] | None = None
    pass_mark: float | None = None


class NewAgentBody(SpecBody):
    key: str
    ask_permission: str


class AskBody(BaseModel):
    question: str


def _spec_call(fn, *a):
    from . import agent_specs
    try:
        return fn(*a)
    except agent_specs.SpecError as e:
        return JSONResponse({"detail": str(e)}, status_code=e.status)
    except approvals.ApprovalError as e:
        return JSONResponse({"detail": str(e)}, status_code=e.status)


@router.get("/api/agents/studio/tools")
def studio_tools():
    """The read-only tools an agent can be given, with what each one reads."""
    from . import agent_specs
    return agent_specs.tool_catalogue()


@router.get("/api/agents/{key}/specs")
def agent_spec_history(key: str):
    """Every approved definition of an agent, newest first: who wrote it, who approved it, and why."""
    from . import agent_specs
    return _spec_call(agent_specs.history, key)


@router.post("/api/agents/{key}/spec")
def propose_agent_spec(key: str, body: SpecBody):
    """File a change to an agent's definition (or adopt the current text as your own); a second administrator approves it."""
    from . import agent_specs
    d = body.model_dump()
    return _spec_call(agent_specs.propose_change, key, d, d.pop("reason"), auth.current())


@router.post("/api/agents/new")
def propose_new_agent(body: NewAgentBody):
    """File a new agent made from the template; a second administrator approves it. It can be used only after its evaluation and release."""
    from . import agent_specs
    d = body.model_dump()
    return _spec_call(agent_specs.propose_new, d, d.pop("reason"), auth.current())


@router.post("/api/agents/{key}/evaluate")
def evaluate_agent(key: str):
    """Evaluate a template agent's newest version on its practice questions; the result is that version's release gate."""
    return _call(agent_gateway.evaluate, key, auth.current())


@router.post("/api/agents/{key}/ask")
def ask_agent(key: str, body: AskBody):
    """Ask a released template agent a question; the answer is a draft the asker accepts, edits or rejects."""
    return _call(agent_gateway.ask, key, body.question, auth.current())


@router.get("/api/agents/{key}/card")
def get_agent_card(key: str):
    """The agent's A2A Agent Card (signature verified), its governance card and its prompt."""
    return _call(agent_gateway.agent_card, key)


@router.get("/api/agents/runs")
def get_runs(agent: str | None = None, limit: int = 100):
    return agent_gateway.list_runs(auth.current(), agent, limit)


@router.get("/api/agents/runs/{run_id}")
def get_run(run_id: int):
    return _call(agent_gateway.get, run_id, auth.current())


@router.post("/api/agents/report-drafts")
def post_report_draft(body: ReportDraft):
    if not auth.in_scope(body.assessment_id):
        raise HTTPException(404, "not found")
    return _started("report_drafter", {"assessment_id": body.assessment_id})


@router.post("/api/agents/investigations")
def post_investigation(body: Investigation):
    try:
        incident_register.get(body.incident_id, auth.current())
    except KeyError:
        raise HTTPException(404, "not found")
    return _started("incident_investigator", {"incident_id": body.incident_id})


@router.post("/api/agents/audits")
def post_audit(body: AuditPrep):
    return _started("audit_assistant", {"traceability_sample": body.traceability_sample})


def _started(key: str, subject: dict):
    r = _call(agent_gateway.start, key, subject, auth.current())
    return JSONResponse(status_code=202, content={"id": r["id"], "agent_key": r["agent_key"], "state": r["state"]})


@router.post("/api/agents/runs/{run_id}/decision")
def post_decision(run_id: int, body: Decision):
    return _call(agent_gateway.decide, run_id, auth.current(), body.decision, body.reason, body.edited_md, body.seconds)


class RiskScan(BaseModel):
    component: str = ""
    skill: str = "scan_component"
    origin: str = "initial"


class ConfigChange(BaseModel):
    config: dict
    reason: str = ""


@router.post("/api/agents/risk-scans")
def post_risk_scan(body: RiskScan):
    if body.skill == "identify_from_signals":
        r = _call(agent_gateway.start, "risk_identifier", {"skill": "identify_from_signals"}, auth.current())
    elif body.skill == "review_register":
        r = _call(agent_gateway.review_register, body.origin, auth.current())
    else:
        r = _call(agent_gateway.scan_component, body.component, auth.current())
    return JSONResponse(status_code=202, content={"id": r["id"], "agent_key": r["agent_key"], "state": r["state"]})


@router.get("/api/agents/register-review")
def get_register_review(origin: str = "initial"):
    """Which risks the risk identifier reviewed against the evidence in the last 30 days, and the next batch."""
    return agent_gateway.register_review(origin)


@router.get("/api/agents/{key}/config")
def get_config(key: str):
    return _call(agent_config.describe, key)


@router.post("/api/agents/{key}/config")
def post_config(key: str, body: ConfigChange):
    return _call(agent_config.propose, key, body.config, body.reason, auth.current())


@router.post("/api/agents/{key}/suspend")
def post_suspend(key: str, body: AgentChange):
    return _call(agent_gateway.suspend, key, auth.current(), body.reason)


@router.post("/api/agents/{key}/release")
def post_release(key: str, body: AgentChange):
    return _call(agent_gateway.release, key, auth.current(), body.reason, body.exception)


@router.post("/api/agents/{key}/resume")
def post_resume(key: str, body: AgentChange):
    return _call(agent_gateway.resume, key, auth.current(), body.reason)
