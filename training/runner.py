"""The training runner: starts approved training runs, one at a time, and records what they do.

  python -m app.training.runner            look every 15 s (app/scripts/trainer.sh start|stop|status runs it in the background)
  python -m app.training.runner --once     one look, then exit

Each look (run_once):
  1. a run marked running whose heartbeat is older than 10 minutes and whose process is gone is marked failed (the process died)
  2. a run still running here is watched until it ends (also one the runner did not start itself, after a restart of the runner)
  3. otherwise the oldest queued run is taken (FOR UPDATE SKIP LOCKED) and started only when the server has room: no other run, no training
     process started by hand, at least 2 GB of free memory, and for a GPU recipe a GPU with at least 60% of its memory free. If not, the run
     stays queued with a note saying why; nothing is retried in a loop. Before starting, the dataset's files are checked against the
     approved manifest again.
  4. the run is a subprocess (the recipe's argument list, never a shell), in its own process group, working directory the project root,
     output in runs/logs/train_<id>.log, the dataset's manifest in ENVIROSENSE_DATA_MANIFEST. While it runs the runner updates the heartbeat,
     copies new epochs of runs/<name>/log.jsonl to train.epochs, stops it when it is cancelled or exceeds the recipe's hours, and at the end
     records completed or failed, the best validation score, the test score and, for a completed run, the model candidate.
"""
import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ..api import audit, training
from ..db.engine import one, rows, run, tx

POLL = 5.0                 # seconds between looks at a running process
TICK = 15.0                # seconds between looks at the queue
STALE_MINUTES = 10
KILL_GRACE = 30.0          # seconds between SIGTERM and SIGKILL
HOST = socket.gethostname()
_stop = False
_children: dict = {}       # run id -> the Popen of a run this process started (so its exit status is known)


# ---- what the server has free ---------------------------------------------------------------------------------------

def free_ram_gb() -> float | None:
    """Memory available to new processes (Linux MemAvailable; macOS free + inactive + purgeable pages), in GB."""
    try:
        with open("/proc/meminfo") as f:
            return next(int(l.split()[1]) for l in f if l.startswith("MemAvailable")) / 2**20
    except (OSError, StopIteration):
        pass
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int(out.split("page size of", 1)[1].split()[0])
        pages = sum(int(l.rsplit(":", 1)[1].strip().rstrip(".")) for l in out.splitlines()
                    if l.startswith(("Pages free", "Pages inactive", "Pages purgeable")))
        return pages * page / 2**30
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return None


def gpus() -> list | None:
    """[(index, total MB, free MB)] from nvidia-smi, or None when this host has no NVIDIA GPU."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.total,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return [tuple(int(x) for x in l.split(",")) for l in out.strip().splitlines() if l.strip()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def outside_training() -> list:
    """Training processes started by hand (outside the application): the server runs one training at a time."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    with tx() as c:
        ours = {r["pid"] for r in rows(c, "SELECT pid FROM train.runs WHERE state = 'running' AND pid IS NOT NULL")}
    found = []
    for line in out.splitlines():
        pid_s, _, cmd = line.strip().partition(" ")
        if not pid_s.isdigit() or "python" not in cmd or "seg_benchmark.py" not in cmd:
            continue
        pid = int(pid_s)
        try:
            group = os.getpgid(pid)
        except OSError:
            continue
        if pid not in ours and group not in ours:      # a run of ours (and its data loader workers) is in the run's own process group
            found.append(pid)
    return found


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    for proc in _children.values():        # a child of this process that ended is a zombie until it is waited for
        if proc.pid == pid:
            return proc.poll() is None
    return True


def room_for(r: dict) -> tuple[str | None, list]:
    """(why the run cannot start now or None, extra arguments such as the GPU chosen)."""
    cap = training.caps()
    ram = free_ram_gb()
    if ram is not None and ram < cap["min_free_ram_gb"]:
        return f"waiting: only {ram:.1f} GB of memory free, at least {cap['min_free_ram_gb']:g} GB needed", []
    other = outside_training()
    if other:
        return f"waiting: a training process started outside the application is running (pid {', '.join(map(str, other))})", []
    rec = training.recipe(r["recipe"])
    if not rec.get("needs_gpu"):
        return None, []
    g = gpus()
    if g is None:
        return "waiting: this recipe needs a GPU and this host has none (no nvidia-smi)", []
    if not g:
        return "waiting: nvidia-smi did not answer", []
    idx, total, free = max(g, key=lambda x: x[2] / max(x[1], 1))
    if free < cap["min_free_gpu_frac"] * total:
        return f"waiting: the freest GPU ({idx}) has {free} of {total} MB free; at least {cap['min_free_gpu_frac']:.0%} needed", []
    return None, [rec["gpu_arg"], str(idx)] if rec.get("gpu_arg") else []


# ---- recording ----------------------------------------------------------------------------------------------------------

def _heartbeat_file(state: str, run_id: int | None = None) -> None:
    d = training.logs_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "trainer.heartbeat").write_text(json.dumps({"host": HOST, "pid": os.getpid(), "state": state, "run": run_id}))


def ingest(run_id: int, run_dir: Path) -> int:
    return training.record_epochs(run_id, training.read_log(run_dir / "log.jsonl"))


def _last_lines(path: str | None, n: int = 3) -> str:
    return " | ".join(l.strip() for l in training._tail(path, n) if l.strip())[-500:]


def finish(r: dict, exit_code: int | None, reason: str | None = None) -> dict:
    """Record the end of a run: completed when it exited 0 with the recipe's outputs, cancelled when someone asked, else failed."""
    run_dir = Path(r["run_dir"])
    ingest(r["id"], run_dir)
    rec = training.recipes()["recipes"].get(r["recipe"]) or {}
    missing = [f for f in rec.get("outputs", []) if not (run_dir / f).is_file()]
    with tx() as c:
        cur = one(c, "SELECT state, cancel_requested_by, started_at FROM train.runs WHERE id = :i FOR UPDATE", i=r["id"])
        if cur["state"] != "running":
            return {"run": r["id"], "state": cur["state"]}
        vals = [training.val_score(e["val"]) for e in rows(c, "SELECT val FROM train.epochs WHERE run_id = :i", i=r["id"])]
        vals = [v for v in vals if v is not None]
        test = training.test_score_of(run_dir)
        error = None
        if cur["cancel_requested_by"]:
            state = "cancelled"
        elif reason:
            state, error = "failed", reason
        elif exit_code == 0 and not missing:
            state = "completed"
        elif exit_code is None and not missing:           # a run the runner found after a restart: no exit status, judged by its outputs
            state = "completed"
        else:
            state = "failed"
            error = (f"exit code {exit_code}" if exit_code not in (None, 0) else "the process ended") + \
                    (f"; missing {', '.join(missing)}" if missing else "") + (f"; last output: {_last_lines(r.get('log_path'))}" if r.get("log_path") else "")
        cand = training.candidate_of({**r, "state": state}) if state == "completed" else None
        run(c, "UPDATE train.runs SET state = :s, finished_at = now(), heartbeat_at = now(), exit_code = :x, error = :e, val_best = :v, test_score = :t, "
               "candidate = CAST(:cd AS jsonb) WHERE id = :i",
            s=state, x=exit_code, e=error, v=max(vals) if vals else None, t=test, cd=json.dumps(cand, default=str) if cand else None, i=r["id"])
    audit.log("training_finished", "runner", run=r["id"], name=r["name"], state=state, exit_code=exit_code, val_best=max(vals) if vals else None,
              test_score=test, error=error, host=HOST)
    return {"run": r["id"], "state": state, "exit_code": exit_code, "test_score": test, "error": error}


def mark_stale() -> list:
    """Runs marked running whose heartbeat stopped more than 10 minutes ago and whose process is gone: failed (or cancelled, if asked)."""
    with tx() as c:
        stale = rows(c, "SELECT id, name, recipe, run_dir, log_path, pid, host FROM train.runs WHERE state = 'running' "
                        "AND heartbeat_at < now() - make_interval(mins => :m)", m=STALE_MINUTES)
    out = []
    for r in stale:
        if r["host"] == HOST and _alive(r["pid"]):
            continue                                       # still running here: the runner was away; it is watched again below
        if r["host"] not in (HOST, None):
            continue                                       # another host's runner looks after it
        out.append(finish(r, None, f"no heartbeat for more than {STALE_MINUTES} minutes and the process is gone (it died or the server restarted)"))
    return out


# ---- starting and watching ----------------------------------------------------------------------------------------------

def _env(manifest: str | None, needs_gpu: bool) -> dict:
    env = {k: v for k, v in os.environ.items() if "DATABASE" not in k and not k.startswith("ENVIROSENSE_SMTP")}   # a training job needs no database or mail secrets
    env["PYTHONUNBUFFERED"] = "1"
    if manifest:
        env["ENVIROSENSE_DATA_MANIFEST"] = manifest
    if not needs_gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def start_next() -> dict | None:
    """Take the oldest queued run and start it if the server has room. Returns what happened, or None when nothing is queued."""
    with tx() as c:
        if one(c, "SELECT id FROM train.runs WHERE state = 'running' LIMIT 1"):
            return {"waiting": "another run is running"}
        r = one(c, "SELECT * FROM train.runs WHERE state = 'queued' ORDER BY queued_at, id FOR UPDATE SKIP LOCKED LIMIT 1")
        if not r:
            return None
        why, extra = room_for(r)
        if why:
            run(c, "UPDATE train.runs SET note = :n WHERE id = :i", n=f"{why} (checked {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC)", i=r["id"])
            return {"run": r["id"], "state": "queued", "note": why}
        rec = training.recipe(r["recipe"])
        d = one(c, "SELECT path, state, approved_manifest FROM train.datasets WHERE id = :i", i=r["dataset_id"])
        error = None
        if not d or d["state"] != "approved":
            error = f"dataset {r['dataset_id']} is no longer approved"
        else:
            res = training.scan(Path(d["path"]))
            if res["manifest_sha256"] != d["approved_manifest"]:
                error = (f"the dataset's files no longer match what was approved (approved {d['approved_manifest'][:12]}, now "
                         f"{(res['manifest_sha256'] or 'none')[:12]}); nothing was started")
        run_dir = Path(r["run_dir"])
        if not error and run_dir.exists():
            error = f"the folder {run_dir} already exists; nothing was started"
        if not error and r["base_run"]:
            b = one(c, "SELECT run_dir FROM train.runs WHERE name = :n", n=r["base_run"])
            if not b or not (Path(b["run_dir"]) / rec["base_run"]["file"]).is_file():
                error = f"the base run {r['base_run']} has no {rec['base_run']['file']} here"
        log_path = training.logs_dir() / f"train_{r['id']}.log"
        if error:
            run(c, "UPDATE train.runs SET state = 'failed', finished_at = now(), error = :e WHERE id = :i", e=error, i=r["id"])
            started = None
        else:
            argv = [sys.executable, *r["argv"], *extra]
            run(c, "UPDATE train.runs SET state = 'running', started_at = now(), heartbeat_at = now(), host = :h, log_path = :l, note = NULL WHERE id = :i",
                h=HOST, l=str(log_path), i=r["id"])
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with open(log_path, "ab") as out:
                    out.write(f"# {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC run {r['id']} {r['name']}: {json.dumps(argv[1:])}\n".encode())
                    out.flush()
                    started = subprocess.Popen(argv, cwd=str(training.ROOT), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                               env=_env(d["approved_manifest"], bool(rec.get("needs_gpu"))), start_new_session=True)
                _children[r["id"]] = started
                run(c, "UPDATE train.runs SET pid = :p WHERE id = :i", p=started.pid, i=r["id"])
            except OSError as e:
                run(c, "UPDATE train.runs SET state = 'failed', finished_at = now(), error = :e WHERE id = :i", e=f"could not start: {e}", i=r["id"])
                error, started = f"could not start: {e}", None
    if error:
        audit.log("training_refused", "runner", run=r["id"], name=r["name"], error=error, host=HOST)
        return {"run": r["id"], "state": "failed", "error": error}
    audit.log("training_started", "runner", run=r["id"], name=r["name"], recipe=r["recipe"], dataset=r["dataset_id"], pid=started.pid, host=HOST,
              manifest=d["approved_manifest"], argv=r["argv"] + extra)
    return {"run": r["id"], "state": "running", "proc": started}


def watch(run_id: int, proc: subprocess.Popen | None = None) -> dict:
    """Follow a running run until it ends: heartbeat, epochs, cancellation and the recipe's time limit."""
    with tx() as c:
        r = one(c, "SELECT id, name, recipe, dataset_id, run_dir, log_path, pid, host, started_at, cancel_requested_by FROM train.runs WHERE id = :i", i=run_id)
    proc = proc or _children.get(run_id)
    rec = training.recipes()["recipes"].get(r["recipe"]) or {}
    deadline = r["started_at"].timestamp() + float(rec.get("max_hours") or 48) * 3600
    term_at, reason = None, None
    while True:
        code = proc.poll() if proc is not None else (None if _alive(r["pid"]) else -1)
        if code is not None:
            break
        ingest(run_id, Path(r["run_dir"]))
        with tx() as c:
            cur = one(c, "UPDATE train.runs SET heartbeat_at = now() WHERE id = :i AND state = 'running' RETURNING cancel_requested_by", i=run_id)
        _heartbeat_file("watching", run_id)
        if cur is None:                                   # no longer marked running (marked failed by hand): stop following it
            training._kill(r["pid"], signal.SIGTERM)
            return {"run": run_id, "state": "gone"}
        now = time.time()
        if term_at is None and (cur["cancel_requested_by"] or now > deadline or _stop):
            if now > deadline and not cur["cancel_requested_by"]:
                reason = f"stopped: ran longer than the recipe's {rec.get('max_hours')} hours"
            if _stop and not reason and not cur["cancel_requested_by"]:
                return {"run": run_id, "state": "running", "note": "runner stopping; the run continues and is watched again when the runner starts"}
            training._kill(r["pid"], signal.SIGTERM)
            term_at = now
        elif term_at is not None and now - term_at > KILL_GRACE:
            training._kill(r["pid"], signal.SIGKILL)
        time.sleep(POLL)
    _children.pop(run_id, None)
    return finish(r, code if proc is not None else None, reason)


def run_once(wait: bool = True) -> dict:
    """One look at the training queue (see the module docstring). With wait, a run that starts (or is running here) is followed to its end."""
    _heartbeat_file("looking")
    out = {"stale": mark_stale()}
    with tx() as c:
        cur = one(c, "SELECT id, pid, host FROM train.runs WHERE state = 'running' LIMIT 1")
    if cur:
        if cur["host"] == HOST and wait:
            out["watched"] = watch(cur["id"])
        else:
            out["busy"] = cur["id"]
        return out
    s = start_next()
    if s and s.get("proc") is not None:
        out["started"] = s["run"]
        if wait:
            out["finished"] = watch(s["run"], s["proc"])
    elif s:
        out["result"] = s
    _heartbeat_file("idle")
    return out


def main(argv=None) -> int:
    global _stop
    p = argparse.ArgumentParser(description="Start approved training runs, one at a time")
    p.add_argument("--once", action="store_true", help="one look at the queue, then exit")
    a = p.parse_args(argv)

    def stop(*_):
        global _stop
        _stop = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        training.import_history()
    except Exception as e:  # noqa: BLE001  the history is a convenience; the runner works without it
        print(f"history import skipped: {e}", flush=True)
    print(f"training runner on {HOST}: looking every {TICK:g} s", flush=True)
    while True:
        try:
            res = run_once(wait=True)
            if any(k in res for k in ("started", "finished", "result", "watched")) or res.get("stale"):
                print(json.dumps({k: v for k, v in res.items() if k != "proc"}, default=str), flush=True)
        except Exception as e:  # noqa: BLE001  a database hiccup must not end the runner; the next look tries again (no run is retried)
            print(f"look failed: {type(e).__name__}: {e}", flush=True)
        if a.once or _stop:
            break
        for _ in range(int(TICK)):
            if _stop:
                break
            time.sleep(1)
    _heartbeat_file("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
