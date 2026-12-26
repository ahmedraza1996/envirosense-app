"""Trigger the notification scenarios for a demonstration, against the database in .env.db (never the test database).

  uv run python -m app.scripts.demo_notify approval     an administrator asks to change a threshold; the second administrator is told
  uv run python -m app.scripts.demo_notify escalate     reminders and escalation judged as if 25 hours had passed: an open serious incident
                                                        goes to the supervisor, waiting proposals to the officers one unit up
  uv run python -m app.scripts.demo_notify tamper       one audit entry is changed with the database owner's rights, the chain check opens a
                                                        serious incident (people are emailed), and the entry is put back at once
  uv run python -m app.scripts.demo_notify deliver      send whatever is queued now
The disaster scenario (an alert proposed, then confirmed and sent to the responders) is done in the application itself: upload or open an
assessment as karachi.analyst1, propose the alert, then confirm it as nda.officer.

Emails go through ENVIROSENSE_SMTP_* when set, else to runs/outbox/*.eml. Every step is an audit row, like any other action.
"""
import argparse
import json
import sys

import sqlalchemy as sa

from ..api import approvals, audit, auth, monitoring, notify
from ..db import semantic
from ..db.engine import engine, one, tx


def approval() -> None:
    admin = auth.public_user("admin", auth.get_user("admin"))
    key = "alert_reminder_hours"
    now = semantic.threshold(key)
    value = 3.0 if now != 3.0 else 4.0
    r = approvals.submit("threshold_change", key, {"value": value, "reason": "Demonstration: officers should be reminded sooner during a large event"},
                         admin)
    print(f"request #{r['id']} {r['status']}: {key} {now:g} -> {value:g}; {r['approvers']} approver(s) told by email and inbox")


def escalate(hours: float) -> None:
    out = notify.reminders(ahead_hours=hours)
    audit.log("demo_escalation", "system (demo)", None, ahead_hours=hours, **out)
    print(f"judged {hours:g} h ahead:", json.dumps(out))
    print("delivery:", notify.deliver())


def tamper() -> None:
    """Change one audit entry as the database owner (the application's own role cannot), let the monitor find it, then restore it."""
    with tx() as c:
        row = one(c, "SELECT seq, detail::text AS detail FROM audit.log WHERE action = 'review' ORDER BY seq DESC LIMIT 1") or \
            one(c, "SELECT seq, detail::text AS detail FROM audit.log ORDER BY seq DESC LIMIT 1 OFFSET 1")
    if not row:
        sys.exit("the audit log is empty")
    seq, original = row["seq"], row["detail"]                # the exact stored text: the hash covers it byte for byte
    forged = {**json.loads(original or "{}"), "status": "dismissed", "note": "forged after the fact"}
    owner = engine("migrate")
    with owner.begin() as c:
        c.execute(sa.text("ALTER TABLE audit.log DISABLE TRIGGER USER"))
        c.execute(sa.text("UPDATE audit.log SET detail = CAST(:d AS json) WHERE seq = :s"), dict(d=json.dumps(forged), s=seq))
        c.execute(sa.text("ALTER TABLE audit.log ENABLE TRIGGER USER"))
    try:
        print("after the change:", audit.verify())
        raised = monitoring.check("system (demo: tampering)")
        print("incidents:", [(i["id"], i["severity"], i["title"]) for i in raised if i.get("kind") == "audit_chain"])
        print("delivery:", notify.deliver())
    finally:
        with owner.begin() as c:
            c.execute(sa.text("ALTER TABLE audit.log DISABLE TRIGGER USER"))
            c.execute(sa.text("UPDATE audit.log SET detail = CAST(:d AS json) WHERE seq = :s"), dict(d=original, s=seq))
            c.execute(sa.text("ALTER TABLE audit.log ENABLE TRIGGER USER"))
        v = audit.verify()
        print("entry restored; chain:", v)
        if not v["ok"]:
            sys.exit("the chain did not verify after the restore: check audit.log by hand")
        print("Close the audit-chain incident on the Incidents page with its cause (a demonstration) and resolution.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenario", choices=["approval", "escalate", "tamper", "deliver"])
    ap.add_argument("--hours", type=float, default=25.0, help="escalate: judge the deadlines this many hours ahead")
    a = ap.parse_args()
    if a.scenario == "approval":
        approval()
    elif a.scenario == "escalate":
        escalate(a.hours)
    elif a.scenario == "tamper":
        tamper()
    else:
        print(notify.deliver())


if __name__ == "__main__":
    main()
