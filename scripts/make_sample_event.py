"""Sample events for trying the event upload: a ZIP of before/after GeoTIFF pairs from one xBD disaster, in the layout the Events page reads.

  <out>/<event>.zip     <pair>/before.tif, <pair>/after.tif, <pair>/metadata.json (name, xBD tile)    one folder per pair
  <out>/<event>.json    name, hazard, date, source and licence the New event form fills in, and what the pairs are

Pairs come from xBD's hold split (never used for training or picking a model), spread from the most to the least damaged tile so an event
has both. The app never sees the xBD labels; the counts in <event>.json are for the presenter.

  uv run --no-sync python app/scripts/make_sample_event.py [out_dir]       (default runs/app/sample_events, which the app offers)
"""
import io
import json
import sys
import zipfile
from pathlib import Path

import cv2
import pandas as pd
from rasterio.transform import Affine

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.api.engines import ROOT, XBD  # noqa: E402
from app.api.imagery import write_geotiff  # noqa: E402
from app.api.scenes import catalogue, geotransforms  # noqa: E402

SAMPLES = [  # (xBD event, pairs, hazard, place)
    ("hurricane-michael", 6, "wind", "Panama City, Florida, USA"),
    ("santa-rosa-wildfire", 4, "fire", "Santa Rosa, California, USA"),
]
SOURCE, LICENCE = "xBD dataset (xView2), Maxar Open Data Program imagery", "CC BY-NC-SA 4.0"


def spread(df: pd.DataFrame, n: int) -> pd.DataFrame:
    df = df.sort_values("severe_true", ascending=False).reset_index(drop=True)
    if len(df) <= n:
        return df
    return df.iloc[[round(i * (len(df) - 1) / (n - 1)) for i in range(n)]]


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    cat = catalogue()
    cat = cat[cat.split == "hold"]
    imgs = pd.read_parquet(ROOT / "data/xbd/_meta/images.parquet", columns=["event_id", "phase", "capture_date"])
    dates = imgs.pivot_table(index="event_id", columns="phase", values="capture_date", aggfunc="first")
    gts = geotransforms()
    for ev, n, hazard, place in SAMPLES:
        tiles = spread(cat[cat.disaster == ev], n)
        if tiles.empty:
            print("no hold tiles for", ev)
            continue
        buf, truth = io.BytesIO(), []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i, r in enumerate(tiles.itertuples(), 1):
                pair = f"block-{i:02d}"
                for ph, name in (("pre", "before"), ("post", "after")):
                    rgb = cv2.cvtColor(cv2.imread(str(XBD / r.split / "images" / f"{r.pair_id}_{ph}_disaster.png")), cv2.COLOR_BGR2RGB)
                    tmp = out / f".{pair}_{name}.tif"
                    write_geotiff(tmp, rgb, Affine.from_gdal(*gts[f"{r.pair_id}_{ph}_disaster.png"][0]))
                    z.write(tmp, f"{pair}/{name}.tif")
                    tmp.unlink()
                z.writestr(f"{pair}/metadata.json", json.dumps({"name": f"Block {i} (xBD tile {r.pair_id.split('_')[-1]})",
                                                                "before_date": str(dates.loc[r.pair_id, "pre"])[:10]}, indent=2))
                truth.append({"pair": pair, "xbd_tile": r.pair_id, "destroyed": int(r.true_destroyed), "major": int(r.true_major),
                              "minor": int(r.true_minor), "none": int(r.true_none)})
        sid = f"xbd-{ev}"
        (out / f"{sid}.zip").write_bytes(buf.getvalue())
        about = {"name": f"{ev.replace('-', ' ').title()} (xBD sample)", "disaster_type": hazard,
                 "event_date": str(dates.loc[tiles.iloc[0].pair_id, "post"])[:10], "place": place, "source": SOURCE, "licence": LICENCE,
                 "pairs": len(truth), "about": f"{len(truth)} before/after GeoTIFF pairs from xBD's hold split, never used in training.",
                 "xbd_truth_for_presenter": truth}
        (out / f"{sid}.json").write_text(json.dumps(about, indent=2))
        print(sid, len(truth), "pairs", round(len(buf.getvalue()) / 2 ** 20, 1), "MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs" / "app" / "sample_events")
