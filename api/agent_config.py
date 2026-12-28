"""What each agent does, configured in the agent registry (agt.agent_config, one row per version, never edited).

  skills_on   which of the agent's skills (from its signed card) may run; a skill switched off is refused by the gateway
  wake        what starts the agent without a person: the incident investigator on a new incident; the risk identifier when new risk signals
              arrive (at most once per interval, from a minimum severity) and after an approved change of the kinds listed
  limits      tool calls and seconds per run; never higher than the released version's own limits (raising them is a new version, released
              by two administrators)

A change is an approval request (agent_config) that a second administrator decides; the approval writes a decision-log entry. Changing the prompt,
tools, output schema or card is not configuration: it makes a new version that must pass its evaluation and be released again.
"""
import json
import time

from ..db.engine import one, rows, run, tx, using

SEVERITIES = ("low", "medium", "high", "serious")
CHANGE_KINDS = ("model_approval", "threshold_change", "role_permissions", "sensor_change", "framework_change", "agent_version", "agent_config", "control_change")
WAKE = {
    "incident_investigator": {"on_incident": bool},
    "risk_identifier": {"on_signals": bool, "min_signals": int, "interval_minutes": int, "min_severity": str, "on_change": list},
    "compliance_analyst": {"on_change": list, "on_gap": bool},
}
_cache: dict = {"at": 0.0, "rows": {}}


class ConfigError(ValueError):
    pass


def _agent(key: str):
    from . import agent_gateway
    try:
        return agent_gateway._agent(key)
    except agent_gateway.AgentError:
        raise KeyError(key) from None


def invalidate() -> None:
    _cache["at"] = 0.0


def current(key: str) -> dict:
    """The configuration in force (cached for 30 s). An agent with no row runs with every skill on, no wake-ups and its own limits."""
    if time.monotonic() - _cache["at"] > 30:
        with tx() as c:
            _cache["rows"] = {r["agent_key"]: r for r in rows(c, "SELECT agent_key, version, config, set_by, approved_by, decision_ref, reason, "
                                                                 "to_char(set_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS set_utc FROM agt.agent_config_current")}
        _cache["at"] = time.monotonic()
    r = _cache["rows"].get(key)
    if not r:
        a = _agent(key)
        return {"agent_key": key, "version": 0, "config": {"skills_on": [s["id"] for s in a.skills], "wake": {}, "limits": {}}}
    return {**r, "config": r["config"] if isinstance(r["config"], dict) else json.loads(r["config"])}


def config(key: str) -> dict:
    return current(key)["config"]


def skill_on(key: str, skill: str) -> bool:
    return skill in (config(key).get("skills_on") or [])


def wake(key: str) -> dict:
    return config(key).get("wake") or {}


def history(key: str) -> list:
    with tx() as c:
        return rows(c, "SELECT version, config, set_by, approved_by, decision_ref, reason, to_char(set_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS set_utc "
                       "FROM agt.agent_config WHERE agent_key = :k ORDER BY version DESC", k=key)


def describe(key: str) -> dict:
    """What the configuration panel shows: the configuration, the skills on the card, the limits it may not exceed, what may wake it, and history."""
    a = _agent(key)
    from . import approvals
    with tx() as c:
        pending = one(c, "SELECT id, requested_by, payload, to_char(requested_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS requested_utc "
                         "FROM wf.approval_requests WHERE kind = 'agent_config' AND subject = :k AND state = 'pending' ORDER BY id DESC LIMIT 1", k=key)
    return {"agent": key, "current": current(key), "skills": [{"id": s["id"], "name": s["name"], "description": s["description"]} for s in a.skills],
            "max_limits": {"max_tool_calls": a.max_tool_calls, "max_seconds": a.max_seconds}, "wake_options": {k: t.__name__ for k, t in WAKE.get(key, {}).items()},
            "change_kinds": list(CHANGE_KINDS), "severities": list(SEVERITIES), "history": history(key), "pending": pending,
            "approvers": len(approvals.eligible("agent_config"))}


def validate(key: str, body: dict) -> dict:
    a = _agent(key)
    if not isinstance(body, dict):
        raise ConfigError("the configuration is an object with skills_on, wake and limits")
    ids = [s["id"] for s in a.skills]
    on = body.get("skills_on")
    if not isinstance(on, list) or any(x not in ids for x in on):
        raise ConfigError(f"skills_on lists skills of this agent: {', '.join(ids)}")
    wake_in = body.get("wake") or {}
    allowed = WAKE.get(key, {})
    unknown = [k for k in wake_in if k not in allowed]
    if unknown:
        raise ConfigError(f"{key} cannot be woken by {', '.join(unknown)}" + (f"; it can be woken by {', '.join(allowed)}" if allowed else "; only a person starts it"))
    w = {}
    for k, t in allowed.items():
        if k not in wake_in:
            continue
        v = wake_in[k]
        if t is bool:
            w[k] = bool(v)
        elif t is int:
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ConfigError(f"{k} is a whole number") from None
            lo, hi = {"min_signals": (1, 50), "interval_minutes": (10, 1440)}[k]
            if not lo <= v <= hi:
                raise ConfigError(f"{k} is {lo} to {hi}")
            w[k] = v
        elif k == "min_severity":
            if v not in SEVERITIES:
                raise ConfigError(f"min_severity is one of {', '.join(SEVERITIES)}")
            w[k] = v
        elif k == "on_change":
            if not isinstance(v, list) or any(x not in CHANGE_KINDS for x in v):
                raise ConfigError(f"on_change lists approval kinds: {', '.join(CHANGE_KINDS)}")
            w[k] = sorted(set(v))
    lim_in = body.get("limits") or {}
    lim = {}
    for k, cap in (("max_tool_calls", a.max_tool_calls), ("max_seconds", a.max_seconds)):
        if lim_in.get(k) in (None, ""):
            continue
        try:
            v = int(lim_in[k])
        except (TypeError, ValueError):
            raise ConfigError(f"{k} is a whole number") from None
        if not 1 <= v <= cap:
            raise ConfigError(f"{k} is 1 to {cap} (the released version's limit; raising it needs a new version)")
        lim[k] = v
    return {"skills_on": [x for x in ids if x in on], "wake": w, "limits": lim}


def apply(key: str, body: dict, by: str, approved_by: str | None, decision_ref: str, reason: str, c=None) -> dict:
    cfg = validate(key, body)
    with using(c) as conn:
        prev = one(conn, "SELECT max(version) AS v FROM agt.agent_config WHERE agent_key = :k", k=key)
        v = int(prev["v"] or 0) + 1
        run(conn, "INSERT INTO agt.agent_config (agent_key, version, config, set_by, approved_by, decision_ref, reason) "
                  "VALUES (:k, :v, CAST(:c AS jsonb), :b, :a, :d, :r)", k=key, v=v, c=json.dumps(cfg), b=by, a=approved_by, d=decision_ref, r=reason)
    invalidate()
    return {"agent": key, "version": v, "config": cfg}


def diff(old: dict, new: dict) -> list:
    out = []
    a, b = set(old.get("skills_on") or []), set(new.get("skills_on") or [])
    out += [f"skill {s} switched on" for s in sorted(b - a)] + [f"skill {s} switched off" for s in sorted(a - b)]
    for part in ("wake", "limits"):
        o, n = old.get(part) or {}, new.get(part) or {}
        for k in sorted(set(o) | set(n)):
            if o.get(k) != n.get(k):
                out.append(f"{part} {k}: {o.get(k, 'not set')} → {n.get(k, 'not set')}")
    return out


def propose(key: str, body: dict, reason: str, user: dict) -> dict:
    from . import approvals
    if len((reason or "").strip()) < 10:
        raise ConfigError("give the reason (at least 10 characters)")
    cfg = validate(key, body)
    changes = diff(config(key), cfg)
    if not changes:
        raise ConfigError("nothing changes")
    return approvals.submit("agent_config", key, {"agent": key, "config": cfg, "changes": changes, "reason": reason.strip()}, user)
