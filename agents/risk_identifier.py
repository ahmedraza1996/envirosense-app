"""Risk identifier: finds risks while EnviroSense runs and drafts proposals for the risk owners. Four skills:

  identify_from_signals  groups the open risk signals, matches each group to the register (a new risk, a new cause of an existing one, a new score)
                         or says why it is not a risk
  scan_component         walks one component's inventory (sensors, risks, signals, thresholds, models, agents, data sources) against every
                         A.R.I.S.E. sub-category and drafts the risks that nothing covers yet
  review_change          a pre-mortem of one approved change (a model release, a threshold, a role's permissions, a sensor, the framework, an agent):
                         what could it break?
  review_register        re-checks a batch of risks already in the register (the hand-written initial assessment first) against the evidence
                         and drafts a new score where the evidence no longer supports the old one

It asks the risk assessor (over A2A, once per run) for suggested scores and links. Each proposal carries a qualification card (statement, evidence,
beyond normal variation, whom the harm reaches, risks that already cover it, scores and their reasons, links). The gateway files the proposals; a risk
owner decides each on the Risk triage page. It reads only; nothing it writes enters the register by itself."""
from .common.a2a_base import Agent, ScopeError
from .common.a2a_client import ask_agent
from .common.schema import STATEMENT, obj

SKILLS = ("identify_from_signals", "scan_component", "review_change", "review_register")
REVIEW_BATCH = 6
OUTCOMES = ["new_risk", "new_cause", "rescore", "not_a_risk"]
REACHES = ["nobody", "analyst", "officer", "responders", "people"]
MAX_PROPOSALS = 6


class RiskIdentifier(Agent):
    key = "risk_identifier"
    label = "Risk identifier"
    description = ("Finds risks while EnviroSense runs: from open risk signals, by scanning one component against every A.R.I.S.E. sub-category, "
                   "and by reviewing each approved change. Drafts proposals with a qualification card for a risk owner to decide; asks the risk "
                   "assessor for scores over A2A. It never writes to the register.")
    tools = ["list_risk_signals", "list_risks", "get_risk", "get_risk_framework", "component_inventory", "get_change", "signal_history",
             "live_precision", "drift_statistics", "review_behaviour", "list_open_incidents", "get_model_card", "recent_decisions"]
    max_tool_calls = 14
    max_seconds = 600
    max_tokens_final = 9000
    skills = [{"id": "identify_from_signals", "name": "Identify risks from signals",
               "description": "Groups the open risk signals, matches each group to the register and drafts a new risk, a new cause, a new score, or "
                              "says why it is not a risk.", "tags": ["risk identification", "signals", "ISO 31000", "NIST AI RMF Map"],
               "examples": ['{"skill": "identify_from_signals"}'], "input_modes": ["application/json"], "output_modes": ["application/json", "text/markdown"]},
              {"id": "scan_component", "name": "Scan a component",
               "description": "Walks one component's sensors, risks, signals, thresholds, models, agents and data sources against every A.R.I.S.E. "
                              "sub-category and drafts the risks nothing covers yet.", "tags": ["risk identification", "A.R.I.S.E.", "scan"],
               "examples": ['{"skill": "scan_component", "component": "model_release"}'], "input_modes": ["application/json"],
               "output_modes": ["application/json", "text/markdown"]},
              {"id": "review_change", "name": "Review a change",
               "description": "A pre-mortem of one approved change (model release, threshold, role permissions, sensor, framework, agent): what "
                              "could it break, and which risks does it raise?", "tags": ["change review", "pre-mortem", "ISO/IEC 42001"],
               "examples": ['{"skill": "review_change", "approval_id": 12}'], "input_modes": ["application/json"],
               "output_modes": ["application/json", "text/markdown"]},
              {"id": "review_register", "name": "Review risks in the register",
               "description": "Re-checks a batch of existing risks (the initial assessment first) against the evidence: sensors, incidents, live "
                              "measurements. Drafts a new score where the evidence no longer supports the old one; a risk that holds gets nothing.",
               "tags": ["risk review", "re-assessment", "ISO 31000 monitoring and review"],
               "examples": ['{"skill": "review_register", "risk_ids": ["R01", "R02"]}'], "input_modes": ["application/json"],
               "output_modes": ["application/json", "text/markdown"]}]

    def output_schema(self) -> dict:
        proposal = obj({
            "outcome": {"type": "string", "enum": OUTCOMES},
            "risk_id": {"type": "string", "description": "the existing risk for new_cause or rescore; empty for new_risk and not_a_risk"},
            "signal_ids": {"type": "array", "items": {"type": "integer"}},
            "category": {"type": "string"}, "subcategory": {"type": "string"}, "component": {"type": "string"},
            "statement": STATEMENT, "evidence": STATEMENT, "beyond_normal": STATEMENT,
            "reaches": {"type": "string", "enum": REACHES},
            "covered_by": {"type": "array", "items": {"type": "string"}},
            "likelihood": {"type": "integer"}, "severity": {"type": "integer"}, "score_reason": STATEMENT,
            "links": {"type": "array", "items": {"type": "string"}},
        })
        return obj({"insufficient_evidence": {"type": "boolean"}, "summary": STATEMENT, "proposals": {"type": "array", "items": proposal}})

    @staticmethod
    def skill_of(subject: dict) -> str:
        sk = (subject or {}).get("skill") or "identify_from_signals"
        if sk not in SKILLS:
            raise ScopeError(f"unknown skill {sk}; this agent's skills are {', '.join(SKILLS)}")
        return sk

    def first_message(self, request: dict) -> str:
        subj = request.get("subject") or {}
        sk = self.skill_of(subj)
        retry = request.get("retry")
        extra = ("\n\nYour previous answer was refused by the checks for these reasons; fix every one of them:\n- " + "\n- ".join(retry["errors"][:30])) if retry else ""
        assess = (" Then ask the risk assessor once, with every draft that is not 'not a risk', and use its scores (if you do not, it is asked with "
                  "your drafts after your answer)." if (request.get("delegations") or {}).get("risk_assessor") else "")
        floor = subj.get("min_severity") or "low"
        if sk == "identify_from_signals":
            task = (f"Skill: identify risks from signals. Read the open risk signals (min_severity {floor}), the register and the framework. Group "
                    "signals that share a cause. Address every signal you were shown exactly once: in a proposal (new risk, new cause of an existing "
                    "risk, new score of an existing risk) or as not a risk, with the reason.")
        elif sk == "scan_component":
            comp = str(subj.get("component") or "")
            if not comp:
                raise ScopeError("scan_component needs a component")
            task = (f"Skill: scan the component {comp}. Read its inventory and the framework. For each A.R.I.S.E. kind, ask whether something in this "
                    "component could go wrong that no listed risk covers. Draft only risks the inventory gives evidence for; every proposal's component "
                    f"is {comp}. Proposals here usually have no signal_ids.")
        elif sk == "review_register":
            ids = [str(x) for x in (subj.get("risk_ids") or [])][:REVIEW_BATCH]
            if not ids:
                raise ScopeError("review_register needs risk_ids")
            task = (f"Skill: review these risks of the register against the evidence: {', '.join(ids)}. Read each with get_risk (its controls, "
                    "incidents and linked signals), then the evidence that bears on it: signal_history of the sensors in its component, "
                    "live_precision, drift_statistics, review_behaviour or list_open_incidents, as fits the risk. Where the evidence shows its "
                    "likelihood or severity is now different from the register, draft a rescore of that risk with the suggested scores and the "
                    "evidence. Where it holds, or no evidence bears on it either way, draft nothing for it and say in the summary that it holds. "
                    "Every proposal is a rescore of one of these risks.")
        else:
            aid = subj.get("approval_id")
            if aid is None:
                raise ScopeError("review_change needs an approval_id")
            task = (f"Skill: review the approved change {int(aid)} (a pre-mortem). Read it with get_change, then what it touches (the model card, the "
                    "threshold history, the component inventory). Ask what this change could break and which existing risks it raises; draft a new "
                    "score for a risk it makes more likely, or a new risk. If it raises nothing, say so in the summary with no proposals.")
        return (task + assess + f" At most {MAX_PROPOSALS} proposals." + extra)

    def local_tools(self, request: dict) -> dict:
        d = (request.get("delegations") or {}).get("risk_assessor")
        if not d:
            return {}

        async def ask(args: dict) -> dict:
            if request.get("_delegation_results"):
                return {"error": "the risk assessor has already been asked in this run"}
            items = [x for x in (args.get("items") or []) if isinstance(x, dict)][:8]
            if not items:
                return {"error": "send at least one draft risk in items"}
            clean = [{"ref": str(x.get("ref") or f"P{i}")[:8], "statement": str(x.get("statement") or "")[:400], "category": str(x.get("category") or "")[:40],
                      "component": str(x.get("component") or "")[:40], "sensor_ids": [str(s)[:60] for s in (x.get("sensor_ids") or [])][:6],
                      "reaches": str(x.get("reaches") or "")[:20]} for i, x in enumerate(items, 1)]
            res = await ask_agent("risk_assessor", d["token"], {"subject": {"items": clean, "skills": d.get("skills")}, "run_id": d["run_id"],
                                                                 "limits": d.get("limits") or {}})
            request.setdefault("_delegation_results", []).append({"run_id": d["run_id"], "items": clean, "skills": d.get("skills"), **res})
            art = res.get("artifact") or {}
            out = art.get("output") if isinstance(art, dict) else None
            return {"delegated_run_id": d["run_id"], "state": res.get("state"),
                    "scores": [{"ref": s.get("ref"), "likelihood": s.get("likelihood"), "severity": s.get("severity"), "reason": (s.get("reason") or {}).get("text")}
                               for s in (out or {}).get("scores") or []] if isinstance(out, dict) else None,
                    "links": [{"ref": l.get("ref"), "risk_id": l.get("risk_id"), "why": (l.get("why") or {}).get("text")}
                              for l in (out or {}).get("links") or []] if isinstance(out, dict) else None,
                    "note": "Another agent's suggestions: use its scores and links; cite numbers only from your own tool results."}

        spec = {"type": "function", "function": {
            "name": "ask_risk_assessor",
            "description": "Ask the risk assessor agent (over A2A) to suggest scores and links for your draft risks. Once per run. Each item: ref (P1, P2 ... in the "
                           "order of your proposals), statement, category, component, sensor_ids, reaches.",
            "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
                "ref": {"type": "string"}, "statement": {"type": "string"}, "category": {"type": "string"}, "component": {"type": "string"},
                "sensor_ids": {"type": "array", "items": {"type": "string"}}, "reaches": {"type": "string"}}, "required": ["ref", "statement"]}}},
                           "required": ["items"]}}}
        return {"ask_risk_assessor": (spec, ask)}

    async def after_answer(self, output: dict, request: dict, local: dict, report: list) -> None:
        """The assessor is always asked: if the model did not ask it, the agent's own code sends it every draft that is not 'not a risk' (no model
        decision involved), so its suggested scores and links always reach the risk owner."""
        if "ask_risk_assessor" not in local or request.get("_delegation_results"):
            return
        drafts = [(i, p) for i, p in enumerate(output.get("proposals") or [], 1) if isinstance(p, dict) and p.get("outcome") != "not_a_risk"]
        if not drafts:
            return
        items = [{"ref": f"P{i}", "statement": (p.get("statement") or {}).get("text") if isinstance(p.get("statement"), dict) else str(p.get("statement") or ""),
                  "category": p.get("category"), "component": p.get("component"), "reaches": p.get("reaches")} for i, p in drafts]
        await local["ask_risk_assessor"][1]({"items": items})          # recorded by the gateway like any delegation (artifact "delegations")

    def render(self, output: dict, request: dict) -> str:
        names = {"new_risk": "New risk", "new_cause": "New cause of", "rescore": "New score for", "not_a_risk": "Not a risk"}
        lines = ["# Risk proposals (drafts for the risk owner)", "",
                 "> **AI-drafted.** Each proposal waits on the Risk triage page; nothing enters the register until a risk owner decides it. "
                 "Every number was checked against the records.", "", output["summary"]["text"], ""]
        for i, p in enumerate(output.get("proposals") or [], 1):
            head = f"{names.get(p['outcome'], p['outcome'])} {p['risk_id']}".strip()
            lines += [f"## P{i}. {head} ({p['category']}{'/' + p['subcategory'] if p.get('subcategory') else ''}, {p['component']})", "",
                      p["statement"]["text"], "", f"- **Evidence:** {p['evidence']['text']}", f"- **Beyond normal variation:** {p['beyond_normal']['text']}",
                      f"- **The harm reaches:** {p['reaches']}", f"- **Already covered by:** {', '.join(p.get('covered_by') or []) or 'nothing in the register'}",
                      f"- **Suggested score:** likelihood {p['likelihood']} × severity {p['severity']} = {int(p['likelihood']) * int(p['severity'])}. {p['score_reason']['text']}",
                      f"- **Signals:** {', '.join('#' + str(s) for s in p.get('signal_ids') or []) or 'none'}", ""]
        return "\n".join(lines).rstrip() + "\n"


AGENT = RiskIdentifier()
