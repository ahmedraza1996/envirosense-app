"""FastAPI app: scenes, models, assessments, evidence crops; serves the React build at /.

  uv run uvicorn app.api.main:app --host 127.0.0.1 --port 8000      (scripts/app.sh)
"""
import json
import re
import shutil
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..db import semantic
from . import (accounts, agent_routes, audit, auth, catalogue_routes, context, engines, events, examples, geocal, geoimage, gov_routes, incident_register, risk_routes, input_quality,
               monitoring, notify, report, reviews, seed, service, training_routes, uploads)
from .scenes import catalogue, dataset_present, image_jpeg, scene



async def authenticate(request: Request):
    """Every /api route needs a rule in auth.POLICY and a signed-in user whose role holds the permission (deny by default)."""
    path = request.url.path
    if not path.startswith("/api"):
        return
    perm = auth.required(request.method, path)
    if perm is None:
        raise HTTPException(403, "no access rule exists for this route")
    if perm == "public":
        return
    bearer = request.headers.get("authorization", "")
    user = await run_in_threadpool(auth.user_from_token, request.cookies.get(auth.COOKIE) or (bearer[7:] if bearer.lower().startswith("bearer ") else None))
    if user is None:
        raise HTTPException(401, "sign in required")
    if user.get("must_change") and path not in ("/api/auth/me", "/api/auth/password"):
        raise HTTPException(403, "change your temporary password first")
    auth.set_current(user)
    if not auth.can(user, perm):
        await run_in_threadpool(audit.log, "denied", user["username"], method=request.method, path=path, needed=perm)
        raise HTTPException(403, f"your role ({user['role']}) may not do this")
    from . import policies
    try:                                                          # route policies (Policies page): a live risk can close an action
        warned = await run_in_threadpool(policies.enforce_route, request.method, path, user["username"])
    except policies.PolicyBlocked as e:
        raise HTTPException(409, str(e))
    if warned:
        request.state.policy_warning = "; ".join(h["name"] for h in warned)


app = FastAPI(title="EnviroSense damage assessment", version="0.1", dependencies=[Depends(authenticate)])


@app.middleware("http")
async def policy_header(request: Request, call_next):
    resp = await call_next(request)
    w = getattr(request.state, "policy_warning", None)
    if w:
        resp.headers["X-EnviroSense-Policy"] = w.encode("ascii", "replace").decode()[:300]
    return resp
app.include_router(accounts.router)
app.include_router(catalogue_routes.router)
app.include_router(gov_routes.router)
app.include_router(risk_routes.router)
app.include_router(agent_routes.router)
app.include_router(training_routes.router)
WEB = Path(__file__).resolve().parents[1] / "web" / "dist"


class AssessRequest(BaseModel):
    pair_id: str
    model_id: str = "clf_B"
    force: bool = False


def known_scene(pair_id):
    if not auth.in_scope(pair_id):
        raise HTTPException(404, f"unknown scene {pair_id}")
    try:
        return scene(pair_id)
    except KeyError:
        raise HTTPException(404, f"unknown scene {pair_id}")


@app.get("/api/health")
def health():
    return {"ok": True, "models": list(service.models())}


@app.get("/api/models")
def list_models():
    models = service.models()
    default = engines.approved_default(models)
    return [{"id": m["id"], "label": m["label"], "kind": m["kind"], "run": m["run_dir"].name, "test_score": m["test_score"],
             "approved_default": m["id"] == default} for m in models.values()]


@app.get("/api/scenes")
def list_scenes(split: str = "hold", disaster: str | None = None):
    df = catalogue()
    df = df[df.split == split]
    if disaster:
        df = df[df.disaster == disaster]
    return {"disasters": sorted(catalogue()[catalogue().split == split].disaster.unique().tolist()),
            "scenes": df.sort_values(["disaster", "pair_id"]).to_dict(orient="records"), "dataset": dataset_present()}


@app.get("/api/scenes/{pair_id}")
def get_scene(pair_id: str):
    return known_scene(pair_id)


@app.get("/api/scenes/{pair_id}/image/{phase}")
def get_image(pair_id: str, phase: str):
    if phase not in ("pre", "post"):
        raise HTTPException(400, "phase must be pre or post")
    if uploads.is_upload(pair_id):  # uploads: the images on the upload's own grid (before = aligned mosaic)
        try:
            path = uploads.folder(pair_id) / f"{phase}.jpg"
        except KeyError:
            path = None
        if not path or not path.exists():
            raise HTTPException(404, f"no {phase} image for {pair_id}")
        return FileResponse(path, media_type="image/jpeg")
    known_scene(pair_id)
    return FileResponse(image_jpeg(pair_id, phase), media_type="image/jpeg")


async def save_upload(f: UploadFile, dest_dir: Path, stem: str) -> Path:
    ext = Path(f.filename or "").suffix.lower()
    if ext not in uploads.EXTENSIONS:
        raise HTTPException(400, f"{f.filename}: use GeoTIFF, PNG or JPEG")
    dest, size = dest_dir / f"{stem}{ext}", 0
    with dest.open("wb") as out:
        while chunk := await f.read(1 << 20):
            size += len(chunk)
            if size > uploads.MAX_BYTES:
                raise HTTPException(413, f"{f.filename} is larger than {uploads.MAX_BYTES >> 20} MB")
            out.write(chunk)
    return dest


@app.post("/api/uploads")
async def create_upload(after: UploadFile = File(...), before: UploadFile | None = File(None),
                        name: str = Form(...), disaster_type: str = Form("other"), event_date: str = Form(""),
                        model_id: str = Form("unet_early"), west: float | None = Form(None), south: float | None = Form(None),
                        east: float | None = Form(None), north: float | None = Form(None),
                        before_west: float | None = Form(None), before_south: float | None = Form(None),
                        before_east: float | None = Form(None), before_north: float | None = Form(None),
                        review_alignment: bool = Form(False), source: str = Form(""), licence: str = Form(""), rights_confirmed: bool = Form(False)):
    """After image (+ optional before image) and metadata; processed in the background, poll GET /api/uploads/{id}.
    Plain PNG/JPEG need the after image's corner coordinates (degrees, north-up); GeoTIFFs carry their own.
    Every upload states where the imagery comes from (source), its licence, and that the uploader has the right to process it (control I1);
    camera and device metadata are removed from the files before anything else reads them (control I3)."""
    source, licence = source.strip()[:200], licence.strip()[:200]
    if len(source) < 3 or len(licence) < 2:
        raise HTTPException(400, "say where the imagery comes from (source) and under which licence or agreement it may be used")
    if not rights_confirmed:
        raise HTTPException(400, "confirm that you have the right to process these images")
    models = service.models()
    if model_id not in models or models[model_id]["kind"] != "unet":
        raise HTTPException(400, "uploads need a full-image U-Net model")
    if disaster_type not in uploads.DISASTER_TYPES:
        raise HTTPException(400, f"disaster_type must be one of {', '.join(uploads.DISASTER_TYPES)}")
    if event_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", event_date):
        raise HTTPException(400, "event_date must be YYYY-MM-DD")
    def corner_box(vals, what):
        if all(v is None for v in vals):
            return None
        w, s, e, n = vals
        if any(v is None for v in vals) or not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
            raise HTTPException(400, f"{what}: corner coordinates need west < east and south < north, in degrees")
        return {"west": w, "south": s, "east": e, "north": n}

    is_tif = lambda f: Path(f.filename or "").suffix.lower() in (".tif", ".tiff")
    bounds = corner_box([west, south, east, north], "after image")
    before_bounds = corner_box([before_west, before_south, before_east, before_north], "before image")
    if bounds is None and not is_tif(after):
        raise HTTPException(400, "plain images need corner coordinates (west, south, east, north)")
    has_before = bool(before and before.filename)
    if has_before and before_bounds is None and not is_tif(before) and bounds is None:
        raise HTTPException(400, "a plain before image needs its own corner coordinates (before_west, before_south, before_east, before_north)")
    uid, d = uploads.new_folder()
    try:
        a = await save_upload(after, d, "after_input")
        b = await save_upload(before, d, "before_input") if has_before else None
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    stripped = [input_quality.strip_metadata(f) for f in (a, b) if f is not None]
    privacy = {"removed": sorted({x for s_ in stripped for x in s_["removed"]}), "kept": next((s_["kept"] for s_ in stripped if s_["kept"]), "")}
    uploads.create(a, {"name": name.strip()[:80] or "Untitled upload", "disaster_type": disaster_type,
                       "event_date": event_date or None, "model_id": model_id, "after_bounds": bounds,
                       "before_bounds": before_bounds, "review_alignment": review_alignment, "source": source, "licence": licence,
                       "rights_confirmed_by": auth.actor(), "privacy": privacy}, b)
    audit.log("upload", auth.actor(), a.parent.name, source=source, licence=licence, metadata_removed=privacy["removed"])
    return uploads.info(uid)


@app.get("/api/uploads")
def get_uploads():
    return uploads.list_uploads(auth.visible_units(auth.current()))


@app.get("/api/uploads/{uid}")
def get_upload(uid: str):
    if not auth.in_scope(uid):
        raise HTTPException(404, f"no upload {uid}")
    try:
        return uploads.info(uid)
    except KeyError:
        raise HTTPException(404, f"no upload {uid}")


PREVIEWS = ("after", "before_placed", "before_auto", "before_manual")


def _alignment_or_404(uid: str) -> dict:
    if not auth.in_scope(uid):
        raise HTTPException(404, f"no upload {uid}")
    try:
        al = uploads.read_alignment(uid)
    except KeyError:
        raise HTTPException(404, f"no upload {uid}")
    if al is None:
        raise HTTPException(404, "the images of this upload have not been prepared yet")
    return al


@app.get("/api/uploads/{uid}/alignment")
def get_alignment(uid: str):
    """The alignment check: how the before image was placed and aligned, its quality, the input checks and the preview size."""
    return _alignment_or_404(uid)


@app.get("/api/uploads/{uid}/preview/{which}")
def get_preview(uid: str, which: str):
    _alignment_or_404(uid)
    if which not in PREVIEWS:
        raise HTTPException(400, f"which must be one of {', '.join(PREVIEWS)}")
    path = uploads.folder(uid) / f"preview_{which}.jpg"
    if not path.exists():
        raise HTTPException(404, f"no {which} preview")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class TiePoints(BaseModel):
    pairs: list[list[float]]


class AlignmentChoice(BaseModel):
    choice: str


def _alignment_action(uid: str, fn):
    _alignment_or_404(uid)
    try:
        return fn()
    except uploads.imagery.ImageryError as e:
        raise HTTPException(409, str(e))


@app.post("/api/uploads/{uid}/alignment/manual")
def manual_alignment(uid: str, body: TiePoints):
    if any(len(p) != 4 for p in body.pairs):
        raise HTTPException(400, "each pair is [x_before, y_before, x_after, y_after]")
    al = _alignment_action(uid, lambda: uploads.manual_align(uid, body.pairs, auth.actor()))
    audit.log("align_upload_manually", auth.actor(), uid, pairs=len(body.pairs), rms_m=al["manual"]["rms_m"])
    return al


@app.post("/api/uploads/{uid}/alignment/choose")
def choose_alignment(uid: str, body: AlignmentChoice):
    return _alignment_action(uid, lambda: uploads.choose_alignment(uid, body.choice))


@app.post("/api/uploads/{uid}/alignment/confirm")
def confirm_alignment(uid: str):
    al = _alignment_action(uid, lambda: uploads.confirm_alignment(uid, auth.actor()))
    audit.log("confirm_alignment", auth.actor(), uid, choice=al["choice"], quality=al["quality"]["level"])
    return uploads.info(uid)


class UploadEdit(BaseModel):
    name: str | None = None
    disaster_type: str | None = None
    event_date: str | None = None


@app.patch("/api/uploads/{uid}")
def edit_upload(uid: str, body: UploadEdit):
    if not auth.in_scope(uid):
        raise HTTPException(404, f"no upload {uid}")
    try:
        return uploads.update(uid, body.name, body.disaster_type, body.event_date)
    except KeyError:
        raise HTTPException(404, f"no upload {uid}")
    except uploads.imagery.ImageryError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/uploads/{uid}")
def delete_upload(uid: str):
    u = auth.current()
    if not auth.in_scope(uid):
        raise HTTPException(404, f"no upload {uid}")
    if "delete_upload" not in auth.perms_of(u["role"]) and (auth.owner_of(uid) or {}).get("by") != u["username"]:
        raise HTTPException(403, "an analyst can delete only their own uploads; an approving officer can delete any in their unit tree")
    try:
        uploads.delete(uid)
    except KeyError:
        raise HTTPException(404, f"no upload {uid}")
    except uploads.imagery.ImageryError as e:
        raise HTTPException(409, str(e))
    audit.log("delete_upload", auth.actor(), uid)
    return {"deleted": uid}


# ---- analyst review and export ------------------------------------------------------------------------------

def area_record_or_404(aid):
    rec = json.loads(stored(aid).read_text())
    if rec.get("kind") != "area":
        raise HTTPException(400, "alerts exist for area assessments only")
    return rec


class ReviewBody(BaseModel):
    status: str
    note: str = ""
    seconds: float | None = None            # from opening the alert to this decision (reported by the screen; for the rubber-stamp measure)
    evidence_viewed: bool | None = None


@app.get("/api/assessments/{aid}/reviews")
def get_reviews(aid: str):
    rec = area_record_or_404(aid)
    r = reviews.load(aid)
    return {"alerts": {a["alert_id"]: reviews.entry(r, a["alert_id"]) for a in rec["alerts"]}, "counts": reviews.counts(rec, r)}


@app.put("/api/assessments/{aid}/alerts/{alert_id}/review")
def put_review(aid: str, alert_id: str, body: ReviewBody):
    rec = area_record_or_404(aid)
    try:
        u = auth.current()
        e = reviews.set_review(aid, rec, alert_id, body.status, body.note, u["username"], u["role"], u["unit"], body.seconds, body.evidence_viewed)
    except PermissionError as err:
        audit.log("denied", auth.actor(), aid, alert_id=alert_id, status=body.status, why=str(err))
        raise HTTPException(403, str(err))
    except KeyError:
        raise HTTPException(404, f"no alert {alert_id} in {aid}")
    except reviews.ReviewError as err:
        raise HTTPException(400, str(err))
    audit.log("review", auth.actor(), aid, alert_id=alert_id, status=body.status, note=body.note, model=rec["model"].get("id"),
              checkpoint_sha256=(rec.get("provenance") or {}).get("checkpoint", {}).get("sha256"), seconds=body.seconds, evidence_viewed=body.evidence_viewed)
    if body.status == "retracted":            # a confirmed alert turned out wrong: that is an incident (control N2)
        incident_register.open_incident("wrong_alert", "high", f"Confirmed alert {alert_id} retracted", f"Reason given: {body.note}", auth.actor(), "check",
                                        u["unit"], {"assessment": aid, "alert_id": alert_id}, dedup_key=f"retract:{aid}:{alert_id}")
    notify.on_review(aid, rec, alert_id, body.status, u, body.note, e.get("proposed_by"))   # officers, responders or the proposer are told
    return {"alert_id": alert_id, **e, "counts": reviews.counts(rec, reviews.load(aid))}


def _include(include: str | None):
    return [x for x in (include or "").split(",") if x] or None


def _cached_context(aid):
    p = service.CACHE / "osm" / f"{aid}.json"
    return json.loads(p.read_text()) if p.exists() else None


def _export_policy(aid: str, kind: str) -> dict:
    """Policies at the export point: a blocking one refuses the download (409); a warning is recorded and sent back in a header."""
    from . import policies
    try:
        res = policies.enforce("export", aid, auth.actor(), detail={"kind": kind})
    except policies.PolicyBlocked as e:
        raise HTTPException(409, str(e))
    msgs = [w["message"] for w in res["warnings"]]
    return {"X-EnviroSense-Policy": " | ".join(msgs).encode("ascii", "ignore").decode()[:900]} if msgs else {}


@app.get("/api/assessments/{aid}/export.geojson")
def export_geojson(aid: str, layer: str = "alerts", include: str | None = None):
    """Alerts (default) or detected structures as GeoJSON (EPSG:4326). include = comma-separated review statuses;
    dismissed alerts are left out unless listed."""
    rec = area_record_or_404(aid)
    if layer not in ("alerts", "structures"):
        raise HTTPException(400, "layer must be alerts or structures")
    try:
        data = (reviews.alerts_geojson(rec, reviews.load(aid), _include(include), _cached_context(aid)) if layer == "alerts"
                else reviews.structures_geojson(rec))
    except reviews.ReviewError as e:
        raise HTTPException(400, str(e))
    pol = _export_policy(aid, f"{layer}.geojson")
    audit.log("export", auth.actor(), aid, kind=f"{layer}.geojson", include=include)
    return JSONResponse(data, media_type="application/geo+json",
                        headers={"Content-Disposition": f'attachment; filename="{layer}_{aid}.geojson"', **pol})


@app.get("/api/assessments/{aid}/export.csv", response_class=PlainTextResponse)
def export_csv(aid: str, include: str | None = None):
    rec = area_record_or_404(aid)
    try:
        text = reviews.alerts_csv(rec, reviews.load(aid), _include(include), _cached_context(aid))
    except reviews.ReviewError as e:
        raise HTTPException(400, str(e))
    pol = _export_policy(aid, "alerts.csv")
    audit.log("export", auth.actor(), aid, kind="alerts.csv", include=include)
    return PlainTextResponse(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="alerts_{aid}.csv"', **pol})


@app.get("/api/assessments/{aid}/context")
def get_context(aid: str, refresh: bool = False):
    """Facilities and roads around the alerts (OpenStreetMap). available=null while it is fetched; poll again."""
    rec = area_record_or_404(aid)
    res = context.for_assessment(aid, rec, refresh)
    return {k: v for k, v in res.items() if not k.startswith("_")}


@app.get("/api/policy")
def get_policy():
    """Upload notice and retention rule shown in the upload dialog."""
    return uploads.policy()


@app.get("/api/examples")
def get_examples():
    """Example before/after pairs the upload dialog offers (api/examples.py)."""
    return examples.list_examples()


@app.get("/api/examples/{example_id}/{name}")
def get_example_file(example_id: str, name: str):
    try:
        return FileResponse(examples.file_path(example_id, name))
    except KeyError:
        raise HTTPException(404, "no such example file")


@app.on_event("startup")
def _retention():
    seed.ensure()                                             # demo accounts (on unless ENVIROSENSE_DEMO_ACCOUNTS=0); before bootstrap, which then has nothing to do
    auth.bootstrap()
    auth.purge_sessions()
    semantic.sync_models(service.models(), engines.APPROVED)
    uploads.purge_expired()
    uploads.requeue_stale()
    uploads._ensure_worker()                                  # picks up jobs that were queued or interrupted before this start
    try:
        monitoring.check()                                    # the monitoring floors and the audit chain, once at every start
    except Exception as e:  # noqa: BLE001  a failing check must not stop the application; it is logged
        audit.log("monitoring_failed", "system (monitoring)", None, error=f"{type(e).__name__}: {e}")
    notify.start_scheduler()                                  # monitoring, reminders, escalation and email delivery every scheduler_interval_s
    notify.kick()                                             # emails queued before this start


# ---- notifications ------------------------------------------------------------------------------------------------

class EmailBody(BaseModel):
    email: str | None = None


@app.get("/api/notifications")
def get_notifications(limit: int = 50):
    return notify.inbox(auth.actor(), min(max(limit, 1), 200))


@app.post("/api/notifications/{nid}/read")
def read_notification(nid: int):
    return {"read": notify.mark_read(nid, auth.actor())}


@app.post("/api/notifications/read-all")
def read_all_notifications():
    return {"read": notify.mark_read(None, auth.actor())}


@app.post("/api/notifications/test")
def test_notification():
    return notify.send_test(auth.current())


@app.put("/api/auth/email")
def put_email(body: EmailBody):
    try:
        notify.set_email(auth.actor(), body.email)
    except Exception as e:  # noqa: BLE001  the database checks the address
        raise HTTPException(400, "that does not look like an email address") from e
    return {"email": (body.email or "").strip() or None}


@app.get("/api/gov/notifications")
def get_outbox(limit: int = 200):
    return notify.outbox(min(max(limit, 1), 1000))


@app.post("/api/gov/scheduler/run")
def run_scheduler():
    return notify.run_once(f"{auth.actor()} (run now)")


# ---- audit ------------------------------------------------------------------------------------------------------

@app.get("/api/audit")
def get_audit(assessment: str | None = None, limit: int = 200):
    """Entries from the caller's unit tree; entries from before accounts existed show only to the top unit."""
    u = auth.current()
    top = (auth.units().get(u["unit"]) or {}).get("parent") is None
    return audit.read(assessment, min(max(limit, 1), 1000), units=auth.visible_units(u), include_unscoped=top)


@app.get("/api/audit/verify")
def verify_audit():
    return audit.verify()


# ---- map offset ------------------------------------------------------------------------------------------------

class GeoOffset(BaseModel):
    east_m: float
    north_m: float
    method: str = "manual"
    note: str | None = None


@app.get("/api/assessments/{aid}/geo-offset")
def get_geo_offset(aid: str):
    return geocal.current(json.loads(stored(aid).read_text()))


@app.put("/api/assessments/{aid}/geo-offset")
def put_geo_offset(aid: str, body: GeoOffset):
    """Move image, outlines and alerts of an assessment on the street map (east / north in metres from the file's own georeference)."""
    path = stored(aid)
    rec = json.loads(path.read_text())
    if not rec["scene"].get("geotransform"):
        raise HTTPException(400, "this assessment has no georeference to move")
    try:
        entry = geocal.set_offset(rec, body.east_m, body.north_m, body.method, body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    path.write_text(json.dumps(rec))
    context.invalidate(aid)
    audit.log("map_offset", auth.actor(), aid, east_m=body.east_m, north_m=body.north_m, method=body.method, note=body.note)
    return entry


@app.post("/api/assessments/{aid}/geo-offset/measure")
def measure_geo_offset(aid: str):
    """Suggest an offset from OpenStreetMap buildings. Slow (up to a minute or two: Overpass); changes nothing."""
    rec = json.loads(stored(aid).read_text())
    try:
        return geocal.measure(rec, lambda phase: service.record_image(rec, phase))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except ConnectionError as e:
        raise HTTPException(503, str(e))


# ---- events: a disaster and the image pairs uploaded for it (api/events.py) -------------------------------------

class NewEvent(BaseModel):
    name: str
    disaster_type: str
    event_date: str = ""
    place: str = ""
    source: str
    licence: str
    rights_confirmed: bool = False


@app.get("/api/events")
def get_events():
    return events.list_events(auth.current())


@app.get("/api/events/samples")
def get_event_samples():
    """Sample events on the server (ZIPs of xBD image pairs) to try the event upload with."""
    return events.samples()


@app.post("/api/events")
def post_event(body: NewEvent):
    try:
        return events.create(body.model_dump(), auth.current())
    except events.EventError as e:
        raise HTTPException(400, str(e))


@app.get("/api/events/{eid}")
def get_event(eid: str):
    try:
        return events.get(eid, auth.current())
    except KeyError:
        raise HTTPException(404, f"no event {eid}")


@app.post("/api/events/{eid}/pairs")
async def post_event_pairs(eid: str, archive: UploadFile | None = File(None), sample: str = Form("")):
    """A ZIP of image pairs (one folder per pair, see api/events.py), or the id of a sample event. Every pair is queued for assessment at once."""
    if sample:
        try:
            data = events.sample_bytes(sample)
        except KeyError:
            raise HTTPException(404, f"no sample event {sample}")
    elif archive and archive.filename:
        if Path(archive.filename).suffix.lower() != ".zip":
            raise HTTPException(400, "upload the pairs as one .zip file")
        buf, size = bytearray(), 0
        while chunk := await archive.read(1 << 20):
            size += len(chunk)
            if size > events.MAX_ZIP_BYTES:
                raise HTTPException(413, f"the ZIP is larger than {events.MAX_ZIP_BYTES >> 20} MB")
            buf.extend(chunk)
        data = bytes(buf)
    else:
        raise HTTPException(400, "attach a .zip of image pairs, or choose a sample event")
    try:
        return events.add_pairs(eid, data, auth.current(), sample or None)
    except KeyError:
        raise HTTPException(404, f"no event {eid}")
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except events.EventError as e:
        raise HTTPException(400, str(e))
    except policies.PolicyBlocked as e:
        raise HTTPException(409, str(e))


@app.get("/api/events/{eid}/report")
def get_event_report(eid: str):
    """The event's situation report as it would be issued now, built from the records."""
    from . import dispatch
    try:
        return dispatch.event_report(eid, auth.current())
    except KeyError:
        raise HTTPException(404, f"no event {eid}")


@app.post("/api/events/{eid}/report")
def post_event_report(eid: str):
    """An officer issues the situation report to the event's responders (stored, hashed and logged)."""
    from . import dispatch
    try:
        return dispatch.issue_event_report(eid, auth.current())
    except KeyError:
        raise HTTPException(404, f"no event {eid}")


# ---- dispatch: confirmed alerts sent to the responders, and what they report back (api/dispatch.py) --------------

class DispatchUpdate(BaseModel):
    action: str
    note: str = ""


class FieldResponse(BaseModel):
    action: str
    note: str = ""
    who: str = ""


@app.get("/api/dispatch")
def get_dispatch_board():
    from . import dispatch
    return dispatch.board(auth.current())


@app.get("/api/dispatch/{did}")
def get_dispatch(did: int):
    from . import dispatch
    try:
        return dispatch.detail(did, auth.current())
    except KeyError:
        raise HTTPException(404, f"no dispatch {did}")


@app.post("/api/dispatch/{did}/update")
def post_dispatch_update(did: int, body: DispatchUpdate):
    from . import dispatch
    try:
        return dispatch.officer_update(did, body.action, body.note, auth.current())
    except KeyError:
        raise HTTPException(404, f"no dispatch {did}")
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))


@app.get("/api/field/{token}")
def get_field(token: str):
    """The responders' page behind the link in a dispatch email (no sign-in; the token is the key and only its hash is stored)."""
    from . import dispatch
    try:
        return dispatch.field_view(token)
    except KeyError:
        raise HTTPException(404, "this link is not valid")


@app.post("/api/field/{token}")
def post_field(token: str, body: FieldResponse):
    from . import dispatch
    try:
        return dispatch.field_respond(token, body.action, body.note, body.who)
    except KeyError:
        raise HTTPException(404, "this link is not valid")
    except dispatch.DispatchError as e:
        raise HTTPException(400, str(e))


@app.get("/api/field/{token}/crop/{phase}")
def get_field_crop(token: str, phase: str):
    from . import dispatch
    if phase not in ("pre", "post"):
        raise HTTPException(400, "phase must be pre or post")
    try:
        return Response(dispatch.field_crop(token, phase), media_type="image/png", headers={"Cache-Control": "no-store"})
    except (KeyError, StopIteration, FileNotFoundError):
        raise HTTPException(404, "no evidence image")


@app.post("/api/assess")
def run_assessment(req: AssessRequest):
    known_scene(req.pair_id)
    if req.model_id not in service.models():
        raise HTTPException(404, f"unknown model {req.model_id}")
    rec = service.assess(req.pair_id, req.model_id, req.force)
    return {k: rec[k] for k in ("id", "pair_id", "model", "summary", "created_utc")}


@app.post("/api/assess-area")
def run_area_assessment(req: AssessRequest):
    """Footprint-free mode: structures detected from the image, one alert per cluster of severe damage."""
    known_scene(req.pair_id)
    if req.model_id not in service.models():
        raise HTTPException(404, f"unknown model {req.model_id}")
    if service.models()[req.model_id]["kind"] != "unet":
        raise HTTPException(400, "area alerts need a full-image U-Net model")
    rec = service.assess_area(req.pair_id, req.model_id, req.force)
    audit.log("assess", auth.actor(), rec["id"], pair_id=req.pair_id, model=req.model_id, forced=req.force,
              checkpoint_sha256=(rec.get("provenance") or {}).get("checkpoint", {}).get("sha256"))
    return {"id": rec["id"], "pair_id": rec["pair_id"], "model": rec["model"], "alerts": len(rec["alerts"]),
            "summary": rec["summary"], "created_utc": rec["created_utc"]}


@app.get("/api/assessments/{aid}/features/{fid}/crop/{phase}")
def get_feature_crop(aid: str, fid: str, phase: str):
    if phase not in ("pre", "post"):
        raise HTTPException(400, "phase must be pre or post")
    stored(aid)
    try:
        return Response(service.feature_crop(aid, fid, phase), media_type="image/png")
    except StopIteration:
        raise HTTPException(404, f"no feature {fid} in {aid}")


def stored(aid):
    if not auth.in_scope(aid):
        raise HTTPException(404, f"no assessment {aid}; POST /api/assess first")
    path = service.STORE / f"{aid}.json"
    if not path.exists():
        raise HTTPException(404, f"no assessment {aid}; POST /api/assess first")
    return path


@app.get("/api/assessments/{aid}")
def get_assessment(aid: str):
    return FileResponse(stored(aid), media_type="application/json", headers={"Cache-Control": "no-cache"})   # a re-run replaces the file: always revalidate


@app.get("/api/assessments/{aid}/summary")
def get_summary(aid: str):
    rec = json.loads(stored(aid).read_text())
    keys = ("id", "kind", "scene", "model", "summary", "zones", "alerts", "alert_rule", "alert_rule_version", "isolated_severe", "benchmark",
            "scene_metrics", "review_confidence_threshold", "has_damage_map", "abstained", "abstain_reasons", "withheld_alerts")
    return {k: rec[k] for k in keys if k in rec}


@app.get("/api/assessments/{aid}/geo/{layer}")
def get_geo_layer(aid: str, layer: str):
    """North-up copy of the after / before image or the damage map for the street-map view (rotated geotransforms only)."""
    if layer not in ("pre", "post", "damage"):
        raise HTTPException(400, "layer must be pre, post or damage")
    rec = json.loads(stored(aid).read_text())
    sc = rec["scene"]
    if not sc.get("geo_bounds"):
        raise HTTPException(404, "this image is north-up already; use the ordinary image")
    out = service.CACHE / "geo" / f"{aid}_{layer}.webp"
    if not out.exists():
        import cv2
        out.parent.mkdir(parents=True, exist_ok=True)
        if layer == "damage":
            img = cv2.cvtColor(cv2.imread(str(service.STORE / f"{aid}_damage.png"), cv2.IMREAD_UNCHANGED), cv2.COLOR_BGRA2RGBA)
        else:
            img = service.record_image(rec, layer)
        out.write_bytes(geoimage.north_up(img, sc["geotransform"], sc["pixel_size_m"]))
    return FileResponse(out, media_type="image/webp")


@app.get("/api/assessments/{aid}/damage-map")
def get_damage_map(aid: str):
    path = service.STORE / f"{aid}_damage.png"
    if not path.exists():
        raise HTTPException(404, "this model has no pixel damage map")
    return FileResponse(path, media_type="image/png")


@app.get("/api/scenes/{pair_id}/buildings/{uid}/crop/{phase}")
def get_crop(pair_id: str, uid: str, phase: str):
    if phase not in ("pre", "post"):
        raise HTTPException(400, "phase must be pre or post")
    known_scene(pair_id)
    try:
        return Response(service.building_crop(pair_id, uid, phase), media_type="image/png")
    except StopIteration:
        raise HTTPException(404, f"no building {uid} in {pair_id}")


def report_or_404(fn, aid, fmt=None):
    """Reports need the export permission (route policy) and stay inside the caller's unit tree; every download is in the audit log (control E1)."""
    stored(aid)
    if fmt:
        _export_policy(aid, f"report.{fmt}")
        audit.log("export", auth.actor(), aid, kind=f"report.{fmt}")
    try:
        return fn(aid)
    except FileNotFoundError:
        raise HTTPException(404, f"no assessment {aid}; POST /api/assess first")
    except report.ReportError as e:  # internal inconsistency: never publish a report whose numbers don't add up
        raise HTTPException(500, str(e))


@app.get("/api/assessments/{aid}/report.md", response_class=PlainTextResponse)
def get_report_md(aid: str):
    text = report_or_404(report.markdown, aid, "md")
    return PlainTextResponse(text, media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="sitrep_{aid}.md"'})


@app.get("/api/assessments/{aid}/report.html", response_class=HTMLResponse)
def get_report_html(aid: str):
    return HTMLResponse(report_or_404(report.to_html, aid, "html"))


@app.get("/api/assessments/{aid}/report-map.png")
def get_report_map(aid: str):
    return Response(report_or_404(report.map_png, aid), media_type="image/png")


class WebFiles(StaticFiles):
    """React build. index.html is never cached, so a new build shows on the next reload; hashed assets cache for good."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return resp


if WEB.exists():  # React build; the API routes above take precedence
    app.mount("/", WebFiles(directory=WEB, html=True), name="web")
