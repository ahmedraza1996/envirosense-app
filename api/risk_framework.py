"""The risk framework (gov.risk_framework): the kinds of risk, the components a risk can live in, the 1-5 scales and the risk appetite.

It says how risks are classified and scored; it lists no risks. Every version is kept. A risk owner proposes a change (approval kind framework_change);
a second risk owner approves it and the new version is written in the same transaction, with a decision-log entry. A change that would orphan something
(a category, sub-category or component still used by a sensor or a risk) is refused, so the register and the sensors always point at the framework.
"""
import json
import threading
import time

from ..db.engine import one, rows, run, tx, using

_cache: dict = {"at": 0.0, "fw": None}
_lock = threading.Lock()
TTL = 30.0


class FrameworkError(ValueError):
    pass


def current() -> dict:
    """The framework now: {version, set_by, set_utc, decision_ref, reason, ...body}."""
    with _lock:
        if _cache["fw"] is not None and time.monotonic() - _cache["at"] < TTL:
            return _cache["fw"]
    with tx() as c:
        r = one(c, "SELECT version, body, set_by, decision_ref, reason, to_char(set_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS set_utc "
                   "FROM gov.risk_framework ORDER BY version DESC LIMIT 1")
    if not r:
        raise FrameworkError("no risk framework is installed (run the database migrations)")
    body = r.pop("body")
    fw = {**r, **(body if isinstance(body, dict) else json.loads(body))}
    with _lock:
        _cache.update(at=time.monotonic(), fw=fw)
    return fw


def invalidate() -> None:
    with _lock:
        _cache.update(at=0.0, fw=None)


def history() -> list:
    with tx() as c:
        return rows(c, "SELECT version, set_by, decision_ref, reason, to_char(set_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS set_utc, "
                       "jsonb_array_length(body->'categories') AS categories, jsonb_array_length(body->'components') AS components "
                       "FROM gov.risk_framework ORDER BY version DESC")


# ---- lookups other modules use ------------------------------------------------------------------------------------

def category_ids(fw: dict | None = None) -> set:
    return {c["id"] for c in (fw or current())["categories"]}


def subcategory_ids(category: str, fw: dict | None = None) -> set:
    return {s["id"] for c in (fw or current())["categories"] if c["id"] == category for s in c.get("subcategories", [])}


def component_ids(fw: dict | None = None) -> set:
    return {c["id"] for c in (fw or current())["components"]}


def band(score: int, fw: dict | None = None) -> dict:
    """The appetite band a score falls in: {band, name, min, max, may_accept, act_within_days, requires}."""
    for b in (fw or current())["appetite"]:
        if b["min"] <= score <= b["max"]:
            return b
    raise FrameworkError(f"no appetite band covers score {score}")


def place(category: str, subcategory: str | None, component: str, fw: dict | None = None) -> None:
    """Refuses a category, sub-category or component the framework does not have."""
    fw = fw or current()
    if category not in category_ids(fw):
        raise FrameworkError(f"unknown category {category!r}; the framework has {', '.join(sorted(category_ids(fw)))}")
    if subcategory and subcategory not in subcategory_ids(category, fw):
        raise FrameworkError(f"{subcategory!r} is not a sub-category of {category}")
    if component not in component_ids(fw):
        raise FrameworkError(f"unknown component {component!r}")


# ---- changing it --------------------------------------------------------------------------------------------------

def _ident(x, what: str) -> str:
    v = str((x or {}).get("id") or "").strip()
    if not v or not v.replace("_", "").isalnum() or not v[0].isalpha() or len(v) > 40 or v != v.lower():
        raise FrameworkError(f"each {what} needs an id of lower-case letters, digits and _ (got {v!r})")
    if len(str(x.get("name") or "").strip()) < 2:
        raise FrameworkError(f"{what} {v} needs a name")
    return v


def validate(body: dict) -> dict:
    """Checks the shape of a framework and returns it cleaned. Raises FrameworkError with a plain reason."""
    if not isinstance(body, dict):
        raise FrameworkError("the framework is an object")
    cats, seen = [], set()
    for cat in body.get("categories") or []:
        cid = _ident(cat, "category")
        if cid in seen:
            raise FrameworkError(f"category {cid} appears twice")
        seen.add(cid)
        subs, sseen = [], set()
        for s in cat.get("subcategories") or []:
            sid = _ident(s, f"sub-category of {cid}")
            if sid in sseen:
                raise FrameworkError(f"sub-category {sid} appears twice in {cid}")
            sseen.add(sid)
            subs.append({"id": sid, "name": str(s["name"]).strip()})
        if not subs:
            raise FrameworkError(f"category {cid} needs at least one sub-category")
        cats.append({"id": cid, "name": str(cat["name"]).strip(), "question": str(cat.get("question") or "").strip(), "subcategories": subs})
    if not cats:
        raise FrameworkError("the framework needs at least one category")
    comps, cseen = [], set()
    for comp in body.get("components") or []:
        cid = _ident(comp, "component")
        if cid in cseen:
            raise FrameworkError(f"component {cid} appears twice")
        cseen.add(cid)
        comps.append({"id": cid, "name": str(comp["name"]).strip()})
    if not comps:
        raise FrameworkError("the framework needs at least one component")
    scales = {}
    for k in ("likelihood", "severity"):
        steps = sorted(body.get(k) or [], key=lambda s: int(s.get("level", 0)))
        if [int(s.get("level", 0)) for s in steps] != [1, 2, 3, 4, 5]:
            raise FrameworkError(f"the {k} scale has the five levels 1 to 5")
        for s in steps:
            if len(str(s.get("name") or "").strip()) < 2 or len(str(s.get("meaning") or "").strip()) < 3:
                raise FrameworkError(f"{k} level {s['level']} needs a name and a meaning")
        scales[k] = [{"level": int(s["level"]), "name": str(s["name"]).strip(), "meaning": str(s["meaning"]).strip()} for s in steps]
    bands = sorted(body.get("appetite") or [], key=lambda b: int(b.get("min", 0)))
    expect = 1
    for b in bands:
        lo, hi = int(b.get("min", 0)), int(b.get("max", 0))
        if lo != expect or hi < lo:
            raise FrameworkError("the appetite bands cover the scores 1 to 25 once each, without gaps or overlaps")
        if len(str(b.get("requires") or "").strip()) < 10:
            raise FrameworkError(f"band {b.get('band')} needs what it requires (at least 10 characters)")
        expect = hi + 1
    if not bands or expect != 26:
        raise FrameworkError("the appetite bands cover the scores 1 to 25 once each, without gaps or overlaps")
    if not any(not b.get("may_accept", True) for b in bands if int(b["max"]) == 25):
        raise FrameworkError("the top band (score 25) cannot allow accepting a risk")
    appetite = [{"band": str(b.get("band") or b.get("name")).strip().lower(), "name": str(b.get("name") or b.get("band")).strip(), "min": int(b["min"]),
                 "max": int(b["max"]), "may_accept": bool(b.get("may_accept", True)),
                 "act_within_days": int(b["act_within_days"]) if b.get("act_within_days") not in (None, "") else None,
                 "requires": str(b["requires"]).strip()} for b in bands]
    return {"categories": cats, "components": comps, **scales, "appetite": appetite}


def _in_use(c) -> dict:
    used = {"category": set(), "pair": set(), "component": set()}
    for r in rows(c, "SELECT category, subcategory, component FROM gov.sensors_current "
                     "UNION SELECT category, subcategory, component FROM gov.risks WHERE status <> 'closed' AND category IS NOT NULL"):
        used["category"].add(r["category"])
        used["component"].add(r["component"])
        if r["subcategory"]:
            used["pair"].add((r["category"], r["subcategory"]))
    return used


def apply(body: dict, by: str, decision_ref: str, reason: str, c=None) -> dict:
    """Writes a new version (inside the approval's transaction). Refuses to drop anything a sensor or an open risk still uses."""
    fw = validate(body)
    if len((reason or "").strip()) < 5:
        raise FrameworkError("give the reason for the change (at least 5 characters)")
    with using(c) as conn:
        used = _in_use(conn)
        cats = category_ids(fw)
        comps = component_ids(fw)
        gone = sorted(used["category"] - cats) + sorted(used["component"] - comps) + \
            sorted(f"{a}/{b}" for a, b in used["pair"] if a in cats and b not in subcategory_ids(a, fw))
        if gone:
            raise FrameworkError(f"still used by a sensor or an open risk, so it cannot be removed: {', '.join(gone)}")
        v = one(conn, "SELECT COALESCE(max(version), 0) + 1 AS v FROM gov.risk_framework")["v"]
        run(conn, "INSERT INTO gov.risk_framework (version, body, set_by, decision_ref, reason) VALUES (:v, CAST(:b AS jsonb), :by, :d, :r)",
            v=v, b=json.dumps(fw), by=by, d=decision_ref, r=reason.strip())
    invalidate()
    return {"version": v}


def propose(body: dict, reason: str, user: dict) -> dict:
    from . import approvals
    validate(body)
    return approvals.submit("framework_change", "framework", {"framework": body, "reason": (reason or "").strip()}, user)


def diff(old: dict, new: dict) -> list:
    """Plain lines saying what a change does, for the approval and the decision log."""
    out = []
    oc, nc = {c["id"]: c for c in old["categories"]}, {c["id"]: c for c in new["categories"]}
    out += [f"category {k} added" for k in nc.keys() - oc.keys()] + [f"category {k} removed" for k in oc.keys() - nc.keys()]
    for k in nc.keys() & oc.keys():
        os_, ns = {s["id"] for s in oc[k]["subcategories"]}, {s["id"] for s in nc[k]["subcategories"]}
        out += [f"sub-category {k}/{s} added" for s in ns - os_] + [f"sub-category {k}/{s} removed" for s in os_ - ns]
        if oc[k]["name"] != nc[k]["name"]:
            out.append(f"category {k} renamed to {nc[k]['name']}")
    ocomp, ncomp = {c["id"] for c in old["components"]}, {c["id"] for c in new["components"]}
    out += [f"component {k} added" for k in ncomp - ocomp] + [f"component {k} removed" for k in ocomp - ncomp]
    for k in ("likelihood", "severity"):
        for a, b in zip(old[k], new[k]):
            if (a["name"], a["meaning"]) != (b["name"], b["meaning"]):
                out.append(f"{k} {a['level']} now '{b['name']}: {b['meaning']}'")
    if [(b["min"], b["max"], b["may_accept"], b["act_within_days"]) for b in old["appetite"]] != \
            [(b["min"], b["max"], b["may_accept"], b["act_within_days"]) for b in new["appetite"]]:
        out.append("appetite bands now " + "; ".join(f"{b['name']} {b['min']}-{b['max']}" for b in new["appetite"]))
    return out or ["wording only"]
