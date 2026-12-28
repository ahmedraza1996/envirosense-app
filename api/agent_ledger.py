"""The agent run ledger (schema agt): runs, steps, claims and the person's decision on each output.

Rows of steps, claims and decisions are never changed (database triggers); a run changes only while it is running. Each step carries the SHA-256 of
its content, and a finished run carries the SHA-256 over all its steps, which also goes into the hash-chained audit log, so a step changed later breaks
the check. Tool-call steps are written by the tool server, never by an agent, so the evidence an agent's claims rest on is recorded independently.
"""
import hashlib
import json

from ..db import semantic
from ..db.engine import one, rows, run, tx
from ..agents.common.llm import canonical

_STAMP = "YYYY-MM-DD HH24:MI:SS"
ACTIVE = ("submitted", "working")
ENDED = ("completed", "checks_failed", "failed", "rejected", "canceled")


def step_sha(run_id: int, kind: str, source: str, name: str, inp, out, ok: bool, error: str | None) -> str:
    return hashlib.sha256(canonical({"run": run_id, "kind": kind, "source": source, "name": name, "input": inp, "output": out, "ok": ok,
                                     "error": error}).encode()).hexdigest()


def add_step(run_id: int, kind: str, source: str, name: str, inp, out, ok: bool = True, error: str | None = None, ms: int | None = None,
             prompt_tokens: int | None = None, completion_tokens: int | None = None) -> int:
    inp = json.loads(canonical(inp if inp is not None else {}))
    out = json.loads(canonical(out)) if out is not None else None
    sha = step_sha(run_id, kind, source, name, inp, out, ok, error)
    with tx() as c:
        sid = one(c, "INSERT INTO agt.steps (run_id, kind, source, name, input, output, ok, error, ms, prompt_tokens, completion_tokens, sha256) "
                     "VALUES (:r, :k, :s, :n, CAST(:i AS jsonb), CAST(:o AS jsonb), :ok, :e, :ms, :pt, :ct, :h) RETURNING id",
                  r=run_id, k=kind, s=source, n=name, i=json.dumps(inp), o=json.dumps(out) if out is not None else None, ok=ok, e=error, ms=ms,
                  pt=prompt_tokens, ct=completion_tokens, h=sha)["id"]
        if kind == "tool_call":
            run(c, "UPDATE agt.runs SET tool_calls = tool_calls + 1 WHERE id = :r AND state IN ('submitted', 'working')", r=run_id)
    return sid


def steps(run_id: int) -> list:
    with tx() as c:
        return rows(c, f"SELECT id, kind, source, name, input, output, ok, error, ms, prompt_tokens, completion_tokens, sha256, "
                       f"to_char(at AT TIME ZONE 'UTC', '{_STAMP}') AS utc FROM agt.steps WHERE run_id = :r ORDER BY id", r=run_id)


def steps_digest(run_id: int) -> str:
    """SHA-256 over the hashes of all the run's steps, in order; recomputed from the stored content by verify_steps."""
    h = hashlib.sha256()
    for s in steps(run_id):
        h.update(s["sha256"].encode())
    return h.hexdigest()


def verify_steps(run_id: int) -> dict:
    """Recompute every step's hash from its stored content: a step edited outside the application no longer matches."""
    def holds(s: dict) -> bool:
        content = (s["kind"], s["source"], s["name"], s["input"], s["output"], s["ok"], s["error"])
        # Delegated runs recorded before 28 December 2026 were hashed with the run id as a decimal (110.0), as it came back over A2A. The
        # content is bound either way, so a changed step still fails; only that one spelling of the run id is also accepted.
        return step_sha(run_id, *content) == s["sha256"] or step_sha(float(run_id), *content) == s["sha256"]
    bad = [s["id"] for s in steps(run_id) if not holds(s)]
    return {"ok": not bad, "bad_steps": bad}


def get_run(run_id: int) -> dict | None:
    with tx() as c:
        return one(c, f"SELECT r.*, to_char(r.started_at AT TIME ZONE 'UTC', '{_STAMP}') AS started_utc, "
                      f"to_char(r.finished_at AT TIME ZONE 'UTC', '{_STAMP}') AS finished_utc, a.label AS agent_label, v.version, v.model AS version_model, "
                      f"v.status AS version_status FROM agt.runs r JOIN agt.agents a ON a.key = r.agent_key JOIN agt.agent_versions v ON v.id = r.version_id "
                      f"WHERE r.id = :i", i=run_id)


def run_by_task(task_id: str) -> dict | None:
    with tx() as c:
        return one(c, "SELECT * FROM agt.runs WHERE task_id = :t", t=task_id)


def allowed_tools(agent: str, run_id: int | None = None) -> set:
    """The tools a run may call: those of the definition its version runs (agt.agent_specs), else the agent's registered tools (agt.agent_tools).
    Only read-only tools can be given in a definition; a note-writing tool stays with the agent it was made for."""
    with tx() as c:
        if run_id is not None:
            spec = one(c, "SELECT s.tools FROM agt.runs r JOIN agt.agent_versions v ON v.id = r.version_id "
                          "JOIN agt.agent_specs s ON s.agent_key = v.agent_key AND s.rev = v.spec_rev WHERE r.id = :r", r=run_id)
            if spec:
                read = {x["name"] for x in rows(c, "SELECT name FROM agt.tools WHERE effect = 'read'")}
                own = {x["tool_name"] for x in rows(c, "SELECT tool_name FROM agt.agent_tools WHERE agent_key = :a", a=agent)}
                return {t for t in spec["tools"] if t in read or t in own}
        return {r["tool_name"] for r in rows(c, "SELECT tool_name FROM agt.agent_tools WHERE agent_key = :a", a=agent)}


def agent_row(agent: str) -> dict | None:
    with tx() as c:
        return one(c, "SELECT * FROM agt.agents WHERE key = :a", a=agent)


def tokens_today() -> int:
    with tx() as c:
        return int(one(c, "SELECT COALESCE(sum(prompt_tokens + completion_tokens), 0) AS n FROM agt.runs WHERE started_at > date_trunc('day', now())")["n"])


def may_run(agent: str) -> str | None:
    """Why an agent may not run now, or None."""
    if semantic.threshold("agents_enabled") < 0.5:
        return "agents are switched off (threshold agents_enabled)"
    a = agent_row(agent)
    if a is None:
        return f"unknown agent {agent}"
    if a["suspended"]:
        return f"{a['label']} is suspended: {a['suspend_reason']}"
    if tokens_today() >= semantic.threshold("agent_daily_token_cap"):
        return "the agents' daily token cap is reached"
    return None
