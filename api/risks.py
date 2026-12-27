"""The risk register (gov.risks): each risk with its stage, cause, likelihood and severity (1 to 5), the controls that reduce it, the owner, its status
and the date it must be looked at again; where it came from (the initial assessment, a person, an agent or a process) and the incidents linked to it.

  raise a score, edit text      one person with risk_manage, with a reason (audit log: old and new values)
  lower a score, accept a risk  a second risk owner approves it (approval kind risk_change); the change is applied when approved
  proposals                     a process proposes a higher likelihood when a risk keeps getting incidents (risk_rescore_incidents in 90 days)
                                or its sensors keep tripping (risk_rescore_trips in 30 days), and a lower one when its sensors stay quiet
                                (risk_quiet_days);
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
        r["links"] = rows(c, "SELECT l.linked_id AS risk_id, x.risk, l.why, l.added_by FROM gov.risk_links l JOIN gov.risks x ON x.id = l.linked_id WHERE l.risk_id = :i "
                             "UNION ALL SELECT l.risk_id, x.risk, l.why, l.added_by FROM gov.risk_links l JOIN gov.risks x ON x.id = l.risk_id WHERE l.linked_id = :i", i=rid)
        r["proposals"] = rows(c, "SELECT id, kind, state, outcome, source, to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS at_utc FROM gov.risk_proposals "
                                 "WHERE risk_id = :i OR result_risk = :i ORDER BY id DESC LIMIT 20", i=rid)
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
            signal_ids: list | None = None, run_id: int | None = None, card: dict | None = None) -> dict | None:
    """Record a proposal for the risk owners; one pending proposal per dedup key. Returns it, or None when one is already waiting."""
    with tx() as c:
        r = one(c, "INSERT INTO gov.risk_proposals (kind, risk_id, proposal, evidence, proposed_by, dedup_key, source, signal_ids, run_id, card) "
                   "VALUES (:k, :r, CAST(:p AS jsonb), :e, :b, :d, :src, :sig, :run, CAST(:card AS jsonb)) "
                   "ON CONFLICT (dedup_key) WHERE state = 'pending' AND dedup_key IS NOT NULL DO NOTHING RETURNING id",
                k=kind, r=risk_id, p=json.dumps(proposal), e=evidence, b=by, d=dedup, src=source, sig=signal_ids or [], run=run_id,
                card=json.dumps(card or {}))
    if not r:
        return None
    audit.log("risk_proposed", by, None, proposal=r["id"], kind=kind, risk=risk_id, change=proposal, source=source, signals=signal_ids or [])
    from . import notify
    what = {"rescore": f"a new score for {risk_id}", "new_cause": f"a new cause of {risk_id}", "not_a_risk": "that signals are not a risk"}.get(kind, "a new risk")
    notify.emit("risk_proposed", "low", None, f"Risk proposal #{r['id']}: {what}", f"{by} proposed {what}. A risk owner decides it (Risk triage).",
                [evidence[:400]], "triage", {"proposal": r["id"]}, dedup=f"prop:{r['id']}")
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


def risk_sensors(c) -> dict:
    """The sensors tied to each risk: those whose signals stood behind a proposal a risk owner accepted for it (a new risk, a new cause or a
    re-score). Nothing is linked by hand: the link is the decision people already took in triage."""
    out: dict = {}
    for r in rows(c, "SELECT COALESCE(p.result_risk, p.risk_id) AS risk, s.sensor_id FROM gov.risk_proposals p JOIN gov.risk_signals s "
                     "ON s.id = ANY(p.signal_ids) WHERE p.state = 'accepted' AND COALESCE(p.outcome, '') <> 'not_a_risk' "
                     "AND COALESCE(p.result_risk, p.risk_id) IS NOT NULL"):
        out.setdefault(r["risk"], set()).add(r["sensor_id"])
    return out


def propose_from_sensors() -> list:
    """Key risk indicators: a risk whose sensors keep tripping gets a proposal for a higher likelihood (risk_rescore_trips trips in 30 days); a
    risk whose sensors have been quiet for risk_quiet_days, and that nobody changed in that time, gets a proposal for a lower one. Proposals only:
    a risk owner decides each in triage."""
    trips_n, quiet = int(semantic.threshold("risk_rescore_trips")), int(semantic.threshold("risk_quiet_days"))
    with tx() as c:
        linked = risk_sensors(c)
        if not linked:
            return []
        risks = {r["id"]: r for r in rows(c, "SELECT id, likelihood, extract(epoch FROM now() - updated_at) / 86400 AS idle_days FROM gov.risks "
                                             "WHERE id = ANY(:i) AND status <> 'closed'", i=list(linked))}
        stats = {r["sensor_id"]: r for r in rows(c, "SELECT sensor_id, COALESCE(sum(occurrences) FILTER (WHERE last_seen > now() - interval '30 days'), 0) AS n30, "
                                                    "extract(epoch FROM now() - max(last_seen)) / 86400 AS days_since FROM gov.risk_signals "
                                                    "WHERE sensor_id = ANY(:s) GROUP BY sensor_id", s=sorted(set().union(*linked.values())))}
    out = []
    for rid, sens in sorted(linked.items()):
        r = risks.get(rid)
        if not r:
            continue
        names = ", ".join(sorted(sens))
        n30 = sum(int(stats[s]["n30"]) for s in sens if s in stats)
        since = min((float(stats[s]["days_since"]) for s in sens if s in stats), default=None)
        if n30 >= trips_n and r["likelihood"] < 5:
            p = propose("rescore", rid, {"likelihood": r["likelihood"] + 1},
                        f"The sensors behind {rid} ({names}) tripped {n30} times in the last 30 days (threshold {trips_n}); its likelihood of "
                        f"{r['likelihood']} looks too low.", PROPOSER, dedup=f"rescore-trips:{rid}:{r['likelihood']}")
        elif r["likelihood"] > 1 and since is not None and since >= quiet and float(r["idle_days"]) >= quiet:
            p = propose("rescore", rid, {"likelihood": r["likelihood"] - 1},
                        f"None of the sensors behind {rid} ({names}) has tripped for {int(since)} days (threshold {quiet}) and nobody changed the risk "
                        f"in that time; its likelihood of {r['likelihood']} may now be too high.", PROPOSER, dedup=f"rescore-quiet:{rid}:{r['likelihood']}")
        else:
            continue
        if p:
            out.append(p["id"])
    return out


def proposals(state: str | None = "pending") -> list:
    with tx() as c:
        return rows(c, "SELECT p.id, p.kind, p.risk_id, r.risk AS risk_text, p.proposal, p.evidence, p.proposed_by, p.state, p.decided_by, p.note, "
                       "p.source, p.signal_ids, p.run_id, p.card, p.outcome, p.result_risk, "
                       "to_char(p.at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS at_utc, to_char(p.decided_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS decided_utc "
                       "FROM gov.risk_proposals p LEFT JOIN gov.risks r ON r.id = p.risk_id WHERE CAST(:s AS text) IS NULL OR p.state = :s "
                       "ORDER BY p.id DESC LIMIT 200", s=state)


OUTCOMES = ("new_risk", "new_cause", "rescore", "not_a_risk")


def decide(pid: int, user: dict, accept: bool, note: str = "", outcome: str | None = None, fields: dict | None = None) -> dict:
    """A risk owner decides a proposal. Accepting means choosing one of four outcomes (the proposal's own, or another): add a new risk, add a cause
    to an existing risk, re-score an existing risk, or not a risk. Rejecting sends it back: its signals stay open for another look.
    The person who filed a proposal does not decide it."""
    note, fields = (note or "").strip(), dict(fields or {})
    if not accept and len(note) < 5:
        raise RiskError("give the reason for sending it back (at least 5 characters)")
    with tx() as c:
        p = one(c, "SELECT * FROM gov.risk_proposals WHERE id = :i", i=pid)
    if not p:
        raise KeyError(pid)
    if p["state"] != "pending":
        raise RiskError(f"this proposal is already {p['state']}")
    if p["proposed_by"] == user["username"]:
        raise RiskError("a different risk owner decides a proposal you filed")
    prop = p["proposal"] if isinstance(p["proposal"], dict) else json.loads(p["proposal"])
    card = p.get("card") if isinstance(p.get("card"), dict) else json.loads(p.get("card") or "{}")
    outcome = (outcome or p["kind"]) if accept else None
    if accept and outcome not in OUTCOMES:
        raise RiskError(f"the outcome is one of {', '.join(OUTCOMES)}")
    if outcome == "not_a_risk" and len(note) < 5:
        raise RiskError("say why it is not a risk (at least 5 characters)")
    rid = (fields.pop("risk_id", None) or p["risk_id"]) if outcome in ("new_cause", "rescore") else None
    if outcome in ("new_cause", "rescore") and not rid:
        raise RiskError("choose the existing risk")
    why = f"Accepted proposal #{pid} from {p['proposed_by']}" + (f": {note}" if note else "")
    result, result_rid = None, None
    if outcome == "new_risk":
        base = {k: prop.get(k) for k in ("risk", "cause", "category", "subcategory", "component", "likelihood", "severity", "owner", "controls") if prop.get(k)}
        base.update({k: v for k, v in fields.items() if k in FIELDS and v not in (None, "")})
        origin = "agent" if p["source"] == "agent" else "person" if p["source"] in ("signal", "person") else "system"
        result = create(base, user["username"], why, origin=origin)
        result_rid = result["id"]
    elif outcome == "rescore":
        change = {k: int(fields.get(k) or prop.get(k)) for k in ("likelihood", "severity") if fields.get(k) or prop.get(k)}
        if not change:
            raise RiskError("give the new likelihood or severity")
        result = update(rid, change, user, why if len(why) >= 10 else why + " (re-score)")
        result_rid = rid
    elif outcome == "new_cause":
        old = get(rid)
        cause = (fields.get("cause") or prop.get("cause") or card.get("statement") or "").strip()
        if len(cause) < 10:
            raise RiskError("write the new cause (at least 10 characters)")
        merged = (old["cause"] + "; " if old["cause"] else "") + cause
        result = update(rid, {"cause": merged[:4000]}, user, why if len(why) >= 10 else why + " (new cause)")
        result_rid = rid
    with tx() as c:
        n = run(c, "UPDATE gov.risk_proposals SET state = :s, decided_by = :b, decided_at = now(), note = :n, outcome = :o, result_risk = :rr "
                   "WHERE id = :i AND state = 'pending'", s="accepted" if accept else "rejected", b=user["username"], n=note or None, o=outcome,
                rr=result_rid, i=pid).rowcount
        if not n:
            raise RiskError("this proposal was decided meanwhile")
        ids = list(p["signal_ids"] or [])
        if ids and accept and outcome == "not_a_risk":
            run(c, "UPDATE gov.risk_signals SET state = 'dismissed', decided_by = :b, decided_at = now(), proposal_id = :p, note = :n "
                   "WHERE id = ANY(:ids) AND state = 'open'", b=user["username"], p=pid, n=f"Not a risk (proposal #{pid}): {note}", ids=ids)
        elif ids and accept:
            run(c, "UPDATE gov.risk_signals SET state = 'proposed', decided_by = :b, decided_at = now(), proposal_id = :p, note = :n "
                   "WHERE id = ANY(:ids) AND state = 'open'", b=user["username"], p=pid, n=f"{outcome} {result_rid or ''} (proposal #{pid})".strip(), ids=ids)
        elif ids:
            run(c, "UPDATE gov.risk_signals SET proposal_id = NULL WHERE id = ANY(:ids) AND state = 'open' AND proposal_id = :p", p=pid, ids=ids)
        if accept and result_rid and outcome != "not_a_risk":
            reasons = {x["risk_id"]: x["why"] for x in card.get("link_reasons") or []}
            for other in fields.get("links", card.get("links") or []):
                if other and other != result_rid and one(c, "SELECT 1 AS x FROM gov.risks WHERE id = :i", i=other):
                    run(c, "INSERT INTO gov.risk_links (risk_id, linked_id, why, proposal_id, added_by) VALUES (:a, :b, :w, :p, :u) ON CONFLICT DO NOTHING",
                        a=result_rid, b=other, w=(reasons.get(other) or f"Linked in triage of proposal #{pid}")[:500], p=pid, u=user["username"])
    audit.log("risk_proposal_decided", user["username"], None, proposal=pid, decision="accepted" if accept else "rejected", outcome=outcome,
              risk=result_rid, note=note, source=p["source"], run=p.get("run_id"))
    return {"proposal": pid, "state": "accepted" if accept else "rejected", "outcome": outcome, "risk": result}


def triage() -> dict:
    """The Risk triage queue: every pending proposal with its qualification card, the signals behind it, the risks that already cover something
    like it (named by the proposer, and the register's risks of the same kind and component), and the band of its suggested score."""
    from . import sensors
    pend = proposals("pending")
    reg = {r["id"]: r for r in list_risks()}
    out = []
    for p in pend:
        card = p["card"] if isinstance(p["card"], dict) else json.loads(p["card"] or "{}")
        prop = p["proposal"] if isinstance(p["proposal"], dict) else json.loads(p["proposal"] or "{}")
        cat, comp = card.get("category") or prop.get("category"), card.get("component") or prop.get("component")
        if p["risk_id"] and p["risk_id"] in reg:
            cat, comp = cat or reg[p["risk_id"]]["category"], comp or reg[p["risk_id"]]["component"]
        named = [x for x in card.get("covered_by") or [] if x in reg]
        alike = [r["id"] for r in reg.values() if r["category"] == cat and r["component"] == comp and r["id"] not in named][:4]
        sig = []
        for i in p["signal_ids"] or []:
            try:
                g = sensors.signal(int(i))
                sig.append({k: g[k] for k in ("id", "sensor_id", "sensor_name", "severity", "summary", "measured", "limit_value", "baseline", "n", "state",
                                              "occurrences", "category", "subcategory", "component")})
            except KeyError:
                pass
        sug = card.get("assessor") or card.get("suggested") or {}
        lik, sev = prop.get("likelihood") or sug.get("likelihood"), prop.get("severity") or sug.get("severity")
        out.append({**p, "card": card, "proposal": prop, "category": cat, "component": comp, "signals": sig,
                    "covered": [{"id": x, "risk": reg[x]["risk"], "score": reg[x]["score"], "named": x in named} for x in named + alike],
                    "score": (int(lik) * int(sev)) if lik and sev else None,
                    "band": risk_framework.band(int(lik) * int(sev)) if lik and sev else None})
    return {"pending": out, "decided": [x for x in proposals(None) if x["state"] != "pending"][:30]}
