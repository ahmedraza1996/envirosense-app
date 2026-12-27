"""Agent trust scores: an agent's track record in real use, measured from its own ledger.

Over the agent's last runs in real use (default 30, evaluation runs excluded):

  passed        share of finished runs whose output passed every check (completed) rather than checks_failed / failed
  accepted      share of decided outputs people kept: a draft accepted or edited (agt.output_decisions), or a risk proposal accepted in triage;
                None when nobody has decided any yet
  refused       tool calls the tool server refused because they were outside the agent's allow-list

  score = 0.6 x passed + 0.4 x accepted (passed alone while nothing is decided), minus 0.1 for each refused call, between 0 and 1

The score is evidence for a person and for the policies (a policy may stop an agent starting by itself while its score is low); it never changes
what the agent may do by itself.
"""
from ..db.engine import one, rows, tx

WINDOW = 30
FINISHED = ("completed", "checks_failed", "failed")


def trust(key: str, window: int = WINDOW) -> dict:
    with tx() as c:
        runs = rows(c, "SELECT id, state FROM agt.runs WHERE agent_key = :k AND purpose = 'use' AND state = ANY(:f) ORDER BY id DESC LIMIT :w",
                    k=key, f=list(FINISHED), w=window)
        ids = [r["id"] for r in runs]
        if not ids:
            return {"agent": key, "score": None, "runs": 0, "passed": None, "accepted": None, "refused": 0, "window": window}
        dec = one(c, "SELECT count(*) FILTER (WHERE decision IN ('accepted', 'edited')) AS kept, count(*) AS n FROM agt.output_decisions "
                     "WHERE run_id = ANY(:i)", i=ids)
        prop = one(c, "SELECT count(*) FILTER (WHERE state = 'accepted') AS kept, count(*) FILTER (WHERE state IN ('accepted', 'rejected')) AS n "
                      "FROM gov.risk_proposals WHERE run_id = ANY(:i)", i=ids)
        refused = one(c, "SELECT count(*) AS n FROM agt.steps WHERE run_id = ANY(:i) AND kind = 'tool_call' AND error LIKE '%%may not call%%'", i=ids)["n"]
    passed = sum(r["state"] == "completed" for r in runs) / len(runs)
    n = dec["n"] + prop["n"]
    accepted = (dec["kept"] + prop["kept"]) / n if n else None
    score = 0.6 * passed + 0.4 * accepted if accepted is not None else passed
    score = max(0.0, min(1.0, score - 0.1 * refused))
    return {"agent": key, "score": round(score, 3), "runs": len(runs), "passed": round(passed, 3),
            "accepted": None if accepted is None else round(accepted, 3), "decided": n, "refused": refused, "window": window}


def all_scores() -> list:
    with tx() as c:
        keys = [r["key"] for r in rows(c, "SELECT key FROM agt.agents ORDER BY key")]
    return [trust(k) for k in keys]
