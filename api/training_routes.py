"""Routes of the training module: datasets, training runs and the history of runs made before the application. Who may call each is a row of
iam.route_policy (migration 0016): reading needs audit, asking for anything needs model_approve. The rules themselves are in api/training.py."""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from . import approvals, auth, training

router = APIRouter()


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (training.TrainingError, approvals.ApprovalError) as e:
        raise HTTPException(e.status, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(404, f"not found: {e}")


class NewDataset(BaseModel):
    id: str
    name: str
    path: str
    source: str
    licence: str
    rights_note: str


class Reason(BaseModel):
    reason: str = ""


class NewRun(BaseModel):
    recipe: str
    dataset_id: str
    name: str
    reason: str
    base_run: str | None = None
    params: dict = {}


@router.get("/api/training/overview")
def get_overview():
    return _call(training.overview, auth.current())


@router.get("/api/training/datasets")
def get_datasets():
    return training.list_datasets()


@router.get("/api/training/datasets/{did}")
def get_dataset(did: str):
    return _call(training.get_dataset, did)


@router.post("/api/training/datasets")
def post_dataset(body: NewDataset):
    return _call(training.register_dataset, body.id, body.name, body.path, body.source, body.licence, body.rights_note, auth.current())


@router.post("/api/training/datasets/{did}/check")
def post_check(did: str):
    return _call(training.check_dataset, did, auth.current())


@router.post("/api/training/datasets/{did}/request-approval")
def post_dataset_approval(did: str, body: Reason):
    return {"approval": _call(training.request_dataset_approval, did, body.reason, auth.current())}


@router.post("/api/training/datasets/{did}/retire")
def post_retire(did: str, body: Reason):
    return _call(training.retire_dataset, did, body.reason, auth.current())


@router.get("/api/training/runs")
def get_runs():
    return training.list_runs()


@router.get("/api/training/runs/{key}")
def get_run(key: str):
    return _call(training.get_run, key)


@router.post("/api/training/runs")
def post_run(body: NewRun):
    return {"approval": _call(training.request_run, body.recipe, body.dataset_id, body.base_run or None, body.params, body.name, body.reason, auth.current())}


@router.post("/api/training/runs/{key}/cancel")
def post_cancel(key: str, body: Reason):
    return _call(training.cancel_run, key, auth.current(), body.reason)


@router.post("/api/training/import-history")
def post_import():
    return _call(training.import_history, auth.current())


class Datasheet(BaseModel):
    datasheet: dict


class FeedbackDataset(BaseModel):
    id: str
    name: str


@router.post("/api/training/datasets/{did}/datasheet")
def post_datasheet(did: str, body: Datasheet):
    """The dataset's datasheet: required before it is put forward for approval."""
    return _call(training.set_datasheet, did, body.datasheet, auth.current())


@router.post("/api/training/datasets/feedback")
def post_feedback_dataset(body: FeedbackDataset):
    """Export the reviewed alerts (confirmed, dismissed, retracted) as a feedback dataset, for checking and calibrating the model."""
    return _call(training.build_feedback_dataset, body.id, body.name, auth.current())


@router.post("/api/training/datasets/upload")
async def post_dataset_upload(request: Request):
    """Upload a .zip or .tar(.gz) of a dataset folder (multipart: file, id, name, source, licence, rights_note); it is unpacked safely into
    data/uploads/<id>/ and registered like a folder on the server."""
    import shutil
    import tempfile
    form = await request.form()
    f = form.get("file")
    if f is None or not getattr(f, "filename", None):
        raise HTTPException(400, "attach the archive (field file)")
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(f.filename).suffix) as tmp:
        shutil.copyfileobj(f.file, tmp)
        path = Path(tmp.name)
    try:
        return _call(training.register_upload, str(form.get("id") or ""), str(form.get("name") or ""), path, f.filename, str(form.get("source") or ""),
                     str(form.get("licence") or ""), str(form.get("rights_note") or ""), auth.current())
    finally:
        path.unlink(missing_ok=True)


@router.get("/api/training/layout")
def get_layout():
    """How a dataset folder must be organised for each recipe (shown on the Datasets tab)."""
    return training.layout_guide()
