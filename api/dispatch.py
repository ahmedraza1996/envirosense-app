"""Dispatch: what happens after an officer confirms an alert.

A confirmed alert is sent to the responders of its unit (the nearest "responders" distribution list up the unit tree) with what was found,
where (coordinates and a map link), what is nearby (OpenStreetMap context), when an answer is due, and a response link. Responders have no
account: the link carries a random token (only its SHA-256 is stored) and lets them say Received, Team sent, Damage confirmed on the ground
or Not as described, with a note. It cannot change anything else, and it stops working after dispatch_link_days, after a field result, or
when the alert is retracted (the responders are then told to stand down). An officer can also record a response given by phone.

If nobody acknowledges in time (dispatch_ack_minutes_high / _medium), the scheduler escalates: the message goes again, to the responders one
unit up, and to the officers; at most dispatch_max_escalations times. Field results are ground truth: they give the field precision on
Monitoring and feed two sensors (false alarms; dispatches nobody acknowledged).

An event's situation report (all its confirmed alerts and their field status) is built from the records and issued by an officer; the
scheduler reminds the officers when an event with confirmed alerts has no report from the last 24 hours.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from ..db import semantic
from ..db.engine import one, rows, run, tx
from . import audit, notify

ACTOR = "system (dispatch)"
RESPONSES = {"received": "Received", "team_sent": "Team sent", "confirmed_ground": "Damage confirmed on the ground",
             "not_as_described": "Not as described on the ground"}
FINAL = ("confirmed_ground", "not_as_described", "stood_down")
ORDER = {"sent": 0, "received": 1, "team_sent": 2, "confirmed_ground": 3, "not_as_described": 3, "stood_down": 4}


class DispatchError(ValueError):
    pass


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _minutes(sev: str) -> float:
    return semantic.threshold("dispatch_ack_minutes_high" if sev == "high" else "dispatch_ack_minutes_medium")


def link(token: str) -> str:
    return f"{notify.app_url()}/?field={token}"


def _nearby(aid: str, alert_id: str) -> list:
    """Lines about what is near the alert, from the OpenStreetMap context if it was already fetched (never waits for it)."""
    from . import context
    ctx = context._jobs.get(aid)
    if ctx is None:
        p = context.CACHE / "osm" / f"{aid}.json"
        if p.exists():
            import json
            ctx = json.loads(p.read_text())
    a = ((ctx or {}).get("alerts") or {}).get(alert_id)
    if not a:
        return []
    out = [f"Warning: {f}" for f in a.get("flags") or []]
    if a.get("inside"):
        out.append("Inside the area: " + ", ".join(f"{f['kind']} {f['name']}".strip() for f in a["inside"][:5]))
    if a.get("nearest_hospital"):
        h = a["nearest_hospital"]
        out.append(f"Nearest hospital: {h['name'] or 'unnamed'}, {h['distance_m']:,} m")
    if a.get("nearest_main_road"):
        r = a["nearest_main_road"]
        out.append(f"Nearest main road: {r['name'] or r['class']}, {r['distance_m']:,} m")
    return out


def _facts(d: dict) -> list:
    f = d["facts"]
    where = []
    if d.get("lat") is not None:
        where = [f"Location: {d['lat']:.5f}, {d['lon']:.5f}",
                 f"Map: https://www.openstreetmap.org/?mlat={d['lat']:.5f}&mlon={d['lon']:.5f}#map=17/{d['lat']:.5f}/{d['lon']:.5f}"]
    return [f"Area: {d['name']}" + (f" (event: {f['event']})" if f.get("event") else ""),
            f"Severity: {d['severity']}; severely damaged roof about {f.get('severe_m2', 0):,.0f} m2 across {f.get('severe', 0)} of {f.get('structures', 0)} structures",
            *where, *(f.get("nearby") or _nearby(d["assessment_id"], d["alert_id"])),
            f"Confirmed by {d['sent_by']} after review by {f.get('proposed_by') or 'an analyst'}"]


# ---- sending ------------------------------------------------------------------------------------------------------

def on_confirmed(aid: str, rec: dict, alert_id: str, user: dict, unit: str, proposed_by: str | None) -> dict | None:
    """Create the dispatch of a confirmed alert and send it to the responders. Never raises (a failure is an audit row)."""
    try:
        return _send(aid, rec, alert_id, user, unit, proposed_by)
    except Exception as e:  # noqa: BLE001
        audit.log("dispatch_failed", user["username"], aid, alert_id=alert_id, error=f"{type(e).__name__}: {e}")
        return None


def _send(aid, rec, alert_id, user, unit, proposed_by):
    from . import auth, uploads
    a = next((x for x in rec.get("alerts") or [] if x.get("alert_id") == alert_id), {})
    sev = a.get("severity", "medium") if a.get("severity") in ("high", "medium") else "medium"
    name = (rec.get("scene") or {}).get("name") or rec.get("name") or aid
    sk = auth.scope_key(aid)
    ev = None
    if sk:
        try:
            eid = uploads.info(sk).get("event_id")
        except KeyError:
            eid = None
        if eid:
            with tx() as c:
                ev = one(c, "SELECT id, name FROM ingest.events WHERE id = :i", i=eid)
    try:                                                           # nearby facilities: fetched in the background if not yet; later messages and the page show them
        from . import context
        if (rec.get("scene") or {}).get("geotransform"):
            context.for_assessment(aid, rec)
    except Exception:  # noqa: BLE001
        pass
    facts = {"severe_m2": round(float(a.get("severe_area_m2") or 0)), "severe": a.get("severe", 0), "structures": a.get("structures", 0),
             "proposed_by": proposed_by, "event": ev["name"] if ev else None, "nearby": _nearby(aid, alert_id)}
    token = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    import json
    with tx() as c:
        d = one(c, "INSERT INTO wf.dispatches (assessment_id, alert_id, unit_id, event_id, severity, name, lat, lon, sent_by, ack_due_at, token_sha256, "
                   "link_expires_at, facts) VALUES (:a, :al, :u, :e, :s, :n, :lat, :lon, :b, :due, :t, :exp, CAST(:f AS jsonb)) "
                   "ON CONFLICT (assessment_id, alert_id) WHERE status <> 'stood_down' DO NOTHING RETURNING *",
                a=aid, al=alert_id, u=unit, e=ev["id"] if ev else None, s=sev, n=name, lat=a.get("centroid_lat"), lon=a.get("centroid_lon"),
                b=user["username"], due=now + timedelta(minutes=_minutes(sev)), t=_sha(token),
                exp=now + timedelta(days=semantic.threshold("dispatch_link_days")), f=json.dumps(facts))
        if not d:
            return None                                            # already dispatched (a repeated confirmation)
        run(c, "INSERT INTO wf.dispatch_events (dispatch_id, actor, via, action, note) VALUES (:d, :a, 'app', 'sent', '')", d=d["id"], a=user["username"])
    due = d["ack_due_at"].strftime("%Y-%m-%d %H:%M UTC")
    r = notify.emit("alert_dispatched", sev, unit, f"{'URGENT: ' if sev == 'high' else ''}Confirmed building damage: {name} ({sev} severity)",
                    f"Building damage at this place was confirmed by an approving officer. Please acknowledge by {due}, and report what you find.",
                    _facts(d) + ["", f"Report back (no sign-in needed): {link(token)}",
                                 "The link lets you say Received, Team sent, Damage confirmed on the ground, or Not as described. If nobody answers in time, "
                                 "the alert is sent one level up.", "", notify.LIMITS_TEXT],
                    None, {"assessment": aid, "alert_id": alert_id, "dispatch": d["id"]}, dedup=f"dispatch:{d['id']}", actor=user["username"])
    audit.log("alert_dispatched", user["username"], aid, alert_id=alert_id, dispatch=d["id"], responders=r.get("email", 0), due=due)
    return d


def stand_down(aid: str, alert_id: str, user: dict, note: str) -> None:
    """The alert was retracted: the dispatch ends and its link stops working (the stand-down email itself is the alert_retracted rule)."""
    try:
        with tx() as c:
            d = one(c, "UPDATE wf.dispatches SET status = 'stood_down', outcome_at = now() WHERE assessment_id = :a AND alert_id = :al "
                       "AND status NOT IN ('stood_down', 'confirmed_ground', 'not_as_described') RETURNING id", a=aid, al=alert_id)
            if d:
                run(c, "INSERT INTO wf.dispatch_events (dispatch_id, actor, via, action, note) VALUES (:d, :a, 'app', 'stood_down', :n)",
                    d=d["id"], a=user["username"], n=(note or "")[:500])
    except Exception as e:  # noqa: BLE001
        audit.log("dispatch_failed", user["username"], aid, alert_id=alert_id, error=f"stand-down: {type(e).__name__}: {e}")


# ---- responses ----------------------------------------------------------------------------------------------------

def _respond(c, d: dict, action: str, actor: str, via: str, note: str) -> dict:
    if action not in RESPONSES and action != "note":
        raise DispatchError(f"the response must be one of: {', '.join(RESPONSES)}")
    if d["status"] in FINAL:
        raise DispatchError("this alert has a final result already" if d["status"] != "stood_down" else "this alert was withdrawn: do not act on it")
    note = (note or "").strip()[:500]
    if action == "not_as_described" and len(note) < 3:
        raise DispatchError("say briefly what you found instead")
    run(c, "INSERT INTO wf.dispatch_events (dispatch_id, actor, via, action, note) VALUES (:d, :a, :v, :x, :n)", d=d["id"], a=actor, v=via, x=action, n=note)
    if action != "note" and ORDER[action] >= ORDER[d["status"]]:
        d = one(c, "UPDATE wf.dispatches SET status = :s, acknowledged_at = COALESCE(acknowledged_at, now()), "
                   "outcome_at = CASE WHEN :s IN ('confirmed_ground', 'not_as_described') THEN now() ELSE outcome_at END WHERE id = :i RETURNING *",
                s=action, i=d["id"])
    return d


def _told(d: dict, action: str, actor: str, note: str):
    if action == "note":
        return
    notify.emit("dispatch_response", "high" if action == "not_as_described" else d["severity"], d["unit_id"],
                f"Responders: {RESPONSES[action]} – {d['name']} ({d['alert_id']})",
                f"{actor} reported: {RESPONSES[action]}." + (f" Note: {note}" if note else ""),
                [f"Alert {d['alert_id']} of {d['name']}, {d['severity']} severity", f"Dispatch #{d['id']}"], "dispatch",
                {"assessment": d["assessment_id"], "alert_id": d["alert_id"], "dispatch": d["id"]})


def by_token(token: str) -> dict:
    with tx() as c:
        d = one(c, "SELECT * FROM wf.dispatches WHERE token_sha256 = :t", t=_sha(token or ""))
    if not d:
        raise KeyError("no such link")
    return d


def field_view(token: str) -> dict:
    """What the response page shows: the alert, its state, and whether the link still takes a response."""
    d = by_token(token)
    expired = d["link_expires_at"] < datetime.now(timezone.utc)
    with tx() as c:
        evs = rows(c, "SELECT to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS at, action, via, note FROM wf.dispatch_events "
                      "WHERE dispatch_id = :d AND action <> 'note' ORDER BY at", d=d["id"])
    return {"name": d["name"], "alert_id": d["alert_id"], "severity": d["severity"], "lat": d["lat"], "lon": d["lon"], "status": d["status"],
            "facts": _facts(d), "due": d["ack_due_at"].strftime("%Y-%m-%d %H:%M UTC"), "sent": d["sent_at"].strftime("%Y-%m-%d %H:%M UTC"),
            "open": not expired and d["status"] not in FINAL, "expired": expired, "responses": RESPONSES,
            "timeline": [{"at": e["at"], "what": RESPONSES.get(e["action"], e["action"].replace("_", " ")), "note": e["note"]} for e in evs],
            "limits": notify.LIMITS_TEXT, "crops": bool(_crop_feature(d))}


def field_respond(token: str, action: str, note: str, who: str) -> dict:
    d = by_token(token)
    if d["link_expires_at"] < datetime.now(timezone.utc):
        raise DispatchError("this link has expired; call the officer who sent the alert")
    who = (who or "").strip()[:80] or "a responder"
    actor = f"{who} (response link)"
    with tx() as c:
        d = _respond(c, one(c, "SELECT * FROM wf.dispatches WHERE id = :i FOR UPDATE", i=d["id"]), action, actor, "link", note)
    audit.log("dispatch_response", actor, d["assessment_id"], alert_id=d["alert_id"], dispatch=d["id"], response=action, via="link")
    _told(d, action, actor, (note or "").strip()[:500])
    return field_view(token)


def officer_update(did: int, action: str, note: str, user: dict) -> dict:
    """An officer records what responders said by phone or radio, or adds a note."""
    from . import auth
    with tx() as c:
        d = one(c, "SELECT * FROM wf.dispatches WHERE id = :i FOR UPDATE", i=did)
        if not d or d["unit_id"] not in auth.visible_units(user):
            raise KeyError(did)
        d = _respond(c, d, action, user["username"], "app", note)
    audit.log("dispatch_response", user["username"], d["assessment_id"], alert_id=d["alert_id"], dispatch=did, response=action, via="app")
    return detail(did, user)


def _crop_feature(d: dict) -> str | None:
    import json
    from .service import STORE
    p = STORE / f"{d['assessment_id']}.json"
    if not p.exists():
        return None
    rec = json.loads(p.read_text())
    a = next((x for x in rec.get("alerts") or [] if x.get("alert_id") == d["alert_id"]), None)
    return (a.get("member_ids") or [None])[0] if a else None


def field_crop(token: str, phase: str) -> bytes:
    from . import service
    d = by_token(token)
    if d["status"] == "stood_down" or d["link_expires_at"] < datetime.now(timezone.utc):
        raise KeyError("no longer available")
    fid = _crop_feature(d)
    if not fid:
        raise KeyError("no evidence image")
    return service.feature_crop(d["assessment_id"], fid, phase)


# ---- the board ----------------------------------------------------------------------------------------------------

_COLS = ("id, assessment_id, alert_id, unit_id, event_id, severity, name, lat, lon, sent_by, status, level, facts, "
         "to_char(sent_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS sent_utc, to_char(ack_due_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS due_utc, "
         "to_char(acknowledged_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS acknowledged_utc, "
         "round(extract(epoch FROM (acknowledged_at - sent_at)) / 60) AS ack_minutes, "
         "(acknowledged_at IS NULL AND status = 'sent' AND ack_due_at < now()) AS overdue")


def board(user: dict) -> dict:
    from . import auth
    with tx() as c:
        ds = rows(c, f"SELECT {_COLS} FROM wf.dispatches WHERE unit_id = ANY(:u) ORDER BY sent_at DESC LIMIT 300", u=sorted(auth.visible_units(user)))
    counts = {k: sum(1 for d in ds if d["status"] == k) for k in ORDER}
    counts["overdue"] = sum(1 for d in ds if d["overdue"])
    return {"dispatches": ds, "counts": counts, "field": field_precision()}


def detail(did: int, user: dict) -> dict:
    from . import auth
    with tx() as c:
        d = one(c, f"SELECT {_COLS} FROM wf.dispatches WHERE id = :i", i=did)
        if not d or d["unit_id"] not in auth.visible_units(user):
            raise KeyError(did)
        evs = rows(c, "SELECT to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS at, actor, via, action, note FROM wf.dispatch_events "
                      "WHERE dispatch_id = :d ORDER BY at, id", d=did)
    return {**d, "timeline": evs, "lines": _facts({**d, "sent_by": d["sent_by"]})}


def field_precision(window: int = 30) -> dict:
    """Ground truth from the responders: of the latest field results, the share where the damage was found as described."""
    with tx() as c:
        rs = rows(c, "SELECT status FROM wf.dispatches WHERE status IN ('confirmed_ground', 'not_as_described') ORDER BY outcome_at DESC LIMIT :w", w=window)
    n, ok = len(rs), sum(r["status"] == "confirmed_ground" for r in rs)
    return {"results": n, "confirmed_ground": ok, "not_as_described": n - ok, "precision": round(ok / n, 4) if n else None, "window": window}


# ---- scheduled: escalation and the daily report reminder ----------------------------------------------------------

def escalate() -> dict:
    """Dispatches nobody acknowledged in time go again, one unit up, and to the officers (at most dispatch_max_escalations times)."""
    top = int(semantic.threshold("dispatch_max_escalations"))
    out = {"escalated": 0, "exhausted": 0}
    with tx() as c:
        due = rows(c, "SELECT * FROM wf.dispatches WHERE status = 'sent' AND acknowledged_at IS NULL AND ack_due_at < now() ORDER BY ack_due_at")
    for d in due:
        if d["level"] >= top:
            out["exhausted"] += 1
            continue
        with tx() as c:
            chain = notify._chain(c, d["unit_id"])
            have = [u for u in chain if one(c, "SELECT 1 AS x FROM gov.distribution_lists WHERE unit_id = :u AND kind = 'responders'", u=u)]
            base = chain.index(have[0]) if have else 0
            target = chain[min(base + d["level"] + 1, len(chain) - 1)]
            unit_name = (one(c, "SELECT name FROM iam.units WHERE id = :u", u=target) or {}).get("name", target)
            mins = _minutes(d["severity"])
            d2 = one(c, "UPDATE wf.dispatches SET level = level + 1, ack_due_at = now() + make_interval(mins => :m) WHERE id = :i AND status = 'sent' "
                        "AND acknowledged_at IS NULL RETURNING *", m=int(mins), i=d["id"])
            if not d2:
                continue
            run(c, "INSERT INTO wf.dispatch_events (dispatch_id, actor, via, action, note) VALUES (:d, :a, 'system', 'escalated', :n)",
                d=d["id"], a=ACTOR, n=f"no acknowledgement in time: sent to {unit_name} and the officers (level {d2['level']})")
        notify.emit("dispatch_escalated", "high", target, f"NOT ACKNOWLEDGED: confirmed damage at {d['name']} ({d['severity']} severity)",
                    f"Responders did not acknowledge this alert in time. It is now escalated (level {d2['level']} of {top}).",
                    _facts(d2) + ["", "Responders: use the response link in the first message, or call the officer who confirmed it.",
                                  "Officers: open Dispatch to record a response given by phone.", "", notify.LIMITS_TEXT],
                    "dispatch", {"assessment": d["assessment_id"], "alert_id": d["alert_id"], "dispatch": d["id"]},
                    dedup=f"dispatch-esc:{d['id']}:{d2['level']}")
        audit.log("dispatch_escalated", ACTOR, d["assessment_id"], alert_id=d["alert_id"], dispatch=d["id"], level=d2["level"], to=target)
        out["escalated"] += 1
    return out


def unacknowledged() -> list:
    top = int(semantic.threshold("dispatch_max_escalations"))
    with tx() as c:
        return rows(c, "SELECT id, name, alert_id, severity, level FROM wf.dispatches WHERE status = 'sent' AND acknowledged_at IS NULL "
                       "AND ack_due_at < now() AND level >= :t ORDER BY sent_at", t=top)


# ---- event situation report ---------------------------------------------------------------------------------------

def event_report(eid: str, user: dict) -> dict:
    """The situation report of an event, built from the records: every confirmed alert with where it is and what responders reported."""
    from . import events
    ev = events.get(eid, user)
    with tx() as c:
        ds = rows(c, "SELECT d.*, (SELECT note FROM wf.dispatch_events e WHERE e.dispatch_id = d.id AND e.note <> '' ORDER BY at DESC LIMIT 1) AS last_note "
                     "FROM wf.dispatches d WHERE d.event_id = :e AND d.status <> 'stood_down' ORDER BY d.severity, d.sent_at", e=eid)
        last = one(c, "SELECT issued_by, to_char(issued_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS at FROM wf.event_reports WHERE event_id = :e "
                      "ORDER BY issued_at DESC LIMIT 1", e=eid)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    al = ev["alerts"]
    lines = [f"SITUATION REPORT: {ev['name']}", f"{ev['disaster_type'].title()}" + (f", {ev['event_date']}" if ev["event_date"] else "")
             + (f", {ev['place']}" if ev["place"] else "") + f". Issued {now}.", "",
             f"Image pairs assessed: {ev['states'].get('done', 0)} of {ev['pairs']}" + (f" ({ev['processing']} still being assessed)" if ev["processing"] else ""),
             f"Alerts: {al['alerts']} ({al['high']} high, {al['medium']} medium); confirmed {al['confirmed']}, waiting for review "
             f"{al['pending'] + al['needs_info']}, proposed {al['proposed']}, dismissed {al['dismissed']}.", ""]
    if ds:
        lines.append("Confirmed alerts:")
        for d in ds:
            where = f"{d['lat']:.5f}, {d['lon']:.5f}" if d["lat"] is not None else "location not recorded"
            st = {"sent": "not yet acknowledged", "received": "received", "team_sent": "team sent",
                  "confirmed_ground": "damage confirmed on the ground", "not_as_described": "not as described on the ground"}[d["status"]]
            lines.append(f"- {d['severity'].upper()} {d['name']} ({d['alert_id']}) at {where}: {d['facts'].get('severe', 0)} severely damaged of "
                         f"{d['facts'].get('structures', 0)} structures; responders: {st}" + (f" ({d['last_note']})" if d["last_note"] else ""))
    else:
        lines.append("No confirmed alerts yet.")
    fp = field_precision()
    lines += ["", f"Field results so far (all events): {fp['confirmed_ground']} confirmed, {fp['not_as_described']} not as described.", "",
              "Method and limits: damage graded from before/after satellite images by the approved model; every alert was proposed by an analyst "
              "and confirmed by a different officer. " + notify.LIMITS_TEXT]
    return {"event": eid, "name": ev["name"], "body": "\n".join(lines), "confirmed": len(ds), "last_issued": last}


def issue_event_report(eid: str, user: dict) -> dict:
    rep = event_report(eid, user)
    body = rep["body"]
    sha = hashlib.sha256(body.encode()).hexdigest()
    from . import events
    ev = events.get(eid, user)
    r = notify.emit("event_report", "medium", ev["unit"], f"Situation report: {ev['name']}", f"Situation report issued by {user['username']}.",
                    body.split("\n"), None, {"event": eid}, dedup=f"event-report:{eid}:{sha[:16]}", actor=user["username"])
    with tx() as c:
        rid = one(c, "INSERT INTO wf.event_reports (event_id, issued_by, body, sha256, emails) VALUES (:e, :b, :t, :s, :n) RETURNING id",
                  e=eid, b=user["username"], t=body, s=sha, n=r.get("email", 0))["id"]
    audit.log("event_report_issued", user["username"], eid, report=rid, sha256=sha, emails=r.get("email", 0))
    return {**rep, "issued": rid, "emails": r.get("email", 0), "sha256": sha}


def report_reminders() -> int:
    """Events with confirmed alerts and no report issued in the last 24 hours: the officers are reminded once a day."""
    with tx() as c:
        evs = rows(c, "SELECT e.id, e.name, e.unit_id FROM ingest.events e WHERE EXISTS (SELECT 1 FROM wf.dispatches d WHERE d.event_id = e.id "
                      "AND d.status <> 'stood_down') AND NOT EXISTS (SELECT 1 FROM wf.event_reports r WHERE r.event_id = e.id "
                      "AND r.issued_at > now() - interval '24 hours')")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = 0
    for e in evs:
        r = notify.emit("event_report_due", "medium", e["unit_id"], f"Daily situation report due: {e['name']}",
                        f"{e['name']} has confirmed alerts and no situation report from the last 24 hours. Open the event and issue one.",
                        [], "events", {"event": e["id"]}, dedup=f"report-due:{e['id']}:{day}")
        n += bool(r.get("inbox"))
    return n
