"""Situation-report drafter: a draft situation report for one assessment, every number checked, for an approving officer to edit and approve."""
from .common.a2a_base import Agent, ScopeError
from .common.schema import STATEMENT, obj

SECTIONS = ["Summary", "Coverage and areas not assessed", "Area alerts", "Model and limits"]


class ReportDrafter(Agent):
    key = "report_drafter"
    label = "Situation-report drafter"
    description = ("Drafts a situation report for one EnviroSense assessment from its stored results. Every number cites the tool result it comes "
                   "from and is checked before a person sees it. The draft is decision support for an approving officer, never an instruction.")
    tools = ["get_assessment_summary", "list_alerts", "get_limits_statement", "get_model_card"]
    max_tool_calls = 8
    max_seconds = 180
    max_tokens_final = 9000
    skills = [{"id": "draft_situation_report", "name": "Draft a situation report",
               "description": "Given an assessment id, drafts a four-section situation report (summary, coverage and areas not assessed, area alerts, "
                              "model and limits) with every number cited.",
               "tags": ["report", "damage assessment", "draft"], "examples": ['{"assessment_id": "upl_1a2b3c4d__unet_paired_mis__area"}'],
               "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]}]

    def output_schema(self) -> dict:
        section = obj({"heading": {"type": "string", "enum": SECTIONS}, "sentences": {"type": "array", "items": STATEMENT}})
        return obj({"insufficient_evidence": {"type": "boolean"}, "title": {"type": "string"},
                    "sections": {"type": "array", "items": section}})

    def first_message(self, request: dict) -> str:
        aid = (request.get("subject") or {}).get("assessment_id")
        if not aid:
            raise ScopeError("the report drafter needs an assessment_id")
        retry = request.get("retry")
        extra = ""
        if retry:
            extra = ("\n\nYour previous draft was refused by the checks for these reasons; fix every one of them:\n- " + "\n- ".join(retry["errors"][:30]))
        return f"Draft the situation report for assessment {aid}.{extra}"

    def render(self, output: dict, request: dict) -> str:
        lines = [f"# {output.get('title') or 'Situation report (draft)'}", "",
                 "> **AI-drafted, not yet approved.** Decision support only: not for dispatch, safety, insurance or legal decisions. "
                 "Every number was checked against the stored records before this draft was shown.", ""]
        if output.get("insufficient_evidence"):
            lines += ["**The agent found too little in the records to draft a report.**", ""]
        by = {s["heading"]: s for s in output.get("sections") or []}
        for h in SECTIONS:
            s = by.get(h)
            if not s:
                continue
            lines += [f"## {h}", "", " ".join(x["text"].strip() for x in s["sentences"]), ""]
        return "\n".join(lines).rstrip() + "\n"


AGENT = ReportDrafter()
