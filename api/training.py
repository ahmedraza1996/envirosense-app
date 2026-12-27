"""Governed model training (schema train): datasets, training runs and their epochs.

A dataset is a folder in the xBD layout (<split>/images, labels, targets) under one of the allowed data roots. Registering it checks the layout
(every before image has an after image and both label files) and writes a manifest hash: the relative path and size of every file, the full
content of every label file and the pair-to-split file. It can be used for training only once a second person approves it (approval kind
dataset_approval); the approval is bound to that manifest, and the runner checks the files against it again before every run.

A training run is a recipe from governance/training_recipes.json with values for its parameters, never a free command. Values outside the
recipe are refused, the command is built as a list of arguments, and the request is an approval (kind training_run) a second person decides.
Once approved the run is queued; app/training/runner.py starts it when the server has room (one run at a time, at most 60% of a GPU, enough
free memory) and records its epochs and result. Runs made by hand before the application are imported as 'historical'.

Who does what: whoever holds model_approve registers datasets and asks for runs; a different holder of model_approve approves them; the runner
(no person) starts, watches and records them. The requester or an approver may cancel a run.
"""
import csv
import hashlib
import json
import math
import os
import re
import signal
import socket
from datetime import datetime, timezone
from pathlib import Path

from ..db.engine import one, rows, run, tx, using
from . import audit, auth, decisions
from .engines import ROOT

RECIPES_FILE = Path(__file__).resolve().parents[1] / "governance" / "training_recipes.json"
RUNS = ROOT / "runs"                     # run folders (runs/<name>) and the runner's logs (runs/logs); tests point it elsewhere
DEFAULT_SPLITS = ROOT / "configs" / "pair_splits.csv"
DATA_ROOTS = [ROOT / "data", *[Path(os.path.expanduser(p)) for p in os.environ.get("ENVIROSENSE_TRAIN_DATA_ROOTS", "").split(os.pathsep) if p.strip()]]
HISTORICAL = "before the application"
DATASET_ID = re.compile(r"^[a-z][a-z0-9_]{2,60}$")
RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
TRAINING_POOL = ("train", "tier3")       # the splits seg_benchmark trains on (the rest are for scoring)
_STAMP = "YYYY-MM-DD HH24:MI:SS"


class TrainingError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def recipes() -> dict:
    return json.loads(RECIPES_FILE.read_text())


def recipe(key: str) -> dict:
    r = recipes()["recipes"].get(key)
    if r is None:
        raise TrainingError(f"unknown recipe {key!r}: only the recipes in governance/training_recipes.json can be run")
    return r


def caps() -> dict:
    return recipes()["caps"]


def logs_dir() -> Path:
    return RUNS / "logs"


def run_dir_for(r: dict, name: str) -> Path:
    """Where a recipe writes its run: the smoke test is told (--runs-dir); src/seg_benchmark.py always writes to <project>/runs/<name>."""
    return (RUNS if r.get("runs_dir_arg") else ROOT / "runs") / name


def _username(label: str) -> str:
    return (label or "").split(" (", 1)[0]


def _ref_id(ref: str) -> int | None:
    m = re.fullmatch(r"approval request (\d+)", ref or "")
    return int(m.group(1)) if m else None


# ---- datasets: checking the files ------------------------------------------------------------------------------

def resolve_path(path: str) -> Path:
    """The dataset folder, which must be inside one of the allowed data roots (<project>/data and ENVIROSENSE_TRAIN_DATA_ROOTS)."""
    raw = (path or "").strip()
    if not raw:
        raise TrainingError("give the folder of the dataset")
    p = Path(os.path.expanduser(raw))
    p = (p if p.is_absolute() else ROOT / p).resolve()
    roots = [r.resolve() for r in DATA_ROOTS]
    if not any(p == r or p.is_relative_to(r) for r in roots):
        raise TrainingError(f"datasets must be inside {' or '.join(str(r) for r in roots)} (set ENVIROSENSE_TRAIN_DATA_ROOTS to allow another folder)")
    if not p.is_dir():
        raise TrainingError(f"no folder at {p}")
    return p


def splits_file_for(root: Path) -> Path | None:
    """The pair-to-split file a run uses: the dataset's own pair_splits.csv, else the project's configs/pair_splits.csv."""
    own = root / "pair_splits.csv"
    return own if own.is_file() else (DEFAULT_SPLITS if DEFAULT_SPLITS.is_file() else None)


def _files(d: Path) -> list:
    try:
        return [(e.name, e.stat().st_size) for e in os.scandir(d) if e.is_file(follow_symlinks=True)]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _sha_file(p: Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def scan(root: Path) -> dict:
    """Check an xBD-layout folder and hash it. Returns {ok, counts, files, manifest_sha256, problems, notes, splits_file}.

    The manifest covers every file of <split>/images, labels and targets by relative path and size, the content of every label file (the
    labels are what the model learns from) and the content of the pair-to-split file. It is computed from directory listings and the label
    files only, so it takes seconds on the full xBD (about 66,000 files)."""
    problems, notes, counts, lines = [], [], {}, []
    try:
        splits = sorted(e.name for e in os.scandir(root) if e.is_dir() and (Path(e.path) / "images").is_dir())
    except OSError as e:
        return {"ok": False, "counts": {}, "files": 0, "manifest_sha256": None, "problems": [f"cannot read {root}: {e}"], "notes": [], "splits_file": None}
    if not splits:
        problems.append("no <split>/images folder: this is not the xBD layout (for example train/images, train/labels)")
    pool_pairs = set()
    for split in splits:
        images, labels, targets = (_files(root / split / sub) for sub in ("images", "labels", "targets"))
        if not (root / split / "labels").is_dir():
            problems.append(f"{split}: no labels folder")
        img = {n for n, _ in images}
        lab = {n for n, _ in labels}
        tgt = {n for n, _ in targets}
        pre = {n[:-len("_pre_disaster.png")] for n in img if n.endswith("_pre_disaster.png")}
        post = {n[:-len("_post_disaster.png")] for n in img if n.endswith("_post_disaster.png")}
        pairs = pre & post
        unpaired = sorted((pre ^ post))
        unlabelled = sorted(p for p in pre | post if f"{p}_pre_disaster.json" not in lab or f"{p}_post_disaster.json" not in lab)
        with_targets = sum(1 for p in pairs if f"{p}_pre_disaster_target.png" in tgt and f"{p}_post_disaster_target.png" in tgt)
        if unpaired:
            problems.append(f"{split}: {len(unpaired)} image(s) without the matching before or after image (for example {unpaired[0]})")
        if unlabelled:
            problems.append(f"{split}: {len(unlabelled)} pair(s) without both label files (for example {unlabelled[0]})")
        if pairs and with_targets < len(pairs):
            notes.append(f"{split}: {len(pairs) - with_targets} of {len(pairs)} pairs have no target masks (make them with src/make_targets.py); "
                         "recipes that need masks refuse this dataset until then")
        counts[split] = {"pairs": len(pairs), "images": len(images), "labels": len(labels), "targets": len(targets), "with_targets": with_targets}
        if split in TRAINING_POOL:
            pool_pairs |= pairs
        for sub, listing in (("images", images), ("labels", labels), ("targets", targets)):
            for n, size in listing:
                rel = f"{split}/{sub}/{n}"
                lines.append(f"{rel}\t{size}\t{_sha_file(root / rel)}" if sub == "labels" and n.endswith(".json") else f"{rel}\t{size}")
    if splits and not any(c["pairs"] for c in counts.values()):
        problems.append("no complete before/after pair in any split")
    sf = splits_file_for(root)
    uncovered = None
    if sf is not None:
        lines.append(f"pair_splits\t{_sha_file(sf)}")
        try:
            with open(sf, newline="") as f:
                listed = {r["pair_id"] for r in csv.DictReader(f)}
            uncovered = len(pool_pairs - listed)
        except (OSError, KeyError, csv.Error):
            notes.append(f"{sf.name}: not a pair_splits file (needs a pair_id column)")
        if uncovered:
            notes.append(f"{uncovered} training pair(s) are not in {sf.name}; recipes that need the pair-to-split file refuse this dataset")
    else:
        notes.append("no pair_splits.csv for this dataset")
    lines.sort()
    manifest = hashlib.sha256("\n".join(lines).encode()).hexdigest() if lines else None
    counts["_splits"] = {"file": str(sf) if sf else None, "uncovered_training_pairs": uncovered}
    return {"ok": not problems, "counts": counts, "files": sum(1 for l in lines if not l.startswith("pair_splits\t")), "manifest_sha256": manifest,
            "problems": problems, "notes": notes, "splits_file": str(sf) if sf else None}


# ---- datasets: register, check, approve, retire ------------------------------------------------------------------

_DS_COLS = (f"d.*, to_char(d.registered_at AT TIME ZONE 'UTC', '{_STAMP}') AS registered_utc, to_char(d.checked_at AT TIME ZONE 'UTC', '{_STAMP}') AS checked_utc, "
            f"to_char(d.approved_at AT TIME ZONE 'UTC', '{_STAMP}') AS approved_utc")


def _pending(kind: str, c) -> dict:
    return {r["subject"]: r for r in rows(c, f"SELECT id, subject, requested_by, payload, to_char(requested_at AT TIME ZONE 'UTC', '{_STAMP}') AS requested_utc "
                                             "FROM wf.approval_requests WHERE kind = :k AND state = 'pending' AND expires_at > now()", k=kind)}


def _dataset_out(d: dict, pending: dict | None = None) -> dict:
    for k in ("registered_at", "checked_at", "approved_at"):
        d.pop(k, None)
    p = (pending or {}).get(d["id"])
    d["pending_approval"] = {"id": p["id"], "requested_by": p["requested_by"], "requested_utc": p["requested_utc"]} if p else None
    d["usable"] = d["state"] == "approved"
    return d


def get_dataset(did: str) -> dict:
    with tx() as c:
        d = one(c, f"SELECT {_DS_COLS} FROM train.datasets d WHERE d.id = :i", i=did)
        if not d:
            raise KeyError(did)
        return _dataset_out(d, _pending("dataset_approval", c))


def list_datasets() -> list:
    with tx() as c:
        pending = _pending("dataset_approval", c)
        return [_dataset_out(d, pending) for d in rows(c, f"SELECT {_DS_COLS} FROM train.datasets d ORDER BY d.state = 'retired', d.registered_at DESC")]


def _store_check(did: str, res: dict, c) -> dict:
    d = one(c, "SELECT state, approved_manifest FROM train.datasets WHERE id = :i FOR UPDATE", i=did)
    error = "; ".join(res["problems"]) or None
    if d["approved_manifest"]:
        if res["ok"] and res["manifest_sha256"] == d["approved_manifest"]:
            state = "approved"
        else:
            state = "failed"
            error = error or (f"the files changed since they were approved (approved manifest {d['approved_manifest'][:12]}, now "
                              f"{(res['manifest_sha256'] or 'none')[:12]}): retire this dataset and register it again")
    else:
        state = "ready" if res["ok"] else "failed"
    run(c, "UPDATE train.datasets SET state = :s, counts = CAST(:n AS jsonb), notes = CAST(:o AS jsonb), files = :f, manifest_sha256 = :m, "
           "splits_file = :sf, checked_at = now(), error = :e WHERE id = :i",
        s=state, n=json.dumps(res["counts"]), o=json.dumps(res["notes"]), f=res["files"], m=res["manifest_sha256"], sf=res["splits_file"], e=error, i=did)
    return {"state": state, "error": error}


def register_dataset(did: str, name: str, path: str, source: str, licence: str, rights_note: str, user: dict) -> dict:
    did = (did or "").strip()
    if not DATASET_ID.fullmatch(did):
        raise TrainingError("the id is 3 to 61 lower-case letters, digits or _ and starts with a letter")
    for label, v, n in (("name", name, 3), ("source", source, 3), ("licence", licence, 2), ("rights note", rights_note, 10)):
        if len((v or "").strip()) < n:
            raise TrainingError(f"give the {label} (at least {n} characters)")
    root = resolve_path(path)
    with tx() as c:
        if one(c, "SELECT 1 FROM train.datasets WHERE id = :i", i=did):
            raise TrainingError(f"a dataset {did} is already registered", 409)
        same = one(c, "SELECT id FROM train.datasets WHERE path = :p AND state <> 'retired'", p=str(root))
        if same:
            raise TrainingError(f"this folder is already registered as {same['id']}", 409)
        run(c, "INSERT INTO train.datasets (id, name, path, source, licence, rights_note, registered_by) VALUES (:i, :n, :p, :s, :l, :r, :b)",
            i=did, n=name.strip(), p=str(root), s=source.strip(), l=licence.strip(), r=rights_note.strip(), b=user["username"])
    res = scan(root)
    with tx() as c:
        st = _store_check(did, res, c)
    audit.log("dataset_registered", user["username"], dataset=did, path=str(root), state=st["state"], manifest=res["manifest_sha256"], files=res["files"],
              source=source.strip(), licence=licence.strip())
    return get_dataset(did)


def check_dataset(did: str, user: dict) -> dict:
    with tx() as c:
        d = one(c, "SELECT path, state, layout FROM train.datasets WHERE id = :i", i=did)
    if not d:
        raise KeyError(did)
    if d["state"] == "retired":
        raise TrainingError("a retired dataset is not checked again", 409)
    res = scan_feedback(Path(d["path"])) if d["layout"] == "feedback" else scan(Path(d["path"]))
    with tx() as c:
        st = _store_check(did, res, c)
    audit.log("dataset_checked", user["username"], dataset=did, state=st["state"], manifest=res["manifest_sha256"], files=res["files"], error=st["error"])
    return get_dataset(did)


# ---- an uploaded archive -------------------------------------------------------------------------------------------

UPLOADS = ROOT / "data" / "uploads"
MAX_ARCHIVE_BYTES = int(os.environ.get("ENVIROSENSE_TRAIN_MAX_ARCHIVE_GB", "20")) * 1_000_000_000
MAX_ARCHIVE_FILES = 200_000


def _safe_members(names: list[str], dest: Path) -> None:
    for n in names:
        q = (dest / n).resolve()
        if n.startswith(("/", "\\")) or ".." in Path(n).parts or not (q == dest or q.is_relative_to(dest)):
            raise TrainingError(f"the archive has an unsafe path ({n}); nothing was unpacked")


def unpack_archive(did: str, archive: Path, filename: str) -> Path:
    """Unpacks a .zip or .tar(.gz) archive into data/uploads/<id>/ safely: no absolute paths, no '..', no links, within the size and file caps.
    The folder it returns is then registered like any other (layout check, manifest, datasheet, approval)."""
    import tarfile
    import zipfile
    if not DATASET_ID.fullmatch(did or ""):
        raise TrainingError("the id is 3 to 61 lower-case letters, digits or _ and starts with a letter")
    dest = (UPLOADS / did).resolve()
    if dest.exists():
        raise TrainingError(f"data/uploads/{did} already exists", 409)
    low = filename.lower()
    try:
        if low.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if len(infos) > MAX_ARCHIVE_FILES or sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
                    raise TrainingError("the archive is larger than the upload limit")
                if any((i.external_attr >> 16) & 0o170000 == 0o120000 for i in infos):
                    raise TrainingError("the archive contains links; nothing was unpacked")
                _safe_members([i.filename for i in infos], dest)
                dest.mkdir(parents=True)
                z.extractall(dest)
        elif low.endswith((".tar", ".tar.gz", ".tgz")):
            with tarfile.open(archive) as t:
                mem = [m for m in t.getmembers() if not m.isdir()]
                if any(not m.isfile() for m in mem):
                    raise TrainingError("the archive contains links or devices; nothing was unpacked")
                if len(mem) > MAX_ARCHIVE_FILES or sum(m.size for m in mem) > MAX_ARCHIVE_BYTES:
                    raise TrainingError("the archive is larger than the upload limit")
                _safe_members([m.name for m in mem], dest)
                dest.mkdir(parents=True)
                t.extractall(dest, members=mem, filter="data")
        else:
            raise TrainingError("upload a .zip, .tar or .tar.gz archive")
    except (zipfile.BadZipFile, tarfile.TarError) as e:
        raise TrainingError(f"the archive could not be read: {e}") from e
    kids = [x for x in dest.iterdir() if not x.name.startswith(".")]
    return kids[0] if len(kids) == 1 and kids[0].is_dir() else dest        # an archive of one top folder: that folder is the dataset


def register_upload(did: str, name: str, archive: Path, filename: str, source: str, licence: str, rights_note: str, user: dict) -> dict:
    root = unpack_archive(did, archive, filename)
    audit.log("dataset_uploaded", user["username"], dataset=did, archive=filename, size=archive.stat().st_size)
    return register_dataset(did, name, str(root), source, licence, rights_note, user)


# ---- a feedback dataset from reviewed alerts ------------------------------------------------------------------------

FEEDBACK = ROOT / "data" / "feedback"


def scan_feedback(root: Path) -> dict:
    files = sorted(x for x in root.rglob("*") if x.is_file())
    h = hashlib.sha256()
    for f in files:
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + _sha_file(f).encode() + b"\n")
    problems, counts = [], {}
    lab = root / "labels.csv"
    if not lab.is_file():
        problems.append("labels.csv is missing")
    else:
        with lab.open() as fh:
            for r in csv.DictReader(fh):
                counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    if not (root / "alerts.geojson").is_file():
        problems.append("alerts.geojson is missing")
    return {"ok": not problems, "problems": problems, "counts": {"feedback": counts}, "notes": ["reviewed alerts: for checking and calibrating the "
            "model, not for training (they carry no building outlines)"], "files": len(files), "manifest_sha256": h.hexdigest(), "splits_file": None}


def build_feedback_dataset(did: str, name: str, user: dict) -> dict:
    """Exports every alert people have decided (confirmed, dismissed or retracted) with its outline, model, hazard and the reason, to
    data/feedback/<id>/, and registers it as a feedback dataset. It shows where the model was right and wrong in real use; it is used to check and
    calibrate the model, not to train it."""
    if not DATASET_ID.fullmatch(did or ""):
        raise TrainingError("the id is 3 to 61 lower-case letters, digits or _ and starts with a letter")
    if len((name or "").strip()) < 3:
        raise TrainingError("give the dataset a name")
    dest = FEEDBACK / did
    if dest.exists():
        raise TrainingError(f"data/feedback/{did} already exists", 409)
    with tx() as c:
        rs = rows(c, "SELECT r.assessment_id, r.alert_id, r.status AS outcome, r.note, r.proposed_by IS NOT NULL AS proposed, "
                     "to_char(r.reviewed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS decided_utc, a.severity, a.area_m2, a.structures, "
                     "a.severe_structures, s.model_id, COALESCE(u.disaster_type, 'benchmark') AS hazard, ST_AsGeoJSON(a.geom) AS geom "
                     "FROM wf.alert_reviews r JOIN core.alerts a USING (assessment_id, alert_id) JOIN core.assessments s ON s.id = r.assessment_id "
                     "LEFT JOIN ingest.uploads u ON u.id = s.upload_id WHERE r.status IN ('confirmed', 'dismissed', 'retracted') ORDER BY 1, 2")
    if not rs:
        raise TrainingError("no alert has been confirmed, dismissed or retracted yet: there is no feedback to export", 409)
    dest.mkdir(parents=True)
    cols = ["assessment_id", "alert_id", "outcome", "hazard", "model_id", "severity", "area_m2", "structures", "severe_structures", "decided_utc", "note"]
    with (dest / "labels.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rs:
            w.writerow({**r, "area_m2": float(r["area_m2"] or 0)})
    feats = [{"type": "Feature", "geometry": json.loads(r["geom"]) if r["geom"] else None,
              "properties": {k: (float(r[k]) if k == "area_m2" and r[k] is not None else r[k]) for k in cols}} for r in rs]
    (dest / "alerts.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    (dest / "README.md").write_text(f"# {name}\n\nReviewed alerts exported from EnviroSense by {user['username']} on "
                                    f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC: {len(rs)} alerts. confirmed = people agreed the area is "
                                    "damaged; dismissed = it was not; retracted = confirmed, then withdrawn. For checking and calibration, not training.\n")
    with tx() as c:
        run(c, "INSERT INTO train.datasets (id, name, path, layout, source, licence, rights_note, registered_by) VALUES (:i, :n, :p, 'feedback', "
               "'EnviroSense reviews', 'Internal: same terms as the reviewed imagery', 'Derived from reviews of imagery uploaded under its own rights "
               "statements; outlines and decisions only, no imagery.', :b)", i=did, n=name.strip(), p=str(dest), b=user["username"])
    res = scan_feedback(dest)
    with tx() as c:
        st = _store_check(did, res, c)
    audit.log("dataset_feedback_built", user["username"], dataset=did, alerts=len(rs), counts=res["counts"], manifest=res["manifest_sha256"], state=st["state"])
    return get_dataset(did)


DATASHEET = {"composition": "What it contains (instances, splits, labels)", "collection": "How and by whom it was collected, when and where",
             "preprocessing": "What was done to it before use (cleaning, cropping, labelling)", "uses": "What it may and may not be used for",
             "limits": "Known gaps, biases and risks (regions, hazards or sensors under-represented)"}
DATASHEET_REQUIRED = ("composition", "collection", "uses", "limits")


def set_datasheet(did: str, sheet: dict, user: dict) -> dict:
    """The dataset's datasheet (after Gebru et al., Datasheets for Datasets): required before the dataset is put forward for approval; fixed once
    the dataset is approved (a changed datasheet then means registering a new dataset)."""
    clean = {k: str((sheet or {}).get(k) or "").strip() for k in DATASHEET}
    short = [DATASHEET[k] for k in DATASHEET_REQUIRED if len(clean[k]) < 10]
    if short:
        raise TrainingError("write at least a sentence for: " + "; ".join(short))
    with tx() as c:
        d = one(c, "SELECT state FROM train.datasets WHERE id = :i", i=did)
        if not d:
            raise KeyError(did)
        if d["state"] in ("approved", "retired"):
            raise TrainingError(f"the dataset is {d['state']}: its datasheet is fixed", 409)
        run(c, "UPDATE train.datasets SET datasheet = CAST(:s AS jsonb) WHERE id = :i", s=json.dumps(clean), i=did)
    audit.log("dataset_datasheet", user["username"], dataset=did, fields=[k for k, v in clean.items() if v])
    return get_dataset(did)


def request_dataset_approval(did: str, reason: str, user: dict) -> dict:
    from . import approvals
    if len((reason or "").strip()) < 10:
        raise TrainingError("give the reason (at least 10 characters): what the data is for and why its rights allow it")
    d = get_dataset(did)
    if d["state"] != "ready":
        raise TrainingError(f"the dataset is {d['state']}: only a dataset whose check passed can be put forward" +
                            (" (it is already approved)" if d["state"] == "approved" else ""), 409)
    sheet = d.get("datasheet") or {}
    if any(len(str(sheet.get(k) or "")) < 10 for k in DATASHEET_REQUIRED):
        raise TrainingError("write the datasheet first (what it contains, how it was collected, what it may be used for, known limits)", 409)
    payload = {"dataset": did, "name": d["name"], "path": d["path"], "manifest_sha256": d["manifest_sha256"], "counts": d["counts"],
               "source": d["source"], "licence": d["licence"], "rights_note": d["rights_note"], "datasheet": sheet, "reason": reason.strip()}
    return approvals.submit("dataset_approval", did, payload, user)


def retire_dataset(did: str, reason: str, user: dict) -> dict:
    if len((reason or "").strip()) < 10:
        raise TrainingError("give the reason (at least 10 characters)")
    with tx() as c:
        d = one(c, "SELECT state FROM train.datasets WHERE id = :i FOR UPDATE", i=did)
        if not d:
            raise KeyError(did)
        if d["state"] == "retired":
            raise TrainingError("already retired", 409)
        if one(c, "SELECT 1 FROM train.runs WHERE dataset_id = :i AND state IN ('queued', 'running')", i=did):
            raise TrainingError("a queued or running run uses this dataset: cancel it first", 409)
        run(c, "UPDATE train.datasets SET state = 'retired', error = :r WHERE id = :i", i=did, r=f"retired by {user['username']}: {reason.strip()}")
    audit.log("dataset_retired", user["username"], dataset=did, reason=reason.strip())
    return get_dataset(did)


# ---- runs: checking a request against its recipe -----------------------------------------------------------------

def _num(v, kind: str):
    if isinstance(v, bool) or v is None:
        raise ValueError
    if kind == "int":
        if isinstance(v, float) and not v.is_integer():
            raise ValueError
        return int(str(v).strip()) if isinstance(v, str) else int(v)
    x = float(v)
    if not math.isfinite(x):
        raise ValueError
    return x


def check_params(r: dict, params: dict | None) -> dict:
    """The recipe's parameters with the given values (defaults for the rest). Unknown names, wrong types and values out of range are refused."""
    params = dict(params or {})
    spec = r["params"]
    unknown = sorted(set(params) - set(spec))
    if unknown:
        raise TrainingError(f"not a parameter of this recipe: {', '.join(unknown)} (allowed: {', '.join(sorted(spec))})")
    out = {}
    for k, s in spec.items():
        v = params.get(k, s["default"])
        label = s.get("label", k)
        if s["type"] == "choice":
            hit = [c for c in s["choices"] if str(c) == str(v).strip()]
            if not hit:
                raise TrainingError(f"{label}: {v!r} is not one of {', '.join(map(str, s['choices']))}")
            out[k] = hit[0]
            continue
        try:
            x = _num(v, s["type"])
        except (TypeError, ValueError):
            raise TrainingError(f"{label}: {v!r} is not {'a whole number' if s['type'] == 'int' else 'a number'}") from None
        if x < s["min"] or x > s["max"]:
            raise TrainingError(f"{label}: {x} is outside the allowed range {s['min']} to {s['max']}")
        out[k] = x
    return out


def _fmt(v) -> str:
    return repr(v) if isinstance(v, float) else str(v)


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def build_argv(rkey: str, name: str, dataset: dict, params: dict, base_dir: Path | None) -> list:
    """The command of a run as a list of arguments (the interpreter is added by the runner). Only the recipe's script, its fixed arguments, the
    dataset, the run's name, the checked parameters and the base checkpoint go in."""
    r = recipe(rkey)
    argv = [r["script"], "--name", name, *r["fixed_args"]]
    da = r.get("data_args") or {}
    if da.get("root"):
        argv += [da["root"], dataset["path"]]
    if da.get("splits") and dataset.get("splits_file"):
        argv += [da["splits"], dataset["splits_file"]]
    if r.get("runs_dir_arg"):
        argv += [r["runs_dir_arg"], str(RUNS)]
    for k in sorted(params):
        argv += [r["params"][k]["arg"], _fmt(params[k])]
    if base_dir is not None:
        argv += [r["base_run"]["arg"], _rel(base_dir / r["base_run"]["file"])]
    if r.get("needs_gpu"):
        i = argv.index("--gpu-mem-frac") if "--gpu-mem-frac" in argv else -1
        if i < 0 or float(argv[i + 1]) > caps()["gpu_mem_frac"]:
            raise TrainingError("a GPU recipe must cap its GPU memory at 60%")
    if any(not isinstance(a, str) for a in argv):
        raise TrainingError("the command could not be built")
    return argv


def _check_run(rkey: str, dataset_id: str, base_run: str | None, params: dict | None, name: str, reason: str, c) -> dict:
    """Everything a run request must satisfy; checked when it is filed and again when it is approved. Returns the checked request."""
    r = recipe(rkey)
    name = (name or "").strip()
    if not RUN_NAME.fullmatch(name):
        raise TrainingError("the run name is 3 to 64 letters, digits, _ or -, starting with a letter or digit")
    if len((reason or "").strip()) < 10:
        raise TrainingError("give the reason for the run (at least 10 characters)")
    p = check_params(r, params)
    if one(c, "SELECT 1 FROM train.runs WHERE name = :n", n=name):
        raise TrainingError(f"a run named {name} already exists", 409)
    if run_dir_for(r, name).exists():
        raise TrainingError(f"the folder {_rel(run_dir_for(r, name))} already exists: choose another name", 409)
    d = one(c, "SELECT * FROM train.datasets WHERE id = :i", i=dataset_id)
    if not d:
        raise TrainingError(f"no dataset {dataset_id!r}", 404)
    if d["layout"] != "xbd":
        raise TrainingError(f"dataset {dataset_id} holds reviewed alerts (feedback): it is for checking the model, not for training it", 409)
    if d["state"] != "approved":
        raise TrainingError(f"dataset {dataset_id} is {d['state']}, not approved: a second person must approve a dataset before it is used for training", 409)
    counts = d["counts"] or {}
    for s in r.get("needs_splits", []):
        if not (counts.get(s) or {}).get("pairs"):
            raise TrainingError(f"this recipe needs pairs in the {s} split; dataset {dataset_id} has none")
    if r.get("needs_targets"):
        short = [s for s in r.get("needs_splits", []) + list(TRAINING_POOL) if s in counts and counts[s]["with_targets"] < counts[s]["pairs"]]
        if short:
            raise TrainingError(f"this recipe needs target masks for every pair; missing in {', '.join(short)} (make them with src/make_targets.py)")
    if r.get("needs_split_file"):
        sp = counts.get("_splits") or {}
        if not sp.get("file") or sp.get("uncovered_training_pairs") not in (0,):
            raise TrainingError("this recipe needs every training pair in the pair-to-split file (pair_splits.csv in the dataset folder)")
    base_dir = None
    if base_run:
        if not (r.get("base_run") or {}).get("allowed"):
            raise TrainingError("this recipe does not continue from another run")
        b = one(c, "SELECT name, state, run_dir FROM train.runs WHERE name = :n", n=base_run)
        if not b or b["state"] not in ("completed", "historical"):
            raise TrainingError(f"no completed or historical run named {base_run!r}")
        base_dir = Path(b["run_dir"])
        if not (base_dir / r["base_run"]["file"]).is_file():
            raise TrainingError(f"run {base_run} has no {r['base_run']['file']} here, so it cannot be continued")
        want = r["base_run"].get("config_must_match") or {}
        try:
            cfg = json.loads((base_dir / "config.json").read_text())
        except (OSError, ValueError):
            cfg = {}
        wrong = [f"{k}={cfg.get(k)!r}" for k, v in want.items() if cfg.get(k) != v]
        if wrong:
            raise TrainingError(f"run {base_run} cannot be continued by this recipe ({', '.join(wrong)}; needs {want})")
    argv = build_argv(rkey, name, d, p, base_dir)
    return {"recipe": rkey, "dataset_id": dataset_id, "base_run": base_run or None, "params": p, "name": name, "reason": reason.strip(),
            "manifest_sha256": d["approved_manifest"], "argv": argv, "smoke": bool(r.get("smoke"))}


def request_run(rkey: str, dataset_id: str, base_run: str | None, params: dict | None, name: str, reason: str, user: dict) -> dict:
    """File a training run as an approval request (training_run). Nothing runs until a second person approves it."""
    from . import approvals
    if not auth.can(user, approvals.policy("training_run")["approver_permission"]):
        raise TrainingError("you may not ask for training runs", 403)
    with tx() as c:
        payload = _check_run(rkey, dataset_id, base_run, params, name, reason, c)
    return approvals.submit("training_run", payload["name"], payload, user)


# ---- approvals: called by api/approvals.py --------------------------------------------------------------------------

def apply(kind: str, subject: str, payload: dict, requester: str, approver_label: str, ref: str, c) -> dict:
    """Make an approved change inside the decision's transaction `c` (also run in a rolled-back transaction when the request is filed)."""
    rid = _ref_id(ref)
    approver = _username(approver_label)
    self_approved = rid is not None and approver == requester
    if kind == "dataset_approval":
        d = one(c, "SELECT * FROM train.datasets WHERE id = :i FOR UPDATE", i=subject)
        if not d:
            raise KeyError(subject)
        if d["state"] != "ready":
            raise TrainingError(f"the dataset is {d['state']}: only a dataset whose check passed can be approved")
        if d["manifest_sha256"] != payload.get("manifest_sha256"):
            raise TrainingError("the files of the dataset changed since the request was filed: check it again and file a new request")
        if rid is not None and not self_approved and approver == d["registered_by"]:
            raise TrainingError("the person who registered a dataset cannot approve it: a different person must")
        run(c, "UPDATE train.datasets SET state = 'approved', approved_by = :a, approved_at = now(), approval_ref = :r, approved_manifest = manifest_sha256, "
               "self_approved = :sa WHERE id = :i", a=approver_label, r=ref, sa=self_approved, i=subject)
        return {"dataset": subject, "manifest_sha256": d["manifest_sha256"], "counts": d["counts"], "self_approved": self_approved}
    if kind == "training_run":
        chk = _check_run(payload["recipe"], payload["dataset_id"], payload.get("base_run"), payload.get("params"), subject, payload.get("reason", ""), c)
        if chk["manifest_sha256"] != payload.get("manifest_sha256") or chk["argv"] != payload.get("argv"):
            raise TrainingError("the dataset or the command changed since the request was filed: file a new request")
        if rid is None:                       # checking a request as it is filed: nothing is queued
            return {"run": None, "name": subject}
        r = one(c, "INSERT INTO train.runs (name, recipe, dataset_id, base_run, params, argv, reason, requested_by, approved_by, approval_id, self_approved, "
                   "state, queued_at, run_dir) VALUES (:n, :r, :d, :b, CAST(:p AS jsonb), CAST(:a AS jsonb), :why, :by, :ap, :rid, :sa, 'queued', now(), :dir) "
                   "RETURNING id",
                n=subject, r=chk["recipe"], d=chk["dataset_id"], b=chk["base_run"], p=json.dumps(chk["params"]), a=json.dumps(chk["argv"]), why=chk["reason"],
                by=requester, ap=approver_label, rid=rid, sa=self_approved, dir=str(run_dir_for(recipe(chk["recipe"]), subject)))
        return {"run": r["id"], "name": subject, "recipe": chk["recipe"], "dataset": chk["dataset_id"], "self_approved": self_approved}
    raise TrainingError(f"unknown kind of request {kind}")


def after(kind: str, subject: str, payload: dict, requester: str, approver: str, rid: int, outcome: dict, self_approved: bool) -> None:
    """The decision log and the audit log, once the approved change is committed."""
    how = {"request": rid, "requested_by": requester, "approved_by": approver, "self_approved": self_approved}
    ref, second = f"approval request {rid}", None if self_approved else approver
    if kind == "dataset_approval":
        decisions.record("training_data", f"Dataset {subject} approved for training (manifest {payload['manifest_sha256'][:12]})", payload["reason"], requester,
                         second, ref, {"dataset": subject, "manifest_sha256": payload["manifest_sha256"], "source": payload.get("source"),
                                       "licence": payload.get("licence"), "counts": payload.get("counts")})
        audit.log("dataset_approved", approver, dataset=subject, manifest=payload["manifest_sha256"], reason=payload["reason"], **how)
    elif kind == "training_run":
        decisions.record("training", f"Training run {subject} approved: recipe {payload['recipe']} on dataset {payload['dataset_id']}"
                         + (f", continuing {payload['base_run']}" if payload.get("base_run") else ""), payload["reason"], requester, second, ref,
                         {"run": outcome.get("run"), "name": subject, "recipe": payload["recipe"], "dataset": payload["dataset_id"],
                          "params": payload["params"], "base_run": payload.get("base_run"), "argv": payload["argv"]})
        audit.log("training_queued", approver, run=outcome.get("run"), name=subject, recipe=payload["recipe"], dataset=payload["dataset_id"],
                  params=payload["params"], **how)


# ---- runs: reading ----------------------------------------------------------------------------------------------------

_RUN_COLS = (f"r.id, r.name, r.recipe, r.dataset_id, r.base_run, r.params, r.argv, r.reason, r.requested_by, r.approved_by, r.approval_id, r.self_approved, "
             f"r.state, r.pid, r.host, r.log_path, r.run_dir, r.exit_code, r.error, r.note, r.cancel_requested_by, r.val_best, r.test_score, r.candidate, "
             f"to_char(r.queued_at AT TIME ZONE 'UTC', '{_STAMP}') AS queued_utc, to_char(r.started_at AT TIME ZONE 'UTC', '{_STAMP}') AS started_utc, "
             f"to_char(r.finished_at AT TIME ZONE 'UTC', '{_STAMP}') AS finished_utc, to_char(r.heartbeat_at AT TIME ZONE 'UTC', '{_STAMP}') AS heartbeat_utc, "
             f"(SELECT count(*) FROM train.epochs e WHERE e.run_id = r.id) AS epochs_done")


def _run_out(r: dict) -> dict:
    rd = Path(r["run_dir"]) if r.get("run_dir") else None
    r["has_last"] = bool(rd and (rd / "last.pt").is_file())
    r["has_best"] = bool(rd and (rd / "best.pt").is_file())
    r["origin"] = "historical" if r["state"] == "historical" else "app"
    rec = recipes()["recipes"].get(r["recipe"])
    r["recipe_label"] = rec["label"] if rec else {"seg_benchmark": "Siamese U-Net (by hand)", "crop_classifier": "Crop classifier (by hand)"}.get(r["recipe"], r["recipe"])
    r["smoke"] = bool(rec and rec.get("smoke"))
    if r.get("epochs_done") is not None:
        r["epochs_done"] = int(r["epochs_done"])
    return r


def list_runs() -> dict:
    with tx() as c:
        runs = [_run_out(r) for r in rows(c, f"SELECT {_RUN_COLS} FROM train.runs r ORDER BY r.state = 'historical', COALESCE(r.queued_at, r.started_at) DESC NULLS LAST, r.id DESC")]
        pending = [{"request": p["id"], "name": s, "requested_by": p["requested_by"], "requested_utc": p["requested_utc"],
                    "recipe": p["payload"].get("recipe"), "dataset_id": p["payload"].get("dataset_id"), "params": p["payload"].get("params"),
                    "base_run": p["payload"].get("base_run"), "reason": p["payload"].get("reason")}
                   for s, p in _pending("training_run", c).items()]
    return {"runs": runs, "pending": pending}


def _tail(path: str | None, n: int = 200) -> list:
    if not path or not Path(path).is_file():
        return []
    with open(path, "rb") as f:
        end = f.seek(0, os.SEEK_END)
        start = f.seek(max(0, end - 256 * 1024))          # the end of the file only: a long run's log can be large
        lines = f.read().decode("utf-8", "replace").splitlines()
    return (lines[1:] if start > 0 else lines)[-n:]       # the first line read may be cut


def get_run(key) -> dict:
    with tx() as c:
        where = "r.id = :k" if str(key).isdigit() else "r.name = :k"
        r = one(c, f"SELECT {_RUN_COLS} FROM train.runs r WHERE {where}", k=int(key) if str(key).isdigit() else str(key))
        if not r:
            raise KeyError(key)
        eps = rows(c, "SELECT epoch, loss, lr, val, gpu_peak_gb, minutes FROM train.epochs WHERE run_id = :i ORDER BY epoch", i=r["id"])
    r = _run_out(r)
    r["epochs"] = eps
    r["log_tail"] = _tail(r["log_path"])
    try:
        r["config"] = json.loads((Path(r["run_dir"]) / "config.json").read_text()) if r.get("run_dir") else None
    except (OSError, ValueError):
        r["config"] = None
    try:
        r["test_metrics"] = json.loads((Path(r["run_dir"]) / "test_metrics.json").read_text()) if r.get("run_dir") else None
    except (OSError, ValueError):
        r["test_metrics"] = None
    return r


# ---- runs: cancel -------------------------------------------------------------------------------------------------------

def _kill(pid: int, sig=signal.SIGTERM) -> bool:
    try:
        os.killpg(pid, sig)                  # the runner starts each run in its own process group (data loader workers included)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False


def cancel_run(key, user: dict, reason: str = "") -> dict:
    from . import approvals
    rid = get_run(key)["id"]
    with tx() as c:
        r = one(c, "SELECT id, name, state, requested_by, pid, host FROM train.runs WHERE id = :i FOR UPDATE", i=rid)
        if r["state"] not in ("queued", "running"):
            raise TrainingError(f"the run is {r['state']}: only a queued or running run can be cancelled", 409)
        if user["username"] != r["requested_by"] and not auth.can(user, approvals.policy("training_run")["approver_permission"]):
            raise TrainingError("only the person who asked for the run, or someone who may approve runs, cancels it", 403)
        note = f"cancelled by {user['username']}" + (f": {reason.strip()}" if (reason or "").strip() else "")
        if r["state"] == "queued":
            run(c, "UPDATE train.runs SET state = 'cancelled', finished_at = now(), cancel_requested_by = :u, cancel_requested_at = now(), note = :n WHERE id = :i",
                u=user["username"], n=note, i=rid)
        else:
            run(c, "UPDATE train.runs SET cancel_requested_by = :u, cancel_requested_at = now(), note = :n WHERE id = :i", u=user["username"], n=note, i=rid)
    killed = False
    if r["state"] == "running" and r["pid"] and r["host"] == socket.gethostname():
        killed = _kill(r["pid"])               # the runner records the end within seconds; it also kills the run itself if this did not reach it
    audit.log("training_cancelled" if r["state"] == "queued" else "training_cancel_requested", user["username"], run=rid, name=r["name"],
              was=r["state"], signalled=killed, reason=(reason or "").strip() or None)
    return get_run(rid)


# ---- runs made before the application -------------------------------------------------------------------------------

def _epoch_row(rec: dict) -> dict | None:
    if not isinstance(rec, dict) or not isinstance(rec.get("epoch"), int) or rec["epoch"] < 0:
        return None
    val = rec.get("val") if isinstance(rec.get("val"), dict) else None
    minutes = rec.get("train_min")
    if minutes is None and isinstance(rec.get("train_s"), (int, float)):
        minutes = round(rec["train_s"] / 60, 2)
    loss = rec.get("loss", rec.get("train_loss"))
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None
    return {"epoch": rec["epoch"], "loss": num(loss), "lr": num(rec.get("lr")), "val": json.dumps(val) if val else None,
            "gpu_peak_gb": num(rec.get("gpu_peak_gb")), "minutes": num(minutes)}


def val_score(val: dict | None) -> float | None:
    if not isinstance(val, dict):
        return None
    v = val.get("score", val.get("macro_f1"))
    return float(v) if isinstance(v, (int, float)) else None


def read_log(path: Path) -> list:
    """The epochs of a run's log.jsonl (lines that are not epoch records, or not yet complete, are skipped)."""
    out = []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            e = _epoch_row(json.loads(line))
        except ValueError:
            continue
        if e:
            out.append(e)
    return out


def record_epochs(run_id: int, epochs: list, c=None) -> int:
    n = 0
    with using(c) as conn:
        for e in epochs:
            n += run(conn, "INSERT INTO train.epochs (run_id, epoch, loss, lr, val, gpu_peak_gb, minutes) VALUES (:r, :epoch, :loss, :lr, CAST(:val AS jsonb), "
                           ":gpu_peak_gb, :minutes) ON CONFLICT (run_id, epoch) DO NOTHING", r=run_id, **e).rowcount
    return n


def test_score_of(run_dir: Path) -> float | None:
    try:
        v = json.loads((run_dir / "test_metrics.json").read_text()).get("test", {}).get("score")
        return float(v) if isinstance(v, (int, float)) else None
    except (OSError, ValueError, AttributeError):
        return None


def _utc(s: str | None):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if s else None
    except ValueError:
        return None


def import_history(user: dict | None = None) -> dict:
    """Run folders under runs/ made by hand before the application (config.json and log.jsonl) become runs in state 'historical', with their
    epochs. Running it again adds only folders not imported yet."""
    added, skipped = [], 0
    base = RUNS
    for d in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        if not ((d / "config.json").is_file() and (d / "log.jsonl").is_file()) or not RUN_NAME.fullmatch(d.name):
            continue
        try:
            cfg = json.loads((d / "config.json").read_text())
        except ValueError:
            continue
        if cfg.get("smoke_test"):
            continue
        rkey = "seg_benchmark" if "encoder" in cfg else "crop_classifier" if "arch" in cfg else "by_hand"
        eps = read_log(d / "log.jsonl")
        vals = [s for s in (val_score(json.loads(e["val"])) if e["val"] else None for e in eps) if s is not None]
        with tx() as c:
            r = one(c, "INSERT INTO train.runs (name, recipe, params, argv, reason, requested_by, state, started_at, finished_at, run_dir, val_best, test_score) "
                       "VALUES (:n, :r, CAST(:p AS jsonb), CAST(:a AS jsonb), :why, :by, 'historical', :s, :f, :dir, :vb, :ts) ON CONFLICT (name) DO NOTHING RETURNING id",
                    n=d.name, r=rkey, p=json.dumps(cfg, default=str), a=json.dumps(str(cfg.get("command", "")).split()),
                    why=f"Trained by hand {HISTORICAL} (imported from runs/{d.name})", by=HISTORICAL, s=_utc(cfg.get("started_utc")),
                    f=datetime.fromtimestamp((d / "log.jsonl").stat().st_mtime, timezone.utc), dir=str(d), vb=max(vals) if vals else None, ts=test_score_of(d))
            if not r:
                skipped += 1
                continue
            record_epochs(r["id"], eps, c)
        added.append(d.name)
    if added:
        audit.log("training_history_imported", user["username"] if user else "runner", runs=added)
    return {"imported": added, "already": skipped}


# ---- results for the model registry ---------------------------------------------------------------------------------

def candidates() -> list:
    """Completed runs with a checkpoint and test scores, in the shape of engines.discover_models() entries. Smoke-test runs are marked (smoke_test):
    their checkpoint is a placeholder, not a model."""
    with tx() as c:
        rs = rows(c, "SELECT id, name, recipe, dataset_id, run_dir, state FROM train.runs WHERE state = 'completed' ORDER BY finished_at, id")
    return [x for x in (candidate_of(r) for r in rs) if x]


def candidate_of(r: dict) -> dict | None:
    """The model candidate of one completed run (id, name, recipe, dataset_id, run_dir), or None without best.pt and test_metrics.json."""
    d = Path(r["run_dir"])
    if r.get("state") != "completed" or not ((d / "best.pt").is_file() and (d / "test_metrics.json").is_file()):
        return None
    rec = recipes()["recipes"].get(r["recipe"]) or {}
    smoke = bool(rec.get("smoke"))
    return {"id": f"trained_{r['name']}", "label": f"{'SMOKE TEST (not a model): ' if smoke else ''}{rec.get('label', r['recipe'])}, run {r['name']}",
            "kind": "unet", "run_dir": d, "test_score": test_score_of(d), "run_id": r["id"], "recipe": r["recipe"], "dataset_id": r.get("dataset_id"),
            "smoke_test": smoke}


# ---- overview -------------------------------------------------------------------------------------------------------

def runner_status() -> dict:
    hb = logs_dir() / "trainer.heartbeat"
    try:
        info = json.loads(hb.read_text())
        age = datetime.now(timezone.utc).timestamp() - hb.stat().st_mtime
    except (OSError, ValueError):
        return {"active": False, "last_seen_utc": None, "host": None}
    return {"active": age < 90, "last_seen_utc": datetime.fromtimestamp(hb.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), **info}


def public_recipes() -> dict:
    out = {}
    for k, r in recipes()["recipes"].items():
        out[k] = {"label": r["label"], "about": r["about"], "smoke": bool(r.get("smoke")), "needs_gpu": bool(r.get("needs_gpu")),
                  "needs_splits": r.get("needs_splits", []), "needs_targets": bool(r.get("needs_targets")), "base_run": bool((r.get("base_run") or {}).get("allowed")),
                  "max_hours": r.get("max_hours"), "script": r["script"], "fixed_args": r["fixed_args"], "params": r["params"]}
    return out


def overview(user: dict) -> dict:
    from . import approvals
    with tx() as c:
        counts = {s: int(n) for s, n in ((r["state"], r["n"]) for r in rows(c, "SELECT state, count(*) AS n FROM train.runs GROUP BY state"))}
        ds = {s: int(n) for s, n in ((r["state"], r["n"]) for r in rows(c, "SELECT state, count(*) AS n FROM train.datasets GROUP BY state"))}
    perm = approvals.policy("training_run")["approver_permission"]
    return {"recipes": public_recipes(), "caps": caps(), "runner": runner_status(), "runs": counts, "datasets": ds, "approver_permission": perm,
            "can_request": auth.can(user, perm), "other_approvers": len(approvals.eligible("training_run", exclude=user["username"])),
            "data_roots": [str(r) for r in DATA_ROOTS]}


# ---- how a dataset folder is organised (shown on the Datasets tab and in docs/training_data.md) ----------------------

LAYOUT_TREE = """my_dataset/                          <- register this folder (inside data/ on the server), or upload it as .zip / .tar.gz
├── train/                           <- training pairs (train and tier3 are trained on; 10% kept aside for validation)
│   ├── images/
│   │   ├── <id>_pre_disaster.png         before image, 1024 x 1024 px, RGB, about 0.3 to 0.8 m per pixel
│   │   └── <id>_post_disaster.png        after image of the same area, same size
│   ├── labels/
│   │   ├── <id>_pre_disaster.json        xBD label file: every building as a pixel polygon (features.xy[].wkt)
│   │   └── <id>_post_disaster.json       the same buildings with properties.subtype: no-damage | minor-damage | major-damage | destroyed
│   └── targets/                         (made by src/make_targets.py if missing)
│       ├── <id>_pre_disaster_target.png  mask: 0 = background, 1 = building
│       └── <id>_post_disaster_target.png mask: 0 = background, 1 no / 2 minor / 3 major / 4 destroyed
├── tier3/                           <- optional, more training pairs, same structure
├── test/                            <- scored after training, same structure (never trained on)
├── hold/                            <- scored after training, same structure (never trained on)
└── pair_splits.csv                  <- optional: pair_id, official_split, disaster, disaster_type, group, fold
                                        (without it, configs/pair_splits.csv of the project is used)"""

LAYOUT_RULES = [
    "<id> is the same for a before image, its after image, their two label files and their two masks (for example hurricane-harvey_00000198).",
    "Every before image needs its after image and both label files, or the check fails and names the first pair that does not.",
    "The fine-tuning recipe needs the train, test and hold folders, the target masks for every pair, and every training pair listed in the "
    "pair-to-split file. The check lists what is missing.",
    "Images and labels follow the xBD dataset (xview2.org) exactly, so an xBD download can be registered as it is; masks are made from the labels "
    "with python src/make_targets.py.",
    "A feedback dataset (reviewed alerts) is made by the application and is used to check the model, not to train it.",
]


def layout_guide() -> dict:
    rec = recipes()["recipes"]
    return {"tree": LAYOUT_TREE, "rules": LAYOUT_RULES, "datasheet": DATASHEET, "datasheet_required": list(DATASHEET_REQUIRED),
            "recipes": {k: {"label": r.get("label"), "needs_splits": r.get("needs_splits", []), "needs_targets": bool(r.get("needs_targets")),
                            "needs_split_file": bool(r.get("needs_split_file"))} for k, r in rec.items()},
            "archive_limit_gb": MAX_ARCHIVE_BYTES // 1_000_000_000}
