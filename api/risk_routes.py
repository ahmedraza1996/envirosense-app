"""Routes of the risk engine: the risk framework, the sensors and the risk signals. Who may call each is a row of iam.route_policy (migration 0013)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import approvals, auth, risk_framework, risks, sensors

router = APIRouter()


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except approvals.ApprovalError as e:
        raise HTTPException(e.status, str(e))
    except (risk_framework.FrameworkError, sensors.SensorError, risks.RiskError, ValueError) as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(404, f"not found: {e}")


# ---- the framework ------------------------------------------------------------------------------------------------

@router.get("/api/gov/risk-framework")
def get_framework():
    from ..db.engine import one, tx
    with tx() as c:
        pending = one(c, "SELECT id, requested_by, payload->>'reason' AS reason FROM wf.approval_requests WHERE kind = 'framework_change' AND state = 'pending'")
    return {"framework": risk_framework.current(), "history": risk_framework.history(), "pending": pending}


class FrameworkChange(BaseModel):
    framework: dict
    reason: str


@router.post("/api/gov/risk-framework")
def post_framework(body: FrameworkChange):
    return _call(risk_framework.propose, body.framework, body.reason, auth.current())


# ---- sensors ------------------------------------------------------------------------------------------------------

@router.get("/api/gov/sensors")
def get_sensors():
    return sensors.listing()


@router.get("/api/gov/sensors/{sid}")
def get_sensor(sid: str):
    return _call(sensors.get, sid)


class SensorChange(BaseModel):
    sensor: dict
    reason: str = ""


@router.post("/api/gov/sensors")
def post_sensor(body: SensorChange):
    """Propose a new sensor, a change, or switching one off or on; a second risk owner approves it."""
    return _call(sensors.propose, body.sensor, body.reason, auth.current())


@router.post("/api/gov/sensors/test")
def test_sensor(body: SensorChange):
    """What the definition would report now (a measure) or over the last 7 days (an event). Records nothing."""
    return _call(sensors.dry_run, body.sensor)


@router.post("/api/gov/sensors/run")
def run_sensors():
    from . import monitoring
    raised = monitoring.check(auth.actor())
    return {"incidents": [i.get("id") for i in raised], "signals": sensors.counts()}


# ---- signals ------------------------------------------------------------------------------------------------------

@router.get("/api/gov/risk-signals")
def get_signals(state: str | None = "open"):
    return {"signals": sensors.signals(None if state == "all" else state), "counts": sensors.counts()}


class SignalDismiss(BaseModel):
    note: str = ""


@router.post("/api/gov/risk-signals/{sig_id}/dismiss")
def dismiss_signal(sig_id: int, body: SignalDismiss):
    return _call(sensors.dismiss, sig_id, auth.current(), body.note)


class SignalProposal(BaseModel):
    signal_ids: list[int] = []
    note: str = ""
    risk_id: str | None = None
    risk: str | None = None
    cause: str | None = None
    category: str | None = None
    subcategory: str | None = None
    component: str | None = None
    likelihood: int | None = None
    severity: int | None = None
    owner: str | None = None


@router.post("/api/gov/risk-signals/{sig_id}/propose")
def propose_from_signal(sig_id: int, body: SignalProposal):
    ids = sorted({sig_id, *body.signal_ids})
    fields = body.model_dump(exclude={"signal_ids", "note"})
    return _call(sensors.propose_risk, ids, auth.current(), fields, body.note)
