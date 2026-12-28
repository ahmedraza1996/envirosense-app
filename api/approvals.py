"""Approval requests: a sensitive change takes effect only when a different eligible person approves it (schema wf).

Three kinds (wf.approval_policy): the approved default model, a threshold that alters what the application flags, and the permissions of a custom role.
Whoever asks files a request; a different active user who holds the approving permission approves or rejects it (a rejection needs a reason); only then is the
change made, inside the same database transaction as the decision, so it is either decided and applied or neither. The database holds the rules too: the decider
is not the requester, a decided request cannot be edited, one pending request per subject.

When nobody else holds the approving permission (a new installation with one administrator) the change is applied at once and the request is recorded as
self-approved; the database refuses that flag as soon as another eligible approver exists. Requests that nobody decides expire after the policy's days.
"""
import json
from datetime import datetime, timezone

from sqlalchemy import exc as sa_exc

from ..db import semantic
from ..db.engine import engine, one, rows, run, tx
from . import audit, auth, decisions, engines, policies

DECISION_LOG = engines.APPROVED.parent / "decision_log.md"
_STAMP = "YYYY-MM-DD HH24:MI:SS"


class _Failed(Exception):
    """The change no longer applies at decision time; raised inside the transaction so the decision and the change are both rolled back."""


class ApprovalError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def _label(u: dict) -> str:
    return f"{u['username']} ({u['name']})"


def policy(kind: str) -> dict:
    with tx() as c:
        p = one(c, "SELECT kind, approver_permission, ttl_days, description FROM wf.approval_policy WHERE kind = :k", k=kind)
    if not p:
        raise ApprovalError(f"unknown kind of request {kind}")
    return p


def eligible(kind: str, exclude: str | None = None) -> list:
    """Active users who may decide a request of this kind (the requester excluded)."""
    perm = policy(kind)["approver_permission"]
    with tx() as c:
        return [r["username"] for r in rows(c, "SELECT u.username FROM iam.users u JOIN iam.role_permissions rp ON rp.role_key = u.role "
                                               "WHERE u.active AND rp.permission_key = :p AND u.username <> COALESCE(:x, '') ORDER BY 1", p=perm, x=exclude)]


def expire_old() -> int:
    with tx() as c:
        return run(c, "UPDATE wf.approval_requests SET state = 'expired' WHERE state = 'pending' AND expires_at < now()").rowcount


# ---- applying a change ----------------------------------------------------------------------------------------

def _apply(kind: str, subject: str, payload: dict, requester: str, approver_label: str, rid: int | None, c) -> dict:
    ref = f"approval request {rid}" if rid else "direct change"
    if kind == "model_approval":
        semantic.approve_model(subject, approver_label, payload["reason"], decision_ref=ref, c=c)
        return {"model": subject}
    if kind == "threshold_change":
        semantic.set_threshold(subject, float(payload["value"]), requester, ref, payload["reason"], c=c)
        return {"threshold": subject, "value": float(payload["value"])}
    if kind == "role_permissions":
        before = next((r["permissions"] for r in auth.list_roles() if r["key"] == subject), None)
        if before is None:
            raise KeyError(subject)
        auth.set_role_permissions(subject, payload["permissions"], c=c)
        return {"role": subject, "before": before, "after": sorted(set(payload["permissions"]))}
    if kind == "agent_version":
        from . import agent_gateway
        return agent_gateway.approve_version(int(subject), approver_label, c)
    if kind == "agent_resume":
        from . import agent_gateway
        return agent_gateway.resume_agent(subject, approver_label, c)
    if kind == "risk_change":
        from . import risks
        before = risks.apply_change(subject, payload["changes"], requester, c)
        return {"risk": subject, "before": before, "after": payload["changes"]}
    if kind == "framework_change":
        from . import risk_framework
        old = risk_framework.current()
        res = risk_framework.apply(payload["framework"], requester, ref, payload["reason"], c)
        return {**res, "changes": risk_framework.diff(old, risk_framework.validate(payload["framework"]))}
    if kind == "sensor_change":
        from . import sensors
        return sensors.apply(payload["sensor"], requester, ref, payload["reason"], c)
    if kind == "control_change":
        from . import compliance
        return compliance.apply_control(subject, payload["control"], requester, ref, payload["reason"], c)
    if kind == "agent_config":
        from . import agent_config
        old = agent_config.config(subject)
        res = agent_config.apply(subject, payload["config"], requester, approver_label if approver_label != requester else None, ref, payload["reason"], c)
        return {**res, "changes": agent_config.diff(old, res["config"])}
    if kind == "policy_change":
        from . import policies
        return policies.apply(subject, payload["policy"], requester, approver_label if approver_label != requester else None, ref, payload["reason"], c)
    if kind in ("agent_spec", "agent_create"):                 # the agent studio (api/agent_specs.py)
        from . import agent_specs
        try:
            return agent_specs.apply(kind, subject, payload, requester, approver_label, rid, c)
        except agent_specs.SpecError as e:
            raise ApprovalError(str(e), e.status) from e
    if kind in ("dataset_approval", "training_run"):           # the training module owns these (api/training.py)
        from . import training
        return training.apply(kind, subject, payload, requester, approver_label, ref, c)
    raise ApprovalError(f"unknown kind of request {kind}")


def validate(kind: str, subject: str, payload: dict, requester: str) -> None:
    """Run the change inside a transaction and roll it back: everything that would refuse it later refuses it now."""
    with engine().connect() as conn:
        trans = conn.begin()
        try:
            _apply(kind, subject, payload, requester, requester, None, conn)
        finally:
            trans.rollback()
    semantic._threshold_cache.pop(subject, None)
    auth.invalidate_roles()
    if kind == "framework_change":
        from . import risk_framework
        risk_framework.invalidate()
    if kind == "agent_config":
        from . import agent_config
        agent_config.invalidate()
    if kind == "control_change":
        from . import compliance
        compliance.invalidate()


def _after(kind: str, subject: str, payload: dict, requester: str, approver: str, rid: int, outcome: dict, self_approved: bool) -> None:
    """Records the change once it has been committed: the audit log and, for the default model, a row in the decision log."""
    semantic._threshold_cache.pop(subject, None)
    auth.invalidate_roles()
    how = {"request": rid, "requested_by": requester, "approved_by": approver, "self_approved": self_approved}
    ref, second = f"approval request {rid}", None if self_approved else approver
    if kind == "model_approval":
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        old = outcome.get("previous")
        gate = payload.get("gate") or {}
        exc = f" Released with a written exception (gate closed: {', '.join(gate.get('failed', []) + gate.get('missing', []))}): {gate['exception']}" \
            if gate.get("exception") else ""
        with DECISION_LOG.open("a") as f:
            f.write(f"| {day} | Application default model changed to `{subject}` (approval request {rid}) | {(payload['reason'] + exc).replace('|', '/')} | "
                    f"{requester}{'' if self_approved else ', approved by ' + approver} | [supervisor, pending] |\n")
        decisions.record("model_release", f"Approved default model changed from {old or 'none'} to {subject}", payload["reason"] + exc, requester, second, ref,
                         {"previous": old, "model": subject, "gate": gate})
        audit.log("model_approval", approver, previous=old, model=subject, reason=payload["reason"], gate=gate, **how)
    elif kind == "threshold_change":
        decisions.record("threshold", f"Threshold {subject} changed from {outcome.get('previous')} to {payload['value']}", payload["reason"], requester, second, ref,
                         {"key": subject, "previous": outcome.get("previous"), "value": payload["value"]})
        audit.log("threshold_change", approver, key=subject, previous=outcome.get("previous"), value=payload["value"], reason=payload["reason"], **how)
    elif kind == "role_permissions":
        decisions.record("access", f"Permissions of role {subject} set to {', '.join(outcome['after']) or 'none'}", payload["reason"], requester, second, ref,
                         {"role": subject, "before": outcome["before"], "after": outcome["after"]})
        audit.log("role_permissions_change", approver, role=subject, before=outcome["before"], after=outcome["after"], reason=payload["reason"], **how)
    elif kind == "agent_version":
        gate = payload.get("gate") or {}
        exc = f" Released with a written exception (gate closed: {', '.join(gate.get('failed', []) + gate.get('missing', []))}): {gate['exception']}" \
            if gate.get("exception") else ""
        decisions.record("agent_release", f"Agent {outcome['agent']} version {outcome['version']} approved for use (was {outcome.get('previous') or 'none'})",
                         payload["reason"] + exc, requester, second, ref, {"agent": outcome["agent"], "version": outcome["version"], "gate": gate})
        audit.log("agent_release", approver, agent=outcome["agent"], version=outcome["version"], previous=outcome.get("previous"), gate=gate, **how)
        from . import agent_specs
        agent_specs.write_file(outcome["agent"])          # the agent's published card now shows the released definition
    elif kind == "agent_resume":
        decisions.record("agent", f"Agent {subject} resumed", payload["reason"], requester, second, ref, {"agent": subject})
        audit.log("agent_resumed", approver, agent=subject, reason=payload["reason"], **how)
    elif kind == "risk_change":
        what = ", ".join(f"{k} {outcome['before'].get(k)} to {v}" for k, v in outcome["after"].items())
        decisions.record("risk", f"Risk {subject} changed: {what}", payload["reason"], requester, second, ref,
                         {"risk": subject, "before": outcome["before"], "after": outcome["after"]})
        audit.log("risk_change", approver, risk=subject, reason=payload["reason"], before=outcome["before"], after=outcome["after"], **how)
    elif kind == "framework_change":
        from . import risk_framework
        risk_framework.invalidate()
        decisions.record("framework", f"Risk framework version {outcome['version']}: {'; '.join(outcome['changes'])}", payload["reason"], requester, second, ref,
                         {"version": outcome["version"], "changes": outcome["changes"]})
        audit.log("framework_change", approver, version=outcome["version"], changes=outcome["changes"], reason=payload["reason"], **how)
    elif kind == "sensor_change":
        decisions.record("sensor", f"Sensor {subject} {outcome['what']} (version {outcome['version']})", payload["reason"], requester, second, ref,
                         {"sensor": subject, "version": outcome["version"], "definition": payload["sensor"]})
        audit.log("sensor_change", approver, sensor=subject, version=outcome["version"], what=outcome["what"], reason=payload["reason"], **how)
    elif kind == "control_change":
        from . import compliance
        compliance.invalidate()
        decisions.record("control", f"Control {subject} {outcome['what']} (rulebook version {outcome['version']})"
                         + (f": {', '.join(outcome['changes'])}" if outcome.get("changes") else ""), payload["reason"], requester, second, ref,
                         {"control": subject, "version": outcome["version"], "definition": payload["control"]})
        audit.log("control_change", approver, control=subject, version=outcome["version"], what=outcome["what"], reason=payload["reason"], **how)
    elif kind == "agent_config":
        from . import agent_config
        agent_config.invalidate()
        decisions.record("agent", f"Agent {subject} configuration version {outcome['version']}: {'; '.join(outcome['changes']) or 'no change'}",
                         payload["reason"], requester, second, ref, {"agent": subject, "version": outcome["version"], "config": outcome["config"]})
        audit.log("agent_config_change", approver, agent=subject, version=outcome["version"], changes=outcome["changes"], reason=payload["reason"], **how)
    elif kind == "policy_change":
        from . import policies
        policies.invalidate()
        decisions.record("policy", f"Policy {subject} version {outcome['version']}: {outcome['what']}", payload["reason"], requester, second, ref,
                         {"policy": subject, "version": outcome["version"], "body": payload["policy"]})
        audit.log("policy_change", approver, policy=subject, version=outcome["version"], what=outcome["what"], reason=payload["reason"], **how)
    elif kind in ("dataset_approval", "training_run"):
        from . import training
        training.after(kind, subject, payload, requester, approver, rid, outcome, self_approved)
    elif kind in ("agent_spec", "agent_create"):
        from . import agent_specs
        what = "New agent" if kind == "agent_create" else "Agent definition"
        decisions.record("agent", f"{what} {subject}, definition {outcome['rev']}: {outcome['what']}", payload["reason"], requester, second, ref,
                         {"agent": subject, "rev": outcome["rev"], "tools": payload["spec"]["tools"], "limits": payload["spec"]["limits"]})
        audit.log(kind, approver, agent=subject, rev=outcome["rev"], what=outcome["what"], reason=payload["reason"], **how)
        agent_specs.after(kind, subject, payload, requester, approver, outcome)
    try:                                                   # an approved change may wake the risk identifier for a review (best effort)
        from . import agent_gateway
        agent_gateway.wake_on_change(rid, kind)
        agent_gateway.wake_compliance_on_change(rid, kind)
    except Exception:  # noqa: BLE001
        pass


# ---- requests -------------------------------------------------------------------------------------------------

def submit(kind: str, subject: str, payload: dict, user: dict) -> dict:
    """File a request. Returns {"status": "pending"|"applied", "id": ..., "approvers": n}; the change is made at once only when nobody else may approve it."""
    expire_old()
    pol = policy(kind)
    me = user["username"]
    validate(kind, subject, payload, me)
    acted = _policies_on_filing(kind, subject, payload, me)
    needed = 2 if acted["cosign"] else 1
    endorse_perm = acted["cosign"][0]["endorse_permission"] if acted["cosign"] else None
    notes = [policies.note(h) for h in acted["warnings"] + acted["cosign"] + acted.get("notices", [])]
    others = eligible(kind, exclude=me)
    if needed > 1 and not others:
        raise ApprovalError("a policy asks for a co-signature, but nobody else may approve this kind of request", 409)
    prev = semantic.approved_id() if kind == "model_approval" else (semantic.threshold(subject) if kind == "threshold_change" else None)
    try:
        with tx() as c:
            rid = one(c, "INSERT INTO wf.approval_requests (kind, subject, payload, requested_by, requested_unit, expires_at, approvers_needed, "
                         "endorse_permission, policy_notes) VALUES (:k, :s, CAST(:p AS jsonb), :b, :u, now() + make_interval(days => :d), :n, :ep, "
                         "CAST(:pn AS jsonb)) RETURNING id",
                      k=kind, s=subject, p=json.dumps(payload), b=me, u=user["unit"], d=pol["ttl_days"], n=needed, ep=endorse_perm,
                      pn=json.dumps(notes))["id"]
            if not others:
                outcome = _apply(kind, subject, payload, me, _label(user), rid, c)
                outcome["previous"] = prev
                run(c, "UPDATE wf.approval_requests SET state = 'approved', self_approved = true, decided_by = :b, decided_at = now(), "
                       "decision_note = 'only eligible approver', outcome = CAST(:o AS jsonb) WHERE id = :i", b=me, i=rid, o=json.dumps(outcome))
    except sa_exc.IntegrityError as e:
        if "approval_one_pending" in str(e):
            raise ApprovalError("a request for this is already waiting for approval", 409) from e
        raise
    if others:
        audit.log("approval_request", me, request=rid, kind=kind, subject=subject, waiting_for=len(others),
                  policies=[n["policy"] for n in notes], cosign=needed > 1)
        from . import notify
        notify.on_approval(rid, kind, subject, me, others)
        return {"status": "pending", "id": rid, "approvers": len(others), "policy_notes": notes, "approvers_needed": needed}
    _after(kind, subject, payload, me, me, rid, outcome, True)
    return {"status": "applied", "id": rid, "approvers": 0}


def decide(rid: int, user: dict, approve: bool, note: str = "") -> dict:
    note = (note or "").strip()
    if not approve and len(note) < 5:
        raise ApprovalError("give the reason for rejecting (at least 5 characters)")
    expire_old()
    if approve:                                            # a risk raised since the request was filed still counts: blocking policies are checked again
        pend = get(rid)
        if pend["state"] == "pending":
            pl = pend["payload"] if isinstance(pend["payload"], dict) else json.loads(pend["payload"])
            point = f"approval:{pend['kind']}"
            for h in policies.evaluate(point, pend["subject"], _policy_names(pend["kind"], pend["subject"], pl)):
                if h["mode"] == "block":
                    policies.record(h, point, pend["subject"], user["username"], {"stage": "decided", "request": rid})
                    raise ApprovalError(str(policies.PolicyBlocked(h)), 409)
            _behaviour_policies(pend, point, user)
    failure, refused = None, None
    try:
        with tx() as c:
            r = one(c, "SELECT * FROM wf.approval_requests WHERE id = :i FOR UPDATE", i=rid)
            if not r:
                raise KeyError(rid)
            if r["state"] != "pending":
                raise ApprovalError(f"this request is already {r['state']}", 409)
            pol = policy(r["kind"])
            if pol["approver_permission"] not in auth.perms_of(user["role"]) or (r["kind"] == "role_permissions" and not auth.is_top(user)):
                refused = (r["kind"], "no_permission")
                raise ApprovalError("you may not decide this kind of request", 403)
            if user["username"] == r["requested_by"]:
                refused = (r["kind"], "own_request")
                raise ApprovalError("a different person must decide a request you filed; you can withdraw it", 403)
            payload = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
            if approve and r["approvers_needed"] > 1:
                signers = [x["username"] for x in rows(c, "SELECT username FROM wf.approval_endorsements WHERE request_id = :i", i=rid)]
                if user["username"] in signers:
                    raise ApprovalError("you co-signed this request; a different person approves it", 403)
                if len(signers) < r["approvers_needed"] - 1:
                    raise ApprovalError(f"a policy asks for a co-signature first: someone holding the {r['endorse_permission']} permission "
                                        "(other than the requester and you) co-signs it", 409)
            if not approve:
                run(c, "UPDATE wf.approval_requests SET state = 'rejected', decided_by = :b, decided_at = now(), decision_note = :n WHERE id = :i", b=user["username"], n=note, i=rid)
            else:
                prev = semantic.approved_id() if r["kind"] == "model_approval" else (semantic.threshold(r["subject"]) if r["kind"] == "threshold_change" else None)
                try:
                    outcome = _apply(r["kind"], r["subject"], payload, r["requested_by"], _label(user), rid, c)
                except Exception as e:  # noqa: BLE001  the change no longer applies (a role gained a conflict, a model vanished): the request fails, nothing is changed
                    raise _Failed(f"{type(e).__name__}: {e}") from e
                outcome["previous"] = prev
                run(c, "UPDATE wf.approval_requests SET state = 'approved', decided_by = :b, decided_at = now(), decision_note = :n, outcome = CAST(:o AS jsonb) WHERE id = :i",
                    b=user["username"], n=note or None, i=rid, o=json.dumps(outcome))
    except _Failed as f:
        failure = str(f)
    except ApprovalError:
        if refused:                    # a refused attempt is evidence for the sensors (unauthorised approval)
            audit.log("approval_refused", user["username"], request=rid, kind=refused[0], reason=refused[1])
        raise
    if failure:
        with tx() as c:
            run(c, "UPDATE wf.approval_requests SET state = 'failed', decided_by = :b, decided_at = now(), decision_note = :n, outcome = CAST(:o AS jsonb) WHERE id = :i",
                b=user["username"], n=note or None, i=rid, o=json.dumps({"error": failure}))
        audit.log("approval_failed", user["username"], request=rid, kind=r["kind"], subject=r["subject"], error=failure)
        raise ApprovalError("the change could not be made, so nothing was changed: " + failure.split(": ", 1)[-1])
    if approve:
        _after(r["kind"], r["subject"], payload, r["requested_by"], user["username"], rid, outcome, False)
    audit.log("approval_decision", user["username"], request=rid, kind=r["kind"], subject=r["subject"], decision="approved" if approve else "rejected", note=note)
    return get(rid)


def withdraw(rid: int, user: dict) -> dict:
    with tx() as c:
        r = one(c, "SELECT state, requested_by FROM wf.approval_requests WHERE id = :i FOR UPDATE", i=rid)
        if not r:
            raise KeyError(rid)
        if r["requested_by"] != user["username"]:
            raise ApprovalError("only the person who filed a request withdraws it", 403)
        if r["state"] != "pending":
            raise ApprovalError(f"this request is already {r['state']}", 409)
        run(c, "UPDATE wf.approval_requests SET state = 'withdrawn', decided_at = now() WHERE id = :i", i=rid)
    audit.log("approval_withdrawn", user["username"], request=rid)
    return get(rid)


_COLS = (f"r.id, r.kind, r.subject, r.payload, r.state, r.requested_by, r.requested_unit, r.decided_by, r.decision_note, r.self_approved, r.outcome, "
         f"to_char(r.requested_at AT TIME ZONE 'UTC', '{_STAMP}') AS requested_utc, to_char(r.expires_at AT TIME ZONE 'UTC', '{_STAMP}') AS expires_utc, "
         f"to_char(r.decided_at AT TIME ZONE 'UTC', '{_STAMP}') AS decided_utc, p.approver_permission, p.description, "
         f"r.approvers_needed, r.endorse_permission, r.policy_notes, "
         f"(SELECT COALESCE(json_agg(json_build_object('username', e.username, 'note', e.note, 'at_utc', to_char(e.at AT TIME ZONE 'UTC', '{_STAMP}')) "
         f"ORDER BY e.at), '[]'::json) FROM wf.approval_endorsements e WHERE e.request_id = r.id) AS endorsements")


def get(rid: int) -> dict:
    with tx() as c:
        r = one(c, f"SELECT {_COLS} FROM wf.approval_requests r JOIN wf.approval_policy p ON p.kind = r.kind WHERE r.id = :i", i=rid)
    if not r:
        raise KeyError(rid)
    return r


def list_requests(user: dict, state: str | None = None, limit: int = 100) -> list:
    """Requests the user filed, and those they may decide."""
    expire_old()
    mine = auth.perms_of(user["role"])
    with tx() as c:
        rs = rows(c, f"SELECT {_COLS} FROM wf.approval_requests r JOIN wf.approval_policy p ON p.kind = r.kind "
                     f"WHERE (r.requested_by = :u OR p.approver_permission = ANY(:perms) OR r.endorse_permission = ANY(:perms)) "
                     f"AND (CAST(:s AS text) IS NULL OR r.state = :s) ORDER BY r.id DESC LIMIT :n",
                  u=user["username"], perms=sorted(mine), s=state, n=min(max(limit, 1), 500))
    for r in rs:
        r["can_decide"] = (r["state"] == "pending" and r["requested_by"] != user["username"] and r["approver_permission"] in mine
                           and (r["kind"] != "role_permissions" or auth.is_top(user)))
        r["can_withdraw"] = r["state"] == "pending" and r["requested_by"] == user["username"]
        signers = [e["username"] for e in (r["endorsements"] or [])]
        r["can_endorse"] = (r["state"] == "pending" and r["approvers_needed"] > 1 and r["endorse_permission"] in mine
                            and r["requested_by"] != user["username"] and user["username"] not in signers
                            and len(signers) < r["approvers_needed"] - 1)
        if r["can_decide"] and r["approvers_needed"] > 1 and (len(signers) < r["approvers_needed"] - 1 or user["username"] in signers):
            r["can_decide"] = False
            r["waiting_for_cosign"] = len(signers) < r["approvers_needed"] - 1
    return rs


# ---- policies and co-signatures -------------------------------------------------------------------------------

def _policy_names(kind: str, subject: str, payload: dict) -> list[str]:
    """What a risk may name for a policy to apply to this request: the subject, and for an agent release the agent itself."""
    names = [str(subject)]
    if kind == "agent_version":
        with tx() as c:
            v = one(c, "SELECT agent_key FROM agt.agent_versions WHERE id = :i", i=int(subject)) if str(subject).isdigit() else None
        if v:
            names.append(v["agent_key"])
    return names


def _behaviour_policies(pend: dict, point: str, user: dict) -> None:
    """Policies on the person deciding (a behaviour condition, such as approving within seconds most of the time): block refuses this person,
    cosign asks an independent co-signature before this person may approve, warn and notify are recorded (and told) and the decision goes on."""
    me = user["username"]
    for h in policies.evaluate(point, pend["subject"], context={"approver": me}):
        if not h.get("behaviour"):
            continue
        detail = {"stage": "deciding", "request": pend["id"]}
        if h["mode"] == "block":
            policies.record(h, point, pend["subject"], me, detail)
            raise ApprovalError(str(policies.PolicyBlocked(h)), 409)
        if h["mode"] == "cosign":
            with tx() as c:
                signed = one(c, "SELECT count(*) AS n FROM wf.approval_endorsements WHERE request_id = :i AND username <> :u", i=pend["id"], u=me)["n"]
                if signed:
                    continue
                policies.record(h, point, pend["subject"], me, detail)
                run(c, "UPDATE wf.approval_requests SET approvers_needed = GREATEST(approvers_needed, 2), endorse_permission = COALESCE(endorse_permission, :p), "
                       "policy_notes = policy_notes || CAST(:n AS jsonb) WHERE id = :i AND state = 'pending'",
                    p=h["endorse_permission"], n=json.dumps([policies.note(h)]), i=pend["id"])
            raise ApprovalError(f"{h['message']} The request now waits for a co-signature (someone holding the {h['endorse_permission']} permission).", 409)
        policies.record(h, point, pend["subject"], me, detail)


def _policies_on_filing(kind: str, subject: str, payload: dict, me: str) -> dict:
    try:
        return policies.enforce(f"approval:{kind}", subject, me, _policy_names(kind, subject, payload), detail={"stage": "filed"})
    except policies.PolicyBlocked as e:
        raise ApprovalError(str(e), 409) from e


def endorse(rid: int, user: dict, note: str = "") -> dict:
    """Co-sign a request a policy asked a co-signature for: a holder of the named permission, other than the requester, before the approver."""
    me = user["username"]
    with tx() as c:
        r = one(c, "SELECT * FROM wf.approval_requests WHERE id = :i FOR UPDATE", i=rid)
        if not r:
            raise KeyError(rid)
        if r["state"] != "pending":
            raise ApprovalError(f"this request is already {r['state']}", 409)
        if r["approvers_needed"] <= 1:
            raise ApprovalError("no policy asked for a co-signature on this request", 409)
        if r["endorse_permission"] not in auth.perms_of(user["role"]):
            raise ApprovalError(f"a co-signer holds the {r['endorse_permission']} permission", 403)
        if me == r["requested_by"]:
            raise ApprovalError("the person who filed a request cannot co-sign it", 403)
        n = one(c, "SELECT count(*) AS n FROM wf.approval_endorsements WHERE request_id = :i", i=rid)["n"]
        if one(c, "SELECT 1 FROM wf.approval_endorsements WHERE request_id = :i AND username = :u", i=rid, u=me):
            raise ApprovalError("you have already co-signed this request", 409)
        if n >= r["approvers_needed"] - 1:
            raise ApprovalError("this request has its co-signatures; it waits for the approver", 409)
        run(c, "INSERT INTO wf.approval_endorsements (request_id, username, note) VALUES (:i, :u, :n)", i=rid, u=me, n=(note or "").strip())
    audit.log("approval_endorsed", me, request=rid, kind=r["kind"], subject=r["subject"], note=(note or "").strip())
    try:
        from . import notify
        notify.on_approval(rid, r["kind"], r["subject"], r["requested_by"], [x for x in eligible(r["kind"], exclude=r["requested_by"]) if x != me])
    except Exception:  # noqa: BLE001
        pass
    return get(rid)
