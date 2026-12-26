"""The risk register (gov.risks): each risk with its stage, cause, likelihood and severity (1 to 5), the controls that reduce it, the owner, its status
and the date it must be looked at again; where it came from (the initial assessment, a person, an agent or a process) and the incidents linked to it.

  raise a score, edit text      one person with risk_manage, with a reason (audit log: old and new values)
  lower a score, accept a risk  a second risk owner approves it (approval kind risk_change); the change is applied when approved
  proposals                     a process proposes a higher likelihood when a risk keeps getting incidents (risk_rescore_incidents in 90 days);
                                agents may propose new risks. Nothing enters the register until a person accepts the proposal.
"""
import json

from ..db import semantic
from ..db.engine import one, rows, run, tx, using
from . import audit, risk_framework

FIELDS = ("stage", "category", "subcategory", "component", "risk", "cause", "likelihood", "severity", "controls", "planned", "owner", "residual", "status", "next_review")
STATUSES = ("open", "reduced", "accepted", "closed")
PROPOSER = "system (risk watch)"
_COLS = ("r.id, r.stage, r.category, r.subcategory, r.component, r.risk, r.cause, r.likelihood, r.severity, r.score, r.controls, r.planned, r.owner, r.residual, r.status, "
         "to_char(r.next_review, 'YYYY-MM-DD') AS next_review, r.next_review < current_date AS overdue, r.updated_by, r.origin, r.created_by, "
         "to_char(r.updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS updated_utc, "
         "(SELECT count(*) FROM gov.incidents i WHERE i.risk_id = r.id) AS incidents, "
         "(SELECT count(*) FROM gov.incidents i WHERE i.risk_id = r.id AND i.state <> 'closed') AS open_incidents, "
         "(SELECT count(*) FROM gov.risk_proposals p WHERE p.risk_id = r.id AND p.state = 'pending') AS pending_proposals, "
         "(SELECT count(*) FROM wf.approval_requests a WHERE a.kind = 'risk_change' AND a.subject = r.id AND a.state = 'pending') AS pending_changes")


class RiskError(ValueError):
    pass


def list_risks() -> list:
    with tx() as c:
        return rows(c, f"SELECT {_COLS} FROM gov.risks r ORDER BY r.score DESC, r.id")


def get(rid: str) -> dict:
    with tx() as c:
        r = one(c, f"SELECT {_COLS} FROM gov.risks r WHERE r.id = :i", i=rid)
        if not r:
            raise KeyError(rid)
        r["linked"] = rows(c, "SELECT id, title, severity, state, to_char(opened_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS opened "
                              "FROM gov.incidents WHERE risk_id = :i ORDER BY opened_at DESC LIMIT 20", i=rid)
    return r


def _check(v: dict):
    for k in ("likelihood", "severity"):
        if k in v and not 1 <= int(v[k]) <= 5:
            raise RiskError(f"{k} is 1 to 5")
    if "status" in v and v["status"] not in STATUSES:
        raise RiskError(f"status must be one of {', '.join(STATUSES)}")
    if "controls" in v and not isinstance(v["controls"], list):
        raise RiskError("controls is a list of control ids")
    if v.get("category") or v.get("component") or v.get("subcategory"):
        try:
            risk_framework.place(v.get("category"), v.get("subcategory") or None, v.get("component"))
        except risk_framework.FrameworkError as e:
            raise RiskError(str(e)) from None


def band(score: int) -> str:
    """The appetite band of a score, from the risk framework (what each band requires is configuration, changed with a second risk owner)."""
    return risk_framework.band(score)["band"]


def needs_second_person(old: dict, changes: dict) -> bool:
    """Lowering the score or accepting the risk loosens the register: a second risk owner approves it."""
    new_score = int(changes.get("likelihood", old["likelihood"])) * int(changes.get("severity", old["severity"]))
    return new_score < old["score"] or (changes.get("status") == "accepted" and old["status"] != "accepted")


def apply_change(rid: str, changes: dict, by: str, c=None) -> dict:
    """Write the change (inside the caller's transaction when `c` is given). Returns the old values of the fields changed."""
    with using(c) as conn:
        old = one(conn, "SELECT * FROM gov.risks WHERE id = :i FOR UPDATE", i=rid)
        if not old:
            raise KeyError(rid)
        sets = ", ".join(f"{k} = CAST(:{k} AS date)" if k == "next_review" else f"{k} = :{k}" for k in changes)
        run(conn, f"UPDATE gov.risks SET {sets}, updated_by = :by, updated_at = now() WHERE id = :i", i=rid, by=by, **changes)
    return {k: (str(old[k]) if k == "next_review" and old[k] is not None else old[k]) for k in changes}


def update(rid: str, changes: dict, user, reason: str) -> dict:
    """Edit a risk. `user` is the signed-in user (dict) or a name. Returns the risk, or {"approval": …} when a second person must approve."""
    by = user["username"] if isinstance(user, dict) else user
    changes = {k: v for k, v in changes.items() if k in FIELDS and v is not None}
    if len((reason or "").strip()) < 10:
        raise RiskError("give the reason for the change (at least 10 characters)")
    old = get(rid)
    _check({**{k: old[k] for k in ("category", "subcategory", "component")}, **changes} if {"category", "subcategory", "component"} & changes.keys() else changes)
    changes = {k: v for k, v in changes.items() if (str(old[k]) if k == "next_review" else old[k]) != v}
    if not changes:
        return old
    score = int(changes.get("likelihood", old["likelihood"])) * int(changes.get("severity", old["severity"]))
    b = risk_framework.band(score)
    if changes.get("status", old["status"]) == "accepted" and not b["may_accept"]:
        raise RiskError(f"a {b['name'].lower()} risk (score {score}, {b['min']} to {b['max']}) cannot be accepted: reduce it with a control first, "
                        "or stop using the affected output")
    if needs_second_person(old, changes) and isinstance(user, dict):
        from . import approvals
        res = approvals.submit("risk_change", rid, {"changes": changes, "reason": reason.strip(), "before": {k: old[k] for k in changes}}, user)
        if res["status"] == "pending":
            return {**get(rid), "approval": res}
        return get(rid)
    before = apply_change(rid, changes, by)
    audit.log("risk_change", by, None, risk=rid, reason=reason.strip(), before=before, after=changes)
    return get(rid)


def create(fields: dict, by: str, reason: str, origin: str = "person") -> dict:
    missing = [k for k in ("risk", "category", "component", "likelihood", "severity", "owner") if not fields.get(k)]
    if missing:
        raise RiskError(f"missing: {', '.join(missing)}")
    _check(fields)
    if not fields.get("stage"):
        fields = {**fields, "stage": next(c["name"] for c in risk_framework.current()["components"] if c["id"] == fields["component"]).lower()}
    with tx() as c:
        n = one(c, "SELECT COALESCE(max(substring(id from 2)::int), 0) + 1 AS n FROM gov.risks")["n"]
        rid = f"R{n:02d}"
        run(c, "INSERT INTO gov.risks (id, stage, category, subcategory, component, risk, cause, likelihood, severity, controls, planned, owner, residual, "
               "status, next_review, updated_by, origin, created_by) VALUES (:i, :stage, :cat, :sub, :comp, :risk, :cause, :l, :s, :ctl, :planned, :owner, "
               ":residual, :status, COALESCE(CAST(:nr AS date), current_date + 90), :by, :origin, :by)",
            i=rid, stage=fields["stage"], cat=fields["category"], sub=fields.get("subcategory") or None, comp=fields["component"], risk=fields["risk"], cause=fields.get("cause", ""), l=int(fields["likelihood"]), s=int(fields["severity"]),
            ctl=fields.get("controls") or [], planned=fields.get("planned", ""), owner=fields["owner"], residual=fields.get("residual", ""),
            status=fields.get("status") or "open", nr=fields.get("next_review"), by=by, origin=origin)
    audit.log("risk_added", by, None, risk=rid, reason=(reason or "").strip(), risk_text=fields["risk"], origin=origin)
    return get(rid)


# ---- proposals ---------------------------------------------------------------------------------------------------

def propose(kind: str, risk_id: str | None, proposal: dict, evidence: str, by: str, dedup: str | None = None, source: str = "process",
            signal_ids: list | None = None) -> dict | None:
    """Record a proposal for the risk owners; one pending proposal per dedup key. Returns it, or None when one is already waiting."""
    with tx() as c:
        r = one(c, "INSERT INTO gov.risk_proposals (kind, risk_id, proposal, evidence, proposed_by, dedup_key, source, signal_ids) "
                   "VALUES (:k, :r, CAST(:p AS jsonb), :e, :b, :d, :src, :sig) "
                   "ON CONFLICT (dedup_key) WHERE state = 'pending' AND dedup_key IS NOT NULL DO NOTHING RETURNING id",
                k=kind, r=risk_id, p=json.dumps(proposal), e=evidence, b=by, d=dedup, src=source, sig=signal_ids or [])
    if not r:
        return None
    audit.log("risk_proposed", by, None, proposal=r["id"], kind=kind, risk=risk_id, change=proposal, source=source, signals=signal_ids or [])
    from . import notify
    notify.emit("risk_proposed", "low", None, f"Risk proposal #{r['id']}: {'re-score ' + risk_id if kind == 'rescore' else 'new risk'}",
                f"{by} proposed {'a new score for ' + risk_id if kind == 'rescore' else 'a new risk'}. A risk owner accepts or rejects it.",
                [evidence], "risks", {"proposal": r["id"]}, dedup=f"prop:{r['id']}")
    return {"id": r["id"]}


def propose_rescores() -> list:
    """Risks that keep getting incidents: a higher likelihood is proposed (never applied by the process itself)."""
    n = int(semantic.threshold("risk_rescore_incidents"))
    with tx() as c:
        hot = rows(c, "SELECT r.id, r.likelihood, r.severity, count(i.id) AS n FROM gov.risks r JOIN gov.incidents i ON i.risk_id = r.id "
                      "WHERE i.opened_at > now() - interval '90 days' AND r.likelihood < 5 AND r.status <> 'closed' "
                      "GROUP BY r.id HAVING count(i.id) >= :n", n=n)
    out = []
    for h in hot:
        p = propose("rescore", h["id"], {"likelihood": h["likelihood"] + 1},
                    f"{h['n']} incidents linked to {h['id']} in the last 90 days (threshold {n}); its likelihood of {h['likelihood']} looks too low.",
                    PROPOSER, dedup=f"rescore:{h['id']}:{h['likelihood']}")
        if p:
            out.append(p["id"])
    return out


def proposals(state: str | None = "pending") -> list:
    with tx() as c:
        return rows(c, "SELECT p.id, p.kind, p.risk_id, r.risk AS risk_text, p.proposal, p.evidence, p.proposed_by, p.state, p.decided_by, p.note, "
                       "p.source, p.signal_ids, "
                       "to_char(p.at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS at_utc, to_char(p.decided_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS decided_utc "
                       "FROM gov.risk_proposals p LEFT JOIN gov.risks r ON r.id = p.risk_id WHERE CAST(:s AS text) IS NULL OR p.state = :s "
                       "ORDER BY p.id DESC LIMIT 200", s=state)


def decide(pid: int, user: dict, accept: bool, note: str = "") -> dict:
    note = (note or "").strip()
    if not accept and len(note) < 5:
        raise RiskError("give the reason for rejecting (at least 5 characters)")
    with tx() as c:
        p = one(c, "SELECT * FROM gov.risk_proposals WHERE id = :i FOR UPDATE", i=pid)
        if not p:
            raise KeyError(pid)
        if p["state"] != "pending":
            raise RiskError(f"this proposal is already {p['state']}")
        if p["proposed_by"] == user["username"]:
            raise RiskError("a different risk owner decides a proposal you filed")
        run(c, "UPDATE gov.risk_proposals SET state = :s, decided_by = :b, decided_at = now(), note = :n WHERE id = :i",
            s="accepted" if accept else "rejected", b=user["username"], n=note or None, i=pid)
    prop = p["proposal"] if isinstance(p["proposal"], dict) else json.loads(p["proposal"])
    result = None
    if accept and p["kind"] == "rescore":
        result = update(p["risk_id"], prop, user, f"Accepted proposal #{pid}: {p['evidence']}")
    elif accept:
        origin = "agent" if p["source"] == "agent" else "person" if p["source"] in ("signal", "person") else "system"
        result = create(prop, user["username"], f"Accepted proposal #{pid} from {p['proposed_by']}", origin=origin)
    audit.log("risk_proposal_decided", user["username"], None, proposal=pid, decision="accepted" if accept else "rejected", note=note)
    return {"proposal": pid, "state": "accepted" if accept else "rejected", "risk": result}
