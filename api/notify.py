"""Notifications: every event reaches the person who must act, by email and in the application, and silence escalates.

An event (an alert proposed, confirmed or retracted; an incident opened; an approval requested; a reminder) is matched against the rules in
gov.notify_rules (changed only by a migration). Each rule names an audience:
  permission   active accounts holding a permission whose unit is the event's unit or one above it (who may act on it)
  list         the nearest distribution list of a kind (responders, supervisor) going up the unit tree: people outside the application
  approvers    the people who may decide an approval request (the requester excluded)
  person       named people (the analyst who proposed an alert; the person asking for a test message)
Each recipient and channel is one row in gov.notifications: an inbox row is delivered at once; an email row is queued and sent by
`deliver()` through SMTP (ENVIROSENSE_SMTP_*), or written to runs/outbox/ as an .eml file when no SMTP server is configured, so a
demonstration needs no mail account. An account without an address uses ENVIROSENSE_NOTIFY_DEFAULT_EMAIL, and the message then says whom
it was meant for. A message never carries a decision: it links into the application, where signing in and the normal rules apply.

The scheduler (`start_scheduler`) runs every `scheduler_interval_s`: the monitoring checks, the reminders and escalations, and delivery.
"""
import json
import os
import smtplib
import ssl
import threading
import time
from datetime import datetime, timezone
from email.message import EmailMessage

from ..db import semantic
from ..db.engine import one, rows, run, tx
from . import audit, auth
from .engines import ROOT

SEV = {"low": 0, "medium": 1, "high": 2, "serious": 3}
OUTBOX_DIR = ROOT / "runs" / "outbox"
ACTOR = "system (notifications)"
LIMITS_TEXT = ("Decision support only. Every alert is produced by a model and confirmed by one approving officer; check it on the ground "
               "before acting. Not for dispatch, safety or routing decisions on its own.")
FOOT = "EnviroSense, damage assessment. This message cannot approve or confirm anything: sign in to act."


def _env(key: str, default: str = "") -> str:
    return os.environ.get("ENVIROSENSE_" + key, default).strip()


def default_email() -> str | None:
    return _env("NOTIFY_DEFAULT_EMAIL") or None


def app_url() -> str:
    return _env("APP_URL", "http://127.0.0.1:8000").rstrip("/")


def sender() -> str:
    return _env("SMTP_FROM") or _env("SMTP_USER") or default_email() or "envirosense@localhost"


def transport_info() -> dict:
    host = _env("SMTP_HOST")
    return {"transport": "smtp" if host else "file", "smtp_host": host or None, "smtp_port": int(_env("SMTP_PORT", "587")) if host else None,
            "sender": sender(), "default_recipient_set": default_email() is not None,
            "outbox_dir": None if host else (str(OUTBOX_DIR.relative_to(ROOT)) if OUTBOX_DIR.is_relative_to(ROOT) else str(OUTBOX_DIR))}


# ---- recipients ---------------------------------------------------------------------------------------------------

def _root(c) -> str | None:
    r = one(c, "SELECT id FROM iam.units WHERE parent_id IS NULL")
    return r["id"] if r else None


def _chain(c, unit: str | None) -> list:
    """The unit and every unit above it, nearest first; no unit = the top unit."""
    cur, out = unit or _root(c), []
    while cur and cur not in out:
        out.append(cur)
        r = one(c, "SELECT parent_id FROM iam.units WHERE id = :u", u=cur)
        cur = r["parent_id"] if r else None
    return out


def _people(c, usernames) -> list:
    if not usernames:
        return []
    return rows(c, "SELECT username, full_name, role, unit_id, email FROM iam.users WHERE active AND username = ANY(:u) ORDER BY username",
                u=list(usernames))


def _holders(c, perm: str, unit: str | None) -> list:
    chain = set(_chain(c, unit)) if unit else {_root(c)}
    return [u for u in rows(c, "SELECT u.username, u.full_name, u.role, u.unit_id, u.email FROM iam.users u JOIN iam.role_permissions rp "
                               "ON rp.role_key = u.role WHERE u.active AND rp.permission_key = :p ORDER BY u.username", p=perm)
            if u["unit_id"] in chain]


def _list(c, kind: str, unit: str | None) -> dict | None:
    for u in _chain(c, unit):
        r = one(c, "SELECT name, emails FROM gov.distribution_lists WHERE unit_id = :u AND kind = :k", u=u, k=kind)
        if r:
            return r
    return None


def rules(c=None) -> list:
    q = "SELECT event, audience, target, channel, min_severity, note FROM gov.notify_rules ORDER BY event, id"
    if c is not None:
        return rows(c, q)
    with tx() as conn:
        return rows(conn, q)


# ---- emitting ---------------------------------------------------------------------------------------------------

def _compose(headline: str, lines: list, section: str | None) -> tuple:
    link = f"{app_url()}/?section={section}" if section else app_url()
    body = "\n".join([headline, "", *[ln for ln in lines if ln is not None], "", f"Open EnviroSense: {link}", "", FOOT])
    return body, link


def emit(event: str, severity: str, unit: str | None, subject: str, headline: str, lines: list, section: str | None = None,
         ref: dict | None = None, people: dict | None = None, exclude=(), dedup: str | None = None, actor: str = ACTOR) -> dict:
    """Queue the messages for one event. Returns {"inbox": n, "email": n, "skipped": n}. Never raises: a notification must not stop the
    action that caused it (a failure is an audit row)."""
    try:
        return _emit(event, severity, unit, subject, headline, lines, section, ref or {}, people or {}, set(exclude), dedup, actor)
    except Exception as e:  # noqa: BLE001
        audit.log("notification_failed", actor, (ref or {}).get("assessment"), event=event, error=f"{type(e).__name__}: {e}")
        return {"inbox": 0, "email": 0, "skipped": 0, "error": str(e)}


def _emit(event, severity, unit, subject, headline, lines, section, ref, people, exclude, dedup, actor) -> dict:
    body, link = _compose(headline, lines, section)
    subj = f"[EnviroSense] {subject}"[:200]
    fallback = default_email()
    counts = {"inbox": 0, "email": 0, "skipped": 0}
    with tx() as c:
        out = []                                                   # (username, email, channel, intended_for)
        for r in rules(c):
            if r["event"] != event or SEV.get(severity, 0) < SEV[r["min_severity"]]:
                continue
            chans = ["inbox", "email"] if r["channel"] == "both" else [r["channel"]]
            if r["audience"] == "list":
                lst = _list(c, r["target"], unit)
                addrs = list(lst["emails"]) if lst and lst["emails"] else ([fallback] if fallback else [])
                label = lst["name"] if lst else r["target"]
                for a in addrs:
                    out.append((None, a, "email", None if lst and lst["emails"] else f"{label} (distribution list)"))
                if not addrs:
                    out.append((None, None, "email", f"{label} (distribution list, no address)"))
                continue
            if r["audience"] == "permission":
                users = _holders(c, r["target"], unit)
            else:
                users = _people(c, people.get(r["target"] or "approvers", []))
            for u in users:
                if u["username"] in exclude and event != "notify_test":
                    continue
                for ch in chans:
                    if ch == "inbox":
                        out.append((u["username"], None, "inbox", None))
                    else:
                        addr = u["email"] or fallback
                        out.append((u["username"], addr, "email", None if u["email"] else f"{u['full_name']} ({u['username']}, {u['role']})"))
        seen = set()
        for username, addr, ch, intended in out:
            key = (username, addr, ch)
            if key in seen:
                continue
            seen.add(key)
            text = (f"Intended for: {intended}\n\n" + body) if intended and ch == "email" else body
            status = "delivered" if ch == "inbox" else ("queued" if addr else "skipped")
            hit = one(c, "INSERT INTO gov.notifications (event, severity, unit_id, ref, recipient_username, recipient_email, channel, subject, body, "
                         "link, dedup_key, status, error, sent_at) VALUES (:e, :s, :u, CAST(:r AS jsonb), :n, :a, :ch, :subj, :b, :l, :k, :st, :err, "
                         "CASE WHEN CAST(:ch AS text) = 'inbox' THEN now() END) "
                         "ON CONFLICT (dedup_key, channel, COALESCE(recipient_username, ''), COALESCE(recipient_email, '')) WHERE dedup_key IS NOT NULL "
                         "DO NOTHING RETURNING id",
                      e=event, s=severity, u=unit, r=json.dumps(ref, default=str), n=username, a=addr, ch=ch, subj=subj, b=text, l=link, k=dedup,
                      st=status, err=None if status != "skipped" else "no email address (set one, or ENVIROSENSE_NOTIFY_DEFAULT_EMAIL)")
            if hit:
                counts["skipped" if status == "skipped" else ch] += 1
    if any(counts.values()):
        audit.log("notifications_queued", actor, ref.get("assessment"), event=event, severity=severity, unit=unit, **counts)
    if counts["email"]:
        kick()
    return counts


# ---- delivery ----------------------------------------------------------------------------------------------------

def _send(m: dict) -> str:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender(), m["recipient_email"], m["subject"]
    msg["Date"] = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    msg["X-EnviroSense-Notification"] = str(m["id"])
    msg.set_content(m["body"])
    host = _env("SMTP_HOST")
    if not host:
        OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
        (OUTBOX_DIR / f"{m['id']:06d}.eml").write_bytes(bytes(msg))
        return "file"
    port, mode = int(_env("SMTP_PORT", "587")), _env("SMTP_TLS", "starttls").lower()
    ctx = ssl.create_default_context()
    if mode == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
        if mode == "starttls":
            server.starttls(context=ctx)
    try:
        if _env("SMTP_USER"):
            server.login(_env("SMTP_USER"), os.environ.get("ENVIROSENSE_SMTP_PASSWORD", ""))
        server.send_message(msg)
    finally:
        server.quit()
    return "smtp"


def deliver(limit: int = 50) -> dict:
    """Send queued emails (one process at a time per message: rows are locked while sent)."""
    sent = failed = 0
    max_attempts = int(semantic.threshold("notify_max_attempts"))
    with tx() as c:
        batch = rows(c, "SELECT id, recipient_email, subject, body, attempts FROM gov.notifications WHERE status = 'queued' AND channel = 'email' "
                        "ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED", n=limit)
        for m in batch:
            try:
                how = _send(m)
                run(c, "UPDATE gov.notifications SET status = 'sent', transport = :t, attempts = attempts + 1, sent_at = now(), error = NULL "
                       "WHERE id = :i", t=how, i=m["id"])
                sent += 1
            except Exception as e:  # noqa: BLE001  the error is kept on the row
                last = m["attempts"] + 1 >= max_attempts
                run(c, "UPDATE gov.notifications SET status = :s, attempts = attempts + 1, error = :e WHERE id = :i",
                    s="failed" if last else "queued", e=f"{type(e).__name__}: {e}"[:500], i=m["id"])
                failed += last
    if failed:
        _failure_incident()
    return {"sent": sent, "failed": failed}


def _failure_incident():
    with tx() as c:
        n = one(c, "SELECT count(*) AS n FROM gov.notifications WHERE status = 'failed' AND created_at > now() - interval '1 hour'")["n"]
    if n >= 3:
        from . import incident_register
        incident_register.open_incident("other", "high", "Notifications are failing to send",
                                        f"{n} emails failed in the last hour. People are not being told about alerts and incidents: check the SMTP "
                                        "settings and the outbox on the Notifications page.", ACTOR, "check", dedup_key="notify_failures")


_kick_lock = threading.Lock()


def kick():
    """Deliver now, in the background, so the request that caused the message does not wait for the mail server."""
    if not _kick_lock.acquire(blocking=False):
        return

    def work():
        try:
            time.sleep(0.2)                                          # let the caller's transaction commit first
            deliver()
        except Exception as e:  # noqa: BLE001
            audit.log("notification_failed", ACTOR, None, error=f"{type(e).__name__}: {e}")
        finally:
            _kick_lock.release()
    threading.Thread(target=work, daemon=True, name="envirosense-deliver").start()


# ---- reminders and escalation ----------------------------------------------------------------------------------

def reminders(ahead_hours: float = 0.0) -> dict:
    """Events nobody acted on in time: a serious incident not assessed, an incident left open, a proposal not decided, a request waiting.
    `ahead_hours` judges the deadlines as if that much time had passed (only for demonstrating escalation; scripts/demo_notify.py)."""
    from . import approvals
    out = {"incident_escalated": 0, "incident_reminder": 0, "incident_overdue": 0, "alert_reminder": 0, "approval_reminder": 0}
    esc_h, inc_h = semantic.threshold("serious_escalation_hours"), semantic.threshold("incident_reminder_hours")
    alert_h, appr_h = semantic.threshold("alert_reminder_hours"), semantic.threshold("approval_reminder_hours")
    with tx() as c:
        serious = rows(c, "SELECT id, title, unit_id, severity, opened_at FROM gov.incidents WHERE severity = 'serious' AND state = 'open' "
                          "AND opened_at < now() - (:h * interval '1 hour')", h=esc_h - ahead_hours)
        stale = rows(c, "SELECT id, title, unit_id, severity FROM gov.incidents WHERE severity IN ('high', 'serious') AND state = 'open' "
                        "AND opened_at < now() - (:h * interval '1 hour')", h=inc_h - ahead_hours)
        waiting = rows(c, "SELECT r.assessment_id, r.alert_id, r.proposed_by, u.unit_id FROM wf.alert_reviews r JOIN core.assessments a "
                          "ON a.id = r.assessment_id LEFT JOIN ingest.uploads u ON u.id = a.upload_id WHERE r.status = 'proposed' "
                          "AND r.reviewed_at < now() - (:h * interval '1 hour')", h=alert_h - ahead_hours)
        pending = rows(c, "SELECT id, kind, subject, requested_by FROM wf.approval_requests WHERE state = 'pending' AND expires_at > now() "
                          "AND requested_at < now() - (:h * interval '1 hour')", h=appr_h - ahead_hours)
        parents = {w["unit_id"]: (_chain(c, w["unit_id"])[1:2] or [None])[0] for w in waiting if w["unit_id"]}
        late = rows(c, "SELECT id, title, unit_id, severity, state, assignee, to_char(due_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS due_utc "
                       "FROM gov.incidents WHERE state <> 'closed' AND due_at < now() + (:h * interval '1 hour')", h=ahead_hours)
    for i in serious:
        r = emit("incident_escalated", "serious", i["unit_id"], f"Escalated: serious incident #{i['id']} not assessed in {esc_h:g} h",
                 f"Serious incident #{i['id']} has not been assessed {esc_h:g} hours after it was opened.",
                 [f"Incident: {i['title']}", "The incident procedure requires the supervisor to be told within 24 hours, and the affected output "
                  "to be withheld until the incident is closed."], "incidents", {"incident": i["id"]}, dedup=f"esc:{i['id']}")
        out["incident_escalated"] += bool(r.get("email") or r.get("inbox"))
    for i in stale:
        r = emit("incident_reminder", i["severity"], i["unit_id"], f"Reminder: incident #{i['id']} is still open",
                 f"Incident #{i['id']} ({i['severity']}) is still open and nobody has assessed it.", [f"Incident: {i['title']}"], "incidents",
                 {"incident": i["id"]}, dedup=f"rem:{i['id']}")
        out["incident_reminder"] += bool(r.get("email") or r.get("inbox"))
    for i in late:
        r = emit("incident_overdue", i["severity"], i["unit_id"], f"Overdue: incident #{i['id']} ({i['state']}) was due {i['due_utc']} UTC",
                 f"Incident #{i['id']} ({i['severity']}) passed its due date at the step '{i['state']}'. Assignee: {i['assignee'] or 'nobody'}.",
                 [f"Incident: {i['title']}", "Assess it, record the cause and the fix, or pass it on with a reason."], "incidents",
                 {"incident": i["id"]}, people={"assignee": [i["assignee"]] if i["assignee"] else []}, dedup=f"due:{i['id']}:{i['state']}:{i['due_utc']}")
        if r.get("email") or r.get("inbox"):
            out["incident_overdue"] += 1
            with tx() as c:
                run(c, "INSERT INTO gov.incident_events (incident_id, actor, action, note) VALUES (:i, :a, 'escalated', :n)",
                    i=i["id"], a=ACTOR, n=f"Overdue at '{i['state']}' (due {i['due_utc']} UTC): the assignee and the unit's incident managers were told")
    for w in waiting:
        r = emit("alert_reminder", "high", parents.get(w["unit_id"]), f"Waiting: alert {w['alert_id']} proposed {alert_h:g} h ago",
                 f"Alert {w['alert_id']} was proposed by {w['proposed_by']} more than {alert_h:g} hours ago and has not been decided.",
                 [f"Assessment: {w['assessment_id']}", "It is sent to the officers one unit up because the unit's own officers have not acted."],
                 "assessments", {"assessment": w["assessment_id"], "alert_id": w["alert_id"]}, dedup=f"rem-alert:{w['assessment_id']}:{w['alert_id']}")
        out["alert_reminder"] += bool(r.get("email") or r.get("inbox"))
    for p in pending:
        r = emit("approval_reminder", "medium", None, f"Reminder: request #{p['id']} is waiting for your decision",
                 f"Request #{p['id']} ({p['kind'].replace('_', ' ')}: {p['subject']}) from {p['requested_by']} is still waiting.", [],
                 "approvals", {"request": p["id"]}, people={"approvers": approvals.eligible(p["kind"], exclude=p["requested_by"])},
                 dedup=f"rem-appr:{p['id']}")
        out["approval_reminder"] += bool(r.get("email") or r.get("inbox"))
    return out


# ---- event helpers called by the application -------------------------------------------------------------------

def _upload_unit(aid: str, fallback: str | None) -> str | None:
    sk = auth.scope_key(aid)
    o = auth.owner_of(sk) if sk else None
    return (o or {}).get("unit") or fallback


def on_review(aid: str, rec: dict, alert_id: str, status: str, user: dict, note: str, proposed_by: str | None) -> None:
    if status not in ("proposed", "confirmed", "retracted"):
        return
    a = next((x for x in rec.get("alerts") or [] if x.get("alert_id") == alert_id), {})
    sev = a.get("severity", "medium")
    name = (rec.get("scene") or {}).get("name") or rec.get("name") or aid
    unit = _upload_unit(aid, user.get("unit"))
    where = f"Location: {a['centroid_lat']:.5f}, {a['centroid_lon']:.5f}" if a.get("centroid_lat") is not None else None
    facts = [f"Assessment: {name} ({aid})", f"Alert: {alert_id}, {sev} severity",
             f"Severely damaged roof area: {a.get('severe_area_m2', 0):,.0f} m2 across {a.get('severe', 0)} of {a.get('structures', 0)} structures",
             where]
    ref = {"assessment": aid, "alert_id": alert_id}
    if status == "proposed":
        emit("alert_proposed", sev, unit, f"{'High-priority alert' if sev == 'high' else 'Alert'} proposed for confirmation: {name}",
             f"{user['username']} proposed alert {alert_id}. It needs a different approving officer to confirm or return it.",
             facts + ([f"Analyst's note: {note}"] if note else []), "assessments", ref, exclude={user["username"]})
    elif status == "confirmed":
        r = emit("alert_confirmed", sev, unit, f"Confirmed damage alert: {name} ({sev} severity)",
                 f"Building damage was confirmed by {user['username']} after review by {proposed_by or 'an analyst'}.",
                 facts + ["", LIMITS_TEXT], "assessments", ref, people={"proposer": [proposed_by] if proposed_by else []},
                 exclude={user["username"]}, dedup=f"conf:{aid}:{alert_id}")
        from . import dispatch
        dispatch.on_confirmed(aid, rec, alert_id, user, unit, proposed_by)      # the responders get it with a link to report back (api/dispatch.py)
    else:
        from . import dispatch
        dispatch.stand_down(aid, alert_id, user, note)
        emit("alert_retracted", sev, unit, f"Retracted: damage alert {alert_id} ({name})",
             f"Alert {alert_id}, confirmed earlier, was retracted by {user['username']}. Do not act on it.",
             facts + [f"Reason given: {note}"], "assessments", ref, exclude={user["username"]}, dedup=f"retr:{aid}:{alert_id}")


def on_incident(inc: dict, actor: str) -> None:
    sev = inc.get("severity", "low")
    emit("incident_opened", sev, inc.get("unit_id") or inc.get("unit"), f"{sev.capitalize()} incident #{inc['id']}: {inc['title']}",
         f"Incident #{inc['id']} was opened by {actor} ({inc.get('source', 'person')}).",
         [f"Kind: {inc.get('kind', '').replace('_', ' ')}", "", (inc.get("description") or "")[:1500]], "incidents",
         {"incident": inc["id"], **({"assessment": (inc.get("links") or {}).get("assessment")} if (inc.get("links") or {}).get("assessment") else {})},
         exclude={actor}, dedup=f"inc:{inc['id']}")


def on_approval(rid: int, kind: str, subject: str, requester: str, approvers: list) -> None:
    emit("approval_requested", "medium", None, f"Approval needed: {kind.replace('_', ' ')} ({subject})",
         f"{requester} asked for a {kind.replace('_', ' ')}: {subject}. A second person must approve or reject it.",
         ["The requester cannot approve their own request."], "approvals", {"request": rid}, people={"approvers": approvers},
         exclude={requester}, dedup=f"appr:{rid}")


# ---- inbox, outbox, test --------------------------------------------------------------------------------------

_COLS = ("id, event, severity, unit_id, ref, recipient_username, recipient_email, channel, subject, body, link, status, transport, attempts, error, "
         "to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS created_utc, "
         "to_char(sent_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS sent_utc, read_at IS NOT NULL AS read")


def inbox(username: str, limit: int = 50) -> dict:
    with tx() as c:
        items = rows(c, f"SELECT {_COLS} FROM gov.notifications WHERE channel = 'inbox' AND recipient_username = :u ORDER BY id DESC LIMIT :n",
                     u=username, n=limit)
        unread = one(c, "SELECT count(*) AS n FROM gov.notifications WHERE channel = 'inbox' AND recipient_username = :u AND read_at IS NULL",
                     u=username)["n"]
    return {"unread": unread, "items": items}


def mark_read(nid: int | None, username: str) -> int:
    with tx() as c:
        return run(c, "UPDATE gov.notifications SET read_at = now() WHERE channel = 'inbox' AND recipient_username = :u AND read_at IS NULL "
                      + ("AND id = :i" if nid is not None else ""), u=username, i=nid).rowcount


def outbox(limit: int = 200) -> dict:
    with tx() as c:
        items = rows(c, f"SELECT {_COLS} FROM gov.notifications WHERE channel = 'email' ORDER BY id DESC LIMIT :n", n=limit)
        by = {r["status"]: r["n"] for r in rows(c, "SELECT status, count(*) AS n FROM gov.notifications WHERE channel = 'email' GROUP BY 1")}
        lists = rows(c, "SELECT l.unit_id, n.name AS unit, l.kind, l.name, cardinality(l.emails) AS addresses FROM gov.distribution_lists l "
                        "JOIN iam.units n ON n.id = l.unit_id ORDER BY l.unit_id, l.kind")
        r = rules(c)
    return {"items": items, "counts": by, "rules": r, "lists": lists, "transport": transport_info(), "scheduler": dict(_state)}


def send_test(user: dict) -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    counts = emit("notify_test", "low", user.get("unit"), f"Test message for {user['username']}",
                  f"This is a test message requested by {user['username']} at {stamp}.",
                  ["If you can read this by email, notifications reach you."], None, {"test": stamp},
                  people={"self": [user["username"]]}, actor=user["username"])
    d = deliver()
    with tx() as c:
        last = one(c, f"SELECT {_COLS} FROM gov.notifications WHERE event = 'notify_test' AND recipient_username = :u AND channel = 'email' "
                      "ORDER BY id DESC LIMIT 1", u=user["username"])
    return {"queued": counts, "delivered": d, "email": last, "transport": transport_info()}


def set_email(username: str, email: str | None) -> None:
    email = (email or "").strip() or None
    with tx() as c:
        run(c, "UPDATE iam.users SET email = :e, updated_at = now() WHERE username = :u", e=email, u=username)
    audit.log("email_set", username, None, has_email=email is not None)


# ---- scheduler -------------------------------------------------------------------------------------------------

_state: dict = {"enabled": False, "interval_s": None, "last_run_utc": None, "last_result": None}


def run_once(actor: str = "system (scheduler)") -> dict:
    """One scheduled pass: monitoring checks, reminders and escalation, delivery. Only one process runs it at a time."""
    from . import monitoring
    with tx() as c:
        if not one(c, "SELECT pg_try_advisory_xact_lock(727011) AS ok")["ok"]:
            return {"skipped": "another process is running the schedule"}
        out = {}
        try:
            out["monitoring"] = [i.get("id") for i in monitoring.check(actor)]
        except Exception as e:  # noqa: BLE001
            out["monitoring_error"] = f"{type(e).__name__}: {e}"
        out["reminders"] = reminders()
        for name, fn in (("assigned", _assign_unassigned), ("risk_proposals", _risk_proposals), ("idle_accounts", _idle_accounts),
                         ("retention", _retention), ("compliance_history", _compliance_history),
                         ("corrective_actions", _corrective_actions), ("dispatch", _dispatch_escalate), ("event_reports", _event_reports)):
            try:
                out[name] = fn()
            except Exception as e:  # noqa: BLE001  one failed step does not stop the others
                out[name + "_error"] = f"{type(e).__name__}: {e}"
        out["delivery"] = deliver()
    _state.update(last_run_utc=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), last_result=out)
    return out


def _dispatch_escalate() -> dict:
    from . import dispatch
    return dispatch.escalate()


def _event_reports() -> int:
    from . import dispatch
    return dispatch.report_reminders()


def _assign_unassigned() -> list:
    from . import incident_register
    return incident_register.assign_unassigned()


def _risk_proposals() -> list:
    from . import risks
    return risks.propose_rescores() + risks.propose_from_sensors()


def _corrective_actions():
    from . import compliance
    return compliance.close_actions_by_evidence()


def _compliance_history():
    from . import compliance
    return compliance.snapshot()


def _retention() -> list:
    from . import uploads
    return uploads.purge_expired()


def _idle_accounts() -> list:
    from . import compliance
    return compliance.disable_idle_accounts()


def scheduler_state() -> dict:
    return {"enabled": _state["enabled"], "last_run_utc": _state["last_run_utc"]}


def start_scheduler() -> None:
    if _env("SCHEDULER", "1") == "0" or _state["enabled"]:
        return
    _state["enabled"] = True

    def loop():
        while True:
            interval = max(30.0, semantic.threshold("scheduler_interval_s"))
            _state["interval_s"] = interval
            time.sleep(interval)
            try:
                run_once()
            except Exception as e:  # noqa: BLE001  a failed pass is logged; the next one runs anyway
                audit.log("scheduler_failed", "system (scheduler)", None, error=f"{type(e).__name__}: {e}")
    threading.Thread(target=loop, daemon=True, name="envirosense-scheduler").start()
