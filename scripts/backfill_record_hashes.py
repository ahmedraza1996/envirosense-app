"""Backfill core.assessments.record_sha256 with the hash of each stored record file (2026-12-06).

Until then registry.register stored the model checkpoint's hash in this column by mistake (found by the audit assistant's traceability test), so no
record had a hash of its own. The values written here prove the record has not changed since the backfill, not since the assessment was made; the
decision log says so. Usage: python -m app.scripts.backfill_record_hashes [--apply]"""
import sys

from ..api import decisions, registry
from ..api.engines import ROOT
from ..db.engine import rows, run, tx


def main(apply: bool) -> None:
    with tx() as c:
        rs = rows(c, "SELECT id, record_path, record_sha256 FROM core.assessments ORDER BY id")
    changes = []
    for r in rs:
        f = ROOT / r["record_path"]
        if f.exists():
            sha = registry.record_sha256(f)
            if sha != r["record_sha256"]:
                changes.append((r["id"], sha))
    print(f"{len(rs)} assessments, {len(changes)} to update")
    if not apply:
        return
    with tx() as c:
        for aid, sha in changes:
            run(c, "UPDATE core.assessments SET record_sha256 = :s WHERE id = :i", s=sha, i=aid)
    decisions.record("data", f"Record hashes backfilled for {len(changes)} assessments",
                     "registry.register stored the checkpoint hash in record_sha256 by mistake (found by the audit assistant's traceability test, fixed "
                     "2026-12-06). The backfilled hashes prove the records unchanged from the backfill on, not from when each assessment was made.",
                     "Owner (Ahmed Raza), implemented by Claude", None, "app/scripts/backfill_record_hashes.py", {"updated": len(changes)})
    print("updated")


if __name__ == "__main__":
    main("--apply" in sys.argv)
