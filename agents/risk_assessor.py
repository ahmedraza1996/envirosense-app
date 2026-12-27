"""Risk assessor: suggests a likelihood and a severity for each draft risk the risk identifier sends it, on the risk framework's written scales,
and proposes links to existing risks. It reads only, writes nothing, and is called over A2A by the risk identifier (a person never calls it).

Likelihood comes from how often the risk's sensors tripped and how many incidents they opened (signal_history); severity from whom the harm
reaches (nobody, an analyst, an officer, responders, the people affected), mapped to the framework's severity steps. Every number in a reason is
checked against this run's own tool results, like every agent's."""
from .common.a2a_base import Agent, ScopeError
from .common.schema import STATEMENT, obj

MAX_ITEMS = 8


class RiskAssessor(Agent):
    key = "risk_assessor"
    label = "Risk assessor"
    description = ("Suggests a likelihood and a severity on the risk framework's written scales for each draft risk, from how often its sensors "
                   "tripped and whom the harm reaches, and proposes links to existing risks. Called by the risk identifier over A2A; it writes nothing.")
    tools = ["list_risks", "get_risk", "get_risk_framework", "signal_history", "list_open_incidents", "list_risk_signals"]
    max_tool_calls = 10
    max_seconds = 300
    max_tokens_final = 5000
    skills = [{"id": "score_risk", "name": "Score a draft risk",
               "description": "Suggests a likelihood (from how often the sensors tripped and the incidents they opened) and a severity (from whom the "
                              "harm reaches) on the framework's 1 to 5 scales, with the reason, for a risk owner to decide.",
               "tags": ["risk", "scoring", "ISO 31000", "NIST AI RMF Measure"], "examples": ['{"items": [{"ref": "P1", "statement": "...", "sensor_ids": ["drift"]}]}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]},
              {"id": "correlate", "name": "Link related risks",
               "description": "Proposes links between a draft risk and existing risks that it would raise or be raised by (for example a fairness risk "
                              "that also raises a regulatory one).",
               "tags": ["risk", "correlation", "A.R.I.S.E."], "examples": ['{"items": [{"ref": "P1", "statement": "..."}], "skills": ["correlate"]}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]}]

    def output_schema(self) -> dict:
        score = obj({"ref": {"type": "string"}, "likelihood": {"type": "integer"}, "severity": {"type": "integer"}, "reason": STATEMENT})
        link = obj({"ref": {"type": "string"}, "risk_id": {"type": "string"}, "why": STATEMENT})
        return obj({"scores": {"type": "array", "items": score}, "links": {"type": "array", "items": link}})

    def first_message(self, request: dict) -> str:
        subj = request.get("subject") or {}
        items = subj.get("items") or []
        if not items or len(items) > MAX_ITEMS:
            raise ScopeError(f"send between 1 and {MAX_ITEMS} draft risks")
        skills = subj.get("skills") or ["score_risk", "correlate"]
        lines = []
        for it in items:
            lines.append(f"- {str(it.get('ref'))[:8]}: {str(it.get('statement'))[:400]} (kind {it.get('category')}, component {it.get('component')}, "
                         f"sensors {', '.join(map(str, it.get('sensor_ids') or [])) or 'none'}, the harm reaches {it.get('reaches') or 'unknown'})")
        retry = request.get("retry")
        extra = ("\n\nYour previous answer was refused by the checks for these reasons; fix every one of them:\n- " + "\n- ".join(retry["errors"][:20])) if retry else ""
        return ("Assess these draft risks from the risk identifier. Read the framework's scales first, then the signal history of each sensor named, "
                "and the register." + (" Suggest a likelihood and a severity for every item." if "score_risk" in skills else " Do not score.")
                + (" Propose links to existing risks only where the item would raise, or be raised by, that risk." if "correlate" in skills else " Do not link.")
                + "\n\nDraft risks:\n" + "\n".join(lines) + extra)

    def render(self, output: dict, request: dict) -> str:
        lines = ["# Risk assessment (suggestions for the risk owner)", "", "| Draft | Likelihood | Severity | Score | Reason |", "| --- | --- | --- | --- | --- |"]
        for s in output.get("scores") or []:
            lines.append(f"| {s['ref']} | {s['likelihood']} | {s['severity']} | {int(s['likelihood']) * int(s['severity'])} | {s['reason']['text'].replace('|', '/')} |")
        if output.get("links"):
            lines += ["", "## Links to existing risks", "", "| Draft | Risk | Why |", "| --- | --- | --- |"]
            lines += [f"| {l['ref']} | {l['risk_id']} | {l['why']['text'].replace('|', '/')} |" for l in output["links"]]
        return "\n".join(lines) + "\n"


AGENT = RiskAssessor()
