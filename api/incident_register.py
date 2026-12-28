"""The incident register (gov.incidents, gov.incident_events): something went wrong, or may have.

Raised by a person (anyone signed in) or by a check (a retracted alert, live accuracy under its floor, drift in the uploads, a broken audit chain).

  open           reported; the system assigns it at once to an incident manager of the unit (fewest open incidents first) and suggests the
                 risk it belongs to. Due: assessed within incident_reminder_hours (high, serious) or incident_assess_hours_other
  assessed       the assignee confirmed the severity and the risk; due: resolved within incident_resolve_days_urgent or _other
  investigating  notes and evidence are being added
  resolved       cause and fix recorded. A low or medium incident closes in the same step; a high or serious one waits for a different person
                 to confirm the closure (the database holds that rule)
  closed         a record; it changes only by being reopened with a note

A check raises at most one open incident per problem (dedup key) and, once it has passed for auto_resolve_days, resolves its own low or medium
incident. Nothing is ever deleted. A serious incident must reach the supervisor within 24 hours (governance/incident_procedure.md).
"""
import json

from sqlalchemy import exc as sa_exc

from ..db import semantic
from ..db.engine import one, rows, run, tx
from . import audit, auth

KINDS = ("wrong_alert", "model_quality", "data_drift", "security", "audit_chain", "access", "other")
SEVERITIES = ("low", "medium", "high", "serious")
URGENT = ("high", "serious")
_STAMP = "YYYY-MM-DD HH24:MI:SS"
SERIOUS_NOTE = "Serious incident: report to the supervisor within 24 hours and stop using the affected output until it is closed."
ROTA = "system (rota)"
# the risk an incident most likely belongs to: by the check that raised it, else by its kind (the assignee confirms or changes it)
RISK_BY_CHECK = {"live_precision": "R02", "drift": "R07", "rubber_stamp": "R05", "agent_checks": "R16", "agent_overreliance": "R18",
                 "agent_injection": "R17", "agent_tokens": "R20", "audit_chain": "R13"}
RISK_BY_KIND = {"wrong_alert": "R02", "model_quality": "R01", "data_drift": "R07", "security": "R15", "audit_chain": "R13", "access": "R15"}


class IncidentError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def _event(c, iid: int, actor: str, action: str, note: str = "", **detail):
    run(c, "INSERT INTO gov.incident_events (incident_id, actor, action, note, detail) VALUES (:i, :a, :x, :n, CAST(:d AS jsonb))",
        i=iid, a=actor, x=action, n=note, d=json.dumps(detail, default=str))


def _due_hours(severity: str, state: str) -> float | None:
    """How long the current step may take, from now, by severity (versioned thresholds)."""
    if state == "open":
        return semantic.threshold("incident_reminder_hours" if severity in URGENT else "incident_assess_hours_other")
    if state in ("assessed", "investigating"):
        return 24 * semantic.threshold("incident_resolve_days_urgent" if severity in URGENT else "incident_resolve_days_other")
    if state == "resolved":
        return semantic.threshold("incident_reminder_hours")
    return None


def _set_due(c, iid: int, severity: str, state: str):
    h = _due_hours(severity, state)
    run(c, "UPDATE gov.incidents SET due_at = CASE WHEN CAST(:h AS float) IS NULL THEN NULL ELSE now() + (CAST(:h AS float) * interval '1 hour') END "
           "WHERE id = :i", h=h, i=iid)


def _candidates(c, unit: str | None, exclude=()) -> list:
    """Incident managers of the unit or a unit above it, fewest open assigned incidents first, then whoever was assigned longest ago."""
    from . import notify
    people = [u["username"] for u in notify._holders(c, "incident_manage", unit) if u["username"] not in set(exclude)]
    if not people:
        return []
    load = {r["assignee"]: r for r in rows(c, "SELECT assignee, count(*) FILTER (WHERE state <> 'closed') AS open, max(assigned_at) AS last "
                                              "FROM gov.incidents WHERE assignee = ANY(:p) GROUP BY assignee", p=people)}
    return sorted(people, key=lambda p: (load.get(p, {}).get("open", 0), str(load.get(p, {}).get("last") or ""), p))


def _assign(c, iid: int, unit: str | None, actor: str, exclude=(), to: str | None = None, note: str = "") -> str | None:
    pick = to or next(iter(_candidates(c, unit, exclude)), None)
    if not pick:
        return None
    run(c, "UPDATE gov.incidents SET assignee = :a, assigned_at = now() WHERE id = :i", a=pick, i=iid)
    _event(c, iid, actor, "assigned", note or f"Assigned to {pick}", assignee=pick)
    return pick


def _tell_assignee(inc: dict, actor: str):
    from . import notify
    if inc.get("assignee") and inc["assignee"] != actor:
        notify.emit("incident_assigned", inc["severity"], inc.get("unit_id"), f"Assigned to you: incident #{inc['id']} ({inc['severity']})",
                    f"Incident #{inc['id']} is assigned to you. Next step: {next_step(inc)}.",
                    [f"Incident: {inc['title']}", f"Due: {inc.get('due_utc') or '–'} UTC"], "incidents", {"incident": inc["id"]},
                    people={"assignee": [inc["assignee"]]}, dedup=f"asg:{inc['id']}:{inc['assignee']}:{inc.get('assigned_utc')}")


def open_incident(kind: str, severity: str, title: str, description: str, actor: str, source: str = "person", unit: str | None = None,
                  links: dict | None = None, dedup_key: str | None = None) -> dict:
    """Open an incident, assign it and suggest its risk. With a dedup key and one already open for it, adds a note to that one instead."""
    if kind not in KINDS:
        raise IncidentError(f"kind must be one of {', '.join(KINDS)}")
    if severity not in SEVERITIES:
        raise IncidentError(f"severity must be one of {', '.join(SEVERITIES)}")
    title, description = (title or "").strip(), (description or "").strip()
    if len(title) < 5:
        raise IncidentError("give a title (at least 5 characters)")
    if severity == "serious" and SERIOUS_NOTE not in description:
        description = (description + "\n\n" if description else "") + SERIOUS_NOTE
    if dedup_key:
        with tx() as c:
            hit = one(c, "SELECT id FROM gov.incidents WHERE dedup_key = :k AND state <> 'closed'", k=dedup_key)
            if hit:
                _event(c, hit["id"], actor, "note", "Seen again: " + title)
                return get(hit["id"])
    try:
        with tx() as c:
            iid = one(c, "INSERT INTO gov.incidents (kind, severity, title, description, source, dedup_key, opened_by, unit_id, links) "
                         "VALUES (:k, :s, :t, :d, :src, :key, :by, :u, CAST(:l AS jsonb)) RETURNING id",
                      k=kind, s=severity, t=title[:160], d=description, src=source, key=dedup_key, by=actor, u=unit, l=json.dumps(links or {}))["id"]
            _event(c, iid, actor, "opened", description)
            _set_due(c, iid, severity, "open")
            who = _assign(c, iid, unit, ROTA, exclude=() if source == "check" else (actor,))
            if not who and source != "check":                   # the reporter is the only incident manager: it is theirs
                who = _assign(c, iid, unit, ROTA)
            rid = RISK_BY_CHECK.get(dedup_key or "") or RISK_BY_KIND.get(kind)
            if rid and one(c, "SELECT 1 AS x FROM gov.risks WHERE id = :r", r=rid):
                run(c, "UPDATE gov.incidents SET risk_id = :r WHERE id = :i", r=rid, i=iid)
                _event(c, iid, ROTA, "risk_linked", f"Suggested risk {rid}, from the {'check' if dedup_key in RISK_BY_CHECK else 'kind of incident'}; "
                                                     "the assignee confirms or changes it", risk=rid)
    except sa_exc.IntegrityError:                          # the same check ran twice at once: the other one opened it
        with tx() as c:
            return get(one(c, "SELECT id FROM gov.incidents WHERE dedup_key = :k AND state <> 'closed'", k=dedup_key)["id"])
    audit.log("incident_opened", actor, (links or {}).get("assessment"), incident=iid, kind=kind, severity=severity, title=title, source=source, assignee=who)
    inc = get(iid)
    from . import notify                                   # the people who must act are told (email and inbox); never blocks the opening
    notify.on_incident(inc, actor)
    _tell_assignee(inc, actor)
    from . import agent_gateway                            # the investigator starts on it, as its configuration says; never blocks the opening
    try:
        agent_gateway.investigate_new_incident(inc)
    except Exception:  # noqa: BLE001
        pass
    return inc


def _visible(user: dict | None):
    """Incidents a user may see: their unit tree's, and those raised by checks (no unit)."""
    return None if user is None else sorted(auth.visible_units(user))


_COLS = (f"i.id, i.kind, i.severity, i.title, i.source, i.state, i.opened_by, i.unit_id, i.links, i.assignee, i.risk_id, r.risk AS risk_text, "
         f"i.resolved_by, i.closed_by, i.dedup_key, i.due_at < now() AND i.state <> 'closed' AS overdue, "
         f"to_char(i.opened_at AT TIME ZONE 'UTC', '{_STAMP}') AS opened_utc, to_char(i.closed_at AT TIME ZONE 'UTC', '{_STAMP}') AS closed_utc, "
         f"to_char(i.due_at AT TIME ZONE 'UTC', '{_STAMP}') AS due_utc, to_char(i.assigned_at AT TIME ZONE 'UTC', '{_STAMP}') AS assigned_utc, "
         f"to_char(i.resolved_at AT TIME ZONE 'UTC', '{_STAMP}') AS resolved_utc")


def next_step(i: dict) -> str:
    who = i.get("assignee") or "an incident manager"
    return {"open": f"{who} assesses it: confirm the severity and the risk",
            "assessed": f"{who} investigates and records the cause and the fix",
            "investigating": f"{who} records the cause and the fix",
            "resolved": f"a second officer or administrator (not {i.get('resolved_by') or 'the resolver'}) confirms the closure",
            "closed": "none: reopen it with a note if the problem returns"}.get(i.get("state"), "")


def get(iid: int, user: dict | None = None) -> dict:
    vis = _visible(user)
    with tx() as c:
        r = one(c, f"SELECT {_COLS}, i.description, i.cause, i.resolution FROM gov.incidents i LEFT JOIN gov.risks r ON r.id = i.risk_id "
                   f"WHERE i.id = :i AND (CAST(:v AS text[]) IS NULL OR i.unit_id IS NULL OR i.unit_id = ANY(:v))", i=iid, v=vis)
        if not r:
            raise KeyError(iid)
        r["events"] = rows(c, f"SELECT actor, action, note, detail, to_char(at AT TIME ZONE 'UTC', '{_STAMP}') AS utc FROM gov.incident_events "
                              f"WHERE incident_id = :i ORDER BY id", i=iid)
        r["handlers"] = _candidates(c, r["unit_id"])      # who may be given it, in rota order
    r["next_step"] = next_step(r)
    r["ai"] = _ai(iid)
    return r


def _ai(iid: int) -> dict:
    """The incident's AI investigations, newest first, and why a new one would not start by itself (None when it would)."""
    from . import agent_gateway
    with tx() as c:
        rs = rows(c, f"SELECT r.id, r.agent_key, r.trigger, r.state, r.purpose, r.requested_by, r.subject, r.checks, r.parent_run_id, "
                     f"to_char(r.started_at AT TIME ZONE 'UTC', '{_STAMP}') AS started_utc, d.decision, d.decided_by FROM agt.runs r "
                     f"LEFT JOIN agt.output_decisions d ON d.run_id = r.id WHERE r.agent_key = 'incident_investigator' AND r.purpose = 'use' "
                     f"AND r.subject->>'incident_id' = :i ORDER BY r.id DESC LIMIT 5", i=str(iid))
    try:
        why = agent_gateway.why_not_automatic("incident_investigator")
    except Exception as e:  # noqa: BLE001
        why = str(e)[:160]
    return {"runs": agent_gateway.describe(rs), "not_automatic": why}


def list_incidents(user: dict | None = None, state: str | None = None, limit: int = 200) -> list:
    with tx() as c:
        rs = rows(c, f"SELECT {_COLS} FROM gov.incidents i LEFT JOIN gov.risks r ON r.id = i.risk_id "
                     f"WHERE (CAST(:s AS text) IS NULL OR i.state = :s) AND (CAST(:v AS text[]) IS NULL OR i.unit_id IS NULL OR i.unit_id = ANY(:v)) "
                     f"ORDER BY i.state = 'closed', CASE i.severity WHEN 'serious' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, i.opened_at DESC LIMIT :n",
                  s=state, v=_visible(user), n=min(max(limit, 1), 1000))
    for r in rs:
        r["next_step"] = next_step(r)
    return rs


ALLOWED = {"assessed": ("open", "assessed", "investigating"), "note": ("open", "assessed", "investigating", "resolved"),
           "resolved": ("open", "assessed", "investigating"), "closed": ("open", "assessed", "investigating", "resolved"), "reopened": ("closed",),
           "assigned": ("open", "assessed", "investigating", "resolved"), "declined": ("open", "assessed", "investigating", "resolved"),
           "risk_linked": ("open", "assessed", "investigating", "resolved", "closed")}


def _lock(c, iid: int, action: str) -> dict:
    cur = one(c, "SELECT id, state, severity, unit_id, assignee, resolved_by, cause, resolution FROM gov.incidents WHERE id = :i FOR UPDATE", i=iid)
    if cur["state"] not in ALLOWED[action]:
        raise IncidentError(f"this incident is {cur['state']}", 409)
    return cur


def _done(iid: int, user: dict, action: str, note: str, **detail) -> dict:
    audit.log(f"incident_{action}", user["username"], None, incident=iid, note=note, **detail)
    return get(iid, user)


def assess(iid: int, user: dict, note: str, severity: str | None = None, risk_id: str | None = None) -> dict:
    if len((note or "").strip()) < 5:
        raise IncidentError("say what was found or done (at least 5 characters)")
    if severity and severity not in SEVERITIES:
        raise IncidentError(f"severity must be one of {', '.join(SEVERITIES)}")
    get(iid, user)                                         # scope: 404 outside the user's unit tree
    with tx() as c:
        cur = _lock(c, iid, "assessed")
        sev = severity or cur["severity"]
        run(c, "UPDATE gov.incidents SET state = 'assessed', severity = :s WHERE id = :i", s=sev, i=iid)
        if not cur["assignee"]:
            _assign(c, iid, cur["unit_id"], user["username"], to=user["username"], note=f"{user['username']} took it while assessing")
        if risk_id:
            _link(c, iid, risk_id, user["username"], "Confirmed while assessing")
        _event(c, iid, user["username"], "assessed", note.strip(), severity=sev)
        _set_due(c, iid, sev, "assessed")
    return _done(iid, user, "assessed", note.strip(), severity=sev, risk=risk_id)


def add_note(iid: int, user: dict, note: str) -> dict:
    if len((note or "").strip()) < 3:
        raise IncidentError("write a note")
    get(iid, user)
    with tx() as c:
        cur = _lock(c, iid, "note")
        if cur["state"] == "assessed":                     # work has started on it
            run(c, "UPDATE gov.incidents SET state = 'investigating' WHERE id = :i", i=iid)
        _event(c, iid, user["username"], "note", note.strip())
    return _done(iid, user, "note", note.strip())


def _check_cause(cause: str, resolution: str) -> tuple:
    cause, resolution = (cause or "").strip(), (resolution or "").strip()
    if len(cause) < 5 or len(resolution) < 10:
        raise IncidentError("give the cause (at least 5 characters) and what was done about it (at least 10)")
    return cause, resolution


def resolve(iid: int, user: dict, cause: str, resolution: str) -> dict:
    """Record the cause and the fix. A low or medium incident closes in the same step; a high or serious one waits for a second person."""
    cause, resolution = _check_cause(cause, resolution)
    get(iid, user)
    with tx() as c:
        cur = _lock(c, iid, "resolved")
        run(c, "UPDATE gov.incidents SET state = 'resolved', cause = :c, resolution = :r, resolved_by = :b, resolved_at = now() WHERE id = :i",
            c=cause, r=resolution, b=user["username"], i=iid)
        _event(c, iid, user["username"], "resolved", f"Cause: {cause}. Resolution: {resolution}", cause=cause, resolution=resolution)
        if cur["severity"] not in URGENT:
            run(c, "UPDATE gov.incidents SET state = 'closed', closed_by = :b, closed_at = now(), due_at = NULL WHERE id = :i", b=user["username"], i=iid)
            _event(c, iid, user["username"], "closed", "Closed with its cause (low or medium severity)")
        else:
            _set_due(c, iid, cur["severity"], "resolved")
    inc = _done(iid, user, "resolved", f"Cause: {cause}", cause=cause, closed=cur["severity"] not in URGENT)
    if inc["state"] == "resolved":
        from . import notify
        notify.emit("incident_resolved", inc["severity"], inc.get("unit_id"), f"Confirm the closure of incident #{iid} ({inc['severity']})",
                    f"{user['username']} recorded the cause and the fix of incident #{iid}. A different officer or administrator must confirm the closure.",
                    [f"Incident: {inc['title']}", f"Cause: {cause}", f"Resolution: {resolution}"], "incidents", {"incident": iid},
                    exclude={user["username"]}, dedup=f"res:{iid}:{inc.get('resolved_utc')}")
    return inc


def close(iid: int, user: dict, cause: str = "", resolution: str = "") -> dict:
    """Close an incident. Low or medium: with its cause and fix, in one step. High or serious: only once resolved, by someone other than the resolver."""
    get(iid, user)
    with tx() as c:
        cur = _lock(c, iid, "closed")
        if cur["severity"] in URGENT:
            if cur["state"] != "resolved":
                raise IncidentError("a high or serious incident is resolved first (cause and fix), then a second person closes it", 409)
            if cur["resolved_by"] == user["username"]:
                raise IncidentError("a different person must confirm the closure of a high or serious incident you resolved", 403)
            run(c, "UPDATE gov.incidents SET state = 'closed', closed_by = :b, closed_at = now(), due_at = NULL WHERE id = :i", b=user["username"], i=iid)
            note = f"Closure confirmed (resolved by {cur['resolved_by']})"
        else:
            if cur["state"] == "resolved":
                cause, resolution = cur["cause"], cur["resolution"]
            cause, resolution = _check_cause(cause, resolution)
            run(c, "UPDATE gov.incidents SET state = 'closed', cause = :c, resolution = :r, resolved_by = COALESCE(resolved_by, :b), "
                   "resolved_at = COALESCE(resolved_at, now()), closed_by = :b, closed_at = now(), due_at = NULL WHERE id = :i",
                c=cause, r=resolution, b=user["username"], i=iid)
            note = f"Cause: {cause}. Resolution: {resolution}"
        _event(c, iid, user["username"], "closed", note)
    return _done(iid, user, "closed", note)


def reopen(iid: int, user: dict, note: str) -> dict:
    if len((note or "").strip()) < 5:
        raise IncidentError("say why it is reopened (at least 5 characters)")
    get(iid, user)
    with tx() as c:
        cur = _lock(c, iid, "reopened")
        run(c, "UPDATE gov.incidents SET state = 'open', closed_by = NULL, closed_at = NULL, resolved_by = NULL, resolved_at = NULL WHERE id = :i", i=iid)
        _event(c, iid, user["username"], "reopened", note.strip())
        _set_due(c, iid, cur["severity"], "open")
    return _done(iid, user, "reopened", note.strip())


def assign(iid: int, user: dict, to: str | None = None, note: str = "") -> dict:
    """Take the incident (no `to`) or give it to another incident manager of its unit tree."""
    get(iid, user)
    target = to or user["username"]
    with tx() as c:
        cur = _lock(c, iid, "assigned")
        if target not in _candidates(c, cur["unit_id"]):
            raise IncidentError(f"{target} cannot handle incidents of this unit", 400)
        _assign(c, iid, cur["unit_id"], user["username"], to=target, note=(note or "").strip() or (f"{user['username']} took it" if target == user["username"] else f"Given to {target} by {user['username']}"))
    inc = _done(iid, user, "assigned", note, assignee=target)
    _tell_assignee(inc, user["username"])
    return inc


def decline(iid: int, user: dict, reason: str) -> dict:
    """The assignee passes the incident on, with a reason; the rota picks the next person."""
    if len((reason or "").strip()) < 5:
        raise IncidentError("say why you pass it on (at least 5 characters)")
    get(iid, user)
    with tx() as c:
        cur = _lock(c, iid, "declined")
        if cur["assignee"] != user["username"]:
            raise IncidentError("only the assignee can pass an incident on", 403)
        _event(c, iid, user["username"], "declined", reason.strip())
        nxt = _assign(c, iid, cur["unit_id"], ROTA, exclude=(user["username"],))
        if not nxt:
            raise IncidentError("nobody else in the unit tree can take it; keep it or ask an administrator", 409)
    inc = _done(iid, user, "declined", reason.strip(), next_assignee=nxt)
    _tell_assignee(inc, ROTA)
    return inc


def _link(c, iid: int, risk_id: str, actor: str, note: str):
    if not one(c, "SELECT 1 AS x FROM gov.risks WHERE id = :r", r=risk_id):
        raise IncidentError(f"no risk {risk_id}")
    run(c, "UPDATE gov.incidents SET risk_id = :r WHERE id = :i", r=risk_id, i=iid)
    _event(c, iid, actor, "risk_linked", note or f"Linked to risk {risk_id}", risk=risk_id)


def link_risk(iid: int, user: dict, risk_id: str, note: str = "") -> dict:
    get(iid, user)
    with tx() as c:
        cur = one(c, "SELECT state FROM gov.incidents WHERE id = :i FOR UPDATE", i=iid)
        if cur["state"] == "closed":                       # a closed record is changed only by reopening it
            raise IncidentError("this incident is closed; reopen it to change its risk", 409)
        _link(c, iid, risk_id, user["username"], (note or "").strip())
    return _done(iid, user, "risk_linked", note, risk=risk_id)


def auto_resolve(dedup_key: str, days: float, actor: str) -> dict | None:
    """A check that has passed for `days`: its open low or medium incident is resolved and closed by the system, with a note anyone can reopen."""
    with tx() as c:
        cur = one(c, "SELECT id, severity FROM gov.incidents WHERE dedup_key = :k AND state <> 'closed' AND source = 'check' FOR UPDATE", k=dedup_key)
        if not cur or cur["severity"] in URGENT:
            return None
        cause = f"The check that raised it has passed again for {days:g} days"
        res = "Resolved by the system after the measurement returned within its threshold; reopen it if the problem returns"
        run(c, "UPDATE gov.incidents SET state = 'closed', cause = :c, resolution = :r, resolved_by = :a, resolved_at = now(), closed_by = :a, "
               "closed_at = now(), due_at = NULL WHERE id = :i", c=cause, r=res, a=actor, i=cur["id"])
        _event(c, cur["id"], actor, "resolved", f"Cause: {cause}. Resolution: {res}", cause=cause, automatic=True)
        _event(c, cur["id"], actor, "closed", "Closed by the system (low or medium severity)")
    audit.log("incident_auto_resolved", actor, None, incident=cur["id"], check=dedup_key, days=days)
    return get(cur["id"])


def overdue() -> list:
    """Open incidents past their due date, with the step they are stuck at."""
    with tx() as c:
        return rows(c, f"SELECT i.id, i.title, i.severity, i.state, i.assignee, i.unit_id, to_char(i.due_at AT TIME ZONE 'UTC', '{_STAMP}') AS due_utc "
                       "FROM gov.incidents i WHERE i.state <> 'closed' AND i.due_at < now() ORDER BY i.due_at")


def counts() -> dict:
    with tx() as c:
        r = one(c, "SELECT count(*) FILTER (WHERE state <> 'closed') AS open, count(*) FILTER (WHERE state <> 'closed' AND severity IN ('high', 'serious')) AS urgent, "
                   "count(*) FILTER (WHERE state <> 'closed' AND due_at < now()) AS overdue, "
                   "count(*) FILTER (WHERE state <> 'closed' AND assignee IS NULL) AS unassigned, count(*) AS total FROM gov.incidents")
    return r


def assign_unassigned() -> list:
    """Open incidents nobody holds (raised before the rota existed, or whose assignee left): the rota assigns them and sets their due date."""
    with tx() as c:
        todo = rows(c, "SELECT id, severity, state, unit_id, due_at FROM gov.incidents WHERE state <> 'closed' AND assignee IS NULL ORDER BY id")
    done = []
    for i in todo:
        with tx() as c:
            who = _assign(c, i["id"], i["unit_id"], ROTA)
            if who and i["due_at"] is None:
                _set_due(c, i["id"], i["severity"], i["state"])
        if who:
            audit.log("incident_assigned", ROTA, None, incident=i["id"], assignee=who, automatic=True)
            _tell_assignee(get(i["id"]), ROTA)
            done.append(i["id"])
    return done
