"""Sensors: what EnviroSense watches for risk, as configuration (gov.sensors), and the engine that runs them.

Two layers, kept apart on purpose:

  the catalogue (this file)   what the platform can measure (MEASURES) and the audit events it can read (EVENTS), with the fields each offers.
                              Adding a new kind of measurement is a code change.
  the sensors (database)      which of those quantities or events count as a risk signal, in which component and A.R.I.S.E. category, against
                              which limit or baseline, how many cases are needed, and what a trip does. A risk owner adds, tunes or switches a sensor
                              off on the Sensors page; a second risk owner approves (approval kind sensor_change). Nothing here decides that.

A measure sensor compares a value with a fixed limit, with its own previous period, or (per segment, such as hazard type) with the rest of the
system. An event sensor matches audit-log entries (the hash-chained record every component writes) on their fields, optionally counting them per
group within a time window. A trip records a risk signal with its evidence (one open signal per sensor and segment); a sensor whose action is
"incident" also opens an incident, as the monitoring checks always did. The engine runs on every scheduler pass (monitoring.check).
"""
import json
import operator
import os
import re
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Callable

from ..db import semantic
from ..db.engine import one, rows, run, tx, using
from . import audit, risk_framework, service

ACTOR = "system (sensors)"
ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_KEEP = 20          # audit entries kept as evidence on one signal
BATCH = 500                 # audit entries one event sensor reads per pass


class SensorError(ValueError):
    pass


# ---- the catalogue: measures ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Measure:
    label: str
    component: str           # where it is usually measured (a suggestion for new sensors)
    unit: str                # share | count | tokens | flag | per_day
    what: str
    fn: Callable
    segments: tuple = ()     # segmentations it can report (for compare "rest")
    baseline: bool = False   # it reports a previous-period value (for compare "previous")
    window: bool = False     # it takes a window (number of recent cases)
    incident_kind: str = "other"
    ttl: int = 0             # seconds a reading is reused (slow probes: file hashes, network, GPU)


_slow: dict = {}


def _memo(ctx: dict, key: str, fn):
    if key not in ctx:
        ctx[key] = fn()
    return ctx[key]


def _pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


def _live_precision(p: dict, ctx: dict) -> dict:
    from . import monitoring
    window = int(p.get("window") or semantic.threshold("live_precision_window"))
    with tx() as c:
        pool = monitoring._precision(c, window)
    seg: dict = {"hazard": {}, "model": {}}
    for r in pool["rows"]:
        for name, key in (("hazard", r["hazard"]), ("model", r["model_id"])):
            s = seg[name].setdefault(str(key), {"num": 0, "den": 0})
            s["den"] += 1
            s["num"] += r["status"] == "confirmed"
    for name in seg:
        for s in seg[name].values():
            s.update(value=s["num"] / s["den"] if s["den"] else None, n=s["den"])
    return {"value": pool["precision"], "n": pool["decided"], "segments": seg,
            "evidence": {k: pool[k] for k in ("decided", "confirmed", "dismissed", "retracted")}, "window": window,
            "text": f"{_pct(pool['precision'])} of the last {pool['decided']} decided alerts confirmed"}


def _unusual_uploads(p: dict, ctx: dict) -> dict:
    from . import monitoring
    d = _memo(ctx, "drift", monitoring.drift)
    cur, prev = d["last_30_days"], d["previous_30_days"]
    return {"value": cur["share"], "n": cur["n"], "baseline": prev["share"], "evidence": {"last_30_days": cur, "previous_30_days": prev},
            "text": f"{_pct(cur['share'])} unusual in the last 30 days ({cur['n']} uploads), {_pct(prev['share'])} before"}


def _quick_confirmations(p: dict, ctx: dict) -> dict:
    from . import monitoring
    rb = _memo(ctx, "review", monitoring.review_behaviour)
    seg = {"reviewer": {r["actor"]: {"num": r["flagged"], "den": r["confirmations"], "n": r["confirmations"],
                                     "value": r["flagged"] / r["confirmations"] if r["confirmations"] else None} for r in rb["by_reviewer"]}}
    return {"value": rb["share_flagged"], "n": rb["measured"], "segments": seg,
            "evidence": {k: rb[k] for k in ("confirmations", "measured", "quick", "no_evidence", "flagged", "median_seconds", "seconds")},
            "text": f"{rb['flagged']} of {rb['measured']} measured confirmations decided in under {rb['seconds']:g} s or without opening the evidence"}


def _agents(ctx: dict) -> dict:
    from . import monitoring
    return _memo(ctx, "agents", monitoring.agents)


def _agent_fail_rate(p: dict, ctx: dict) -> dict:
    ag = _agents(ctx)
    return {"value": ag["fail_rate"], "n": ag["runs"], "evidence": {"runs": ag["runs"], "checks_failed": ag["checks_failed"]},
            "text": f"{ag['checks_failed']} of the last {ag['runs']} agent runs refused by the checks"}


def _agent_unedited(p: dict, ctx: dict) -> dict:
    ag = _agents(ctx)
    d = ag["decisions"]
    return {"value": ag["unedited_share"], "n": d["n"], "evidence": d,
            "text": f"{d['unedited']} of the last {d['n']} agent drafts accepted unedited, {d['quick']} in under {ag['quick_seconds']:g} s"}


def _agent_injection(p: dict, ctx: dict) -> dict:
    n = _agents(ctx)["guard_flags_today"]
    return {"value": float(n), "n": 1, "evidence": {"withheld_last_day": n}, "text": f"{n} untrusted text(s) withheld in the last day"}


def _agent_tokens(p: dict, ctx: dict) -> dict:
    ag = _agents(ctx)
    return {"value": float(ag["tokens_today"]), "n": 1, "evidence": {"tokens_today": ag["tokens_today"], "cap": ag["token_cap"]},
            "text": f"{ag['tokens_today']:,} tokens used today"}


def _audit_chain(p: dict, ctx: dict) -> dict:
    v = _memo(ctx, "chain", audit.verify)
    return {"value": 1.0 if v["ok"] else 0.0, "n": v["entries"], "evidence": v,
            "text": f"{v['entries']} entries verified" if v["ok"] else f"broken at entry {v['first_bad_line']}"}


def _abstention(p: dict, ctx: dict) -> dict:
    with tx() as c:
        rs = rows(c, "SELECT COALESCE(u.disaster_type, 'benchmark') AS hazard, count(*) AS den, count(*) FILTER (WHERE a.abstained) AS num "
                     "FROM core.assessments a LEFT JOIN ingest.uploads u ON u.id = a.upload_id WHERE a.created_at > now() - interval '30 days' GROUP BY 1")
    den, num = sum(r["den"] for r in rs), sum(r["num"] for r in rs)
    seg = {"hazard": {r["hazard"]: {"num": r["num"], "den": r["den"], "n": r["den"], "value": r["num"] / r["den"]} for r in rs if r["den"]}}
    return {"value": num / den if den else None, "n": den, "segments": seg, "evidence": {"assessments": den, "declined": num},
            "text": f"declined {num} of {den} assessments in the last 30 days"}


def _model_hash(p: dict, ctx: dict) -> dict:
    from . import compliance
    mid, m = compliance._approved()
    if not m:
        return {"value": None, "n": 0, "evidence": {}, "text": "no approved model is installed on this server"}
    status, text = compliance._approved_model_hash()
    return {"value": 1.0 if status == compliance.OK else 0.0, "n": 1, "evidence": {"model": mid, "check": text}, "text": text}


def _disk_free(p: dict, ctx: dict) -> dict:
    u = shutil.disk_usage(ROOT)
    return {"value": u.free / u.total, "n": 1, "evidence": {"free_gb": round(u.free / 1e9, 1), "total_gb": round(u.total / 1e9, 1)},
            "text": f"{u.free / u.total:.0%} free ({u.free / 1e9:.0f} of {u.total / 1e9:.0f} GB)"}


def _gpu_memory(p: dict, ctx: dict) -> dict:
    if not shutil.which("nvidia-smi"):
        return {"value": None, "n": 0, "evidence": {}, "text": "no GPU on this server"}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        gpus = [[float(x) for x in line.split(",")] for line in out.strip().splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"value": None, "n": 0, "evidence": {}, "text": "the GPU could not be read"}
    if not gpus:
        return {"value": None, "n": 0, "evidence": {}, "text": "no GPU reported"}
    worst = max(gpus, key=lambda g: g[1] / g[2] if g[2] else 0)
    share = worst[1] / worst[2] if worst[2] else 0.0
    return {"value": share, "n": len(gpus), "evidence": {"gpus": [{"index": int(g[0]), "used_mib": g[1], "total_mib": g[2]} for g in gpus]},
            "text": f"GPU {int(worst[0])} uses {share:.0%} of its memory"}


def _llm_reachable(p: dict, ctx: dict) -> dict:
    base = (os.environ.get("LLM_BASE_URL") or os.environ.get("GPUSTACK_BASE_URL") or "").rstrip("/")
    if not base:
        return {"value": None, "n": 0, "evidence": {}, "text": "no language-model server is configured"}
    url = base + ("/models" if base.endswith("/v1") else "/v1/models")
    req = urllib.request.Request(url)
    key = os.environ.get("LLM_API_KEY") or os.environ.get("GPUSTACK_API_KEY")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(req, timeout=3) as r:         # noqa: S310  the configured server, not user input
            ok = r.status < 500
    except Exception:  # noqa: BLE001  unreachable, refused or timed out
        ok = False
    return {"value": 1.0 if ok else 0.0, "n": 1, "evidence": {"answered": ok}, "text": "the server answers" if ok else "the server does not answer"}


def _exports(p: dict, ctx: dict) -> dict:
    with tx() as c:
        r = one(c, "SELECT count(*) FILTER (WHERE utc > now() - interval '1 day') AS day, "
                   "count(*) FILTER (WHERE utc <= now() - interval '1 day' AND utc > now() - interval '31 days') AS before FROM audit.log WHERE action = 'export'")
    base = r["before"] / 30.0
    return {"value": float(r["day"]), "n": r["day"], "baseline": base, "evidence": {"last_day": r["day"], "daily_average_before": round(base, 2)},
            "text": f"{r['day']} exports in the last day, {base:.1f} a day before"}


def _training_runs() -> list:
    """Completed runs started from the application (smoke tests excluded), newest first."""
    from . import training
    smoke = {k for k, r in training.recipes()["recipes"].items() if r.get("smoke")}
    with tx() as c:
        rs = rows(c, "SELECT id, name, recipe, base_run, val_best, test_score FROM train.runs WHERE state = 'completed' ORDER BY finished_at DESC, id DESC")
    return [r for r in rs if r["recipe"] not in smoke]


def _training_val_change(p: dict, ctx: dict) -> dict:
    runs = _training_runs()
    if not runs or runs[0]["val_best"] is None:
        return {"value": None, "n": 0, "evidence": {}, "text": "no completed training run with a validation score yet"}
    new = runs[0]
    with tx() as c:
        ref = one(c, "SELECT name, val_best FROM train.runs WHERE name = :n AND val_best IS NOT NULL", n=new["base_run"]) if new["base_run"] else None
    if not ref:
        ref = next(({"name": r["name"], "val_best": r["val_best"]} for r in runs[1:] if r["val_best"] is not None), None)
    if not ref:
        return {"value": None, "n": 0, "evidence": {"run": new["name"]}, "text": f"run {new['name']} has nothing earlier to compare with"}
    d = float(new["val_best"]) - float(ref["val_best"])
    return {"value": d, "n": 1, "evidence": {"run": new["name"], "val_best": new["val_best"], "compared_with": ref["name"], "their_val_best": ref["val_best"]},
            "text": f"run {new['name']} validates at {float(new['val_best']):.3f}, {ref['name']} at {float(ref['val_best']):.3f} ({d:+.3f})"}


def _candidate_vs_approved(p: dict, ctx: dict) -> dict:
    from ..db import semantic
    runs = [r for r in _training_runs() if r["test_score"] is not None]
    mid = semantic.approved_id()
    base = (service.models().get(mid) or {}).get("test_score") if mid else None
    if not runs or base is None:
        return {"value": None, "n": 0, "evidence": {}, "text": "no trained candidate, or no approved model with a test score, to compare"}
    new = runs[0]
    d = float(new["test_score"]) - float(base)
    return {"value": d, "n": 1, "evidence": {"candidate": f"trained_{new['name']}", "test_score": new["test_score"], "approved": mid, "approved_test_score": base},
            "text": f"candidate trained_{new['name']} scores {float(new['test_score']):.3f} on the test split, the approved {mid} {float(base):.3f} ({d:+.3f})"}


def _controls_stopped_met(p: dict, ctx: dict) -> dict:
    from . import compliance
    with tx() as c:
        prev = one(c, "SELECT day, controls FROM gov.compliance_history WHERE day < current_date ORDER BY day DESC LIMIT 1")
    if not prev:
        return {"value": None, "n": 0, "evidence": {}, "text": "no earlier daily snapshot to compare with"}
    now = {x["id"]: x for x in compliance.register()["controls"]}
    gone = sorted(cid for cid, st in prev["controls"].items() if st == "met" and cid in now and now[cid]["status"] != "met")
    return {"value": float(len(gone)), "n": 1, "evidence": {"since": str(prev["day"]), "controls": [{"id": g, "status": now[g]["status"], "problem": now[g]["problem"]} for g in gone]},
            "text": f"{len(gone)} control(s) met on {prev['day']} and not met now" + (f": {', '.join(gone)}" if gone else "")}


def _actions_overdue(p: dict, ctx: dict) -> dict:
    with tx() as c:
        late = rows(c, "SELECT id, control_id, owner, due_at FROM gov.corrective_actions WHERE state = 'open' AND due_at < now() ORDER BY due_at")
    return {"value": float(len(late)), "n": 1, "evidence": {"actions": [{"id": r["id"], "control": r["control_id"], "owner": r["owner"], "due": str(r["due_at"])[:10]} for r in late]},
            "text": f"{len(late)} corrective action(s) past their due date" + (f": {', '.join(r['control_id'] for r in late)}" if late else "")}


def _field_false_alarms(p: dict, ctx: dict) -> dict:
    from . import dispatch
    fp = dispatch.field_precision(int(p.get("window") or 20))
    if not fp["results"]:
        return {"value": None, "n": 0, "evidence": {}, "text": "no field results from responders yet"}
    share = fp["not_as_described"] / fp["results"]
    return {"value": share, "n": fp["results"], "evidence": fp,
            "text": f"{fp['not_as_described']} of the latest {fp['results']} field results were not as described ({share:.0%})"}


def _dispatches_unacknowledged(p: dict, ctx: dict) -> dict:
    from . import dispatch
    ds = dispatch.unacknowledged()
    return {"value": float(len(ds)), "n": 1, "evidence": {"dispatches": [{"id": d["id"], "name": d["name"], "alert": d["alert_id"]} for d in ds]},
            "text": f"{len(ds)} dispatched alert(s) escalated as far as they go and still not acknowledged" + (f": {', '.join(d['name'] for d in ds[:5])}" if ds else "")}


MEASURES: dict[str, Measure] = {
    "controls_stopped_met": Measure("Controls that stopped being met", "audit", "count", "Compliance controls met in the last daily snapshot and not "
                                    "met now", _controls_stopped_met),
    "corrective_actions_overdue": Measure("Corrective actions overdue", "audit", "count", "Open corrective actions past their due date", _actions_overdue),
    "live_precision": Measure("Live precision", "prediction", "share", "Share of the most recently decided alerts that people confirmed (a retracted alert "
                              "counts as wrong); per hazard type and model", _live_precision, ("hazard", "model"), window=True, incident_kind="model_quality"),
    "field_false_alarm_share": Measure("Confirmed alerts not found on the ground", "alerts", "share", "Share of the latest field results where "
                                       "responders found the damage not as described", _field_false_alarms, window=True, incident_kind="model_quality"),
    "dispatches_unacknowledged": Measure("Dispatched alerts nobody acknowledged", "alerts", "count", "Confirmed alerts escalated as far as they go "
                                         "and still not acknowledged by a responder", _dispatches_unacknowledged),
    "unusual_upload_share": Measure("Uploads unlike the training images", "image_intake", "share", "Share of uploads in the last 30 days flagged as unlike "
                                    "the training images, with the 30 days before as the previous period", _unusual_uploads, baseline=True,
                                    incident_kind="data_drift"),
    "quick_confirmation_share": Measure("Quick or unchecked confirmations", "human_review", "share", "Share of measured confirmations decided faster than "
                                        "rubber_stamp_seconds or without opening the evidence; per reviewer", _quick_confirmations, ("reviewer",)),
    "agent_check_fail_rate": Measure("Agent drafts refused by the checks", "agents", "share", "Share of recent agent runs whose draft the claim checker "
                                     "refused", _agent_fail_rate, window=True, incident_kind="model_quality"),
    "agent_unedited_share": Measure("Agent drafts accepted unedited", "agents", "share", "Share of recent agent outputs accepted without any edit",
                                    _agent_unedited, window=True),
    "agent_injection_flags": Measure("Injected text withheld", "agents", "count", "Untrusted texts the guard model withheld from the agents in the last day",
                                     _agent_injection, incident_kind="security"),
    "agent_tokens_today": Measure("Agent tokens today", "agents", "tokens", "Tokens all agents used since midnight (UTC)", _agent_tokens),
    "audit_chain_intact": Measure("Audit chain intact", "audit", "flag", "1 when every audit-log entry matches its hash chain, 0 when it is broken",
                                  _audit_chain, incident_kind="audit_chain"),
    "abstention_rate": Measure("Declined assessments", "prediction", "share", "Share of assessments in the last 30 days the system declined to make; "
                               "per hazard type", _abstention, ("hazard",)),
    "approved_model_hash_ok": Measure("Approved model file matches its hash", "model_release", "flag", "1 when the file the server would load is the one "
                                      "that was approved, 0 when it differs", _model_hash, ttl=600),
    "disk_free_share": Measure("Free disk space", "infrastructure", "share", "Share of the disk that holds uploads and results that is still free",
                               _disk_free, ttl=300),
    "gpu_memory_used_share": Measure("GPU memory in use", "infrastructure", "share", "Memory in use on the busiest GPU of this server", _gpu_memory, ttl=120),
    "llm_server_reachable": Measure("Language-model server answers", "agents", "flag", "1 when the OpenAI-compatible server the agents use answers, "
                                    "0 when it does not", _llm_reachable, ttl=300),
    "training_val_change": Measure("Validation score change of the latest training run", "training", "share", "Best validation score of the latest "
                                   "completed training run minus that of its base run (or the run before it)", _training_val_change),
    "candidate_vs_approved": Measure("Latest candidate against the approved model", "evaluation", "share", "Test score of the latest model trained "
                                     "in the application minus the test score of the approved model", _candidate_vs_approved),
    "exports_per_day": Measure("Exports per day", "export", "per_day", "Exports in the last day, with the daily average of the 30 days before as the "
                               "previous period", _exports, baseline=True),
}


# ---- the catalogue: events (audit-log entries) -------------------------------------------------------------------------

def _approval_fields(d: dict, e: dict, c) -> dict:
    r = one(c, "SELECT requested_by, EXTRACT(EPOCH FROM decided_at - requested_at) AS secs FROM wf.approval_requests WHERE id = :i", i=d.get("request"))
    return {"kind": d.get("kind"), "decision": d.get("decision"), "note_length": len((d.get("note") or "").strip()),
            "seconds_to_decide": float(r["secs"]) if r and r["secs"] is not None else None, "requested_by": r["requested_by"] if r else None}


def _upload_fields(d: dict, e: dict, c) -> dict:
    lic = (d.get("licence") or "").strip()
    seen = one(c, "SELECT 1 AS x FROM audit.log WHERE action = 'upload' AND seq < :s AND lower(btrim(detail->>'licence')) = lower(:l) LIMIT 1",
               s=e["seq"], l=lic) if lic else None
    return {"licence": lic, "source": d.get("source"), "licence_first_seen": bool(lic) and not seen}


def _role_fields(d: dict, e: dict, c) -> dict:
    before, after = set(d.get("before") or []), set(d.get("after") or [])
    return {"role": d.get("role"), "added_count": len(after - before), "removed_count": len(before - after), "added": ", ".join(sorted(after - before))}


def _threshold_fields(d: dict, e: dict, c) -> dict:
    prev, val = d.get("previous"), d.get("value")
    try:
        rel = abs(float(val) - float(prev)) / abs(float(prev)) if prev not in (None, 0, "0") else None
    except (TypeError, ValueError):
        rel = None
    return {"key": d.get("key"), "relative_change": rel}


@dataclass(frozen=True)
class Event:
    label: str
    component: str
    fields: dict             # field -> number | text | bool  (actor is always there)
    derive: Callable


EVENTS: dict[str, Event] = {
    "approval_decision": Event("An approval request was decided", "approvals",
                               {"kind": "text", "decision": "text", "seconds_to_decide": "number", "note_length": "number", "requested_by": "text"},
                               _approval_fields),
    "approval_refused": Event("A refused attempt to decide an approval request", "approvals", {"kind": "text", "reason": "text"},
                              lambda d, e, c: {"kind": d.get("kind"), "reason": d.get("reason")}),
    "login_failed": Event("A failed sign-in", "access", {"username": "text", "reason": "text"},
                          lambda d, e, c: {"username": d.get("username"), "reason": d.get("reason")}),
    "denied": Event("An action refused for lack of permission or scope", "access", {"why": "text"}, lambda d, e, c: {"why": d.get("why")}),
    "role_permissions_change": Event("A custom role's permissions changed", "access",
                                     {"role": "text", "added_count": "number", "removed_count": "number", "added": "text"}, _role_fields),
    "model_approval": Event("A default model was approved", "model_release", {"model": "text", "with_exception": "bool"},
                            lambda d, e, c: {"model": d.get("model"), "with_exception": bool((d.get("gate") or {}).get("exception"))}),
    "agent_release": Event("An agent version was released", "agents", {"agent": "text", "with_exception": "bool"},
                           lambda d, e, c: {"agent": d.get("agent"), "with_exception": bool((d.get("gate") or {}).get("exception"))}),
    "threshold_change": Event("A threshold was changed", "approvals", {"key": "text", "relative_change": "number"}, _threshold_fields),
    "upload": Event("An image was uploaded", "data", {"licence": "text", "source": "text", "licence_first_seen": "bool"}, _upload_fields),
    "export": Event("Results were exported", "export", {"kind": "text"}, lambda d, e, c: {"kind": d.get("kind") or d.get("format")}),
    "policy_blocked": Event("A policy refused an action", "approvals", {"policy": "text", "point": "text", "risk_count": "number"},
                            lambda d, e, c: {"policy": d.get("policy"), "point": d.get("point"), "risk_count": len(d.get("risks") or [])}),
    "training_finished": Event("A training run finished", "training", {"state": "text", "recipe": "text", "test_score": "number", "val_best": "number"},
                               lambda d, e, c: {"state": d.get("state"), "recipe": d.get("recipe"), "test_score": d.get("test_score"),
                                                "val_best": d.get("val_best")}),
    "agent_output_decision": Event("An agent draft was accepted, edited or rejected", "agents",
                                   {"agent": "text", "decision": "text", "seconds": "number", "edit_chars": "number"},
                                   lambda d, e, c: {k: d.get(k) for k in ("agent", "decision", "seconds", "edit_chars")}),
    "user_create": Event("An account was created", "access", {"username": "text", "role": "text"},
                         lambda d, e, c: {"username": d.get("username"), "role": d.get("role")}),
    "password_reset": Event("A password was reset by an administrator", "access", {"username": "text"}, lambda d, e, c: {"username": d.get("username")}),
    "two_step_disabled": Event("Two-step sign-in was turned off", "access", {}, lambda d, e, c: {}),
}

MEASURE_OPS = {"above": operator.gt, "at_least": operator.ge, "below": operator.lt, "at_most": operator.le}
EVENT_OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "=": operator.eq, "!=": operator.ne,
             "is_true": None, "is_false": None, "contains": None}


def catalogue() -> dict:
    return {"measures": [{"key": k, "label": m.label, "component": m.component, "unit": m.unit, "what": m.what, "segments": list(m.segments),
                          "baseline": m.baseline, "window": m.window} for k, m in MEASURES.items()],
            "events": [{"key": k, "label": e.label, "component": e.component, "fields": {"actor": "text", **e.fields}} for k, e in EVENTS.items()],
            "measure_ops": list(MEASURE_OPS), "event_ops": list(EVENT_OPS), "compare": ["fixed", "previous", "rest"]}


# ---- the sensors (configuration) ------------------------------------------------------------------------------------

_SENSOR_COLS = ("s.id, s.version, s.name, s.description, s.component, s.category, s.subcategory, s.kind, s.source, s.rule, s.severity, s.action, "
                "s.enabled, s.set_by, s.decision_ref, s.reason, to_char(s.set_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS set_utc")


def current(enabled_only: bool = False) -> list:
    with tx() as c:
        return rows(c, f"SELECT {_SENSOR_COLS} FROM gov.sensors_current s " + ("WHERE s.enabled " if enabled_only else "") + "ORDER BY s.id")


def get(sid: str) -> dict:
    with tx() as c:
        vs = rows(c, f"SELECT {_SENSOR_COLS} FROM gov.sensors s WHERE s.id = :i ORDER BY s.version DESC", i=sid)
    if not vs:
        raise KeyError(sid)
    return {**vs[0], "versions": vs}


def listing() -> dict:
    """Every sensor now, with its last result and open signals, for the Sensors page."""
    with tx() as c:
        state = {r["key"]: r for r in rows(c, "SELECT key, ok, measured, value, n, incident_id, "
                                              "to_char(last_run AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS last_utc FROM gov.check_status")}
        open_ = {r["sensor_id"]: r["n"] for r in rows(c, "SELECT sensor_id, count(*) AS n FROM gov.risk_signals WHERE state = 'open' GROUP BY 1")}
        total = {r["sensor_id"]: r["n"] for r in rows(c, "SELECT sensor_id, count(*) AS n FROM gov.risk_signals GROUP BY 1")}
        pending = {r["subject"]: r for r in rows(c, "SELECT id, subject, requested_by, payload FROM wf.approval_requests "
                                                       "WHERE kind = 'sensor_change' AND state = 'pending'")}
    out = []
    for s in current():
        st = state.get(s["id"], {})
        out.append({**s, "origin": "initial" if s["set_by"] == "migration" else "approved", "last_utc": st.get("last_utc"), "ok": st.get("ok"),
                    "measured": st.get("measured"), "value": st.get("value"), "n": st.get("n"), "incident_id": st.get("incident_id"),
                    "open_signals": open_.get(s["id"], 0), "signals": total.get(s["id"], 0),
                    "pending_change": (pending.get(s["id"]) or {}).get("id"), "pending_by": (pending.get(s["id"]) or {}).get("requested_by")})
    known = {o["id"] for o in out}
    proposed = []
    for sid, r in pending.items():
        if sid not in known:
            pl = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
            proposed.append({**(pl.get("sensor") or {}), "id": sid, "pending_change": r["id"], "pending_by": r["requested_by"], "reason": pl.get("reason")})
    return {"sensors": out, "proposed": proposed, "catalogue": catalogue()}


def _num(x, what: str) -> float:
    if isinstance(x, dict):
        key = x.get("threshold")
        if not key or key not in semantic.LIMITS:
            raise SensorError(f"{what}: unknown threshold {key!r}")
        return float(semantic.threshold(key))
    try:
        return float(x)
    except (TypeError, ValueError):
        raise SensorError(f"{what} must be a number or {{\"threshold\": key}}") from None


def _thresholds_in(rule: dict) -> list:
    return sorted({v["threshold"] for v in rule.values() if isinstance(v, dict) and v.get("threshold")})


def validate(defn: dict) -> dict:
    """Checks a sensor definition against the framework and the catalogue; returns it cleaned. Raises SensorError with a plain reason."""
    d = {k: defn.get(k) for k in ("id", "name", "description", "component", "category", "subcategory", "kind", "source", "rule", "severity", "action", "enabled")}
    sid = str(d["id"] or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", sid):
        raise SensorError("the sensor id is 3 to 41 lower-case letters, digits and _, starting with a letter")
    if len(str(d["name"] or "").strip()) < 5:
        raise SensorError("give the sensor a name (at least 5 characters)")
    try:
        risk_framework.place(d["category"], d["subcategory"] or None, d["component"])
    except risk_framework.FrameworkError as e:
        raise SensorError(str(e)) from None
    if d["severity"] not in ("low", "medium", "high", "serious"):
        raise SensorError("severity is low, medium, high or serious")
    if d["action"] not in ("signal", "incident"):
        raise SensorError("a trip either raises a signal, or raises a signal and opens an incident")
    rule = d["rule"] if isinstance(d["rule"], dict) else {}
    if d["kind"] == "measure":
        m = MEASURES.get(d["source"])
        if not m:
            raise SensorError(f"unknown measure {d['source']!r}")
        if rule.get("op") not in MEASURE_OPS:
            raise SensorError(f"the comparison is one of {', '.join(MEASURE_OPS)}")
        cmp_ = rule.get("compare", "fixed")
        if cmp_ == "fixed":
            _num(rule.get("limit"), "the limit")
        elif cmp_ == "previous":
            if not m.baseline:
                raise SensorError(f"{m.label} has no previous period to compare with")
            if _num(rule.get("factor"), "the factor") <= 1:
                raise SensorError("the factor is more than 1 (for example 2: twice the previous period)")
        elif cmp_ == "rest":
            if rule.get("segment") not in m.segments:
                raise SensorError(f"{m.label} can be compared per {', '.join(m.segments) or 'nothing'}" if m.segments else f"{m.label} has no segments")
            if _num(rule.get("factor"), "the factor") <= 1:
                raise SensorError("the factor is more than 1 (for example 2: half, or twice, the rest)")
        else:
            raise SensorError("compare with a fixed limit, the previous period or the rest of the system")
        if rule.get("window") is not None and not m.window:
            raise SensorError(f"{m.label} takes no window")
        if _num(rule.get("min_n", 0), "the minimum number of cases") < 0:
            raise SensorError("the minimum number of cases is 0 or more")
        if rule.get("when_no_baseline") is not None:
            _num(rule["when_no_baseline"], "the value used when there is no previous period")
        clean = {k: rule[k] for k in ("op", "compare", "limit", "factor", "segment", "min_n", "window", "when_no_baseline", "auto_resolve") if k in rule}
        clean.setdefault("compare", "fixed")
    elif d["kind"] == "event":
        ev = EVENTS.get(d["source"])
        if not ev:
            raise SensorError(f"unknown event {d['source']!r}")
        fields = {"actor": "text", **ev.fields}
        match = []
        for m_ in rule.get("match") or []:
            f, op = m_.get("field"), m_.get("op")
            if f not in fields:
                raise SensorError(f"{ev.label} has no field {f!r}; it has {', '.join(fields)}")
            if op not in EVENT_OPS:
                raise SensorError(f"the test is one of {', '.join(EVENT_OPS)}")
            if op not in ("is_true", "is_false") and m_.get("value") in (None, ""):
                raise SensorError(f"give the value {f} is compared with")
            if op in ("<", "<=", ">", ">=") and fields[f] != "number":
                raise SensorError(f"{f} is not a number, so it cannot be compared with {op}")
            match.append({"field": f, "op": op, **({"value": m_["value"]} if op not in ("is_true", "is_false") else {})})
        count = int(rule.get("count") or 1)
        if not 1 <= count <= 100:
            raise SensorError("the count is 1 to 100")
        within = rule.get("within_minutes")
        if count > 1 and not within:
            raise SensorError("when more than one entry is needed, say within how many minutes")
        if within is not None and not 1 <= int(within) <= 10080:
            raise SensorError("the window is 1 minute to 7 days")
        group = rule.get("group_by") or None
        if group and group not in fields:
            raise SensorError(f"cannot group by {group!r}; the fields are {', '.join(fields)}")
        clean = {"match": match, "count": count, **({"within_minutes": int(within)} if within else {}), **({"group_by": group} if group else {})}
    else:
        raise SensorError("a sensor is a measure sensor or an event sensor")
    return {"id": sid, "name": str(d["name"]).strip(), "description": str(d["description"] or "").strip(), "component": d["component"],
            "category": d["category"], "subcategory": d["subcategory"] or None, "kind": d["kind"], "source": d["source"], "rule": clean,
            "severity": d["severity"], "action": d["action"], "enabled": bool(True if d["enabled"] is None else d["enabled"])}


def apply(defn: dict, by: str, decision_ref: str, reason: str, c=None) -> dict:
    """Writes the next version of a sensor (inside the approval's transaction)."""
    s = validate(defn)
    if len((reason or "").strip()) < 5:
        raise SensorError("give the reason for the change (at least 5 characters)")
    with using(c) as conn:
        prev = one(conn, "SELECT version, enabled FROM gov.sensors_current WHERE id = :i", i=s["id"])
        v = (prev["version"] + 1) if prev else 1
        run(conn, "INSERT INTO gov.sensors (id, version, name, description, component, category, subcategory, kind, source, rule, severity, action, enabled, "
                  "set_by, decision_ref, reason) VALUES (:id, :v, :name, :description, :component, :category, :subcategory, :kind, :source, CAST(:rule AS jsonb), "
                  ":severity, :action, :enabled, :by, :ref, :reason)", **{**s, "rule": json.dumps(s["rule"])}, v=v, by=by, ref=decision_ref, reason=reason.strip())
        if prev and s["kind"] == "event":
            pass                                  # an event sensor keeps reading from where it was
    what = "added" if not prev else ("switched off" if prev["enabled"] and not s["enabled"] else "switched on" if not prev["enabled"] and s["enabled"] else "changed")
    return {"sensor": s["id"], "version": v, "what": what}


def propose(defn: dict, reason: str, user: dict) -> dict:
    from . import approvals
    s = validate(defn)
    return approvals.submit("sensor_change", s["id"], {"sensor": defn, "reason": (reason or "").strip()}, user)


# ---- the engine -----------------------------------------------------------------------------------------------------

def _measure(s: dict, ctx: dict) -> dict:
    """Evaluates a measure sensor. {ok: True|False|None, text, value, n, limit, baseline, trips: [...]}"""
    m, rule = MEASURES[s["source"]], s["rule"]
    params = {"window": int(_num(rule["window"], "window"))} if rule.get("window") is not None else {}
    key = f"m:{s['source']}:{json.dumps(params, sort_keys=True)}"
    if m.ttl:
        import time
        hit = _slow.get(key)
        if not hit or time.monotonic() - hit[0] > m.ttl:
            _slow[key] = hit = (time.monotonic(), m.fn(params, ctx))
        ctx.setdefault(key, hit[1])
    r = _memo(ctx, key, lambda: m.fn(params, ctx))
    op = MEASURE_OPS[rule["op"]]
    min_n = _num(rule.get("min_n", 0), "min_n")
    out = {"value": r.get("value"), "n": r.get("n"), "limit": None, "baseline": r.get("baseline"), "trips": [], "text": r["text"], "evidence": r.get("evidence", {})}
    cmp_ = rule.get("compare", "fixed")
    if cmp_ == "rest":
        factor = _num(rule["factor"], "factor")
        segs = (r.get("segments") or {}).get(rule["segment"], {})
        tot_num = sum(v.get("num", 0) for v in segs.values())
        tot_den = sum(v.get("den", 0) for v in segs.values())
        compared = 0
        for name, v in sorted(segs.items()):
            if v.get("value") is None or (v.get("n") or 0) < min_n:
                continue
            rd, rn = tot_den - v.get("den", 0), tot_num - v.get("num", 0)
            if rd < max(min_n, 1):
                continue
            rest = rn / rd
            compared += 1
            hit = op(v["value"], rest / factor) if rule["op"] in ("below", "at_most") else op(v["value"], rest * factor)
            if hit:
                out["trips"].append({"segment": name, "measured": v["value"], "baseline": rest, "limit": rest / factor if rule["op"] in ("below", "at_most") else rest * factor,
                                     "n": v.get("n"), "evidence": {"segment": name, "value": v["value"], "cases": v.get("n"), "rest": rest, "rest_cases": rd},
                                     "summary": f"{s['name']}: {rule['segment']} {name} at {_fmt(m, v['value'])} against {_fmt(m, rest)} for the rest "
                                                f"({v.get('n')} cases)"})
        if not compared:
            out.update(ok=None, text=f"not enough cases per {rule['segment']} yet ({r['text']})")
        else:
            out.update(ok=not out["trips"], text=(f"{len(out['trips'])} {rule['segment']}(s) outside {factor:g}x of the rest"
                                                  if out["trips"] else f"{compared} {rule['segment']}(s) compared, none outside {factor:g}x of the rest"))
        return out
    if r.get("value") is None or (r.get("n") or 0) < min_n:
        need = f" ({r.get('n') or 0} of {min_n:g} cases needed)" if min_n else ""
        out.update(ok=None, text=r["text"] + need)
        return out
    if cmp_ == "fixed":
        limit = _num(rule["limit"], "limit")
        hit = op(r["value"], limit)
    else:                                                   # previous period
        factor = _num(rule["factor"], "factor")
        base = r.get("baseline")
        if base in (None, 0):
            nb = rule.get("when_no_baseline")
            limit = _num(nb, "when_no_baseline") if nb is not None else None
            hit = limit is not None and op(r["value"], limit)
        else:
            limit = base * factor if rule["op"] in ("above", "at_least") else base / factor
            hit = op(r["value"], limit)
    out.update(limit=limit, ok=not hit)
    if hit:
        out["trips"].append({"segment": None, "measured": r["value"], "baseline": r.get("baseline"), "limit": limit, "n": r.get("n"),
                             "evidence": r.get("evidence", {}), "summary": f"{s['name']}: {r['text']} (limit {_fmt(m, limit)})"})
    return out


def _fmt(m: Measure, x) -> str:
    if x is None:
        return "–"
    return f"{x:.0%}" if m.unit == "share" else (f"{x:,.0f}" if m.unit in ("count", "tokens") else f"{x:g}")


def _test(f: dict, fields: dict) -> bool:
    v = fields.get(f["field"])
    op = f["op"]
    if op == "is_true":
        return v is True
    if op == "is_false":
        return v is False
    if v is None:
        return False
    want = f.get("value")
    if op == "contains":
        return str(want).lower() in str(v).lower()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        try:
            want = float(want)
        except (TypeError, ValueError):
            return False
    else:
        v, want = str(v).lower(), str(want).lower()
    return bool(EVENT_OPS[op](v, want))


def _entries(c, action: str, after_seq: int, since_utc=None, upto_seq: int | None = None) -> list:
    return rows(c, "SELECT seq, utc, actor, detail FROM audit.log WHERE action = :a AND seq > :s " +
                ("AND utc >= :u " if since_utc is not None else "") + ("AND seq <= :t " if upto_seq is not None else "") + "ORDER BY seq LIMIT :n",
                a=action, s=after_seq, u=since_utc, t=upto_seq, n=BATCH)


def _event(s: dict, cursor: int | None, ctx: dict, since_days: int | None = None) -> dict:
    """Evaluates an event sensor over the audit entries after the cursor. Returns the trips and the new cursor."""
    ev, rule = EVENTS[s["source"]], s["rule"]
    with tx() as c:
        if since_days is not None:          # a dry run: what the rule would have caught recently
            cursor = one(c, "SELECT COALESCE(max(seq), 0) AS s FROM audit.log WHERE utc < now() - make_interval(days => :d)", d=since_days)["s"]
        elif cursor is None:                # a new sensor reads what happens after it was set up
            cursor = one(c, "SELECT COALESCE(max(seq), 0) AS s FROM audit.log WHERE utc < (SELECT set_at FROM gov.sensors WHERE id = :i AND version = :v)",
                         i=s["id"], v=s["version"])["s"]
        new = _entries(c, s["source"], cursor)
        within = rule.get("within_minutes")
        older = []
        if new and rule.get("count", 1) > 1 and within:
            older = _entries(c, s["source"], 0, new[0]["utc"] - timedelta(minutes=within), upto_seq=cursor)
        def fields_of(e):
            d = e["detail"] if isinstance(e["detail"], dict) else json.loads(e["detail"] or "{}")
            return {"actor": e["actor"], **ev.derive(d, e, c)}
        seen = [(e, fields_of(e)) for e in older + new]
    matched = [(e, f) for e, f in seen if all(_test(m, f) for m in rule.get("match") or [])]
    new_seqs = {e["seq"] for e in new}
    count, group = rule.get("count", 1), rule.get("group_by")
    trips: dict = {}
    for e, f in matched:
        if e["seq"] not in new_seqs:
            continue
        g = str(f.get(group)) if group else None
        if count > 1:
            lo = e["utc"] - timedelta(minutes=within)
            window = [(x, xf) for x, xf in matched if (not group or str(xf.get(group)) == g) and lo <= x["utc"] <= e["utc"]]
            if len(window) < count:
                continue
        else:
            window = [(e, f)]
        t = trips.setdefault(g, {"segment": g, "entries": {}, "times": 0})
        t["times"] += 1
        for x, xf in window:
            t["entries"][x["seq"]] = {"seq": x["seq"], "utc": x["utc"].strftime("%Y-%m-%d %H:%M:%S"), "actor": x["actor"], **{k: v for k, v in xf.items() if k != "actor"}}
    out_trips = []
    for g, t in trips.items():
        ents = sorted(t["entries"].values(), key=lambda x: x["seq"])[-EVIDENCE_KEEP:]
        who = f" ({group} {g})" if group else ""
        out_trips.append({"segment": g, "measured": float(len(ents)), "baseline": None, "limit": float(count), "n": len(ents), "times": t["times"],
                          "evidence": {"entries": ents},
                          "summary": f"{s['name']}{who}: {t['times']} time(s); latest audit entry {ents[-1]['seq']} by {ents[-1]['actor']} at {ents[-1]['utc']} UTC"})
    last = max([e["seq"] for e in new], default=cursor)
    hits = sum(t["times"] for t in trips.values())
    text = (f"no new '{s['source']}' entries in the audit log" if not new else
            f"{len(new)} new '{s['source']}' entr{'y' if len(new) == 1 else 'ies'} in the audit log, {hits} matched the rule")
    return {"ok": not out_trips, "text": text, "value": float(len(matched)), "n": len(new), "limit": float(count), "baseline": None, "trips": out_trips,
            "cursor": last, "read": len(new)}


def evaluate(s: dict, ctx: dict | None = None, state: dict | None = None) -> dict:
    ctx = {} if ctx is None else ctx
    try:
        return _measure(s, ctx) if s["kind"] == "measure" else _event(s, (state or {}).get("cursor"), ctx)
    except SensorError as e:
        return {"ok": None, "text": f"the rule cannot be run: {e}", "trips": [], "value": None, "n": None, "error": str(e)}


def dry_run(defn: dict) -> dict:
    """What a definition would report now (measure) or over the last 7 days (event), without recording anything."""
    s = validate(defn)
    s["version"] = 0
    r = _measure(s, {}) if s["kind"] == "measure" else _event(s, None, {}, since_days=7)
    return {"ok": r["ok"], "text": r["text"], "value": r.get("value"), "n": r.get("n"), "limit": r.get("limit"), "baseline": r.get("baseline"),
            "would_raise": [{"segment": t["segment"], "summary": t["summary"]} for t in r["trips"]],
            "period": "now" if s["kind"] == "measure" else "the last 7 days"}


def _signal(s: dict, t: dict, fresh: bool) -> tuple:
    """Records a trip as a risk signal (one open signal per sensor and segment). Returns (signal id, created)."""
    dedup = f"{s['id']}:{t['segment'] or ''}"
    ev = t["evidence"]
    with tx() as c:
        r = one(c, "SELECT id, evidence FROM gov.risk_signals WHERE dedup_key = :d AND state = 'open' FOR UPDATE", d=dedup)
        if r:
            old = r["evidence"] if isinstance(r["evidence"], dict) else json.loads(r["evidence"] or "{}")
            if "entries" in ev:             # event evidence accumulates
                merged = {e["seq"]: e for e in (old.get("entries") or []) + ev["entries"]}
                ev = {"entries": [merged[k] for k in sorted(merged)][-EVIDENCE_KEEP:]}
            run(c, "UPDATE gov.risk_signals SET last_seen = now(), occurrences = occurrences + :add, summary = :sm, measured = :m, limit_value = :l, "
                   "baseline = :b, n = :n, evidence = CAST(:e AS jsonb) WHERE id = :i",
                add=t.get("times", 1) if fresh else 0, sm=t["summary"][:600], m=t["measured"], l=t["limit"], b=t["baseline"], n=t["n"],
                e=json.dumps(ev, default=str), i=r["id"])
            return r["id"], False
        if not fresh and one(c, "SELECT 1 AS x FROM gov.risk_signals WHERE dedup_key = :d AND state <> 'open' LIMIT 1", d=dedup):
            return None, False                    # the same ongoing trip that a person already dismissed or turned into a proposal
        r = one(c, "INSERT INTO gov.risk_signals (sensor_id, sensor_version, component, category, subcategory, segment, severity, occurrences, summary, measured, "
                   "limit_value, baseline, n, evidence, dedup_key) VALUES (:sid, :sv, :comp, :cat, :sub, :seg, :sev, :occ, :sm, :m, :l, :b, :n, CAST(:e AS jsonb), :d) "
                   "RETURNING id",
                sid=s["id"], sv=s["version"], comp=s["component"], cat=s["category"], sub=s["subcategory"], seg=t["segment"], sev=s["severity"],
                occ=max(1, t.get("times", 1)), sm=t["summary"][:600], m=t["measured"], l=t["limit"], b=t["baseline"], n=t["n"],
                e=json.dumps(ev, default=str), d=dedup)
    return r["id"], True


def _state(c, sid: str) -> dict:
    return one(c, "SELECT ok, cursor FROM gov.check_status WHERE key = :k", k=sid) or {}


def _record(s: dict, r: dict, incident_id) -> bool:
    """Keeps the sensor's latest result; True when it has passed for auto_resolve_days (its own low or medium incident may then be resolved)."""
    days = semantic.threshold("auto_resolve_days")
    with tx() as c:
        x = one(c, "INSERT INTO gov.check_status (key, label, last_run, ok, measured, thresholds, passing_since, incident_id, value, n, cursor) "
                   "VALUES (:k, :l, now(), CAST(:ok AS boolean), :m, :t, CASE WHEN CAST(:ok AS boolean) THEN now() END, :inc, :v, :n, :cur) "
                   "ON CONFLICT (key) DO UPDATE SET label = EXCLUDED.label, last_run = now(), ok = EXCLUDED.ok, measured = EXCLUDED.measured, "
                   "thresholds = EXCLUDED.thresholds, value = EXCLUDED.value, n = EXCLUDED.n, cursor = COALESCE(EXCLUDED.cursor, gov.check_status.cursor), "
                   "passing_since = CASE WHEN EXCLUDED.ok IS TRUE THEN COALESCE(gov.check_status.passing_since, now()) "
                   "WHEN EXCLUDED.ok IS NULL THEN gov.check_status.passing_since END, "
                   "incident_id = COALESCE(EXCLUDED.incident_id, gov.check_status.incident_id) "
                   "RETURNING ok IS TRUE AND passing_since <= now() - (:d * interval '1 day') AS settled",
                k=s["id"], l=s["name"][:120], ok=r["ok"], m=r["text"][:300], t=_thresholds_in(s["rule"]) if s["kind"] == "measure" else [],
                inc=incident_id, v=r.get("value"), n=r.get("n"), cur=r.get("cursor"), d=days)
    return bool(x["settled"])


def run_all(actor: str = ACTOR, incident_text: Callable | None = None) -> dict:
    """One pass over every enabled sensor: evaluate, record signals and (for incident sensors) incidents, keep each sensor's state.
    Returns {"signals": [new signal ids], "incidents": [incident dicts], "tripped": {sensor id: [segments]}, "settled": [sensor ids]}."""
    from . import incident_register, notify
    ctx, out = {}, {"signals": [], "incidents": [], "tripped": {}, "settled": []}
    for s in current(enabled_only=True):
        with tx() as c:
            st = _state(c, s["id"])
        r = evaluate(s, ctx, st)
        fresh = s["kind"] == "event" or st.get("ok") is not False          # a measure that was already failing is the same trip, not a new one
        incident_id = None
        for t in r["trips"]:
            sig, created = _signal(s, t, fresh)
            if sig is None and s["action"] != "incident":
                continue
            if created:
                out["signals"].append(sig)
                notify.emit("risk_signal", s["severity"], None, f"Risk signal: {s['name']}", t["summary"],
                            [f"Sensor {s['id']} ({s['component']}, {s['category']}{'/' + s['subcategory'] if s['subcategory'] else ''}).",
                             "A risk owner dismisses it or turns it into a risk proposal (Risk → Signals)."], "signals", {"signal": sig}, dedup=f"sig:{sig}")
            if s["action"] == "incident":
                m = MEASURES.get(s["source"])
                title, desc = (incident_text(s, r, t) if incident_text else None) or (f"{s['name']}", t["summary"])
                kind = m.incident_kind if m else ("security" if s["category"] == "security" else "other")
                inc = incident_register.open_incident(kind, s["severity"], title[:160], desc, actor, "check",
                                                      dedup_key=s["id"] if not t["segment"] else f"{s['id']}:{t['segment']}")
                out["incidents"].append(inc)
                incident_id = incident_id or inc.get("id")
                with tx() as c:
                    run(c, "UPDATE gov.risk_signals SET incident_id = :inc WHERE id = :i AND state = 'open' AND incident_id IS NULL", inc=inc.get("id"), i=sig)
        if r["trips"]:
            out["tripped"][s["id"]] = [t["segment"] for t in r["trips"]]
        if _record(s, r, incident_id) and s["action"] == "incident" and s["rule"].get("auto_resolve", True):
            out["settled"].append(s["id"])
    return out


# ---- the signals ----------------------------------------------------------------------------------------------------

_SIG_COLS = ("g.id, g.sensor_id, g.sensor_version, s.name AS sensor_name, g.component, g.category, g.subcategory, g.segment, g.severity, g.occurrences, "
             "g.summary, g.measured, g.limit_value, g.baseline, g.n, g.evidence, g.incident_id, g.state, g.decided_by, g.note, g.proposal_id, "
             "to_char(g.first_seen AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS first_utc, to_char(g.last_seen AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS last_utc, "
             "to_char(g.decided_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS decided_utc, s.kind AS sensor_kind")


def signals(state: str | None = "open", limit: int = 300) -> list:
    with tx() as c:
        return rows(c, f"SELECT {_SIG_COLS} FROM gov.risk_signals g JOIN gov.sensors s ON s.id = g.sensor_id AND s.version = g.sensor_version "
                       "WHERE CAST(:st AS text) IS NULL OR g.state = :st ORDER BY (g.state = 'open') DESC, "
                       "array_position(ARRAY['serious', 'high', 'medium', 'low'], g.severity), g.last_seen DESC LIMIT :n", st=state, n=limit)


def signal(sig_id: int) -> dict:
    with tx() as c:
        r = one(c, f"SELECT {_SIG_COLS} FROM gov.risk_signals g JOIN gov.sensors s ON s.id = g.sensor_id AND s.version = g.sensor_version WHERE g.id = :i",
                i=sig_id)
    if not r:
        raise KeyError(sig_id)
    return r


def dismiss(sig_id: int, user: dict, note: str) -> dict:
    note = (note or "").strip()
    if len(note) < 5:
        raise SensorError("say why this is not a risk (at least 5 characters)")
    with tx() as c:
        n = run(c, "UPDATE gov.risk_signals SET state = 'dismissed', decided_by = :b, decided_at = now(), note = :n WHERE id = :i AND state = 'open'",
                b=user["username"], n=note, i=sig_id).rowcount
    if not n:
        raise SensorError("this signal is not open")
    audit.log("risk_signal_dismissed", user["username"], signal=sig_id, note=note)
    return signal(sig_id)


def propose_risk(sig_ids: list, user: dict, fields: dict, note: str) -> dict:
    """A person turns one or more open signals into a risk proposal (a new risk, or a re-score of an existing one) for the risk owners to decide."""
    from . import risks
    ids = sorted({int(i) for i in sig_ids})
    if not ids:
        raise SensorError("choose at least one signal")
    sigs = [signal(i) for i in ids]
    if any(g["state"] != "open" for g in sigs):
        raise SensorError("only open signals can be turned into a proposal")
    evidence = "; ".join(f"signal #{g['id']} ({g['sensor_id']}): {g['summary']}" for g in sigs)
    if (note or "").strip():
        evidence = note.strip() + " Evidence: " + evidence
    rid = fields.get("risk_id")
    if rid:
        change = {k: int(fields[k]) for k in ("likelihood", "severity") if fields.get(k)}
        if not change:
            raise SensorError("give the new likelihood or severity of the risk")
        p = risks.propose("rescore", rid, change, evidence, user["username"], source="signal", signal_ids=ids)
    else:
        need = [k for k in ("risk", "category", "component", "likelihood", "severity", "owner") if not fields.get(k)]
        if need:
            raise SensorError(f"missing: {', '.join(need)}")
        prop = {k: fields[k] for k in ("risk", "cause", "category", "subcategory", "component", "likelihood", "severity", "owner", "controls") if fields.get(k)}
        try:
            risk_framework.place(prop["category"], prop.get("subcategory"), prop["component"])
        except risk_framework.FrameworkError as e:
            raise SensorError(str(e)) from None
        p = risks.propose("new_risk", None, prop, evidence, user["username"], source="signal", signal_ids=ids)
    if not p:
        raise SensorError("a proposal like this is already waiting for the risk owners")
    with tx() as c:
        run(c, "UPDATE gov.risk_signals SET state = 'proposed', decided_by = :b, decided_at = now(), proposal_id = :p, note = :n "
               "WHERE id = ANY(:ids) AND state = 'open'", b=user["username"], p=p["id"], n=(note or "").strip() or None, ids=ids)
    audit.log("risk_signal_proposed", user["username"], signals=ids, proposal=p["id"])
    return {"proposal": p["id"], "signals": ids}


def counts() -> dict:
    with tx() as c:
        return one(c, "SELECT count(*) FILTER (WHERE state = 'open') AS open, count(*) FILTER (WHERE state = 'open' AND severity IN ('high', 'serious')) AS urgent, "
                      "count(*) AS total FROM gov.risk_signals")
