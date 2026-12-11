"""Incident investigator: investigates one incident from the records (or, when asked by the audit assistant, how incidents are being handled) and
recommends an action from a fixed list. It reads only; the gateway adds its checked investigation to the incident as a note, and a person decides."""
from .common.a2a_base import Agent, ScopeError
from .common.schema import STATEMENT, obj

ACTIONS = ["no_action", "recheck_model", "propose_threshold_change", "propose_model_rollback", "reviewer_guidance", "data_or_upload_issue",
           "escalate_as_serious", "insufficient_evidence"]


class IncidentInvestigator(Agent):
    key = "incident_investigator"
    label = "Incident investigator"
    description = ("Investigates an EnviroSense incident from the records: builds a timeline, ranks likely causes with evidence and recommends one "
                   "action from a fixed list. Read-only; the incident manager accepts or rejects the investigation and still decides.")
    tools = ["get_incident", "list_open_incidents", "live_precision", "dismissal_reasons", "drift_statistics", "review_behaviour",
             "threshold_history", "recent_decisions", "audit_search"]
    max_tool_calls = 25
    max_seconds = 300
    max_tokens_final = 9000
    skills = [{"id": "investigate_incident", "name": "Investigate an incident",
               "description": "Given an incident id, finds the likely cause from the monitoring, review, threshold, decision and audit records.",
               "tags": ["incident", "monitoring", "root cause"], "examples": ['{"incident_id": 7}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]},
              {"id": "review_incident_handling", "name": "Review how incidents are handled",
               "description": "For the audit assistant: whether incidents are opened, assessed and closed with a cause, and anything left open too long.",
               "tags": ["incident", "audit"], "examples": ['{"question": "How have incidents been handled?"}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]}]

    def output_schema(self) -> dict:
        cause = obj({"cause": STATEMENT, "likelihood": {"type": "string", "enum": ["likely", "possible", "unlikely"]}})
        change = obj({"kind": {"type": "string", "enum": ["none", "threshold_change", "model_rollback"]}, "key": {"type": "string"},
                      "value": {"type": "string"}, "basis": {"type": "string"}})
        return obj({"insufficient_evidence": {"type": "boolean"}, "incident_id": {"type": ["integer", "null"]}, "summary": STATEMENT,
                    "timeline": {"type": "array", "items": STATEMENT}, "causes": {"type": "array", "items": cause},
                    "recommended_action": {"type": "string", "enum": ACTIONS}, "action_detail": STATEMENT, "proposed_change": change})

    def first_message(self, request: dict) -> str:
        subject = request.get("subject") or {}
        retry = request.get("retry")
        extra = ("\n\nYour previous answer was refused by the checks for these reasons; fix every one of them:\n- " + "\n- ".join(retry["errors"][:30])) if retry else ""
        if subject.get("incident_id") is not None:
            return f"Investigate incident {int(subject['incident_id'])}.{extra}"
        if subject.get("question"):
            return f"Answer this question from the records, as an investigation without a single incident (incident_id null): {subject['question']}{extra}"
        raise ScopeError("the incident investigator needs an incident_id or a question about incident handling")

    def render(self, output: dict, request: dict) -> str:
        iid = output.get("incident_id")
        lines = [f"# AI investigation{f' of incident {iid}' if iid is not None else ''} (draft)", "",
                 "> **AI-drafted, for the incident manager to assess.** It does not change the incident; every number was checked against the records.", "",
                 "## Summary", "", output["summary"]["text"], ""]
        if output.get("timeline"):
            lines += ["## Timeline", ""] + [f"- {s['text']}" for s in output["timeline"]] + [""]
        if output.get("causes"):
            lines += ["## Likely causes", ""] + [f"- **{c['likelihood']}**: {c['cause']['text']}" for c in output["causes"]] + [""]
        lines += ["## Recommended action", "", f"**{output['recommended_action'].replace('_', ' ')}**. {output['action_detail']['text']}", ""]
        pc = output.get("proposed_change") or {}
        if pc.get("kind") and pc["kind"] != "none":
            lines += [f"Proposed change for a person to file: {pc['kind'].replace('_', ' ')} `{pc.get('key')}` → {pc.get('value')} ({pc.get('basis')}). "
                      "It takes effect only if two administrators approve it.", ""]
        return "\n".join(lines).rstrip() + "\n"


AGENT = IncidentInvestigator()
