"""My work: what is waiting for this person now, and their role in one line. Every role lands here after signing in.

Each item is a count from the records with the page that handles it; nothing here changes anything. Units: a person sees the work of their
own unit and the units below it (auth.visible_units)."""
from ..db.engine import one, tx
from . import approvals, auth

ROLE_LINE = {
    "analyst": "You assess imagery and propose alerts. An approving officer confirms them before anyone acts.",
    "officer": "You confirm, send back or retract the alerts analysts propose, export them for responders and handle incidents.",
    "admin": "You run the system: people, model and agent releases, settings and risks. You never see imagery or alerts.",
    "auditor": "You check that the system is governed as it claims. You read everything, co-sign where a policy asks, and change nothing.",
}


def _n(c, sql: str, **kw) -> int:
    return int(one(c, f"SELECT count(*) AS n FROM ({sql}) q", **kw)["n"])


def items(user: dict) -> dict:
    perms = auth.perms_of(user["role"])
    units = sorted(auth.visible_units(user))
    me = user["username"]
    out: list = []

    def add(key, title, n, section, action, detail="", tone="amber"):
        if n:
            out.append({"key": key, "title": title, "count": n, "detail": detail, "section": section, "action": action, "tone": tone})

    with tx() as c:
        alerts_in_units = ("SELECT l.assessment_id, l.alert_id FROM core.alerts l JOIN core.assessments a ON a.id = l.assessment_id "
                           "JOIN ingest.uploads u ON u.id = a.upload_id WHERE u.unit_id = ANY(:units)")
        status = ("(SELECT r.status FROM wf.alert_reviews r WHERE r.assessment_id = x.assessment_id AND r.alert_id = x.alert_id)")
        if "review" in perms:
            add("alerts_to_review", "Alerts to review", _n(c, f"SELECT 1 FROM ({alerts_in_units}) x WHERE COALESCE({status}, 'pending') = 'pending'", units=units),
                "assessments", "Open assessments", "Check each against the images, then propose it or dismiss it")
            add("alerts_sent_back", "Alerts sent back for more information", _n(c, f"SELECT 1 FROM ({alerts_in_units}) x WHERE {status} = 'needs_info'", units=units),
                "assessments", "Open assessments", "An officer asked for more before confirming", "red")
        if "approve" in perms:
            add("alerts_to_confirm", "Alerts waiting for your confirmation",
                _n(c, f"SELECT 1 FROM ({alerts_in_units}) x JOIN wf.alert_reviews r ON r.assessment_id = x.assessment_id AND r.alert_id = x.alert_id "
                      "WHERE r.status = 'proposed' AND r.proposed_by <> :me", units=units, me=me),
                "assessments", "Review proposed alerts", "Confirm, send back or retract; you cannot confirm your own", "red")
        if "upload" in perms:
            add("processing", "Assessments still processing", _n(c, "SELECT 1 FROM ingest.jobs j JOIN ingest.uploads u ON u.id = j.upload_id "
                                                                   "WHERE j.state IN ('queued', 'running') AND u.unit_id = ANY(:units)", units=units),
                "assessments", "Open assessments", "They appear in Assessments when done", "neutral")
        if "incident_manage" in perms:
            add("incidents_mine", "Incidents assigned to you", _n(c, "SELECT 1 FROM gov.incidents WHERE assignee = :me AND state <> 'closed'", me=me),
                "incidents", "Open incidents", "Take the next step shown on each one", "red")
            add("incidents_unassigned", "Incidents nobody has taken", _n(c, "SELECT 1 FROM gov.incidents WHERE assignee IS NULL AND state <> 'closed'"),
                "incidents", "Open incidents", "Assign one to yourself or to a colleague")
        if "risk_manage" in perms:
            add("proposals", "Risk proposals to decide", _n(c, "SELECT 1 FROM gov.risk_proposals WHERE state = 'pending' AND proposed_by <> :me", me=me),
                "triage", "Decide proposals", "A sensor, an agent or a colleague proposed them; you cannot decide your own")
            add("signals", "Open risk signals", _n(c, "SELECT 1 FROM gov.risk_signals WHERE state = 'open'"),
                "signals", "Review signals", "Turn each into a risk proposal, or close it as not a risk", "neutral")
            add("risks_overdue", "Risks past their review date", _n(c, "SELECT 1 FROM gov.risks WHERE status <> 'closed' AND next_review < current_date"),
                "risks", "Open the risk register", "Re-score or confirm each one")
        if "users" in perms:
            add("access_due", "Accounts due for the quarterly access review",
                _n(c, "SELECT 1 FROM iam.users u WHERE u.active AND NOT EXISTS (SELECT 1 FROM gov.access_reviews r WHERE r.username = u.username "
                      "AND r.reviewed_at > now() - interval '92 days')"), "access", "Review access", "Keep or disable each account", "neutral")
        if "model_approve" in perms:
            add("thresholds", "Settings still at their initial value",
                _n(c, "SELECT 1 FROM sem.threshold_meta m WHERE m.reviewed_by IS NULL AND NOT EXISTS (SELECT 1 FROM sem.thresholds t "
                      "WHERE t.key = m.key AND t.set_by <> 'migration')"), "thresholds", "Review settings", "Confirm each value or propose a change", "neutral")
    if "risk_manage" in perms:                   # compliance owners: analyst findings to decide, corrective actions to finish
        with tx() as c:
            nf = one(c, "SELECT count(*) AS n FROM gov.compliance_findings WHERE state = 'open'")["n"]
            na = one(c, "SELECT count(*) FILTER (WHERE due_at < now()) AS late, count(*) AS n FROM gov.corrective_actions WHERE state = 'open' "
                        "AND (assigned_to IS NULL OR assigned_to = :u)", u=user["username"])
        add("findings", "Compliance findings to decide", nf, "compliance", "Open compliance", "Drafted by the compliance analyst", "amber")
        add("actions_late", "Corrective actions overdue", na["late"], "compliance", "Open compliance", "Past their due date", "red")
        add("actions", "Corrective actions open", na["n"] - na["late"], "compliance", "Open compliance", "Each closes by itself when its control is met", "neutral")
    if "users" in perms:                         # administrators act for the control owners inside the application
        from . import compliance
        own = [c for c in compliance.register()["controls"] if c["owner"] in ("Administrators", "Principal investigator") and c["status"] in ("not met", "partly met")]
        add("controls", "Controls you own that are not met", len(own), "compliance", "Open compliance",
            "Each shows what is wrong and the next action", "amber")
    reqs = approvals.list_requests(user, "pending")
    add("approvals", "Requests waiting for your approval", sum(1 for r in reqs if r.get("can_decide")), "approvals", "Open approvals",
        "Someone else filed each; read what changes, then approve or reject", "red")
    add("cosign", "Requests waiting for your co-signature", sum(1 for r in reqs if r.get("can_endorse")), "approvals", "Open approvals",
        "A policy asks an auditor to co-sign before an administrator decides", "red")
    add("mine_pending", "Your requests waiting for someone else", sum(1 for r in reqs if r.get("can_withdraw")), "approvals", "See your requests",
        "Nothing to do unless you want to withdraw one", "neutral")
    order = {"red": 0, "amber": 1, "neutral": 2}
    out.sort(key=lambda i: order[i["tone"]])
    return {"role_line": ROLE_LINE.get(user["role"], ""), "items": out}
