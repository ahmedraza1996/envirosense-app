"""Audit assistant: prepares the internal audit of the governance controls (SMACTR: scoping, mapping, artefact collection, testing, reflection) for
the human auditor, who reviews and signs it. It reads only; it can ask the incident investigator, over A2A, how incidents have been handled.

It examines the controls that are not met (one finding each, with the evidence that fails); controls whose live checks pass are reported as
conforming by count. The traceability test runs as code in the tool server; the agent interprets it. This keeps an audit inside the GPU server's
16k-token context."""
from datetime import date

from .common.a2a_base import Agent, ScopeError
from .common.a2a_client import ask_agent
from .common.schema import STATEMENT, obj

FINDINGS = ["minor_nonconformity", "major_nonconformity", "observation"]


class AuditAssistant(Agent):
    key = "audit_assistant"
    label = "Audit assistant"
    description = ("Prepares the internal audit of EnviroSense's governance controls following SMACTR: a finding for every control that is not met, "
                   "with its evidence, a traceability test that rebuilds sampled alerts from the records, and corrective actions. "
                   "The human auditor reviews and signs it.")
    tools = ["list_control_gaps", "traceability_test", "verify_audit_chain", "read_governance_document", "list_agent_runs", "list_open_incidents"]
    max_tool_calls = 12
    max_seconds = 600
    max_tokens_final = 9500
    skills = [{"id": "prepare_internal_audit", "name": "Prepare the internal audit",
               "description": "Audits the governance controls that are not met against their evidence, runs a traceability test on sampled alerts and "
                              "drafts corrective actions, for the human auditor to sign (control G8).",
               "tags": ["audit", "SMACTR", "governance", "ISO/IEC 42001"], "examples": ['{"traceability_sample": 20}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]}]

    def output_schema(self) -> dict:
        finding = obj({"control_id": {"type": "string"}, "finding": {"type": "string", "enum": FINDINGS}, "statement": STATEMENT})
        action = obj({"control_id": {"type": "string"}, "action": {"type": "string"}, "owner": {"type": "string"}, "due": {"type": "string"}})
        trace = obj({"sampled": {"type": "integer"}, "rebuilt": {"type": "integer"}, "statement": STATEMENT})
        return obj({"insufficient_evidence": {"type": "boolean"}, "scope": STATEMENT, "conforming": STATEMENT,
                    "findings": {"type": "array", "items": finding}, "traceability": trace, "incident_handling": STATEMENT,
                    "corrective_actions": {"type": "array", "items": action}, "reflection": STATEMENT})

    def first_message(self, request: dict) -> str:
        n = int((request.get("subject") or {}).get("traceability_sample", 20))
        if not 1 <= n <= 50:
            raise ScopeError("the traceability sample must be between 1 and 50 alerts")
        retry = request.get("retry")
        extra = ("\n\nYour previous audit was refused by the checks for these reasons; fix every one of them:\n- " + "\n- ".join(retry["errors"][:30])) if retry else ""
        has_delegate = bool((request.get("delegations") or {}).get("incident_investigator"))
        return (f"Today is {date.today().isoformat()}. Prepare the internal audit. Run the traceability test with n={n} and seed 1. "
                + ("Ask the incident investigator how incidents have been handled. " if has_delegate else "Use list_open_incidents for incident handling. ")
                + extra)

    def local_tools(self, request: dict) -> dict:
        d = (request.get("delegations") or {}).get("incident_investigator")
        if not d:
            return {}

        async def ask(args: dict) -> dict:
            if request.get("_delegation_results"):
                return {"error": "the incident investigator has already been asked in this audit"}
            q = str(args.get("question") or "How have incidents been handled: opened, assessed, closed with a cause, anything left open too long?")
            res = await ask_agent("incident_investigator", d["token"], {"subject": {"question": q[:500]}, "run_id": d["run_id"]})
            request.setdefault("_delegation_results", []).append({"run_id": d["run_id"], **res})
            art = res.get("artifact") or {}
            out = art.get("output") if isinstance(art, dict) else None
            return {"delegated_run_id": d["run_id"], "state": res.get("state"),
                    "summary": (out or {}).get("summary", {}).get("text") if isinstance(out, dict) else None,
                    "recommended_action": (out or {}).get("recommended_action") if isinstance(out, dict) else None,
                    "note": "Another agent's answer: use it in words, and cite numbers only from your own tool results."}

        spec = {"type": "function", "function": {"name": "ask_incident_investigator",
                                                  "description": "Ask the incident investigator agent (over A2A) how incidents have been handled. Once per audit.",
                                                  "parameters": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}}}
        return {"ask_incident_investigator": (spec, ask)}

    def render(self, output: dict, request: dict) -> str:
        names = {"minor_nonconformity": "Minor nonconformity", "major_nonconformity": "Major nonconformity", "observation": "Observation"}
        lines = ["# Internal audit of the governance controls (draft)", "",
                 "> **AI-prepared for the human auditor.** It becomes the internal-audit record (control G8) only when the auditor has reviewed and signed it. "
                 "Every number was checked against the records.", "", "## Scope", "", output["scope"]["text"], "", output["conforming"]["text"], "",
                 "## Findings", "", "| Control | Finding | Evidence |", "| --- | --- | --- |"]
        order = {k: i for i, k in enumerate(["major_nonconformity", "minor_nonconformity", "observation"])}
        for f in sorted(output.get("findings") or [], key=lambda f: (order.get(f["finding"], 9), f["control_id"])):
            lines.append(f"| {f['control_id']} | {names.get(f['finding'], f['finding'])} | {f['statement']['text'].replace('|', '/')} |")
        lines += ["", "## Traceability test", "", output["traceability"]["statement"]["text"], "", "## Incident handling", "",
                  output["incident_handling"]["text"], ""]
        if output.get("corrective_actions"):
            lines += ["## Corrective actions", "", "| Control | Action | Owner | Due |", "| --- | --- | --- | --- |"]
            lines += [f"| {a['control_id']} | {a['action'].replace('|', '/')} | {a['owner']} | {a['due']} |" for a in output["corrective_actions"]]
            lines.append("")
        lines += ["## Reflection", "", output["reflection"]["text"], ""]
        return "\n".join(lines).rstrip() + "\n"


AGENT = AuditAssistant()
