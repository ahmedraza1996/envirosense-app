"""What each tool returns. Every function takes the requesting person (the agent sees no more than they could) and a Guard for untrusted text.

Untrusted text is anything a person typed or an outside source supplied: upload names, incident titles and notes, dismissal reasons, decision texts.
Each such string goes through the guard model before an agent sees it; a flagged string is withheld and the guard event is recorded. Account names are
replaced by stable pseudonyms (privacy.py), so no agent ever sees who a reviewer is.
"""
import hashlib
import json
import re
from pathlib import Path

from ...api import audit, auth, compliance, decisions, incident_register, monitoring, reviews, service
from ...db import semantic
from ...db.engine import one, rows, tx
from ..common import llm
from . import privacy

STORE = service.STORE
GOVERNANCE = Path(__file__).resolve().parents[2] / "governance"
DOCS = {"intended_use": "intended_use.md", "ai_policy": "ai_policy.md", "impact_assessment": "impact_assessment.md", "roles": "roles.md",
        "incident_procedure": "incident_procedure.md", "acceptance_criteria": "acceptance_criteria.json", "records": "records/README.md",
        "datasheet": "datasheet_xbd.md", "agents_card_report_drafter": "agents/report_drafter.md",
        "agents_card_incident_investigator": "agents/incident_investigator.md", "agents_card_audit_assistant": "agents/audit_assistant.md"}


class ToolError(ValueError):
    pass


class Guard:
    """Screens untrusted strings for a run; keeps what it did for the ledger."""

    def __init__(self):
        self.events: list = []

    def text(self, s, where: str) -> str:
        s = "" if s is None else str(s)
        if not s.strip():
            return s
        g = llm.guard(s)
        if g["flagged"] or g["label"] != "SAFE":
            self.events.append({"where": where, "label": g["label"], "text_sha256": llm.sha256(s), "excerpt": s[:160]})
            return "[withheld: this text was flagged as possible instructions to an AI system]"
        return s


def _scoped_assessment(aid: str, user: dict) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,160}", aid or ""):
        raise ToolError("not an assessment id")
    if not auth.in_scope(aid, user):
        raise ToolError("this assessment is outside the requesting person's units")
    path = STORE / f"{aid}.json"
    if not path.exists():
        raise ToolError(f"no stored assessment {aid}")
    return json.loads(path.read_text())


def _status_counts(rec: dict, aid: str) -> tuple[dict, dict]:
    rv = reviews.load(aid)
    counts = {k: v for k, v in reviews.counts(rec, rv).items() if v}
    return counts, rv


# ---- report drafter -------------------------------------------------------------------------------------------

def get_assessment_summary(user: dict, guard: Guard, assessment_id: str) -> dict:
    a = _scoped_assessment(assessment_id, user)
    s, sc = a["summary"], a["scene"]
    with tx() as c:
        row = one(c, "SELECT abstained, abstain_reasons, rule_version, model_id FROM core.assessments WHERE id = :i", i=assessment_id) or {}
    p = s["predicted"]
    counts, _ = _status_counts(a, assessment_id)
    before = sc.get("before") or {}
    side_km = sc.get("size_px", 1024) * sc["pixel_size_m"] / 1000
    return {
        "assessment_id": assessment_id,
        "name": guard.text(sc.get("name") or sc.get("disaster"), "assessment name"),
        "hazard": sc.get("disaster_type"),
        "event_date": sc.get("event_date") or sc.get("post_date"),
        "model": {"id": a["model"]["id"], "label": a["model"].get("label")},
        "image": {"pixel_size_m": round(sc["pixel_size_m"], 2), "area_km2": round(side_km * side_km, 2)},
        "structures": {"found": s["buildings"], "assessed": s.get("assessed"), "needing_review": s.get("needs_review"),
                       "no_damage": p["no-damage"], "minor_damage": p["minor-damage"], "major_damage": p["major-damage"], "destroyed": p["destroyed"],
                       "severe": p["major-damage"] + p["destroyed"]},
        "coverage_share": round(s.get("coverage") or 0, 3),
        "before_image": {"covered_share": round(before["coverage"], 3) if "coverage" in before else None,
                         "offset_m": round(before["shift_m"], 1) if "shift_m" in before else None, "offset_corrected": before.get("corrected")},
        "not_assessed": {"abstained": bool(row.get("abstained")), "reasons": list(row.get("abstain_reasons") or [])},
        "alerts": {"total": len(a.get("alerts") or []), "by_review_status": counts},
        "review_confidence_threshold": a.get("review_confidence_threshold"),
        "rule_version": row.get("rule_version"),
    }


def list_alerts(user: dict, guard: Guard, assessment_id: str) -> dict:
    a = _scoped_assessment(assessment_id, user)
    _, rv = _status_counts(a, assessment_id)
    out = []
    for i, x in enumerate((a.get("alerts") or [])[:25], 1):          # alerts are ranked; the first 25 are enough for a report
        e = reviews.entry(rv, x["alert_id"])
        out.append({"number": i, "alert_id": x["alert_id"], "severity": x["severity"], "review_status": e["status"],
                    "severe_roof_m2": int(round(x["severe_area_m2"])), "structures": x["structures"], "severe_structures": x["severe"],
                    "destroyed": x["counts"]["destroyed"], "major_damage": x["counts"]["major-damage"],
                    "centre_lat": round(x["centroid_lat"], 5), "centre_lon": round(x["centroid_lon"], 5),
                    "reviewer_note": guard.text(e.get("note"), f"note on {x['alert_id']}") if e.get("note") else ""})
    return {"assessment_id": assessment_id, "alert_rule": a.get("alert_rule"), "alerts_total": len(a.get("alerts") or []), "alerts": out}


def _section(md: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}.*?$(.*?)(?=^## |\Z)", md, re.M | re.S)
    return m.group(1).strip() if m else ""


def get_limits_statement(user: dict, guard: Guard) -> dict:
    md = (GOVERNANCE / "intended_use.md").read_text()
    excluded = [re.sub(r"^\d+\.\s*", "", l).strip() for l in _section(md, "4. Excluded uses").splitlines() if re.match(r"^\d+\.", l.strip())]
    limits = [l.split("|")[1].strip() for l in _section(md, "5. Known limits").splitlines()
              if l.startswith("|") and not l.startswith("| Limit") and not l.startswith("| ---")]
    meaning = [l.lstrip("- ").strip() for l in _section(md, "3. What the outputs mean").splitlines() if l.strip().startswith("-")]
    return {"purpose": "Helps an analyst decide which areas to inspect first after a disaster. Every alert is a draft until a person confirms it.",
            "what_outputs_mean": meaning, "excluded_uses": excluded, "known_limits": limits}


def get_model_card(user: dict, guard: Guard, model_id: str) -> dict:
    m = service.models().get(model_id)
    if m is None:
        raise ToolError(f"unknown model {model_id}")
    out = {"model_id": model_id, "label": m.get("label"), "kind": m.get("kind")}
    run_dir = Path(m["run_dir"]) if m.get("run_dir") else None
    tm = run_dir / "test_metrics.json" if run_dir else None
    if tm and tm.exists():
        d = json.loads(tm.read_text())
        for split in ("test", "hold"):
            if split in d:
                x = d[split]
                out[split] = {"xview2_score": round(x["score"], 3), "building_f1": round(x["loc_f1"], 3), "damage_f1": round(x["dmg_f1"], 3),
                              "per_class_f1": {k: round(x[k], 3) for k in ("no-damage", "minor-damage", "major-damage", "destroyed") if k in x}}
    return out


# ---- incident investigator ------------------------------------------------------------------------------------

def get_incident(user: dict, guard: Guard, incident_id: int) -> dict:
    try:
        r = incident_register.get(int(incident_id), user)
    except KeyError:
        raise ToolError(f"no incident {incident_id} in the requesting person's units")
    r["title"] = guard.text(r["title"], "incident title")
    r["description"] = guard.text(r["description"], "incident description")
    for k in ("cause", "resolution"):
        if r.get(k):
            r[k] = guard.text(r[k], f"incident {k}")
    for e in r["events"]:
        e["note"] = guard.text(e["note"], "incident note")
    r.pop("handlers", None)                     # who may be given it, and the next step's wording, name people: not for the agents
    r.pop("next_step", None)
    return r


def list_open_incidents(user: dict, guard: Guard) -> dict:
    rs = [r for r in incident_register.list_incidents(user) if r["state"] != "closed"][:50]
    return {"incidents": [{"id": r["id"], "kind": r["kind"], "severity": r["severity"], "state": r["state"], "source": r["source"],
                           "title": guard.text(r["title"], "incident title"), "opened_utc": r["opened_utc"]} for r in rs]}


def live_precision(user: dict, guard: Guard) -> dict:
    lp = monitoring.live_precision()
    lp.pop("dismissal_reasons", None)
    return lp


def dismissal_reasons(user: dict, guard: Guard) -> dict:
    rs = monitoring.live_precision()["dismissal_reasons"]
    return {"reasons": [{"note": guard.text(r["note"], "dismissal reason"), "reviewer": r["reviewed_by"], "utc": r["utc"]} for r in rs]}


def drift_statistics(user: dict, guard: Guard) -> dict:
    return monitoring.drift()


def review_behaviour(user: dict, guard: Guard) -> dict:
    return monitoring.review_behaviour()


def threshold_history(user: dict, guard: Guard, key: str) -> dict:
    if key not in semantic.LIMITS:
        raise ToolError(f"unknown threshold; known: {', '.join(sorted(semantic.LIMITS))}")
    return {"key": key, "versions": [{**v, "note": guard.text(v.get("note"), "threshold note")} for v in semantic.threshold_history(key)[:20]]}


def recent_decisions(user: dict, guard: Guard, limit: int = 10) -> dict:
    out = []
    for d in decisions.list_decisions(max(1, min(int(limit), 25))):
        out.append({"id": d.get("id"), "utc": d.get("utc") or str(d.get("at")), "kind": d.get("kind"),
                    "decision": guard.text(d.get("decision"), "decision text"), "reason": guard.text(d.get("reason"), "decision reason"),
                    "decided_by": d.get("decided_by"), "approved_by": d.get("approved_by")})
    return {"decisions": out}


def audit_search(user: dict, guard: Guard, action: str = "", limit: int = 15) -> dict:
    es = audit.read(limit=500)
    if action:
        es = [e for e in es if e["action"] == action]
    es = es[-max(1, min(int(limit), 40)):]
    for e in es:
        for k in ("note", "reason", "title", "comment"):
            if isinstance(e["detail"].get(k), str):
                e["detail"][k] = guard.text(e["detail"][k], f"audit {k}")
        keep = {k: v for k, v in e["detail"].items() if k not in ("actor_unit", "pair_id") and not (isinstance(v, str) and len(v) > 200)}
        e["detail"] = keep
    return {"entries": [{k: e[k] for k in ("seq", "utc", "action", "actor", "assessment", "detail")} for e in es]}


def add_investigation_note(user: dict, guard: Guard, incident_id: int, note: str, *, agent: str, run_id: int) -> dict:
    note = (note or "").strip()
    if len(note) < 20:
        raise ToolError("the note must be at least 20 characters")
    try:
        incident_register.get(int(incident_id), user)
    except KeyError:
        raise ToolError(f"no incident {incident_id} in the requesting person's units")
    with tx() as c:
        dup = one(c, "SELECT 1 AS x FROM agt.steps WHERE run_id = :r AND name = 'add_investigation_note' AND ok", r=run_id)
        if dup:
            raise ToolError("this run has already added its note")
        incident_register._event(c, int(incident_id), f"agent.{agent}", "note", f"[AI investigation, agent run {run_id}; draft for a person to assess]\n{note[:4000]}",
                                 agent_run=run_id, requested_by=user["username"])
    audit.log("agent_incident_note", f"agent.{agent}", incident=int(incident_id), run=run_id, requested_by=user["username"])
    return {"incident_id": int(incident_id), "noted": True}


# ---- audit assistant ------------------------------------------------------------------------------------------

def list_controls(user: dict, guard: Guard) -> dict:
    reg = compliance.register()
    return {"checked_utc": reg["checked_utc"], "counts": reg["counts"], "stages": reg["stages"],
            "controls": [{"id": c["id"], "stage": c["stage"], "name": c["name"], "owner": c.get("owner"), "status": c["status"]} for c in reg["controls"]]}


def get_control_evidence(user: dict, guard: Guard, control_id: str) -> dict:
    reg = compliance.register()
    c = next((c for c in reg["controls"] if c["id"] == control_id), None)
    if c is None:
        raise ToolError(f"no control {control_id}")
    return c


def list_control_gaps(user: dict, guard: Guard) -> dict:
    """The counts of all controls by status, and every control that is not met, with the evidence that is failing: what an audit needs to examine."""
    reg = compliance.register()
    gaps = []
    for c in reg["controls"]:
        if c["status"] == "met":
            continue
        failing = [{"type": e["type"], "what": e.get("check") or e.get("ref"), "status": e["status"], "detail": str(e.get("detail", ""))[:160]}
                   for e in c["evidence"] if e["status"] != "ok"]
        finding = {"partly met": "minor_nonconformity", "not measured": "observation"}.get(c["status"], "major_nonconformity or minor_nonconformity")
        gaps.append({"id": c["id"], "stage": c["stage"], "name": c["name"], "status": c["status"], "finding_required": finding, "owner": c.get("owner"),
                     "rule": c["rule"][:220], "failing_evidence": failing})
    return {"checked_utc": reg["checked_utc"], "controls_total": len(reg["controls"]), "counts": reg["counts"], "gaps": gaps}


def traceability_test(user: dict, guard: Guard, n: int = 20, seed: int = 1) -> dict:
    """Samples n alerts reproducibly and rebuilds each from the records alone (the test is code, not the model's judgement)."""
    sample = sample_alerts(user, guard, n, seed)["alerts"]
    results = []
    for s_ in sample:
        try:
            t = trace_alert(user, guard, s_["assessment_id"], s_["alert_id"])
            results.append({"assessment_id": s_["assessment_id"], "alert_id": s_["alert_id"], "rebuilt": t["rebuilt"], "missing": t["missing"],
                            "review_events": len(t["review_events"]), "has_rule_version": t["rule_version"] is not None})
        except ToolError as e:
            results.append({"assessment_id": s_["assessment_id"], "alert_id": s_["alert_id"], "rebuilt": False, "missing": [str(e)]})
    return {"seed": seed, "sampled": len(results), "rebuilt": sum(r["rebuilt"] for r in results),
            "with_rule_version": sum(bool(r.get("has_rule_version")) for r in results), "not_rebuilt": [r for r in results if not r["rebuilt"]][:10],
            "method": "each sampled alert's stored record hash, input-image hashes, checkpoint hash and model are looked up from the records alone"}


def sample_alerts(user: dict, guard: Guard, n: int = 20, seed: int = 1) -> dict:
    with tx() as c:
        rs = rows(c, "SELECT a.assessment_id, a.alert_id FROM core.alerts a ORDER BY md5(a.alert_id || CAST(:s AS text)) LIMIT :n",
                  s=int(seed), n=max(1, min(int(n), 50)))
    return {"alerts": rs, "method": "deterministic pseudo-random order by md5(alert_id || seed)"}


def trace_alert(user: dict, guard: Guard, assessment_id: str, alert_id: str) -> dict:
    with tx() as c:
        a = one(c, "SELECT id, model_id, record_path, record_sha256, provenance, thresholds, rule_version, created_by, "
                   "to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS created_utc FROM core.assessments WHERE id = :i", i=assessment_id)
        al = one(c, "SELECT alert_id, severity, area_m2 FROM core.alerts WHERE assessment_id = :i AND alert_id = :a", i=assessment_id, a=alert_id)
        events = rows(c, "SELECT status, actor, role, note, seconds_to_decide, evidence_viewed, to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS utc "
                         "FROM wf.alert_review_events WHERE assessment_id = :i AND alert_id = :a ORDER BY at", i=assessment_id, a=alert_id)
    if not a or not al:
        raise ToolError("no such alert")
    path = Path(service.ROOT) / a["record_path"]
    actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    prov = a["provenance"] if isinstance(a["provenance"], dict) else json.loads(a["provenance"] or "{}")
    found = {
        "record_stored": path.exists(), "record_hash_matches": actual == a["record_sha256"],
        "input_hashes": {k: v.get("sha256") for k, v in (prov.get("inputs") or {}).items()},
        "checkpoint_sha256": (prov.get("checkpoint") or {}).get("sha256"), "model": a["model_id"],
        "rule_version": a["rule_version"], "thresholds": a["thresholds"], "made_by": a["created_by"], "made_utc": a["created_utc"],
    }
    missing = [k for k, v in (("record", found["record_stored"]), ("record hash", found["record_hash_matches"]),
                              ("input hashes", all(found["input_hashes"].values()) and found["input_hashes"]),
                              ("checkpoint hash", found["checkpoint_sha256"]), ("model", found["model"])) if not v]
    return {"assessment_id": assessment_id, "alert_id": alert_id, "severity": al["severity"], **found,
            "review_events": [{**e, "note": guard.text(e["note"], "review note")} for e in events],
            "rebuilt": not missing, "missing": missing,
            "note": "rule_version is recorded for assessments made since migration 0007; older ones carry the rule in their thresholds"}


def read_governance_document(user: dict, guard: Guard, name: str) -> dict:
    if name not in DOCS:
        raise ToolError(f"not an allowed document; allowed: {', '.join(sorted(DOCS))}")
    p = GOVERNANCE / DOCS[name]
    if not p.exists():
        return {"name": name, "exists": False}
    text = p.read_text()
    return {"name": name, "exists": True, "characters": len(text), "text": text[:12000], "truncated": len(text) > 12000}


def list_access_reviews(user: dict, guard: Guard) -> dict:
    rs = compliance.access_reviews(user)
    return {"accounts": rs}


def verify_audit_chain(user: dict, guard: Guard) -> dict:
    return audit.verify()


def list_agent_runs(user: dict, guard: Guard, limit: int = 30) -> dict:
    with tx() as c:
        rs = rows(c, "SELECT r.id, r.agent_key, r.purpose, r.state, r.requested_by, r.checks, r.prompt_tokens + r.completion_tokens AS tokens, "
                     "to_char(r.started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS started_utc, d.decision, d.edit_chars, d.seconds_to_decide "
                     "FROM agt.runs r LEFT JOIN agt.output_decisions d ON d.run_id = r.id ORDER BY r.id DESC LIMIT :n", n=max(1, min(int(limit), 100)))
    for r in rs:
        ch = r.pop("checks") or {}
        r["checks_passed"] = ch.get("passed")
    return {"runs": rs}


def handler(name: str):
    return {f.__name__: f for f in (get_assessment_summary, list_alerts, get_limits_statement, get_model_card, get_incident, list_open_incidents,
                                    live_precision, dismissal_reasons, drift_statistics, review_behaviour, threshold_history, recent_decisions,
                                    audit_search, add_investigation_note, list_controls, get_control_evidence, sample_alerts, trace_alert,
                                    read_governance_document, list_access_reviews, verify_audit_chain, list_agent_runs, list_control_gaps,
                                    traceability_test)}.get(name)


def pseudonymised(obj):
    return privacy.pseudonymise(obj)

