"""Put the raw xBD records behind each demo scenario next to it, and show how metadata.json was made from them.

For every demo_set/<NN_event>/ whose metadata.json names a source_tile:
  xbd_raw/<tile>_pre_disaster.json    the xBD label file of the before image, unchanged (metadata + building outlines)
  xbd_raw/<tile>_post_disaster.json   the same for the after image (outlines with their damage class)
  xbd_raw/geotransforms.json          the two entries of xBD's geotransforms/xview_geotransforms.json for this tile, unchanged
  xbd_raw/MAPPING.md                  each metadata.json field, its value, the raw value it comes from and the step between them,
                                      recomputed here from the raw files and checked against metadata.json

The labels are the answer key: the app never reads them (it finds the buildings itself).

  uv run --no-sync python app/scripts/demo_set_raw.py [demo_set_dir]
"""
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.api.engines import ROOT, XBD  # noqa: E402

TYPE = {"wildfire": "fire", "fire": "fire", "wind": "wind", "tsunami": "tsunami", "flooding": "flooding", "earthquake": "earthquake",
        "volcano": "volcano"}
SIDE = ("west", "south", "east", "north")


def corners(gt, w, h):
    return {"west": gt[0], "south": gt[3] + h * gt[5], "east": gt[0] + w * gt[1], "north": gt[3]}


def one(folder: Path, gts: dict) -> str:
    meta = json.loads((folder / "metadata.json").read_text())
    tile = meta.get("source_tile")
    if not tile:
        return f"{folder.name}: no source_tile, skipped"
    if "after_corners" not in meta:                       # a stress case built from another scenario's tile: its raw files are there
        return f"{folder.name}: built from {tile} (see that scenario's xbd_raw/), skipped"
    found = sorted(XBD.glob(f"*/labels/{tile}_post_disaster.json"))
    if not found:
        return f"{folder.name}: {tile} not in {XBD}, skipped"
    split = found[0].parts[-3]
    raw = folder / "xbd_raw"
    raw.mkdir(exist_ok=True)
    lab = {}
    for ph in ("pre", "post"):
        src = XBD / split / "labels" / f"{tile}_{ph}_disaster.json"
        shutil.copy2(src, raw / src.name)
        lab[ph] = json.loads(src.read_text())
    entries = {f"{tile}_{ph}_disaster.png": gts[f"{tile}_{ph}_disaster.png"] for ph in ("pre", "post")}
    (raw / "geotransforms.json").write_text(json.dumps(entries, indent=2))

    pm, qm = lab["post"]["metadata"], lab["pre"]["metadata"]
    w, h = pm["width"], pm["height"]
    rows = [  # field, value in metadata.json, recomputed value, raw source, step
        ("name", meta["name"], f"{pm['disaster'].replace('-', ' ').title()} ({tile.split('_')[-1]})",
         f"`{tile}_post_disaster.json` → `metadata.disaster` = `{pm['disaster']}`; tile number from `metadata.img_name`", "title case + tile number"),
        ("disaster_type", meta["disaster_type"], TYPE.get(pm["disaster_type"], "other"),
         f"`…_post_disaster.json` → `metadata.disaster_type` = `{pm['disaster_type']}`", "mapped to the app's hazard list"),
        ("event_date", meta["event_date"], pm["capture_date"][:10],
         f"`…_post_disaster.json` → `metadata.capture_date` = `{pm['capture_date']}`",
         "date part. **This is when the after image was taken, not the day of the disaster**"),
        ("before_date", meta["before_date"], qm["capture_date"][:10],
         f"`…_pre_disaster.json` → `metadata.capture_date` = `{qm['capture_date']}`", "date part"),
        ("source_tile", meta["source_tile"], tile, f"`metadata.img_name` = `{pm['img_name']}`", "without `_post_disaster.png`"),
    ]
    for ph, key in (("pre", "before_corners"), ("post", "after_corners")):
        name = f"{tile}_{ph}_disaster.png"
        gt = gts[name][0]
        calc = corners(gt, w, h)
        how = {"west": "geotransform[0]", "north": "geotransform[3]",
               "east": f"geotransform[0] + {w} × geotransform[1]", "south": f"geotransform[3] + {h} × geotransform[5]"}
        for s in SIDE:
            rows.append((f"{key}.{s}", meta[key][s], calc[s], f"`geotransforms.json` → `{name}` = `[{', '.join(repr(v) for v in gt)}]`", how[s]))
    ok = all(str(v) == str(c) if not isinstance(v, float) else abs(v - c) < 1e-12 for _, v, c, _, _ in rows)

    classes = Counter(f["properties"].get("subtype") for f in lab["post"]["features"]["xy"])
    lines = [f"# {meta['name']}: from the raw xBD files to metadata.json", "",
             f"xBD split **{split}**, tile `{tile}`. The files in this folder are copied unchanged from the xBD download "
             f"(`{split}/labels/` and `geotransforms/xview_geotransforms.json`).", "",
             "| File | What it is |", "| --- | --- |",
             f"| `{tile}_pre_disaster.json` | label file of the before image: `metadata` ({qm['sensor']}, {qm['capture_date'][:10]}) and "
             f"`features` (the {len(lab['pre']['features']['xy'])} building outlines, in `lng_lat` and in pixel `xy`) |",
             f"| `{tile}_post_disaster.json` | label file of the after image: `metadata` ({pm['sensor']}, {pm['capture_date'][:10]}) and the same "
             f"buildings, each with its damage class ({', '.join(f'{k} {v}' for k, v in classes.most_common())}) |",
             "| `geotransforms.json` | the two entries of `xview_geotransforms.json` for this tile: `[west edge, degrees per pixel east, 0, north edge, "
             "0, −degrees per pixel south]` and the coordinate system (WGS 84) |", "",
             "## How each field of `../metadata.json` was made", "",
             "| Field | In metadata.json | From the raw files | Raw source | Step |", "| --- | --- | --- | --- | --- |"]
    for f, v, c, src, step in rows:
        lines.append(f"| `{f}` | {v} | {c} | {src} | {step} |")
    lines += ["", f"**Check:** every value above recomputed from the raw files {'matches' if ok else 'DOES NOT match'} metadata.json.", "",
              "Added by us, not in xBD: `why` (what the scenario shows), `source` and `licence` (xBD's licence, CC BY-NC-SA 4.0).", "",
              "Not given to the app: the building outlines and damage classes. They are the answer key for Model check and the evaluation; "
              "the app has to find the buildings itself.", "",
              "Note: xBD's geotransforms are approximate. Over 383 hold tiles, the label files' own pixel-to-lon/lat mapping differs from them in "
              "scale by 1 to 9 % (38 m median, 55 m at most at the far corner of a tile); see app/docs/app_log.md."]
    (raw / "MAPPING.md").write_text("\n".join(lines) + "\n")
    return f"{folder.name}: {tile} ({split}) {'ok' if ok else 'MISMATCH'}"


def main(demo: Path):
    gts = json.loads((XBD / "geotransforms" / "xview_geotransforms.json").read_text())
    for folder in sorted(p for p in demo.iterdir() if (p / "metadata.json").exists()):
        print(one(folder, gts))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "demo_set")
