"""Events: a disaster an analyst records, and the before/after image pairs uploaded for it in one go.

An analyst creates an event (name, hazard, date, place) and states once where its imagery comes from, its licence and that the unit may process
it (control I1). Then they upload a ZIP with one folder per image pair. Every pair becomes an ordinary upload of the event: camera metadata is
removed (I3), it is queued at once and assessed by the background worker with the approved model (P4), and its alerts go through the same
review as any other (analyst proposes, a different officer confirms). Nobody starts a batch: the analyst only inspects the results.

ZIP layout (one folder per pair; a flat ZIP is read as one pair):
  <pair>/before.tif  <pair>/after.tif           GeoTIFFs carry their own map position
  <pair>/before.jpg  <pair>/after.jpg           plain images also need <pair>/metadata.json with after_corners (and before_corners when they differ)
  <pair>/metadata.json                          optional: name, after_corners, before_corners, before_date
Names "pre", "before", "*_pre_disaster" mean the before image; "post", "after", "*_post_disaster" the after image. A pair without a before image
is still assessed; the pipeline looks for an earlier image of the same place.
"""
import io
import json
import os
import re
import secrets
import shutil
import zipfile
from pathlib import Path

from ..db.engine import one, rows, run, tx
from . import audit, auth, input_quality, policies, service, uploads
from .engines import ROOT

MAX_PAIRS = 50
MAX_ZIP_BYTES = 1 << 30                       # 1 GB as sent
MAX_FILE_BYTES = uploads.MAX_BYTES            # one image, unpacked
IMAGE = (".tif", ".tiff", ".png", ".jpg", ".jpeg")
SAMPLES = ROOT / os.path.expanduser(os.environ.get("ENVIROSENSE_SAMPLE_EVENTS_DIR") or "runs/app/sample_events")
_BEFORE = re.compile(r"(^|[_\-. ])(pre|before)([_\-. ]disaster)?$", re.I)
_AFTER = re.compile(r"(^|[_\-. ])(post|after)([_\-. ]disaster)?$", re.I)
_SAMPLE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,60}")


class EventError(ValueError):
    pass


def _new_id() -> str:
    return f"evt_{secrets.token_hex(4)}"


def approved_unet() -> str:
    from .engines import approved_default
    models = service.models()
    m = approved_default(models)
    if not m or models.get(m, {}).get("kind") != "unet":
        raise EventError("no damage model is approved for use; an administrator releases one on Models first")
    return m


# ---- events ---------------------------------------------------------------------------------------------------

def create(fields: dict, user: dict) -> dict:
    name, place = (fields.get("name") or "").strip()[:80], (fields.get("place") or "").strip()[:120]
    source, licence = (fields.get("source") or "").strip()[:200], (fields.get("licence") or "").strip()[:200]
    if len(name) < 3:
        raise EventError("give the event a name (at least 3 characters)")
    if fields.get("disaster_type") not in uploads.DISASTER_TYPES:
        raise EventError(f"hazard must be one of {', '.join(uploads.DISASTER_TYPES)}")
    date = fields.get("event_date") or None
    if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise EventError("event date must be YYYY-MM-DD")
    if len(source) < 3 or len(licence) < 2:
        raise EventError("say where the imagery comes from (source) and under which licence or agreement it may be used")
    if not fields.get("rights_confirmed"):
        raise EventError("confirm that your unit has the right to process this imagery")
    eid = _new_id()
    with tx() as c:
        run(c, "INSERT INTO ingest.events (id, unit_id, created_by, name, disaster_type, event_date, place, source, licence, rights_confirmed_by) "
               "VALUES (:i, :u, :b, :n, :t, CAST(:d AS date), :p, :s, :l, :b)",
            i=eid, u=user["unit"], b=user["username"], n=name, t=fields["disaster_type"], d=date, p=place, s=source, l=licence)
    audit.log("event_created", user["username"], eid, name=name, disaster_type=fields["disaster_type"], event_date=date, source=source, licence=licence)
    return get(eid, user)


def _row(eid: str) -> dict | None:
    with tx() as c:
        return one(c, "SELECT id, unit_id AS unit, created_by, name, disaster_type, to_char(event_date, 'YYYY-MM-DD') AS event_date, place, source, licence, "
                      "rights_confirmed_by, to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS created_utc FROM ingest.events WHERE id = :i", i=eid)


def _visible(ev: dict | None, user: dict) -> dict:
    if not ev or ev["unit"] not in auth.visible_units(user):
        raise KeyError("no such event")
    return ev


def _reviews(assessment_ids: list) -> dict:
    """Review states of the alerts of these assessments: {assessment_id: {status: n}} (an alert without a review row is a draft)."""
    if not assessment_ids:
        return {}
    with tx() as c:
        rs = rows(c, "SELECT a.assessment_id, COALESCE(r.status, 'pending') AS status, a.severity, count(*) AS n FROM core.alerts a "
                     "LEFT JOIN wf.alert_reviews r USING (assessment_id, alert_id) WHERE a.assessment_id = ANY(:a) GROUP BY 1, 2, 3", a=assessment_ids)
    out: dict = {}
    for r in rs:
        d = out.setdefault(r["assessment_id"], {"high": 0, "medium": 0})
        d[r["status"]] = d.get(r["status"], 0) + r["n"]
        d[r["severity"]] += r["n"]
    return out


def _pairs(eid: str) -> list:
    with tx() as c:
        ids = [r["id"] for r in rows(c, "SELECT id FROM ingest.uploads WHERE event_id = :e ORDER BY created_at, id", e=eid)]
    return [uploads.info(i) for i in ids]


def _summary(ev: dict, pairs: list) -> dict:
    states = {}
    for p in pairs:
        states[p["status"]["state"]] = states.get(p["status"]["state"], 0) + 1
    revs = _reviews([p["status"]["assessment_id"] for p in pairs if p["status"].get("assessment_id")])
    tot = {"alerts": 0, "high": 0, "medium": 0, "confirmed": 0, "proposed": 0, "pending": 0, "dismissed": 0, "needs_info": 0, "retracted": 0}
    for d in revs.values():
        for k in tot:
            if k != "alerts":
                tot[k] += d.get(k, 0)
        tot["alerts"] += d["high"] + d["medium"]
    return {**ev, "pairs": len(pairs), "states": states, "processing": states.get("queued", 0) + states.get("running", 0), "alerts": tot}


def list_events(user: dict) -> list:
    with tx() as c:
        ids = [r["id"] for r in rows(c, "SELECT id FROM ingest.events WHERE unit_id = ANY(:u) ORDER BY created_at DESC", u=sorted(auth.visible_units(user)))]
    return [_summary(_row(i), _pairs(i)) for i in ids]


def get(eid: str, user: dict) -> dict:
    ev = _visible(_row(eid), user)
    pairs = _pairs(eid)
    revs = _reviews([p["status"]["assessment_id"] for p in pairs if p["status"].get("assessment_id")])
    return {**_summary(ev, pairs), "items": [{**{k: p[k] for k in ("id", "name", "status", "created_utc", "created_by", "after_bounds")},
                                              "reviews": revs.get(p["status"].get("assessment_id"), {})} for p in pairs]}


# ---- adding pairs from a ZIP ----------------------------------------------------------------------------------

def _role(stem: str) -> str | None:
    s = stem.lower()
    return "before" if _BEFORE.search(s) else "after" if _AFTER.search(s) else None


def read_zip(data: bytes) -> tuple[list, list]:
    """The pairs in a ZIP: [{"key", "after": (name, bytes), "before": (name, bytes) | None, "meta": {...}}], and what was skipped, with why.
    Only names are used, never paths from the archive, so nothing is written outside the upload folders."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise EventError("the file is not a ZIP archive") from None
    groups: dict = {}
    skipped = []
    for info in z.infolist():
        if info.is_dir():
            continue
        parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
        if not parts or any(p.startswith(".") or p == "__MACOSX" for p in parts):
            continue
        fname, key = parts[-1], "/".join(parts[:-1]) or "."
        ext = Path(fname).suffix.lower()
        g = groups.setdefault(key, {})
        if fname.lower() == "metadata.json":
            try:
                g["meta"] = json.loads(z.read(info))
            except ValueError:
                skipped.append({"pair": key, "why": "metadata.json is not valid JSON"})
            continue
        if ext not in IMAGE:
            continue
        if info.file_size > MAX_FILE_BYTES:
            skipped.append({"pair": key, "why": f"{fname} is larger than {MAX_FILE_BYTES >> 20} MB"})
            continue
        role = _role(Path(fname).stem)
        if role is None:
            skipped.append({"pair": key, "why": f"{fname}: name it before/pre or after/post"})
            continue
        if role in g:
            skipped.append({"pair": key, "why": f"two {role} images ({g[role][0]}, {fname})"})
            continue
        g[role] = (fname, z.read(info))
    pairs = []
    for key in sorted(groups):
        g = groups[key]
        if "after" not in g:
            if "before" in g:
                skipped.append({"pair": key, "why": "no after image"})
            continue
        meta = g.get("meta") if isinstance(g.get("meta"), dict) else {}
        plain = Path(g["after"][0]).suffix.lower() not in (".tif", ".tiff")
        if plain and not isinstance(meta.get("after_corners"), dict):
            skipped.append({"pair": key, "why": "a plain image needs metadata.json with after_corners (west, south, east, north)"})
            continue
        pairs.append({"key": key, "after": g["after"], "before": g.get("before"), "meta": meta})
    if len(pairs) > MAX_PAIRS:
        raise EventError(f"at most {MAX_PAIRS} pairs in one go; this ZIP has {len(pairs)}")
    return pairs, skipped


def _corners(m) -> dict | None:
    if not isinstance(m, dict):
        return None
    try:
        w, s, e, n = (float(m[k]) for k in ("west", "south", "east", "north"))
    except (KeyError, TypeError, ValueError):
        raise EventError("corner coordinates need west, south, east and north in degrees") from None
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise EventError("corner coordinates need west < east and south < north")
    return {"west": w, "south": s, "east": e, "north": n}


def add_pairs(eid: str, data: bytes, user: dict, sample: str | None = None) -> dict:
    """Add the pairs of a ZIP to the event; each is queued for assessment at once. Returns the new upload ids and what was skipped."""
    ev = _visible(_row(eid), user)
    if ev["unit"] != user["unit"]:
        raise PermissionError("pairs are added by the event's own unit")
    policies.enforce_route("POST", "/api/uploads", user["username"])    # the same intake policies as a single upload (e.g. a high intake risk)
    model = approved_unet()
    pairs, skipped = read_zip(data)
    if not pairs:
        raise EventError("no image pairs found: " + ("; ".join(f"{s['pair']}: {s['why']}" for s in skipped[:5]) or "the ZIP has no images"))
    made = []
    for p in pairs:
        try:
            after_b, before_b = _corners(p["meta"].get("after_corners")), _corners(p["meta"].get("before_corners"))
        except EventError as e:
            skipped.append({"pair": p["key"], "why": str(e)})
            continue
        uid, d = uploads.new_folder()
        try:
            a = d / f"after_input{Path(p['after'][0]).suffix.lower()}"
            a.write_bytes(p["after"][1])
            b = None
            if p["before"]:
                b = d / f"before_input{Path(p['before'][0]).suffix.lower()}"
                b.write_bytes(p["before"][1])
            stripped = [input_quality.strip_metadata(f) for f in (a, b) if f is not None]
            privacy = {"removed": sorted({x for s_ in stripped for x in s_["removed"]}), "kept": next((s_["kept"] for s_ in stripped if s_["kept"]), "")}
            label = str(p["meta"].get("name") or (p["key"] if p["key"] != "." else "pair 1"))[:60]
            uploads.create(a, {"name": f"{ev['name']} · {label}"[:80], "disaster_type": ev["disaster_type"], "event_date": ev["event_date"],
                               "model_id": model, "after_bounds": after_b, "before_bounds": before_b, "review_alignment": False,
                               "source": ev["source"], "licence": ev["licence"], "rights_confirmed_by": ev["rights_confirmed_by"],
                               "privacy": privacy, "event_id": eid, "pair": p["key"]}, b)
        except Exception as e:  # noqa: BLE001  one bad pair does not stop the others
            shutil.rmtree(d, ignore_errors=True)
            skipped.append({"pair": p["key"], "why": f"{type(e).__name__}: {str(e)[:120]}"})
            continue
        audit.log("upload", user["username"], uid, event=eid, source=ev["source"], licence=ev["licence"], metadata_removed=privacy["removed"])
        made.append(uid)
    audit.log("event_pairs_added", user["username"], eid, uploads=made, skipped=len(skipped), sample=sample)
    return {"added": made, "skipped": skipped, "event": get(eid, user)}


# ---- sample events (ZIPs on the server, made by app/scripts/make_sample_event.py) ----------------------------

def samples() -> list:
    if not SAMPLES.is_dir():
        return []
    out = []
    for z in sorted(SAMPLES.glob("*.zip")):
        about = SAMPLES / f"{z.stem}.json"
        try:
            meta = json.loads(about.read_text()) if about.exists() else {}
        except ValueError:
            meta = {}
        out.append({"id": z.stem, "name": meta.get("name", z.stem), "about": meta.get("about", ""), "pairs": meta.get("pairs"),
                    "disaster_type": meta.get("disaster_type", "other"), "event_date": meta.get("event_date", ""), "place": meta.get("place", ""),
                    "source": meta.get("source", ""), "licence": meta.get("licence", ""), "mb": round(z.stat().st_size / 2 ** 20, 1)})
    return out


def sample_bytes(sample_id: str) -> bytes:
    if not _SAMPLE_ID.fullmatch(sample_id or "") or not (SAMPLES / f"{sample_id}.zip").is_file():
        raise KeyError(sample_id)
    return (SAMPLES / f"{sample_id}.zip").read_bytes()
