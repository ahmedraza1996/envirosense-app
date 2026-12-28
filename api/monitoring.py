"""Monitoring after release: is the system still doing what it was approved to do?

  live precision    of the most recent decided alerts (window: threshold live_precision_window), the share people confirmed; a retracted alert counts
                    as wrong. Overall, per model, per hazard type. Below live_precision_floor an incident is raised.
  abstention        how often the system declined to assess, and why (last 30 days)
  drift             share of uploads flagged unusual in the last 30 days against the 30 days before; growing by drift_ratio raises an incident
  review behaviour  confirmations decided in under rubber_stamp_seconds or without opening the evidence (possible rubber-stamping)
  audit chain       verified; a break raises an incident

`check()` runs the sensors (gov.sensors: what is watched and its limits are configuration, see api/sensors.py) and raises incidents for the sensors
whose action is "incident" (one open incident per problem); it runs on every scheduler pass, at start-up, when the monitoring page is opened and from the
compliance page. The functions here are how the measures are computed.
"""
from ..db import semantic
from ..db.engine import one, rows, run, tx
from . import audit, incident_register

ACTOR = "system (monitoring)"
HAZARD = "COALESCE(u.disaster_type, 'benchmark')"


def _precision(c, window: int, where: str = "", **p) -> dict:
    rs = rows(c, "SELECT r.status, a.model_id, " + HAZARD + " AS hazard FROM wf.alert_reviews r JOIN core.assessments a ON a.id = r.assessment_id "
                 "LEFT JOIN ingest.uploads u ON u.id = a.upload_id WHERE r.status IN ('confirmed', 'dismissed', 'retracted') " + where +
                 " ORDER BY r.reviewed_at DESC NULLS LAST LIMIT :w", w=window, **p)
    conf = sum(r["status"] == "confirmed" for r in rs)
    return {"decided": len(rs), "confirmed": conf, "dismissed": sum(r["status"] == "dismissed" for r in rs),
            "retracted": sum(r["status"] == "retracted" for r in rs), "precision": round(conf / len(rs), 4) if rs else None, "rows": rs}


def live_precision() -> dict:
    window = int(semantic.threshold("live_precision_window"))
    floor = semantic.threshold("live_precision_floor")
    with tx() as c:
        overall = _precision(c, window)
        models = [r["model_id"] for r in rows(c, "SELECT DISTINCT a.model_id FROM wf.alert_reviews r JOIN core.assessments a ON a.id = r.assessment_id")]
        by_model = {m: {k: v for k, v in _precision(c, window, "AND a.model_id = :m", m=m).items() if k != "rows"} for m in models}
        hazards = [r["h"] for r in rows(c, "SELECT DISTINCT " + HAZARD + " AS h FROM wf.alert_reviews r JOIN core.assessments a ON a.id = r.assessment_id "
                                           "LEFT JOIN ingest.uploads u ON u.id = a.upload_id")]
        by_hazard = {h: {k: v for k, v in _precision(c, window, "AND " + HAZARD + " = :h", h=h).items() if k != "rows"} for h in hazards}
        reasons = rows(c, "SELECT r.note, r.reviewed_by, to_char(r.reviewed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS utc FROM wf.alert_reviews r "
                          "WHERE r.status IN ('dismissed', 'retracted') ORDER BY r.reviewed_at DESC LIMIT 15")
    overall.pop("rows")
    below = overall["precision"] is not None and overall["decided"] >= window and overall["precision"] < floor
    return {"window": window, "floor": floor, "overall": overall, "by_model": by_model, "by_hazard": by_hazard, "dismissal_reasons": reasons,
            "below_floor": below, "enough_data": overall["decided"] >= window}


def abstention(days: int = 30) -> dict:
    with tx() as c:
        r = one(c, "SELECT count(*) AS total, count(*) FILTER (WHERE abstained) AS abstained FROM core.assessments WHERE created_at > now() - make_interval(days => :d)", d=days)
        why = rows(c, "SELECT reason, count(*) AS n FROM core.assessments, unnest(abstain_reasons) AS reason WHERE created_at > now() - make_interval(days => :d) "
                      "GROUP BY reason ORDER BY n DESC", d=days)
    return {"days": days, **r, "rate": round(r["abstained"] / r["total"], 4) if r["total"] else None, "reasons": why}


def drift() -> dict:
    ratio = semantic.threshold("drift_ratio")
    with tx() as c:
        cur = one(c, "SELECT count(*) AS n, count(*) FILTER (WHERE (input_quality->>'unusual')::boolean) AS unusual FROM ingest.uploads "
                     "WHERE created_at > now() - interval '30 days' AND input_quality ? 'unusual'")
        prev = one(c, "SELECT count(*) AS n, count(*) FILTER (WHERE (input_quality->>'unusual')::boolean) AS unusual FROM ingest.uploads "
                      "WHERE created_at <= now() - interval '30 days' AND created_at > now() - interval '60 days' AND input_quality ? 'unusual'")
        months = rows(c, "SELECT to_char(date_trunc('month', created_at), 'YYYY-MM') AS month, count(*) AS uploads, "
                         "count(*) FILTER (WHERE (input_quality->>'unusual')::boolean) AS unusual, "
                         "round(avg((input_quality->>'empty_share')::numeric), 3)::float AS empty_share, "
                         "round(avg((input_quality->'stats'->>'brightness')::numeric), 1)::float AS brightness "
                         "FROM ingest.uploads WHERE input_quality ? 'unusual' GROUP BY 1 ORDER BY 1 DESC LIMIT 12")
    share = lambda r: r["unusual"] / r["n"] if r["n"] else None
    s_cur, s_prev = share(cur), share(prev)
    rising = cur["n"] >= 5 and s_cur is not None and ((s_prev not in (None, 0) and s_cur / s_prev >= ratio) or (s_prev == 0 and s_cur >= 0.2))
    return {"ratio": ratio, "last_30_days": {**cur, "share": s_cur}, "previous_30_days": {**prev, "share": s_prev}, "rising": rising, "months": months}


def review_behaviour() -> dict:
    secs = semantic.threshold("rubber_stamp_seconds")
    with tx() as c:
        r = one(c, "SELECT count(*) AS confirmations, count(*) FILTER (WHERE seconds_to_decide IS NOT NULL OR evidence_viewed IS NOT NULL) AS measured, "
                   "count(*) FILTER (WHERE seconds_to_decide < :s) AS quick, count(*) FILTER (WHERE evidence_viewed IS FALSE) AS no_evidence, "
                   "count(*) FILTER (WHERE seconds_to_decide < :s OR evidence_viewed IS FALSE) AS flagged, "
                   "round(percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds_to_decide)::numeric, 1)::float AS median_seconds "
                   "FROM wf.alert_review_events WHERE status = 'confirmed'", s=secs)
        people = rows(c, "SELECT actor, count(*) AS confirmations, count(*) FILTER (WHERE seconds_to_decide < :s OR evidence_viewed IS FALSE) AS flagged "
                         "FROM wf.alert_review_events WHERE status = 'confirmed' GROUP BY actor ORDER BY flagged DESC, confirmations DESC LIMIT 20", s=secs)
    return {"seconds": secs, **r, "share_flagged": round(r["flagged"] / r["measured"], 4) if r["measured"] else None, "by_reviewer": people}


def agents() -> dict:
    """The agents after release: do their drafts pass the checks, do people read them before accepting, are untrusted texts being flagged,
    how many tokens they use (the GPU server is shared)."""
    window = int(semantic.threshold("agent_check_window"))
    quick = semantic.threshold("agent_quick_accept_seconds")
    with tx() as c:
        recent = rows(c, "SELECT state FROM agt.runs WHERE purpose = 'use' AND state IN ('completed', 'checks_failed') ORDER BY id DESC LIMIT :w", w=window)
        dec = one(c, "SELECT count(*) AS n, count(*) FILTER (WHERE d.decision = 'accepted') AS unedited, "
                     "count(*) FILTER (WHERE d.decision <> 'rejected' AND d.seconds_to_decide < :q) AS quick, "
                     "count(*) FILTER (WHERE d.decision = 'rejected') AS rejected FROM (SELECT * FROM agt.output_decisions ORDER BY id DESC LIMIT :w) d",
                  q=quick, w=window)
        guard = one(c, "SELECT count(*) AS n FROM agt.steps WHERE kind = 'guard' AND source = 'tool_server' AND at > now() - interval '1 day'")["n"]
        tokens = one(c, "SELECT COALESCE(sum(prompt_tokens + completion_tokens), 0) AS n FROM agt.runs WHERE started_at > date_trunc('day', now())")["n"]
    failed = sum(r["state"] == "checks_failed" for r in recent)
    return {"window": window, "runs": len(recent), "checks_failed": failed, "fail_rate": round(failed / len(recent), 4) if recent else None,
            "fail_floor": semantic.threshold("agent_check_fail_rate"), "decisions": dec,
            "unedited_share": round(dec["unedited"] / dec["n"], 4) if dec["n"] else None, "unedited_floor": semantic.threshold("agent_unedited_share"),
            "quick_seconds": quick, "guard_flags_today": guard, "tokens_today": int(tokens), "token_cap": semantic.threshold("agent_daily_token_cap")}


def summary() -> dict:
    with tx() as c:
        approvals = one(c, "SELECT count(*) AS n FROM wf.approval_requests WHERE state = 'pending'")["n"]
    from . import dispatch
    return {"field_precision": dispatch.field_precision(), "live_precision": live_precision(), "abstention": abstention(), "drift": drift(), "review_behaviour": review_behaviour(),
            "agents": agents(), "incidents": incident_register.counts(), "pending_approvals": approvals, "checks": statuses(),
            "scheduler": _scheduler()}


BREAKER = "system (circuit breaker)"


def statuses() -> list:
    """Each sensor that opens an incident (the monitoring checks): what it measures, its limits now, last result, since when it passes, and the
    incident it opened (state, assignee). The sensors themselves are configuration (Sensors page); this only reads them."""
    from . import sensors
    with tx() as c:
        got = {r["key"]: r for r in rows(c, "SELECT s.key, s.ok, s.measured, s.thresholds, s.incident_id, "
                                            "to_char(s.last_run AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS last_utc, "
                                            "to_char(s.passing_since AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS passing_since_utc, "
                                            "i.state AS incident_state, i.assignee AS incident_assignee, i.title AS incident_title, i.severity AS incident_severity "
                                            "FROM gov.check_status s LEFT JOIN gov.incidents i ON i.id = s.incident_id")}
    out = []
    for sn in sensors.current():
        if sn["action"] != "incident":
            continue
        g = got.get(sn["id"], {})
        out.append({"key": sn["id"], "label": sn["name"], "what": sn["description"], "enabled": sn["enabled"], "category": sn["category"],
                    "component": sn["component"], "ok": g.get("ok"), "measured": g.get("measured"), "last_utc": g.get("last_utc"),
                    "passing_since_utc": g.get("passing_since_utc"), "incident_id": g.get("incident_id"), "incident_state": g.get("incident_state"),
                    "incident_assignee": g.get("incident_assignee"), "incident_title": g.get("incident_title"), "incident_severity": g.get("incident_severity"),
                    "thresholds": [{"key": t, "value": semantic.threshold(t)} for t in (g.get("thresholds") or [])]})
    return out


def _breaker(actor: str) -> list:
    """An agent whose own recent drafts fail the checks more often than the floor is suspended at once (resuming needs two administrators)."""
    window, floor = int(semantic.threshold("agent_check_window")), semantic.threshold("agent_check_fail_rate")
    from . import decisions, notify
    hit = []
    with tx() as c:
        for a in rows(c, "SELECT key, resumed_at FROM agt.agents WHERE NOT suspended ORDER BY key"):
            # only the drafts since the last resume: the ones that tripped the breaker were weighed already, by the people who resumed it
            rs = rows(c, "SELECT state FROM agt.runs WHERE agent_key = :k AND purpose = 'use' AND state IN ('completed', 'checks_failed') "
                         "AND started_at > COALESCE(CAST(:since AS timestamptz), '-infinity') ORDER BY id DESC LIMIT :w", k=a["key"], since=a["resumed_at"], w=window)
            failed = sum(r["state"] == "checks_failed" for r in rs)
            if len(rs) >= 5 and failed / len(rs) > floor:
                reason = f"{failed} of its last {len(rs)} drafts failed the checks (floor {floor:.0%})"
                run(c, "UPDATE agt.agents SET suspended = true, suspended_by = :b, suspended_at = now(), suspend_reason = :r WHERE key = :k AND NOT suspended",
                    b=BREAKER, r=reason, k=a["key"])
                hit.append((a["key"], reason))
    for key, reason in hit:
        audit.log("agent_suspended", BREAKER, agent=key, reason=reason, automatic=True)
        decisions.record("agent", f"Agent {key} suspended by its circuit breaker", reason, BREAKER, None, None, {"agent": key, "automatic": True})
        notify.emit("agent_auto_suspended", "high", None, f"Agent {key} suspended automatically", f"The circuit breaker suspended {key}: {reason}.",
                    ["Resuming it needs two administrators (Agents)."], "agents", {"agent": key}, dedup=f"brk:{key}:{reason}")
    return [k for k, _ in hit]


def _incident_text(s: dict, r: dict, t: dict):
    """The wording of an incident a sensor opens, for the measures the monitoring checks have always used; None means the sensor's own summary."""
    e = t.get("evidence") or {}
    src = s["source"]
    if src == "live_precision" and not t.get("segment"):
        return (f"Live precision {t['measured']:.0%} is below the floor of {t['limit']:.0%}",
                f"Of the last {e.get('decided')} decided alerts, {e.get('confirmed')} were confirmed, {e.get('dismissed')} dismissed and {e.get('retracted')} "
                "retracted. Re-check the approved model on recent events before more alerts are issued.")
    if src == "unusual_upload_share":
        cur, prev = e.get("last_30_days") or {}, e.get("previous_30_days") or {}
        return ("More uploaded images are unlike the training images",
                f"Unusual uploads: {cur.get('unusual')} of {cur.get('n')} in the last 30 days, against {prev.get('unusual')} of {prev.get('n')} in the 30 days before.")
    if src == "quick_confirmation_share":
        return ("Many confirmations look like rubber stamps",
                f"{e.get('flagged')} of {e.get('measured')} measured confirmations were decided in under {e.get('seconds'):g} s or without opening the evidence.")
    if src == "agent_check_fail_rate":
        return (f"Agent drafts fail their checks too often ({t['measured']:.0%})",
                f"{e.get('checks_failed')} of the last {e.get('runs')} agent runs produced drafts whose numbers or rules did not pass the checks. "
                "Re-evaluate the agents' current versions before more drafts are used.")
    if src == "agent_unedited_share":
        return ("Agent drafts are accepted without edits most of the time",
                f"{e.get('unedited')} of the last {e.get('n')} agent outputs were accepted unedited and {e.get('quick')} quickly: possible over-reliance on the agents.")
    if src == "agent_injection_flags":
        return ("Text that looked like instructions to an AI agent was withheld",
                f"The guard model withheld {e.get('withheld_last_day')} untrusted text(s) in the last day before an agent saw them. Check where they came from "
                "(upload names, notes, reasons) on the Agent runs page.")
    if src == "agent_tokens_today":
        return ("The agents reached their daily token cap",
                f"{e.get('tokens_today')} tokens used today against a cap of {e.get('cap'):g}; agent runs are refused until tomorrow.")
    if src == "audit_chain_intact":
        return (f"Audit chain broken at entry {e.get('first_bad_line')}", "An entry of the audit log was changed or removed outside the application.")
    return None


def check(actor: str = ACTOR) -> list:
    """One pass of the sensors (gov.sensors, configured on the Sensors page): every trip records a risk signal; a sensor whose action is "incident"
    also raises one incident per problem (a second run adds a note to the open one). Then: resolve the low and medium incidents of sensors that have
    passed long enough, suspend agents whose drafts keep failing, and start the risk identifier on new signals (the investigator starts
    on each new incident as it is opened, in incident_register) (each as its configuration in the agent registry says). Returns what was raised or noted."""
    from . import agent_gateway, sensors
    res = sensors.run_all(actor, _incident_text)
    raised = res["incidents"]
    if any(sn["source"] == "agent_check_fail_rate" and sn["id"] in res["tripped"] for sn in sensors.current(enabled_only=True)):
        _breaker(actor)
    days = semantic.threshold("auto_resolve_days")
    for key in res["settled"]:
        incident_register.auto_resolve(key, days, actor)
    agent_gateway.wake_on_signals()                        # the risk identifier, when its configuration wakes it on new signals
    return raised


def _scheduler() -> dict:
    from . import notify
    st = notify.scheduler_state() if hasattr(notify, "scheduler_state") else {}
    return {"interval_s": semantic.threshold("scheduler_interval_s"), **st}
