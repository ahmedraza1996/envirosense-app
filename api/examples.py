"""Example before/after pairs for trying the app: the upload dialog offers them, so a new user can run an assessment without imagery of their own.

Each example is a folder in the examples folder (default <project>/demo_set; ENVIROSENSE_EXAMPLES_DIR in app/.env points elsewhere) holding
metadata.json and an after image (post.jpg or post.tif) with, usually, a before image (pre.jpg or pre.tif). metadata.json gives the name,
disaster type, event date, the corner coordinates a plain JPEG needs, and the source and licence of the imagery. The dialog fetches the files
and uploads them like any others, so an example goes through the same checks, rights confirmation and audit log as real imagery.
"""
import json
import os
import re
from pathlib import Path

from .engines import ROOT

EXAMPLES = ROOT / os.path.expanduser(os.environ.get("ENVIROSENSE_EXAMPLES_DIR") or "demo_set")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
_PAIRS = (("post.jpg", "pre.jpg"), ("post.tif", "pre.tif"))          # a JPEG pair first: smaller, and shows the corner coordinates


def _example(d: Path) -> dict | None:
    meta = d / "metadata.json"
    if not (_ID.fullmatch(d.name) and meta.is_file()):
        return None
    try:
        m = json.loads(meta.read_text())
    except ValueError:
        return None
    for after, before in _PAIRS:
        if (d / after).is_file():
            return {"id": d.name, "name": m.get("name", d.name), "disaster_type": m.get("disaster_type", "other"),
                    "event_date": m.get("event_date", ""), "about": m.get("why") or m.get("what") or "",
                    "after": after, "before": before if (d / before).is_file() else None,
                    "source": m.get("source", ""), "licence": m.get("licence", "")}
    return None


def list_examples() -> list:
    """The examples whose images are present, in folder order."""
    if not EXAMPLES.is_dir():
        return []
    return [e for e in (_example(d) for d in sorted(EXAMPLES.iterdir()) if d.is_dir()) if e]


def file_path(example_id: str, name: str) -> Path:
    """One of an example's own files (its metadata or its two images); KeyError for anything else."""
    e = _example(EXAMPLES / example_id) if _ID.fullmatch(example_id) else None
    if not e or name not in {"metadata.json", e["after"], e["before"]}:
        raise KeyError(f"{example_id}/{name}")
    return EXAMPLES / example_id / name
