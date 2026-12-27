"""Measured gains of the risk engine: does finding risks from evidence (sensors, signals, the risk agents, policies) do better than the hand-written
register it started from? Every number is read from the records the engine already keeps (gov.risks, gov.risk_signals, gov.risk_proposals,
gov.policy_hits, agt.runs); nothing here is entered by hand, so the figures can be checked against those tables.

  register    risks added after the first assessment, and how many came from evidence (a signal or an agent) rather than a person
  signals     how many sensors tripped, and what share people turned into proposals or dismissed as noise
  proposals   how many were filed, by whom, and the share people accepted (an accepted "not a risk" counts as not accepted)
  speed       hours from a signal to the decision on it, and from a proposal to its decision (medians)
  policies    how often a risk changed what someone could do (blocked, warned, needed a co-signature)
  agents      runs of the risk agents, how many passed their checks, and the language-model tokens spent per accepted proposal
"""
from statistics import median

from ..db.engine import one, rows, tx

RISK_AGENTS = ("risk_identifier", "risk_assessor")


def _med(xs: list) -> float | None:
    xs = [float(x) for x in xs if x is not None]
    return round(median(xs), 1) if xs else None


def gains() -> dict:
    with tx() as c:
        reg = rows(c, "SELECT origin, count(*) AS n FROM gov.risks GROUP BY origin")
        from_evidence = one(c, "SELECT count(DISTINCT p.result_risk) AS n FROM gov.risk_proposals p JOIN gov.risks r ON r.id = p.result_risk "
                               "WHERE p.source IN ('signal', 'agent') AND p.outcome = 'new_risk' AND p.state = 'accepted'")["n"]
        changed = one(c, "SELECT count(DISTINCT risk_id) AS n FROM gov.risk_proposals WHERE state = 'accepted' AND outcome IN ('rescore', 'new_cause') "
                         "AND source IN ('signal', 'agent')")["n"]
        sig = rows(c, "SELECT state, count(*) AS n FROM gov.risk_signals GROUP BY state")
        by_cat = rows(c, "SELECT category, count(*) AS n FROM gov.risk_signals GROUP BY category ORDER BY n DESC")
        props = rows(c, "SELECT source, state, outcome, count(*) AS n FROM gov.risk_proposals GROUP BY source, state, outcome")
        sig_hours = rows(c, "SELECT extract(epoch FROM p.decided_at - (SELECT min(s.first_seen) FROM gov.risk_signals s WHERE s.id = ANY(p.signal_ids))) / 3600 AS h "
                            "FROM gov.risk_proposals p WHERE p.decided_at IS NOT NULL AND cardinality(p.signal_ids) > 0")
        dismissed_hours = rows(c, "SELECT extract(epoch FROM decided_at - first_seen) / 3600 AS h FROM gov.risk_signals WHERE state = 'dismissed' AND decided_at IS NOT NULL")
        prop_hours = rows(c, "SELECT extract(epoch FROM decided_at - at) / 3600 AS h FROM gov.risk_proposals WHERE decided_at IS NOT NULL")
        hits = rows(c, "SELECT outcome, policy_id, count(*) AS n FROM gov.policy_hits GROUP BY outcome, policy_id ORDER BY n DESC")
        runs = rows(c, "SELECT agent_key, state, count(*) AS n, sum(prompt_tokens + completion_tokens) AS tokens FROM agt.runs "
                       "WHERE agent_key = ANY(:keys) GROUP BY agent_key, state", keys=list(RISK_AGENTS))
        agent_accepted = one(c, "SELECT count(*) AS n FROM gov.risk_proposals WHERE source = 'agent' AND state = 'accepted' AND outcome <> 'not_a_risk'")["n"]
    origin = {r["origin"]: r["n"] for r in reg}
    sstate = {r["state"]: r["n"] for r in sig}
    s_total = sum(sstate.values())
    decided = [p for p in props if p["state"] != "pending"]
    accepted = sum(p["n"] for p in decided if p["state"] == "accepted" and p["outcome"] != "not_a_risk")
    n_decided = sum(p["n"] for p in decided)
    by_source: dict = {}
    for p in props:
        b = by_source.setdefault(p["source"], {"filed": 0, "decided": 0, "accepted": 0})
        b["filed"] += p["n"]
        if p["state"] != "pending":
            b["decided"] += p["n"]
        if p["state"] == "accepted" and p["outcome"] != "not_a_risk":
            b["accepted"] += p["n"]
    outcomes: dict = {}
    for p in decided:
        k = p["outcome"] or ("rejected" if p["state"] == "rejected" else "accepted")
        outcomes[k] = outcomes.get(k, 0) + p["n"]
    hout: dict = {}
    for h in hits:
        hout[h["outcome"]] = hout.get(h["outcome"], 0) + h["n"]
    tokens = sum(int(r["tokens"] or 0) for r in runs)
    passed = sum(r["n"] for r in runs if r["state"] == "completed")
    return {
        "register": {"initial": origin.get("initial", 0), "added": sum(v for k, v in origin.items() if k != "initial"), "by_origin": origin,
                     "new_from_evidence": from_evidence, "existing_changed_by_evidence": changed},
        "signals": {"total": s_total, "by_state": sstate, "by_category": {r["category"]: r["n"] for r in by_cat},
                    "share_proposed": round(sstate.get("proposed", 0) / s_total, 3) if s_total else None,
                    "share_dismissed": round(sstate.get("dismissed", 0) / s_total, 3) if s_total else None},
        "proposals": {"filed": sum(p["n"] for p in props), "decided": n_decided, "pending": sum(p["n"] for p in props if p["state"] == "pending"),
                      "accepted": accepted, "share_accepted": round(accepted / n_decided, 3) if n_decided else None, "by_source": by_source, "outcomes": outcomes},
        "speed": {"median_hours_signal_to_decision": _med([r["h"] for r in sig_hours]),
                  "median_hours_proposal_to_decision": _med([r["h"] for r in prop_hours]),
                  "median_hours_to_dismiss_a_signal": _med([r["h"] for r in dismissed_hours]), "n_signal_decisions": len(sig_hours)},
        "policies": {"hits": sum(hout.values()), "by_outcome": hout, "by_policy": [dict(h) for h in hits[:10]]},
        "agents": {"runs": sum(r["n"] for r in runs), "completed": passed, "tokens": tokens, "accepted_proposals": agent_accepted,
                   "tokens_per_accepted_proposal": round(tokens / agent_accepted) if agent_accepted else None,
                   "by_agent": {k: {r["state"]: r["n"] for r in runs if r["agent_key"] == k} for k in RISK_AGENTS}},
        "about": "Read live from the risk engine's own records. 'From evidence' means a sensor signal or a risk agent proposed it and a risk owner accepted it.",
    }
