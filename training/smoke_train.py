"""SMOKE TEST: trains nothing. It stands in for src/seg_benchmark.py so the training pipeline (request, approval, runner, epochs, result, model
candidate) can be shown on a laptop without a GPU or the xBD images.

It writes what a real run writes, in the same places and formats: runs/<name>/config.json, one log.jsonl line per epoch (made-up, smoothly
improving numbers), a placeholder best.pt and last.pt (a few bytes of text, not a model) and test_metrics.json. It reads only the file names of
the dataset, to report how many pairs it would have used. Standard library only, so it starts in well under a second.

  python app/training/smoke_train.py --name demo --data-root data/xbd --epochs 3 --seconds-per-epoch 1
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = b"ENVIROSENSE SMOKE TEST PLACEHOLDER: this file is not a model and cannot be loaded.\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Smoke test of the training pipeline (trains nothing)")
    p.add_argument("--name", required=True)
    p.add_argument("--data-root", default="data/xbd")
    p.add_argument("--splits", default="configs/pair_splits.csv")
    p.add_argument("--runs-dir", default="runs")
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--seconds-per-epoch", type=float, default=1.0)
    p.add_argument("--fail-at-epoch", type=int, default=-1)
    a = p.parse_args(argv)

    out = ROOT / a.runs_dir / a.name
    out.mkdir(parents=True, exist_ok=True)
    data = ROOT / a.data_root
    pairs = sum(1 for _ in (data / "train" / "images").glob("*_pre_disaster.png")) if (data / "train" / "images").is_dir() else 0
    cfg = {**vars(a), "smoke_test": True, "trains_nothing": True, "n_train": pairs, "command": " ".join(sys.argv),
           "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}
    if os.environ.get("ENVIROSENSE_DATA_MANIFEST"):
        cfg["data_manifest_sha256"] = os.environ["ENVIROSENSE_DATA_MANIFEST"]
    (out / "config.json").write_text(json.dumps(cfg, indent=2))
    print(f"SMOKE TEST (trains nothing): {pairs} training pairs found under {a.data_root}, {a.epochs} epochs", flush=True)

    best = -1.0
    with open(out / "log.jsonl", "a") as log:
        for ep in range(a.epochs):
            t0 = time.time()
            time.sleep(max(a.seconds_per_epoch, 0.0))
            if ep == a.fail_at_epoch:
                print(f"smoke test: stopping with an error at epoch {ep}, as asked", file=sys.stderr, flush=True)
                return 3
            score = round(0.2 + 0.3 * (1 - 0.6 ** (ep + 1)), 4)
            rec = {"epoch": ep, "loss": round(2.6 * 0.8 ** ep, 4), "lr": 1e-4, "train_min": round((time.time() - t0) / 60, 3), "gpu_peak_gb": 0.0,
                   "ram_avail_gb": None, "val": {"score": score, "loc_f1": round(score + 0.25, 4), "dmg_f1": round(score - 0.05, 4)}, "smoke_test": True}
            (out / "last.pt").write_bytes(PLACEHOLDER)
            if score > best:
                best = score
                (out / "best.pt").write_bytes(PLACEHOLDER)
            log.write(json.dumps(rec) + "\n")
            log.flush()
            print(json.dumps(rec), flush=True)
    (out / "test_metrics.json").write_text(json.dumps({"smoke_test": True, "test": {"score": round(best - 0.02, 4)}, "hold": {"score": round(best - 0.04, 4)}}, indent=2))
    print("smoke test finished: nothing was trained", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
