"""Routes of the governance screens: compliance and the technical file, the model registry, the data register, monitoring, incidents, the risk register,
the decision log and access reviews. Who may call each is a row of iam.route_policy (migration 0007)."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..db import semantic
from . import agent_trust, approvals, audit, auth, compliance, decisions, incident_register, model_registry, monitoring, policies, risk_gains, risks

router = APIRouter()


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (incident_register.IncidentError, approvals.ApprovalError) as e:
        raise HTTPException(e.status, str(e))
    except policies.PolicyBlocked as e:
        raise HTTPException(409, str(e))
    except (risks.RiskError, ValueError) as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(404, f"not found: {e}")


# ---- compliance ---------------------------------------------------------------------------------------------------

@router.get("/api/gov/controls")
def get_controls():
    return compliance.register()


@router.get("/api/gov/frameworks")
def get_frameworks():
    reg = compliance.register()
    return {"frameworks": reg["frameworks"], "checked_utc": reg["checked_utc"]}


class ControlChange(BaseModel):
    id: str
    control: dict | None = None          # None retires the control
    reason: str = ""


@router.post("/api/gov/controls")
def post_control(body: ControlChange):
    """Propose adding, changing or retiring a control (its rule, owner, evidence or links to articles); a second compliance owner approves it."""
    try:
        return compliance.propose_control(body.id.strip().upper(), body.control, body.reason, auth.current())
    except compliance.ControlError as e:
        raise HTTPException(400, str(e))
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, str(e))


@router.get("/api/gov/compliance/findings")
def get_compliance_findings(state: str = "open"):
    return {"findings": compliance.findings(None if state == "all" else state)}


class FindingDecision(BaseModel):
    decision: str
    note: str = ""
    due_days: int | None = None


@router.post("/api/gov/compliance/findings/{fid}/decide")
def decide_compliance_finding(fid: int, body: FindingDecision):
    try:
        return compliance.decide_finding(fid, auth.current(), body.decision, body.note, body.due_days)
    except compliance.ControlError as e:
        raise HTTPException(400, str(e))
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, str(e))
    except KeyError as e:
        raise HTTPException(404, f"not found: {e}")


@router.get("/api/gov/compliance/gains")
def get_compliance_gains():
    return compliance.gains()


@router.get("/api/gov/compliance/actions")
def get_corrective_actions(state: str = "open"):
    return {"actions": compliance.actions(None if state == "all" else state)}


class CloseAction(BaseModel):
    note: str


@router.post("/api/gov/compliance/actions/{aid}/close")
def post_close_action(aid: int, body: CloseAction):
    try:
        return compliance.close_action(aid, auth.current(), body.note)
    except compliance.ControlError as e:
        raise HTTPException(400, str(e))


class AskAnalyst(BaseModel):
    skill: str
    control_id: str | None = None
    framework: str | None = None
    article: str | None = None
    text: str | None = None


@router.post("/api/gov/compliance/analyst")
def post_compliance_analyst(body: AskAnalyst):
    """Ask the compliance analyst to explain a failing control or map a framework clause; its findings wait for a compliance owner."""
    from . import agent_gateway
    subject = {k: v for k, v in body.model_dump().items() if v not in (None, "")}
    try:
        return agent_gateway.ask_compliance_analyst(subject, auth.current())
    except agent_gateway.AgentError as e:
        raise HTTPException(e.status, str(e))


@router.get("/api/gov/compliance/history")
def get_compliance_history(days: int = 90):
    return compliance.history(max(1, min(days, 400)))


@router.get("/api/gov/technical-file.md", response_class=PlainTextResponse)
def get_technical_file():
    return PlainTextResponse(compliance.technical_file(), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="envirosense_technical_file.md"'})


@router.post("/api/gov/checks")
def run_checks():
    """Run the monitoring floors now (they also run at start-up and when the monitoring page opens)."""
    return {"raised": monitoring.check(), "controls": compliance.register()["counts"]}


# ---- model registry -----------------------------------------------------------------------------------------------

@router.get("/api/gov/models")
def get_models():
    return {"models": model_registry.registry(), "criteria": model_registry.criteria()}


@router.get("/api/gov/models/{model_id}")
def get_model(model_id: str):
    return _call(model_registry.detail, model_id)


@router.get("/api/gov/models/{model_id}/card")
def get_card(model_id: str):
    return _call(model_registry.card, model_id)


# ---- data, decisions ----------------------------------------------------------------------------------------------

@router.get("/api/gov/data")
def get_data():
    return compliance.data_register()


@router.get("/api/gov/decisions")
def get_decisions(limit: int = 300):
    return decisions.list_decisions(limit)


# ---- monitoring and incidents -------------------------------------------------------------------------------------

@router.get("/api/gov/monitoring")
def get_monitoring():
    monitoring.check()
    return monitoring.summary()


class NewIncident(BaseModel):
    kind: str
    severity: str
    title: str
    description: str = ""
    assessment: str | None = None
    alert_id: str | None = None


class IncidentAction(BaseModel):
    note: str = ""
    severity: str | None = None
    cause: str = ""
    resolution: str = ""
    risk_id: str | None = None
    to: str | None = None


@router.get("/api/gov/incidents")
def get_incidents(state: str | None = None):
    return incident_register.list_incidents(auth.current(), state)


@router.get("/api/gov/incidents/{iid}")
def get_incident(iid: int):
    return _call(incident_register.get, iid, auth.current())


@router.post("/api/gov/incidents")
def post_incident(body: NewIncident):
    u = auth.current()
    links = {k: v for k, v in (("assessment", body.assessment), ("alert_id", body.alert_id)) if v}
    return _call(incident_register.open_incident, body.kind, body.severity, body.title, body.description, u["username"], "person", u["unit"], links)


@router.post("/api/gov/incidents/{iid}/assess")
def assess_incident(iid: int, body: IncidentAction):
    return _call(incident_register.assess, iid, auth.current(), body.note, body.severity, body.risk_id)


@router.post("/api/gov/incidents/{iid}/note")
def note_incident(iid: int, body: IncidentAction):
    return _call(incident_register.add_note, iid, auth.current(), body.note)


@router.post("/api/gov/incidents/{iid}/close")
def close_incident(iid: int, body: IncidentAction):
    return _call(incident_register.close, iid, auth.current(), body.cause, body.resolution)


@router.post("/api/gov/incidents/{iid}/reopen")
def reopen_incident(iid: int, body: IncidentAction):
    return _call(incident_register.reopen, iid, auth.current(), body.note)


@router.post("/api/gov/incidents/{iid}/resolve")
def resolve_incident(iid: int, body: IncidentAction):
    return _call(incident_register.resolve, iid, auth.current(), body.cause, body.resolution)


@router.post("/api/gov/incidents/{iid}/assign")
def assign_incident(iid: int, body: IncidentAction):
    return _call(incident_register.assign, iid, auth.current(), body.to, body.note)


@router.post("/api/gov/incidents/{iid}/decline")
def decline_incident(iid: int, body: IncidentAction):
    return _call(incident_register.decline, iid, auth.current(), body.note)


@router.post("/api/gov/incidents/{iid}/link-risk")
def link_incident_risk(iid: int, body: IncidentAction):
    if not body.risk_id:
        raise HTTPException(400, "give the risk")
    return _call(incident_register.link_risk, iid, auth.current(), body.risk_id, body.note)



# ---- risks --------------------------------------------------------------------------------------------------------

class RiskChange(BaseModel):
    reason: str
    stage: str | None = None
    category: str | None = None
    subcategory: str | None = None
    component: str | None = None
    risk: str | None = None
    cause: str | None = None
    likelihood: int | None = None
    severity: int | None = None
    controls: list[str] | None = None
    planned: str | None = None
    owner: str | None = None
    residual: str | None = None
    status: str | None = None
    next_review: str | None = None


@router.get("/api/gov/risks")
def get_risks():
    return risks.list_risks()


@router.put("/api/gov/risks/{rid}")
def put_risk(rid: str, body: RiskChange):
    ch = body.model_dump(exclude={"reason"})
    return _call(risks.update, rid, ch, auth.current(), body.reason)


@router.post("/api/gov/risks")
def post_risk(body: RiskChange):
    return _call(risks.create, body.model_dump(exclude={"reason"}), auth.actor(), body.reason)


class ProposalDecision(BaseModel):
    note: str = ""


@router.get("/api/gov/risk-proposals")
def get_risk_proposals(state: str | None = "pending"):
    return risks.proposals(None if state == "all" else state)


@router.post("/api/gov/risk-proposals/{pid}/accept")
def accept_risk_proposal(pid: int, body: ProposalDecision):
    return _call(risks.decide, pid, auth.current(), True, body.note)


@router.post("/api/gov/risk-proposals/{pid}/reject")
def reject_risk_proposal(pid: int, body: ProposalDecision):
    return _call(risks.decide, pid, auth.current(), False, body.note)


class TriageDecision(BaseModel):
    accept: bool = True
    outcome: str | None = None
    note: str = ""
    fields: dict = {}


@router.get("/api/gov/risk-triage")
def get_risk_triage():
    return risks.triage()


@router.post("/api/gov/risk-proposals/{pid}/decide")
def decide_risk_proposal(pid: int, body: TriageDecision):
    return _call(risks.decide, pid, auth.current(), body.accept, body.note, body.outcome, body.fields)


@router.get("/api/gov/risk-options")
def get_risk_options():
    """The risks an incident can be linked to (id and wording only), for the people who handle incidents."""
    return sorted(({"id": r["id"], "risk": r["risk"]} for r in risks.list_risks() if r["status"] != "closed"), key=lambda r: (len(r["id"]), r["id"]))


@router.get("/api/gov/risks/{rid}")
def get_risk(rid: str):
    return _call(risks.get, rid)


class ThresholdReview(BaseModel):
    note: str = ""


@router.post("/api/gov/thresholds/{key}/review")
def review_threshold(key: str, body: ThresholdReview):
    """The owner confirms a threshold's value is still right (an initial value counts as unreviewed until this is done)."""
    u = auth.current()
    return _call(semantic.review_threshold, key, u["username"], body.note)


# ---- access reviews -----------------------------------------------------------------------------------------------

class AccessReview(BaseModel):
    username: str
    decision: str
    note: str = ""


@router.get("/api/gov/access-reviews")
def get_access_reviews():
    return compliance.access_reviews(auth.current())


@router.post("/api/gov/access-reviews")
def post_access_review(body: AccessReview):
    return _call(compliance.review_access, body.username, body.decision, body.note, auth.current())


# ---- policies (governance as a service) -----------------------------------------------------------------------------

class PolicyBody(BaseModel):
    id: str | None = None
    policy: dict
    reason: str


@router.get("/api/gov/policies")
def get_policies():
    """The policies now, what each acted on in the last 30 days, the decision points and recent policy hits; agents' trust scores."""
    return {**policies.describe(), "trust": agent_trust.all_scores()}


@router.post("/api/gov/policies")
def propose_policy(body: PolicyBody):
    """Add or change a policy: an approval request a second risk owner decides."""
    return _call(policies.propose, body.id, body.policy, body.reason, auth.current())


@router.post("/api/gov/policies/check")
def check_policy(body: dict):
    """What a draft policy would act on now."""
    return _call(policies.check, body)


@router.get("/api/my-work")
def get_my_work():
    """What is waiting for the signed-in person, and their role in one line (the landing page of every role)."""
    from . import my_work
    return my_work.items(auth.current())


@router.get("/api/gov/risk-gains")
def get_risk_gains():
    """Measured gains of the risk engine, read live from its own records."""
    return risk_gains.gains()
