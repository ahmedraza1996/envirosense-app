"""Agent definitions (agt.agent_specs): what an agent is called, what it is for, its prompt, the read-only tools it may call and its limits.

A definition is written by a person and approved by a second administrator (approval kinds agent_spec and agent_create); every revision is kept.
Revision 1 of a built-in agent is the text in the code, written during development with an AI assistant: it is recorded as that, so the pages say
so until a person adopts or rewrites it.

A new definition does not change what runs: it becomes a new candidate version (agent_gateway.sync_version), which must pass its evaluation and be
released by two administrators. Until then the released version keeps running with the definition it was released with. The agent services read
the released definition of each agent from runs/app/agent_specs/<key>.json (written here) for the Agent Card they publish; a task carries the
definition it must run with.
"""
import json
import re
from pathlib import Path

from ..db.engine import one, rows, tx

SPEC_DIR = Path(__file__).resolve().parents[2] / "runs" / "app" / "agent_specs"
AI_AUTHOR = "development team (drafted with an AI assistant)"
KEY = re.compile(r"^[a-z][a-z_]{2,40}$")
LIMITS = {"max_tool_calls": (1, 20), "max_seconds": (30, 600)}
ASK_PERMISSIONS = ("view", "approve", "export", "audit", "risk_manage", "incident_manage", "agent_manage", "admin_users")
_STAMP = "YYYY-MM-DD HH24:MI"


class SpecError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def _code_agent(key: str):
    from ..agents.serve import AGENTS, agent
    return agent(key) if key in AGENTS else None


def _shape(r: dict | None) -> dict | None:
    if not r:
        return None
    d = dict(r)
    for k in ("limits", "extra"):
        if isinstance(d.get(k), str):
            d[k] = json.loads(d[k])
    d["tools"] = list(d.get("tools") or [])
    return d


def _select(c, where: str, **kw):
    return rows(c, "SELECT agent_key, rev, label, description, prompt, tools, limits, extra, authored_by, ai_drafted, approved_by, request_id, reason, "
                   f"to_char(created_at AT TIME ZONE 'UTC', '{_STAMP}') AS created_utc FROM agt.agent_specs WHERE {where} ORDER BY rev DESC", **kw)


def seed(key: str) -> None:
    """Revision 1 of a built-in agent, from the code, if there is none yet."""
    a = _code_agent(key)
    if a is None:
        return
    with tx() as c:
        if one(c, "SELECT 1 AS x FROM agt.agent_specs WHERE agent_key = :k", k=key):
            return
        c.execute(__import__("sqlalchemy").text(
            "INSERT INTO agt.agent_specs (agent_key, rev, label, description, prompt, tools, limits, authored_by, ai_drafted, reason) "
            "VALUES (:k, 1, :l, :d, :p, :t, CAST(:lim AS jsonb), :by, true, :r) ON CONFLICT DO NOTHING"),
            dict(k=key, l=a.label, d=a.description, p=a.system_prompt(), t=list(a.tools),
                 lim=json.dumps({"max_tool_calls": a.max_tool_calls, "max_seconds": a.max_seconds}), by=AI_AUTHOR,
                 r="The definition in the code when the studio was introduced; written during development with an AI assistant, not yet adopted by a person"))


def current(key: str) -> dict | None:
    seed(key)
    with tx() as c:
        got = _select(c, "agent_key = :k", k=key)
    return _shape(got[0]) if got else None


def at(key: str, rev: int | None) -> dict | None:
    if rev is None:
        return _rev1_or_current(key)
    seed(key)
    with tx() as c:
        got = _select(c, "agent_key = :k AND rev = :r", k=key, r=rev)
    return _shape(got[0]) if got else None


def _rev1_or_current(key: str) -> dict | None:
    """A version recorded before definitions existed ran the code's text: revision 1."""
    seed(key)
    with tx() as c:
        got = _select(c, "agent_key = :k AND rev = 1", k=key) or _select(c, "agent_key = :k", k=key)
    return _shape(got[-1]) if got else None


def history(key: str) -> list:
    seed(key)
    with tx() as c:
        return [_shape(r) for r in _select(c, "agent_key = :k", k=key)]


def released(key: str) -> dict | None:
    """The definition of the released version (or revision 1 if the released version predates definitions)."""
    with tx() as c:
        v = one(c, "SELECT spec_rev FROM agt.agent_versions WHERE agent_key = :k AND status = 'approved'", k=key)
    if not v:
        return None
    return at(key, v["spec_rev"])


def as_run_spec(s: dict) -> dict:
    """What a task carries to the agent service."""
    return {"rev": s["rev"], "label": s["label"], "description": s["description"], "prompt": s["prompt"], "tools": s["tools"], "limits": s["limits"],
            "extra": s.get("extra") or {}}


def write_file(key: str) -> None:
    """runs/app/agent_specs/<key>.json: the released definition (for the published Agent Card) and the newest one."""
    SPEC_DIR.mkdir(parents=True, exist_ok=True)
    with tx() as c:
        a = one(c, "SELECT key, kind, ask_permission FROM agt.agents WHERE key = :k", k=key)
    rel, cur = released(key), current(key)
    body = {"agent": key, "kind": a["kind"] if a else "built_in", "released": as_run_spec(rel) if rel else None,
            "current": as_run_spec(cur) if cur else None}
    tmp = SPEC_DIR / f".{key}.json.tmp"
    tmp.write_text(json.dumps(body, indent=1))
    tmp.replace(SPEC_DIR / f"{key}.json")


def write_all() -> None:
    with tx() as c:
        keys = [r["key"] for r in rows(c, "SELECT key FROM agt.agents ORDER BY key")]
    for k in keys:
        write_file(k)


# ---- the tool catalogue and validation ----------------------------------------------------------------------------

def tool_catalogue() -> list:
    """The tools an agent can be given: every read-only tool the tool server offers (a note-writing tool stays with the agent it was made for)."""
    with tx() as c:
        return rows(c, "SELECT name, description FROM agt.tools WHERE effect = 'read' ORDER BY name")


def _clean(body: dict, template: bool) -> dict:
    label = " ".join(str(body.get("label") or "").split())
    desc = " ".join(str(body.get("description") or "").split())
    prompt = str(body.get("prompt") or "").replace("\r\n", "\n")   # kept as written: adopting the same text must not make a new version
    if not 3 <= len(label) <= 60:
        raise SpecError("the name needs 3 to 60 characters")
    if not 20 <= len(desc) <= 600:
        raise SpecError("the description needs 20 to 600 characters: what the agent is for, who uses its drafts")
    if len(prompt.strip()) < 50:
        raise SpecError("the prompt needs at least 50 characters")
    if len(prompt) > 20000:
        raise SpecError("the prompt is longer than 20,000 characters")
    tools = sorted({str(t) for t in body.get("tools") or []})
    if not tools:
        raise SpecError("give the agent at least one tool: it can only read the records through its tools")
    readable = {t["name"] for t in tool_catalogue()}
    bad = [t for t in tools if t not in readable]
    if bad and template:
        raise SpecError(f"not a read-only tool of the tool server: {', '.join(bad)}")
    limits = {}
    for k, (lo, hi) in LIMITS.items():
        v = (body.get("limits") or {}).get(k)
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise SpecError(f"{k} must be a whole number from {lo} to {hi}") from None
        if not lo <= v <= hi:
            raise SpecError(f"{k} must be from {lo} to {hi}")
        limits[k] = v
    return {"label": label, "description": desc, "prompt": prompt, "tools": tools, "limits": limits}


def _diff(old: dict, new: dict) -> list:
    out = []
    for k, name in (("label", "name"), ("description", "description"), ("prompt", "prompt"), ("tools", "tools"), ("limits", "limits")):
        if old.get(k) != new.get(k):
            if k == "tools":
                add, rem = sorted(set(new["tools"]) - set(old["tools"])), sorted(set(old["tools"]) - set(new["tools"]))
                out.append("tools" + (f" +{', +'.join(add)}" if add else "") + (f" -{', -'.join(rem)}" if rem else ""))
            elif k == "limits":
                out.append("limits " + ", ".join(f"{x} {old[k].get(x)}→{new[k].get(x)}" for x in new[k] if old[k].get(x) != new[k].get(x)))
            else:
                out.append(f"{name} rewritten")
    return out


def _agent_row(key: str) -> dict | None:
    with tx() as c:
        return one(c, "SELECT key, label, kind, ask_permission, created_by FROM agt.agents WHERE key = :k", k=key)


def propose_change(key: str, body: dict, reason: str, user: dict) -> dict:
    """File a new definition for an agent. "Adopt" (the same text, filed by a person) is a change too: it takes the text off 'drafted with an AI
    assistant' and puts the person's name on it."""
    from . import approvals
    a = _agent_row(key)
    if not a:
        raise SpecError(f"unknown agent {key}", 404)
    if len((reason or "").strip()) < 10:
        raise SpecError("give the reason (at least 10 characters)")
    old = current(key)
    new = _clean(body, a["kind"] == "template")
    if a["kind"] == "built_in":
        code = _code_agent(key)
        if code is not None and set(new["tools"]) - set(code.tools) - {t["name"] for t in tool_catalogue()}:
            raise SpecError("a tool that is not read-only can only stay with the agent it was made for")
    if a["kind"] == "template":
        new["extra"] = _practice(body, (old or {}).get("extra") or {})
    changes = _diff(old or {}, new) if old else ["first definition"]
    if a["kind"] == "template" and (old or {}).get("extra") != new.get("extra"):
        changes.append("practice questions or pass mark")
    adopting = not changes and old and old["ai_drafted"]
    if not changes and not adopting:
        raise SpecError("nothing changes")
    return approvals.submit("agent_spec", key, {"agent": key, "spec": new, "changes": changes or ["adopted as written by a person"],
                                                 "reason": reason.strip()}, user)


def _practice(body: dict, old_extra: dict) -> dict:
    qs = [" ".join(str(q).split()) for q in (body.get("practice") or old_extra.get("practice") or []) if str(q).strip()]
    if not 3 <= len(qs) <= 10:
        raise SpecError("give 3 to 10 practice questions: the evaluation asks each one before the agent can be released")
    if any(len(q) < 10 for q in qs):
        raise SpecError("each practice question needs at least 10 characters")
    try:
        mark = float(body.get("pass_mark", old_extra.get("pass_mark", 0.8)))
    except (TypeError, ValueError):
        raise SpecError("the pass mark is a share from 0.6 to 1") from None
    if not 0.6 <= mark <= 1:
        raise SpecError("the pass mark is a share from 0.6 to 1")
    return {"practice": qs, "pass_mark": round(mark, 2)}


def propose_new(body: dict, reason: str, user: dict) -> dict:
    from . import approvals
    key = str(body.get("key") or "").strip()
    if not KEY.match(key):
        raise SpecError("the key is 3 to 41 lower-case letters or underscores, starting with a letter (for example flood_briefer)")
    if _agent_row(key) or _code_agent(key):
        raise SpecError(f"an agent {key} already exists", 409)
    perm = str(body.get("ask_permission") or "")
    if perm not in ASK_PERMISSIONS:
        raise SpecError(f"who may ask it: one of {', '.join(ASK_PERMISSIONS)}")
    if len((reason or "").strip()) < 10:
        raise SpecError("give the reason (at least 10 characters)")
    spec = _clean(body, True)
    spec["extra"] = _practice(body, {})
    return approvals.submit("agent_create", key, {"agent": key, "spec": spec, "ask_permission": perm, "reason": reason.strip()}, user)


# ---- applying an approved request (inside the approval's transaction) ----------------------------------------------

def apply(kind: str, key: str, payload: dict, requester: str, approver_label: str, rid: int | None, c) -> dict:
    import sqlalchemy as sa
    spec = payload["spec"]
    if kind == "agent_create":
        if c.execute(sa.text("SELECT 1 FROM agt.agents WHERE key = :k"), dict(k=key)).first():
            raise SpecError(f"an agent {key} already exists", 409)
        c.execute(sa.text("INSERT INTO agt.agents (key, label, description, port, kind, ask_permission, created_by) VALUES "
                          "(:k, :l, :d, NULL, 'template', :p, :by)"), dict(k=key, l=spec["label"], d=spec["description"], p=payload["ask_permission"], by=requester))
        rev = 1
    else:
        top = c.execute(sa.text("SELECT max(rev) FROM agt.agent_specs WHERE agent_key = :k"), dict(k=key)).scalar()
        rev = (top or 1) + 1 if top else 2
        if not top:                       # revision 1 (the code's text) is written first so the history is complete
            a = _code_agent(key)
            if a is not None:
                c.execute(sa.text("INSERT INTO agt.agent_specs (agent_key, rev, label, description, prompt, tools, limits, authored_by, ai_drafted, reason) "
                                  "VALUES (:k, 1, :l, :d, :p, :t, CAST(:lim AS jsonb), :by, true, 'The definition in the code')"),
                          dict(k=key, l=a.label, d=a.description, p=a.system_prompt(), t=list(a.tools),
                               lim=json.dumps({"max_tool_calls": a.max_tool_calls, "max_seconds": a.max_seconds}), by=AI_AUTHOR))
        c.execute(sa.text("UPDATE agt.agents SET label = :l, description = :d WHERE key = :k"), dict(l=spec["label"], d=spec["description"], k=key))
    approver = approver_label.split(" (")[0] if approver_label else None
    c.execute(sa.text("INSERT INTO agt.agent_specs (agent_key, rev, label, description, prompt, tools, limits, extra, authored_by, ai_drafted, "
                      "approved_by, request_id, reason) VALUES (:k, :r, :l, :d, :p, :t, CAST(:lim AS jsonb), CAST(:x AS jsonb), :by, false, :ap, :rid, :why)"),
              dict(k=key, r=rev, l=spec["label"], d=spec["description"], p=spec["prompt"], t=spec["tools"], lim=json.dumps(spec["limits"]),
                   x=json.dumps(spec.get("extra") or {}), by=requester, ap=approver or requester, rid=rid, why=payload["reason"]))
    return {"agent": key, "rev": rev, "what": "; ".join(payload.get("changes") or ["new agent"])}


def after(kind: str, key: str, payload: dict, requester: str, approver: str, outcome: dict) -> None:
    """Once committed: the new candidate version is registered and the agent services see the definitions."""
    from . import agent_gateway
    try:
        agent_gateway.sync_version(key)
    except Exception:  # noqa: BLE001  registering the candidate is retried on the next registry view
        pass
    write_file(key)


# ---- the governance card of a template agent ----------------------------------------------------------------------

def governance_card(key: str) -> str | None:
    a = _agent_row(key)
    s = current(key)
    if not a or not s or a["kind"] != "template":
        return None
    x = s.get("extra") or {}
    tools = ", ".join(f"`{t}`" for t in s["tools"])
    return "\n".join([
        f"# Agent card: {s['label']} (definition {s['rev']})", "",
        f"Made from the EnviroSense agent template. Defined by {s['authored_by']}; approved by {s.get('approved_by') or '–'}.", "",
        "| | |", "| --- | --- |",
        f"| **Purpose** | {s['description']} |",
        f"| **Who starts it** | A person holding the permission `{a['ask_permission']}`, from the agent's window on the Agents page. It never starts by itself. |",
        "| **Who decides** | The person who asked accepts, edits or rejects the draft. Nothing it writes takes effect by itself. |",
        "| **Output** | A titled draft in short sections; every number cites the tool result it comes from. |",
        f"| **Tools (read-only)** | {tools} |",
        "| **Cannot** | Write to any record, change any setting, start another agent, or name a person. |",
        f"| **Limits** | {s['limits'].get('max_tool_calls')} tool calls, {s['limits'].get('max_seconds')} s per run. |", "",
        "## Checks",
        "Every number checked against the tool results of its own run; no person named; at least one tool read; a draft refused twice is not shown.", "",
        "## Evaluation",
        f"{len(x.get('practice') or [])} practice questions, written with the definition before any evaluation. The pass mark: at least "
        f"{round((x.get('pass_mark') or 0.8) * 100)}% of them answered with a draft that passes every check (criterion TA-1), and every one answered "
        "without an error (TA-2). Released only by two administrators.",
    ])
