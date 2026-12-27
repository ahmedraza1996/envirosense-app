"""Policies: what the application does when a live risk matches (governance as a service).

A policy names a decision point and a condition, and acts in one of three modes:

  block   (coercive)   the action is refused, with the policy's message and the risks behind it
  warn    (normative)  the action goes ahead, the warning travels with it (shown to the approver, kept on the request) and is recorded
  cosign  (adaptive)   an approval request needs an independent co-signature (from a holder of the permission the policy names) before the
                       second person may approve it

Decision points: ``approval:<kind>`` (when a request is filed and again when it is decided, so a risk raised in between still counts), ``export``
(downloading alerts or a report) and ``agent_autonomy`` (an agent starting by itself; people may still start it).

Conditions: a **risk** condition matches live risks in the register by A.R.I.S.E. kind, component, minimum band of the risk framework and status,
optionally only risks whose text names the subject (a model id, an agent); a **trust** condition matches an agent whose trust score
(api/agent_trust.py) is below a limit over enough runs. Nothing is a fixed rule here: the policies are versioned rows (gov.policies) changed only by a
policy_change request a second risk owner approves, and the bands come from the risk framework. Every time a policy acts it is a row in
gov.policy_hits and an audit entry.
"""
import json
import re
import time

from ..db.engine import one, rows, run, tx
from . import audit

MODES = {"block": "Block", "warn": "Warn", "cosign": "Co-sign"}
STATUSES = ("open", "reduced", "accepted")
FIXED_POINTS = {"export": "Exporting alerts or a report", "agent_autonomy": "An agent starting by itself"}
_cache: dict = {"t": 0.0, "v": None}


class PolicyError(ValueError):
    pass


class PolicyBlocked(Exception):
    """An action refused by a coercive policy; str() is the message shown to the person."""

    def __init__(self, hit: dict):
        super().__init__(f"Refused by policy “{hit['name']}”: {hit['message']}")
        self.hit = hit


def invalidate() -> None:
    _cache["v"] = None


def current() -> list:
    if _cache["v"] is not None and time.time() - _cache["t"] < 30:
        return _cache["v"]
    with tx() as c:
        out = [{**(r["body"] if isinstance(r["body"], dict) else json.loads(r["body"])), "id": r["id"], "version": r["version"], "set_by": r["set_by"],
                "approved_by": r["approved_by"], "decision_ref": r["decision_ref"], "set_at": r["set_at"].strftime("%Y-%m-%d %H:%M")}
               for r in rows(c, "SELECT * FROM gov.policies_current ORDER BY id")]
    _cache.update(t=time.time(), v=out)
    return out


def points() -> dict:
    with tx() as c:
        kinds = {r["kind"]: r["description"] for r in rows(c, "SELECT kind, description FROM wf.approval_policy ORDER BY kind")}
    return {**{f"approval:{k}": f"Approval request: {d}" for k, d in kinds.items()}, **FIXED_POINTS}


def _framework():
    from . import risk_framework
    return risk_framework.current()


def _band_min(band: str) -> int:
    for b in _framework()["appetite"]:
        if b["band"] == band:
            return int(b["min"])
    raise PolicyError(f"the risk framework has no band {band}")


# ---- validating and changing policies -------------------------------------------------------------------------

def validate(body: dict) -> dict:
    b = {k: body.get(k) for k in ("name", "point", "mode", "condition", "message", "enabled", "endorse_permission")}
    b["name"] = (b["name"] or "").strip()
    b["message"] = (b["message"] or "").strip()
    b["enabled"] = bool(True if b["enabled"] is None else b["enabled"])
    if len(b["name"]) < 5:
        raise PolicyError("give the policy a name (at least 5 characters)")
    if len(b["message"]) < 10:
        raise PolicyError("write the message people see when the policy acts (at least 10 characters)")
    if b["point"] not in points():
        raise PolicyError(f"unknown decision point {b['point']}")
    if b["mode"] not in MODES:
        raise PolicyError("the mode is block, warn or cosign")
    cond = b["condition"] or {}
    if set(cond) not in ({"risk"}, {"trust"}):
        raise PolicyError("a condition is either about risks or about an agent's trust score")
    fw = _framework()
    if "risk" in cond:
        r = cond["risk"] or {}
        cats, comps = {c["id"] for c in fw["categories"]}, {c["id"] for c in fw["components"]}
        if r.get("category") not in (None, "", *cats):
            raise PolicyError(f"unknown kind of risk {r.get('category')}")
        if r.get("component") not in (None, "", *comps):
            raise PolicyError(f"unknown component {r.get('component')}")
        _band_min(r.get("min_band") or "")
        st = r.get("statuses") or ["open"]
        if not set(st) <= set(STATUSES):
            raise PolicyError(f"risk statuses are {', '.join(STATUSES)}")
        cond = {"risk": {"category": r.get("category") or None, "component": r.get("component") or None, "min_band": r["min_band"],
                         "names_subject": bool(r.get("names_subject")), "statuses": sorted(set(st))}}
    else:
        t = cond["trust"] or {}
        if b["point"] != "agent_autonomy":
            raise PolicyError("a trust condition applies to an agent starting by itself")
        below, n = t.get("below"), t.get("min_runs", 5)
        if not isinstance(below, (int, float)) or not 0 < below < 1:
            raise PolicyError("the trust limit is a number between 0 and 1")
        if not isinstance(n, int) or not 1 <= n <= 100:
            raise PolicyError("the minimum number of runs is between 1 and 100")
        cond = {"trust": {"below": float(below), "min_runs": n}}
    b["condition"] = cond
    if b["mode"] == "cosign":
        if not b["point"].startswith("approval:"):
            raise PolicyError("a co-signature can only be asked of an approval request")
        with tx() as c:
            if not one(c, "SELECT 1 FROM iam.permissions WHERE key = :k", k=b["endorse_permission"] or ""):
                raise PolicyError("name the permission a co-signer must hold (for example audit)")
    else:
        b["endorse_permission"] = None
    if b["point"] == "agent_autonomy" and b["mode"] == "cosign":
        raise PolicyError("an agent starting by itself is either blocked or warned about")
    return {k: v for k, v in b.items() if v is not None or k == "endorse_permission"}


def apply(pid: str, body: dict, requester: str, approver: str | None, ref: str, reason: str, c) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,60}", pid or ""):
        raise PolicyError("a policy id is lower-case letters, digits and underscores")
    new = validate(body)
    old = one(c, "SELECT version, body FROM gov.policies_current WHERE id = :i", i=pid)
    version = (old["version"] if old else 0) + 1
    run(c, "INSERT INTO gov.policies (id, version, body, set_by, approved_by, decision_ref, reason) VALUES (:i, :v, CAST(:b AS jsonb), :s, :a, :d, :r)",
        i=pid, v=version, b=json.dumps(new), s=requester, a=approver, d=ref, r=reason)
    oldb = (old["body"] if isinstance(old["body"], dict) else json.loads(old["body"])) if old else None
    what = "added" if not old else ("switched off" if oldb.get("enabled", True) and not new["enabled"] else
                                    "switched on" if not oldb.get("enabled", True) and new["enabled"] else "changed")
    return {"policy": pid, "version": version, "what": what}


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50]
    return s if re.fullmatch(r"[a-z][a-z0-9_]{2,60}", s) else f"policy_{s}"[:50]


def propose(pid: str | None, body: dict, reason: str, user: dict) -> dict:
    from . import approvals
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise PolicyError("give the reason for the change (at least 10 characters)")
    body = validate(body)
    pid = pid or slug(body["name"])
    return approvals.submit("policy_change", pid, {"policy": body, "reason": reason}, user)


# ---- evaluating -----------------------------------------------------------------------------------------------

def _risks(cond: dict, names: list[str]) -> list:
    with tx() as c:
        found = rows(c, "SELECT id, risk, cause, planned, controls, score, category, component, status FROM gov.risks "
                        "WHERE status = ANY(:st) AND score >= :m AND (CAST(:cat AS text) IS NULL OR category = :cat) "
                        "AND (CAST(:comp AS text) IS NULL OR component = :comp) ORDER BY score DESC, id",
                     st=list(cond["statuses"]), m=_band_min(cond["min_band"]), cat=cond["category"], comp=cond["component"])
    if cond["names_subject"]:
        keys = [n.lower() for n in names if n and len(str(n)) >= 3]
        found = [r for r in found if any(k in " ".join([r["risk"], r["cause"], r["planned"], " ".join(r["controls"] or [])]).lower() for k in keys)]
    return [{"id": r["id"], "risk": r["risk"], "score": r["score"], "category": r["category"], "component": r["component"], "status": r["status"]}
            for r in found]


def evaluate(point: str, subject: str, names: list[str] | None = None, context: dict | None = None) -> list:
    """The policies that act on this action now, with the risks (or trust score) behind each."""
    names = names or [subject]
    out = []
    for p in current():
        if not p.get("enabled", True) or p["point"] != point:
            continue
        cond, extra = p["condition"], {}
        if "risk" in cond:
            found = _risks(cond["risk"], names)
            if not found:
                continue
            extra = {"risks": [r["id"] for r in found], "risk_rows": found}
            fill = {"risks": ", ".join(f"{r['id']} (score {r['score']})" for r in found)}
        else:
            t = (context or {}).get("trust") or {}
            if t.get("score") is None or t.get("runs", 0) < cond["trust"]["min_runs"] or t["score"] >= cond["trust"]["below"]:
                continue
            extra = {"risks": [], "trust": t}
            fill = {"trust": f"{t['score']:.2f}", "runs": t["runs"], "risks": ""}
        msg = p["message"]
        for k, v in {"subject": subject, **fill}.items():
            msg = msg.replace("{" + k + "}", str(v))
        out.append({"policy": p["id"], "version": p["version"], "name": p["name"], "mode": p["mode"], "message": msg,
                    "endorse_permission": p.get("endorse_permission"), **extra})
    return out


OUTCOME = {"block": "blocked", "warn": "warned", "cosign": "cosign_required"}


def record(hit: dict, point: str, subject: str, actor: str, detail: dict | None = None) -> None:
    outcome = OUTCOME[hit["mode"]]
    with tx() as c:
        run(c, "INSERT INTO gov.policy_hits (policy_id, policy_version, point, subject, outcome, actor, risks, detail) "
               "VALUES (:p, :v, :pt, :s, :o, :a, :r, CAST(:d AS jsonb))",
            p=hit["policy"], v=hit["version"], pt=point, s=str(subject), o=outcome, a=actor, r=hit.get("risks") or [],
            d=json.dumps({"message": hit["message"], **({"trust": hit["trust"]} if hit.get("trust") else {}), **(detail or {})}, default=str))
    audit.log(f"policy_{outcome}", actor, str(subject), policy=hit["policy"], version=hit["version"], point=point, risks=hit.get("risks") or [],
              message=hit["message"])


def _recent(policy: str, subject: str, minutes: int) -> bool:
    with tx() as c:
        return bool(one(c, "SELECT 1 FROM gov.policy_hits WHERE policy_id = :p AND subject = :s AND at > now() - make_interval(mins => :m) LIMIT 1",
                        p=policy, s=str(subject), m=minutes))


def enforce(point: str, subject: str, actor: str, names: list[str] | None = None, context: dict | None = None, quiet_minutes: int = 0,
            detail: dict | None = None) -> dict:
    """Evaluate and record. Raises PolicyBlocked for the first blocking policy (after recording it); returns the warnings and co-signatures asked."""
    hits = evaluate(point, subject, names, context)
    for h in hits:
        if not (quiet_minutes and _recent(h["policy"], subject, quiet_minutes)):
            record(h, point, subject, actor, detail)
    block = next((h for h in hits if h["mode"] == "block"), None)
    if block:
        raise PolicyBlocked(block)
    return {"warnings": [h for h in hits if h["mode"] == "warn"], "cosign": [h for h in hits if h["mode"] == "cosign"]}


def note(h: dict) -> dict:
    """The part of a hit kept on an approval request (policy_notes)."""
    return {k: h.get(k) for k in ("policy", "version", "name", "mode", "message", "risks", "endorse_permission")}


# ---- reading --------------------------------------------------------------------------------------------------

def hits(limit: int = 100, policy: str | None = None) -> list:
    with tx() as c:
        return [{**r, "at_utc": r["at"].strftime("%Y-%m-%d %H:%M"), "at": None}
                for r in rows(c, "SELECT id, policy_id, policy_version, point, subject, outcome, actor, risks, detail, at FROM gov.policy_hits "
                                 "WHERE CAST(:p AS text) IS NULL OR policy_id = :p ORDER BY id DESC LIMIT :l", p=policy, l=limit)]


def check(body: dict) -> dict:
    """What a draft policy would match now (a risk condition: the live risks; names_subject is shown, not applied)."""
    b = validate(body)
    if "risk" in b["condition"]:
        cond = {**b["condition"]["risk"], "names_subject": False}
        found = _risks(cond, [])
        return {"risks": found, "names_subject": b["condition"]["risk"]["names_subject"],
                "summary": (f"{len(found)} live risk(s) match now" if found else "no live risk matches now")
                + (" (it acts only on those whose text names the subject)" if b["condition"]["risk"]["names_subject"] and found else "")}
    from . import agent_trust
    low = [t for t in agent_trust.all_scores() if t["score"] is not None and t["runs"] >= b["condition"]["trust"]["min_runs"]
           and t["score"] < b["condition"]["trust"]["below"]]
    return {"agents": low, "summary": f"{len(low)} agent(s) below the limit now" if low else "no agent is below the limit now"}


def describe() -> dict:
    with tx() as c:
        counts = {r["policy_id"]: r["n"] for r in rows(c, "SELECT policy_id, count(*) AS n FROM gov.policy_hits WHERE at > now() - interval '30 days' "
                                                           "GROUP BY 1")}
        perms = [r["key"] for r in rows(c, "SELECT key FROM iam.permissions ORDER BY key")]
        pending = {r["subject"]: r["id"] for r in rows(c, "SELECT id, subject FROM wf.approval_requests WHERE kind = 'policy_change' AND state = 'pending'")}
    return {"policies": [{**p, "hits_30d": counts.get(p["id"], 0), "pending": pending.get(p["id"])} for p in current()],
            "points": points(), "modes": MODES, "permissions": perms, "statuses": list(STATUSES), "hits": hits(50)}
