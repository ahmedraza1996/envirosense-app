"""The EnviroSense tool server (MCP, Streamable HTTP, 127.0.0.1:8104): the only way an agent reaches EnviroSense data.

For every call it
  1. verifies the agent token (signed by the gateway; names the agent, the run and the requesting person),
  2. checks that the run is running, that this agent may call this tool (agt.agent_tools) and that agents are switched on,
  3. runs the tool as the requesting person (their units, nothing more), screening untrusted text with the guard model,
  4. replaces account names with pseudonyms,
  5. writes the call, its input and its output to the run ledger (agt.steps), and returns the output with the step id.

The step id is how an agent cites evidence: the gateway checks each claim against the output recorded here, not against what the agent says it saw.
"""
import time
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from ...api import agent_ledger, auth, policies
from ..common import telemetry, tokens
from . import data

server = MCPServer("envirosense-tools", instructions="EnviroSense records, read-only. Every call is checked against the agent's allow-list and the requester's units, and recorded.",
                   version="1.0")


def _call(ctx: Context, name: str, **args) -> dict:
    t0 = time.monotonic()
    headers = dict(ctx.headers or {})
    with telemetry.extracted(headers), telemetry.tracer("envirosense.tools").start_as_current_span(f"execute_tool {name}") as span:
        span.set_attribute("gen_ai.operation.name", "execute_tool")
        span.set_attribute("gen_ai.tool.name", name)
        try:
            claims = tokens.verify(tokens.bearer(headers))
        except tokens.TokenError as e:
            return {"error": f"refused: {e}"}
        agent, run_id = claims["agent"], claims["run_id"]
        span.set_attribute("envirosense.agent", agent)
        span.set_attribute("envirosense.run_id", run_id)
        run = agent_ledger.get_run(run_id)

        def refuse(why: str) -> dict:
            sid = agent_ledger.add_step(run_id, "tool_call", "tool_server", name, args, None, ok=False, error=why, ms=int((time.monotonic() - t0) * 1000))
            span.set_attribute("envirosense.refused", why)
            return {"error": f"refused: {why}", "step_id": sid}

        if not run or run["agent_key"] != agent:
            return {"error": "refused: the token does not match a run"}
        if run["state"] not in agent_ledger.ACTIVE:             # nothing is added to an ended run: its steps are sealed by the run's hash
            span.set_attribute("envirosense.refused", f"the run is {run['state']}")
            return {"error": f"refused: the run is {run['state']}"}
        if name not in agent_ledger.allowed_tools(agent, run_id):
            return refuse(f"{agent} may not call {name}")
        why = agent_ledger.may_run(agent)
        if why:
            return refuse(why)
        try:                                                      # agent_tool policies (Policies page): a live risk can close a tool
            policies.enforce_tool(agent, name, f"agent.{agent}")
        except policies.PolicyBlocked as e:
            return refuse(str(e))
        if claims["requester"].startswith("system ("):            # a run the monitoring started for a new incident: read scope of the top unit
            top = next((k for k, u in auth.units().items() if u.get("parent") is None), None)
            user = {"username": claims["requester"], "name": claims["requester"], "role": "auditor", "unit": top, "active": True}
        else:
            user = auth.get_user(claims["requester"])
            if not user or not user.get("active", True):
                return refuse("the requesting person's account is not active")
            user = {"username": claims["requester"], **user}
        guard = data.Guard()
        fn = data.handler(name)
        try:
            out = data.pseudonymised(fn(user, guard, **args))
            ok, err = True, None
        except (data.ToolError, TypeError, ValueError) as e:
            out, ok, err = None, False, str(e)[:300]
        ms = int((time.monotonic() - t0) * 1000)
        for g in guard.events:
            agent_ledger.add_step(run_id, "guard", "tool_server", f"guard during {name}", {"where": g["where"], "text_sha256": g["text_sha256"]},
                                  {"label": g["label"], "excerpt": g["excerpt"]}, ok=False, error="untrusted text withheld")
        sid = agent_ledger.add_step(run_id, "tool_call", "tool_server", name, args, out, ok=ok, error=err, ms=ms)
        span.set_attribute("envirosense.step_id", sid)
        return {"step_id": sid, "result": out} if ok else {"step_id": sid, "error": err}


# ---- tools (signatures are what the agents see) -----------------------------------------------------------------

@server.tool(description="Facts of one assessment: hazard, date, model, structure counts by damage class, coverage, before-image coverage, "
                         "whether the system declined to assess and why, and the number of alerts by review status.")
def get_assessment_summary(assessment_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_assessment_summary", assessment_id=assessment_id)


@server.tool(description="The area alerts of an assessment: number, severity, review status, severely damaged roof area (m2), structures, "
                         "destroyed and major-damage counts, centre coordinates and any reviewer note.")
def list_alerts(assessment_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_alerts", assessment_id=assessment_id)


@server.tool(description="The intended use, what the outputs mean, the excluded uses and the known limits that every report must state.")
def get_limits_statement(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_limits_statement")


@server.tool(description="Scores of a damage model on the xBD test and hold sets (xView2 score, building F1, per-class F1).")
def get_model_card(model_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_model_card", model_id=model_id)


@server.tool(description="One incident with its full history of events and notes.")
def get_incident(incident_id: int, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_incident", incident_id=incident_id)


@server.tool(description="Incidents that are open or under investigation.")
def list_open_incidents(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_open_incidents")


@server.tool(description="Live precision: share of the most recent decided alerts that people confirmed, overall, per model and per hazard; the floor.")
def live_precision(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "live_precision")


@server.tool(description="The most recent reasons reviewers gave for dismissing or retracting alerts.")
def dismissal_reasons(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "dismissal_reasons")


@server.tool(description="Share of uploads flagged as unlike the training images in the last 30 days and the 30 days before, by month.")
def drift_statistics(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "drift_statistics")


@server.tool(description="Confirmations decided very quickly or without opening the evidence (possible rubber stamps), overall and per reviewer.")
def review_behaviour(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "review_behaviour")


@server.tool(description="All versions of one threshold (for example live_precision_floor, alert_min_severe_m2) with when and how they were set.")
def threshold_history(key: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "threshold_history", key=key)


@server.tool(description="The most recent rows of the decision log (model releases, threshold changes, scope and access decisions).")
def recent_decisions(ctx: Context, limit: int = 10) -> dict[str, Any]:
    return _call(ctx, "recent_decisions", limit=limit)


@server.tool(description="Audit-log entries, newest last, optionally only one action (for example threshold_change, model_approval, review, login).")
def audit_search(ctx: Context, action: str = "", limit: int = 15) -> dict[str, Any]:
    return _call(ctx, "audit_search", action=action, limit=limit)


@server.tool(description="Every governance control with its stage, owner and live status (met, partly met, not met, not measured).")
def list_controls(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_controls")


@server.tool(description="One control: its rule, owner, framework references, each piece of evidence and the result of checking it now.")
def get_control_evidence(control_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_control_evidence", control_id=control_id)


@server.tool(description="Counts of all governance controls by status, and every control that is not met with its failing evidence.")
def list_control_gaps(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_control_gaps")


@server.tool(description="Traceability test: samples n alerts reproducibly (seed) and rebuilds each from the records alone; returns how many were rebuilt.")
def traceability_test(ctx: Context, n: int = 20, seed: int = 1) -> dict[str, Any]:
    return _call(ctx, "traceability_test", n=n, seed=seed)


@server.tool(description="A reproducible sample of alerts (assessment id and alert id) for a traceability test.")
def sample_alerts(ctx: Context, n: int = 20, seed: int = 1) -> dict[str, Any]:
    return _call(ctx, "sample_alerts", n=n, seed=seed)


@server.tool(description="Rebuild one alert from the records alone: stored record and its hash, input-image hashes, model, checkpoint hash, "
                         "rule version, thresholds and every review event. 'rebuilt' is true when nothing is missing.")
def trace_alert(assessment_id: str, alert_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "trace_alert", assessment_id=assessment_id, alert_id=alert_id)


@server.tool(description="One governance document by name: intended_use, ai_policy, impact_assessment, roles, incident_procedure, "
                         "acceptance_criteria, records, datasheet, risk_management, agents_card_report_drafter, agents_card_incident_investigator, "
                         "agents_card_audit_assistant, agents_card_risk_identifier, agents_card_risk_assessor.")
def read_governance_document(name: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "read_governance_document", name=name)


@server.tool(description="Each account's role, whether it is active, uses two-step sign-in, and when it was last access-reviewed.")
def list_access_reviews(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_access_reviews")


@server.tool(description="Recompute the hash chain of the audit log and say whether it is intact.")
def verify_audit_chain(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "verify_audit_chain")


@server.tool(description="Recent agent runs with whether they passed their checks and what the person decided.")
def list_agent_runs(ctx: Context, limit: int = 30) -> dict[str, Any]:
    return _call(ctx, "list_agent_runs", limit=limit)


@server.tool(description="Risk signals the sensors recorded, newest first: sensor, severity, A.R.I.S.E. kind, component, measured value, limit, "
                         "baseline, number of cases, occurrences and a summary. state is open (default), proposed, dismissed or all.")
def list_risk_signals(ctx: Context, state: str = "open", min_severity: str = "low", limit: int = 25) -> dict[str, Any]:
    return _call(ctx, "list_risk_signals", state=state, min_severity=min_severity, limit=limit)


@server.tool(description="The risk register in short: risk id, A.R.I.S.E. kind and sub-category, component, the risk, likelihood, severity, score, "
                         "band and status. Optionally only one component or one kind.")
def list_risks(ctx: Context, component: str = "", category: str = "") -> dict[str, Any]:
    return _call(ctx, "list_risks", component=component, category=category)


@server.tool(description="One risk: its cause, controls, plan, score, linked incidents and links to other risks.")
def get_risk(risk_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_risk", risk_id=risk_id)


@server.tool(description="The risk framework: A.R.I.S.E. kinds of risk with their sub-categories, the components, the likelihood and severity "
                         "scales (1 to 5) with the meaning of each step, and the score bands with what each requires.")
def get_risk_framework(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_risk_framework")


@server.tool(description="What one component has: its sensors, risks, open signals, the thresholds its sensors use, and its models, agents or "
                         "data sources.")
def component_inventory(component: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "component_inventory", component=component)


@server.tool(description="One approval request (model release, threshold, role permissions, sensor, framework or agent change): what was asked, "
                         "its payload, its state and when it was asked and decided.")
def get_change(approval_id: int, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_change", approval_id=approval_id)


@server.tool(description="How often one sensor tripped in the last 7, 30 and 90 days, how many of its signals were dismissed, and how many "
                         "incidents it opened.")
def signal_history(sensor_id: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "signal_history", sensor_id=sensor_id)


@server.tool(description="Every governance control in short: rule, owner, live status, kinds of evidence, and the framework articles it is linked to.")
def list_control_links(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "list_control_links")


@server.tool(description="One framework (eu, nist, iso, oecd, data, pk): each article with its title, the controls linked to it and its status.")
def get_framework(framework: str, ctx: Context) -> dict[str, Any]:
    return _call(ctx, "get_framework", framework=framework)


@server.tool(description="How compliance moved: the daily counts, each control whose status changed and when, and the latest rulebook versions.")
def compliance_changes(ctx: Context) -> dict[str, Any]:
    return _call(ctx, "compliance_changes")


def app():
    telemetry.setup("envirosense-tools")
    return server.streamable_http_app(stateless_http=True, json_response=True)
