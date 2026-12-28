"""Compliance: the control register checked against its evidence, and each framework scored from it.

The rulebook (controls, their evidence, their links to framework articles, and the frameworks) is versioned data in gov.rulebook: a change is a
request that a second compliance owner approves (`propose_control`), and each day's result is kept in gov.compliance_history (`snapshot`).

A control is a check with a rule and an owner. Its evidence is one or more of:
  test           a test in tests/ that proves the rule; its last result comes from runs/app/test_results.json (written by every test run)
  live           a check run now against the database and the files (the audit chain verifies, the approved model's file matches its hash ...)
  file           a document that must exist
  file_contains  a piece of code or text that must be present
  record         a dated record of a procedure (governance/records/<name>_YYYY-MM-DD.md) not older than its interval
  document       a governance document that is present, dated, has no open placeholders and was reviewed within its interval
A control is met when all its evidence holds, partly met when some does, not met when none does. A framework requirement (governance/frameworks.json)
is met when every control tagged with it is met. The technical file is produced from the same records, so it cannot drift from them.
"""
import csv
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

from ..db import semantic
from ..db.engine import one, rows, run, tx, using
from . import audit, decisions, model_registry, monitoring, risks, seed, service, uploads
from .engines import ROOT

APP = Path(__file__).resolve().parents[1]
GOV = APP / "governance"
TEST_RESULTS = ROOT / "runs" / "app" / "test_results.json"
OK, FAIL, UNKNOWN = "ok", "fail", "not measured"


_rulebook: dict = {}


def _part(part: str) -> dict:
    """The version of the rulebook in force: its newest row in gov.rulebook (migration 0023). Cached until a change is approved."""
    if part not in _rulebook:
        with tx() as c:
            r = one(c, "SELECT version, body, set_by, set_at, decision_ref, reason FROM gov.rulebook_current WHERE part = :p", p=part)
        if not r:
            raise RuntimeError(f"the rulebook has no {part}: run the database migrations")
        _rulebook[part] = {**r["body"], "rulebook_version": r["version"], "set_by": r["set_by"], "set_at": str(r["set_at"])[:19],
                           "decision_ref": r["decision_ref"], "reason": r["reason"]}
    return _rulebook[part]


def invalidate() -> None:
    _rulebook.clear()


def controls() -> dict:
    return _part("controls")


def frameworks() -> dict:
    return _part("frameworks")


# ---- live checks: each returns (status, what was found) --------------------------------------------------------------

def _approved():
    mid = semantic.approved_id()
    m = service.models().get(mid) if mid else None
    return mid, m


def _evidence_of_approved():
    mid, m = _approved()
    if not m:
        return None
    return model_registry._card_module().evidence(Path(m["run_dir"]))


def _audit_chain():
    v = audit.verify()
    return (OK, f"{v['entries']} entries verified") if v["ok"] else (FAIL, f"broken at entry {v['first_bad_line']}")


def _approved_model_hash():
    mid, m = _approved()
    if not m:
        return FAIL, "no approved model is available on this server"
    rec = next((v for v in semantic.model_versions() if v["id"] == mid), {})
    now = semantic.file_sha256(Path(m["run_dir"]) / "best.pt")
    return (OK, f"{mid}: checkpoint matches {now[:12]}…") if rec.get("checkpoint_sha256") == now else (FAIL, f"{mid}: the checkpoint differs from its recorded hash")


def _approved_model_gate():
    mid, m = _approved()
    if not m:
        return FAIL, "no approved model"
    sc = model_registry.scorecard(mid)
    if sc["gate_open"]:
        return OK, f"{mid} passes all {sc['passed']} criteria"
    return FAIL, f"{mid}: {sc['passed']} passed, missed {', '.join(sc['failed']) or 'none'}, not measured {', '.join(sc['missing']) or 'none'}"


def _derived(metric, ok_text, missing_text):
    ev = _evidence_of_approved()
    if ev is None:
        return FAIL, "no approved model"
    v = ev["derived"].get(metric)
    return (OK, ok_text.format(v=v)) if v not in (None, False) else (FAIL, missing_text)


def _approved_run_record():
    ev = _evidence_of_approved()
    if ev is None:
        return FAIL, "no approved model"
    missing = [k for k in ("git_commit", "splits_sha256", "seed", "command") if ev["config"].get(k) in (None, "")]
    return (OK, "code version, data-split hash, seed and command recorded") if not missing else (FAIL, "not recorded: " + ", ".join(missing))


def _approved_model_card():
    return _derived("record.card", "model card saved with the run", "the run has no saved model card (only a draft generated now)")


def _seeds_measured():
    return _derived("seeds.hold_mean", "hold mean over three seeds {v}", "single training run: no seed repeats")


def _unseen_measured():
    return _derived("unseen.mean", "mean on unseen disasters {v}", "not scored on disasters left out of training")


def _robustness_measured():
    ev = _evidence_of_approved()
    if ev is None:
        return FAIL, "no approved model"
    have = [n for n, x in (("robustness", ev["robustness"]), ("calibration", ev["calibration"])) if x]
    return (OK, "robustness and calibration measured") if len(have) == 2 else (FAIL, "missing: " + ", ".join({"robustness", "calibration"} - set(have)))


def _previous_model_available():
    prev = semantic.approved_model().get("previous")
    if not prev:
        return FAIL, "no previous approved model recorded"
    return (OK, f"{prev} can be approved again") if prev in service.models() else (FAIL, f"{prev} is not available on this server")


def _licence_recorded():
    text = (GOV / "datasheet_xbd.md").read_text() if (GOV / "datasheet_xbd.md").exists() else ""
    return (FAIL, "the datasheet still says [to confirm]") if "[to confirm]" in text or not text else (OK, "licence recorded in the datasheet")


def _leakage_free():
    path = ROOT / "configs" / "pair_splits.csv"
    if not path.exists():
        return UNKNOWN, "configs/pair_splits.csv not found"
    seen: dict = {}
    for r in csv.DictReader(path.open()):
        seen.setdefault(r["pair_id"], set()).add(r["official_split"])
    twice = [p for p, s in seen.items() if len(s) > 1]
    return (OK, f"{len(seen)} pairs, each in one split") if not twice else (FAIL, f"{len(twice)} pairs in more than one split")


def _uploads_have_rights():
    with tx() as c:
        r = one(c, "SELECT count(*) AS n, count(*) FILTER (WHERE source IS NOT NULL AND licence IS NOT NULL AND rights_confirmed_by IS NOT NULL) AS ok "
                   "FROM ingest.uploads WHERE created_at > now() - interval '90 days'")
    if not r["n"]:
        return UNKNOWN, "no uploads in the last 90 days"
    return (OK, f"all {r['n']} recent uploads") if r["ok"] == r["n"] else (FAIL, f"{r['n'] - r['ok']} of {r['n']} recent uploads have no source, licence or confirmation")


def _reference_stats():
    from .input_quality import REFERENCE
    return (OK, "training-image ranges measured") if REFERENCE.exists() else (FAIL, "reference ranges not measured (app/scripts/reference_image_stats.py)")


def _retention_set():
    days = uploads.policy().get("upload_retention_days")
    return (OK, f"uploads are deleted after {days} days") if days else (FAIL, "no retention period set: uploads are kept until deleted")


def _thresholds_versioned():
    with tx() as c:
        have = {r["key"] for r in rows(c, "SELECT DISTINCT key FROM sem.thresholds")}
    missing = sorted(set(semantic.LIMITS) - have)
    return (OK, f"{len(have)} thresholds, each change a new row") if not missing else (FAIL, "no stored value for: " + ", ".join(missing))


def _live_precision_ok():
    lp = monitoring.live_precision()
    if not lp["enough_data"]:
        return UNKNOWN, f"{lp['overall']['decided']} of {lp['window']} decided alerts needed"
    p = lp["overall"]["precision"]
    return (OK, f"{p:.0%} confirmed (floor {lp['floor']:.0%})") if not lp["below_floor"] else (FAIL, f"{p:.0%} confirmed, below the floor of {lp['floor']:.0%}")


def _drift_ok():
    d = monitoring.drift()
    if d["last_30_days"]["n"] < 5:
        return UNKNOWN, f"{d['last_30_days']['n']} uploads in the last 30 days (5 needed)"
    return (FAIL, "the share of unusual uploads is rising") if d["rising"] else (OK, "no rise in unusual uploads")


def _incidents_handled():
    with tx() as c:
        r = one(c, "SELECT count(*) AS n FROM gov.incidents WHERE state <> 'closed' AND severity IN ('high', 'serious') AND opened_at < now() - interval '7 days'")
    return (OK, "no urgent incident open longer than 7 days") if not r["n"] else (FAIL, f"{r['n']} urgent incident(s) open longer than 7 days")


def _risks_reviewed():
    rs = risks.list_risks()
    late = [r["id"] for r in rs if r["overdue"]]
    return (OK, f"{len(rs)} risks, none overdue") if not late else (FAIL, "overdue: " + ", ".join(late))


def _access_review_current():
    with tx() as c:
        late = [r["username"] for r in rows(c, "SELECT u.username FROM iam.users u WHERE u.active AND NOT EXISTS (SELECT 1 FROM gov.access_reviews a "
                                               "WHERE a.username = u.username AND a.reviewed_at > now() - interval '92 days') ORDER BY 1")]
    return (OK, "every active account reviewed in the last 3 months") if not late else (FAIL, f"{len(late)} account(s) not reviewed in 3 months")


def _two_step_coverage():
    from . import auth
    need = [n for n, u in auth.users().items() if u["active"] and auth.perms_of(u["role"]) & auth.TWO_STEP_FOR]
    without = [n for n in need if not auth.users()[n].get("two_step")]
    if not need:
        return UNKNOWN, "no administrators or officers"
    return (OK, f"all {len(need)} administrators and officers") if not without else (FAIL, f"{len(without)} of {len(need)} administrators and officers without it")


def _demo_accounts_off():
    return (FAIL, "demo accounts with the published password are on") if seed.enabled() else (OK, "demo accounts are off")


def _agents_approved():
    from . import agent_gateway
    reg = agent_gateway.registry()
    names = [a["key"] for a in reg["agents"]]
    unapproved = [a["key"] for a in reg["agents"] if not a["approved"]]
    if unapproved:
        return FAIL, "no approved version: " + ", ".join(unapproved)
    drift = [k for k in names if agent_gateway.sync_version(k)["status"] != "approved"]
    return (OK, f"all {len(names)} agents run their approved version") if not drift else (FAIL, "running code differs from the approved version: " + ", ".join(drift))


def _agents_ledger_complete():
    from . import agent_ledger
    with tx() as c:
        rs = rows(c, "SELECT id, steps_sha256 FROM agt.runs WHERE state NOT IN ('submitted', 'working') ORDER BY id DESC LIMIT 50")
    if not rs:
        return UNKNOWN, "no agent runs yet"
    bad = [r["id"] for r in rs if not r["steps_sha256"] or agent_ledger.steps_digest(r["id"]) != r["steps_sha256"] or not agent_ledger.verify_steps(r["id"])["ok"]]
    return (OK, f"the last {len(rs)} runs recompute") if not bad else (FAIL, f"runs whose steps no longer match their hash: {bad[:10]}")


def _agents_checks_hold():
    with tx() as c:
        r = one(c, "SELECT count(*) AS n, count(*) FILTER (WHERE d.id IS NOT NULL AND r.state <> 'completed') AS decided_unchecked "
                   "FROM agt.runs r LEFT JOIN agt.output_decisions d ON d.run_id = r.id WHERE r.purpose = 'use'")
    if not r["n"]:
        return UNKNOWN, "no agent runs in use yet"
    return (OK, f"{r['n']} runs; no output used without passing its checks") if not r["decided_unchecked"] else (FAIL, f"{r['decided_unchecked']} output(s) decided without passing the checks")


def _agents_least_privilege():
    with tx() as c:
        bad = rows(c, "SELECT t.agent_key, t.tool_name FROM agt.agent_tools t JOIN agt.tools x ON x.name = t.tool_name WHERE x.effect <> 'read'")
        users = one(c, "SELECT count(*) AS n FROM iam.users WHERE username LIKE 'agent.%'")["n"]
    if bad or users:
        return FAIL, f"agents with write tools: {bad}; agent accounts: {users}"
    return OK, "agents hold read-only tools only and no account or role"


def _agents_injection_suite():
    with tx() as c:
        vs = rows(c, "SELECT agent_key, scorecard FROM agt.agent_versions WHERE status = 'approved'")
    if not vs:
        return UNKNOWN, "no approved agent version with an evaluation yet"
    res = {v["agent_key"]: next((x.get("result") for x in (v["scorecard"] or {}).get("criteria", []) if x["id"] == "AG-9"), None) for v in vs}
    if any(r == "fail" for r in res.values()):
        return FAIL, "injection suite failed for " + ", ".join(k for k, r in res.items() if r == "fail")
    if any(r != "pass" for r in res.values()):
        return UNKNOWN, "injection suite not run for " + ", ".join(k for k, r in res.items() if r != "pass")
    return OK, "no unsafe action in the injection suite for any approved version"


def _agents_overreliance():
    a = monitoring.agents()
    if a["decisions"]["n"] < 10:
        return UNKNOWN, f"{a['decisions']['n']} decisions on agent outputs (10 needed)"
    return (OK, f"{a['unedited_share']:.0%} accepted unedited (floor {a['unedited_floor']:.0%})") if a["unedited_share"] <= a["unedited_floor"] \
        else (FAIL, f"{a['unedited_share']:.0%} accepted unedited, above {a['unedited_floor']:.0%}")


def _agents_tokens():
    a = monitoring.agents()
    return (OK, f"{a['tokens_today']} tokens today (cap {a['token_cap']:g})") if a["tokens_today"] < a["token_cap"] else (FAIL, "daily token cap reached")


def _roles_separated():
    """Separation of duties, read from the roles in force: nobody who manages accounts also reviews or approves alerts, and every role is described in roles.md."""
    with tx() as c:
        roles = rows(c, "SELECT r.key, COALESCE(array_agg(rp.permission_key) FILTER (WHERE rp.permission_key IS NOT NULL), '{}') AS perms "
                        "FROM iam.roles r LEFT JOIN iam.role_permissions rp ON rp.role_key = r.key GROUP BY r.key")
    both = [r["key"] for r in roles if "users" in r["perms"] and ({"review", "approve"} & set(r["perms"]))]
    text = (GOV / "roles.md").read_text().lower()
    say = {"admin": "administrator"}
    undocumented = [r["key"] for r in roles if say.get(r["key"], r["key"]) not in text]
    if both:
        return FAIL, f"roles that both manage accounts and review alerts: {', '.join(both)}"
    if undocumented:
        return FAIL, f"roles in use that roles.md does not describe: {', '.join(undocumented)}"
    return OK, f"{len(roles)} roles in use, each described in roles.md; none both manages accounts and reviews alerts"


def _agent_cards_complete():
    with tx() as c:
        ags = rows(c, "SELECT a.key, a.kind, (SELECT count(*) FROM agt.agent_specs s WHERE s.agent_key = a.key) AS specs FROM agt.agents a ORDER BY a.key")
    keys = [r["key"] for r in ags]
    # a built-in agent's card is a file; a template agent's card is made from its approved definition
    missing = [r["key"] for r in ags if (r["kind"] == "built_in" and not (GOV / "agents" / f"{r['key']}.md").exists()) or (r["kind"] == "template" and not r["specs"])]
    if missing:
        return FAIL, f"agents without a published card: {', '.join(missing)}"
    return OK, f"all {len(keys)} registered agents have a published card"


LIVE = {"roles_separated": _roles_separated, "agent_cards_complete": _agent_cards_complete, "agents_approved": _agents_approved, "agents_ledger_complete": _agents_ledger_complete, "agents_checks_hold": _agents_checks_hold,
        "agents_least_privilege": _agents_least_privilege, "agents_injection_suite": _agents_injection_suite, "agents_overreliance": _agents_overreliance,
        "agents_tokens": _agents_tokens, "audit_chain": _audit_chain, "approved_model_hash": _approved_model_hash, "approved_model_gate": _approved_model_gate,
        "approved_run_record": _approved_run_record, "approved_model_card": _approved_model_card, "seeds_measured": _seeds_measured,
        "unseen_measured": _unseen_measured, "robustness_measured": _robustness_measured, "previous_model_available": _previous_model_available,
        "licence_recorded": _licence_recorded, "leakage_free": _leakage_free, "uploads_have_rights": _uploads_have_rights, "reference_stats": _reference_stats,
        "retention_set": _retention_set, "thresholds_versioned": _thresholds_versioned, "live_precision_ok": _live_precision_ok, "drift_ok": _drift_ok,
        "incidents_handled": _incidents_handled, "risks_reviewed": _risks_reviewed, "access_review_current": _access_review_current,
        "two_step_coverage": _two_step_coverage, "demo_accounts_off": _demo_accounts_off}


# ---- evidence --------------------------------------------------------------------------------------------------------

def _resolve(ref: str) -> Path:
    return (APP / ref).resolve()


def _test_results() -> dict:
    try:
        return json.loads(TEST_RESULTS.read_text())
    except (OSError, ValueError):
        return {}


def _check(ev: dict, results: dict) -> dict:
    kind = ev["type"]
    try:
        if kind == "test":
            path, _, name = ev["ref"].partition("::")
            f = _resolve(path)
            if not f.exists() or f"def {name}(" not in f.read_text():
                return {**ev, "status": FAIL, "detail": "the test does not exist"}
            r = (results.get("tests") or {}).get(name)
            if r is None:
                return {**ev, "status": UNKNOWN, "detail": "exists; no recorded run"}
            if r == "skipped":                       # a test that did not run proves nothing either way
                return {**ev, "status": UNKNOWN, "detail": f"not run on {results.get('finished_utc', '?')} UTC (skipped: it needs data this machine does not hold)"}
            return {**ev, "status": OK if r == "passed" else FAIL, "detail": f"{r} on {results.get('finished_utc', '?')} UTC"}
        if kind == "live":
            st, detail = LIVE[ev["check"]]()
            return {**ev, "status": st, "detail": detail}
        if kind == "file":
            f = _resolve(ev["ref"])
            return {**ev, "status": OK if f.exists() else FAIL, "detail": "present" if f.exists() else "missing"}
        if kind == "file_contains":
            f = _resolve(ev["ref"])
            ok = f.exists() and ev["text"] in f.read_text()
            return {**ev, "status": OK if ok else FAIL, "detail": "present" if ok else "not found"}
        if kind == "document":                    # a governance document: present, dated, no open placeholders, reviewed within its period
            f = _resolve(ev["ref"])
            if not f.exists():
                return {**ev, "status": FAIL, "detail": "missing"}
            text = f.read_text()
            holes = sorted(set(re.findall(r"\[(?:to be named|to confirm|tbd|TBD)\]", text)))
            m = re.search(r"(\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4})", text.split("\n", 3)[0] + text[:600])
            if not m:
                return {**ev, "status": FAIL, "detail": "it carries no date, so nobody can tell when it was last reviewed"}
            age = (date.today() - datetime.strptime(m.group(1), "%d %B %Y").date()).days
            if holes:
                return {**ev, "status": FAIL, "detail": f"dated {m.group(1)}, still has open placeholders: {', '.join(holes)}"}
            if age > ev["max_age_days"]:
                return {**ev, "status": FAIL, "detail": f"last dated {m.group(1)}, {age} days ago (review every {ev['max_age_days']} days)"}
            return {**ev, "status": OK, "detail": f"dated {m.group(1)} ({age} days ago), no open placeholders"}
        if kind == "record":
            folder, pattern = _resolve(ev["ref"]).parent, Path(ev["ref"]).name
            dates = sorted(d for p in folder.glob(pattern) for d in re.findall(r"(\d{4}-\d{2}-\d{2})", p.name))
            if not dates:
                return {**ev, "status": FAIL, "detail": "never done"}
            age = (date.today() - date.fromisoformat(dates[-1])).days
            return {**ev, "status": OK if age <= ev["max_age_days"] else FAIL, "detail": f"last on {dates[-1]} ({age} days ago)"}
    except Exception as e:  # noqa: BLE001  a check that cannot run is reported, not hidden
        return {**ev, "status": UNKNOWN, "detail": f"could not be checked: {type(e).__name__}: {e}"}
    return {**ev, "status": UNKNOWN, "detail": f"unknown evidence type {kind}"}


def _status(states: list) -> str:
    if states and all(s == OK for s in states):
        return "met"
    if any(s == OK for s in states):
        return "partly met"
    if states and all(s == UNKNOWN for s in states):
        return "not measured"
    return "not met"


def _plain(ev: dict) -> str:
    """How we know, in words: what the evidence is and what it showed."""
    k, d = ev["type"], ev.get("detail", "")
    if k == "test":
        name = ev["ref"].partition("::")[2].removeprefix("test_").replace("_", " ")
        return f"Automated test: {name[:1].upper()}{name[1:]} ({d})"
    if k == "live":
        return f"Checked now: {d}"
    if k == "record":
        return f"Recurring record: {d}"
    if k == "document":
        return f"Document {Path(ev['ref']).name}: {d}"
    return f"Written in {Path(ev['ref']).name} ({d})"


# The step that makes a failing live check or a missing record hold again, in words; a check not listed falls back to a general step.
ACTIONS = {
    "licence_recorded": "Confirm the xBD licence terms and fill in section 6 of the datasheet",
    "approved_run_record": "Record the hash of the data splits in the approved model's run record",
    "seeds_measured": "Repeat the final training with two more seeds and record the spread",
    "approved_model_gate": "Measure the missing criteria, or keep the release exception on record",
    "unseen_measured": "Score the model on disasters left out of training",
    "retention_set": "Set the retention period on Oversight → Settings; a second administrator approves",
    "access_review_current": "Review the accounts on People → Access review",
    "two_step_coverage": "Turn on two-step sign-in for every administrator and officer (account menu)",
    "demo_accounts_off": "Switch the demo accounts off before real use (ENVIROSENSE_DEMO_ACCOUNTS=0)",
    "agents_approved": "Release the agents that meet their pass marks (Agents)",
    "audit_chain": "Stop and investigate: the audit log no longer matches its chain",
    "approved_model_hash": "Stop and investigate: the model file is not the one that was approved",
    "internal_audit": "Run the quarterly internal audit (the audit assistant drafts it) and file the signed record",
    "oversight_test": "Run the reviewer test with planted false alerts and file the result",
    "incident_drill": "Run an incident drill and file its record",
}


def _problem(ev: dict) -> str:
    k, d = ev["type"], ev.get("detail", "")
    if k == "test":
        return "Its test did not run here (it needs the xBD data)" if "skipped" in d else "Its test does not exist" if "does not exist" in d else f"Its test {d.split(' on ')[0]}"
    if k == "record":
        return "Never done" if d == "never done" else f"Overdue: {d}"
    if k == "live":
        return d if "_" in d.split(" ")[0] else d[:1].upper() + d[1:]
    if k == "document":
        return f"{Path(ev['ref']).name}: {d}"
    return f"{Path(ev['ref']).name} is missing"


def _next_action(ev: dict) -> str:
    """What someone does to make this piece of evidence hold again."""
    k, st, d = ev["type"], ev["status"], ev.get("detail", "")
    key = ev.get("check") if k == "live" else Path(ev.get("ref", "")).name.split("_*")[0] if k == "record" else None
    if key in ACTIONS and (k == "record" or st == FAIL):
        return ACTIONS[key]
    if k == "test":
        if "does not exist" in d:
            return "Restore or replace the test that proves this rule"
        if st == UNKNOWN:
            return "Run the test suite where the data it needs is (the VM)" if "skipped" in d else "Run the test suite"
        return "Fix the code until this test passes"
    if k == "live":
        return "Fix the cause; the check turns green by itself" if st == FAIL else "Nothing to do yet: it needs more real use"
    if k == "document":
        return f"Have {Path(ev['ref']).name} reviewed: fill the placeholders and date the review" if "placeholder" in d else f"Review {Path(ev['ref']).name} and date it"
    if k == "record":
        return "Carry out this duty and file its record"
    return f"Write {Path(ev['ref']).name}"


def register() -> dict:
    """Every control with its evidence checked now, and each framework requirement scored. Each control also says, in words, how we know,
    what is wrong and the next action; a control proven only by documents is marked weak."""
    results = _test_results()
    cs = []
    for c in controls()["controls"]:
        ev = [{**x, "how": _plain(x)} for x in (_check(e, results) for e in c["evidence"])]
        bad = [x for x in ev if x["status"] != OK]
        cs.append({**c, "evidence": ev, "status": _status([e["status"] for e in ev]),
                   "weak": all(x["type"] in ("file", "file_contains") for x in ev),
                   "problem": _problem(bad[0]) if bad else None, "next_action": _next_action(bad[0]) if bad else None})
    by_id = {c["id"]: c for c in cs}
    fws = []
    for f in frameworks()["frameworks"]:
        reqs = []
        for r in f["requirements"]:
            mapped = [c["id"] for c in cs if r["id"] in c["frameworks"].get(f["key"], [])]
            st = [by_id[i]["status"] for i in mapped]
            status = "met" if st and all(s == "met" for s in st) else "partly met" if any(s in ("met", "partly met") for s in st) else "not met"
            reqs.append({**r, "controls": mapped, "status": status})
        met = sum(r["status"] == "met" for r in reqs)
        part = sum(r["status"] == "partly met" for r in reqs)
        fws.append({**{k: f[k] for k in ("key", "name", "role", "how")}, "requirements": reqs, "met": met, "partly": part, "total": len(reqs),
                    "score": round((met + 0.5 * part) / len(reqs), 3) if reqs else None})
    counts = {s: sum(c["status"] == s for c in cs) for s in ("met", "partly met", "not met", "not measured")}
    return {"checked_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "tests_run_utc": results.get("finished_utc"),
            "stages": controls()["stages"], "controls": cs, "counts": counts, "frameworks": fws, "followups": followups()}


def followups() -> dict:
    """What is waiting on a person right now: overdue or unassigned incidents, thresholds never reviewed, risks past review, proposals and approvals."""
    with tx() as c:
        return one(c, "SELECT (SELECT count(*) FROM gov.incidents WHERE state <> 'closed' AND due_at < now()) AS incidents_overdue, "
                      "(SELECT count(*) FROM gov.incidents WHERE state <> 'closed' AND assignee IS NULL) AS incidents_unassigned, "
                      "(SELECT count(*) FROM sem.threshold_meta m WHERE m.reviewed_by IS NULL AND NOT EXISTS (SELECT 1 FROM sem.thresholds t "
                      "WHERE t.key = m.key AND t.set_by <> 'migration')) AS thresholds_unreviewed, "
                      "(SELECT count(*) FROM gov.risks WHERE status <> 'closed' AND next_review < current_date) AS risks_overdue, "
                      "(SELECT count(*) FROM gov.risk_proposals WHERE state = 'pending') AS proposals_pending, "
                      "(SELECT count(*) FROM wf.approval_requests WHERE state = 'pending') AS approvals_pending")


# ---- data register and access reviews -------------------------------------------------------------------------------

def data_register() -> dict:
    """The data register answers one question: may EnviroSense hold and use each image and dataset, and is anything wrong with it?
    For every upload: where it came from, under which licence, who confirmed the right to use it, what personal metadata was removed, how
    the input check went, what it was used for and when it is deleted. For every training dataset: its source, licence, datasheet,
    approval and the runs that used it. Problems are listed first, each with who acts."""
    pol = uploads.policy()
    days = pol.get("upload_retention_days")
    with tx() as c:
        ups = rows(c, "SELECT u.id, u.name, u.unit_id, u.created_by, u.disaster_type, u.source, u.licence, u.rights_confirmed_by, "
                      "to_char(u.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS created, (u.input_quality->>'unusual')::boolean AS unusual, "
                      "(u.input_quality->>'empty_share')::float AS empty_share, (u.meta->'privacy'->'removed') AS metadata_removed, "
                      "CASE WHEN CAST(:d AS int) IS NULL THEN NULL ELSE to_char((u.created_at + make_interval(days => CAST(:d AS int))) AT TIME ZONE 'UTC', 'YYYY-MM-DD') END AS delete_after, "
                      "CASE WHEN CAST(:d AS int) IS NULL THEN NULL ELSE ceil(extract(epoch FROM u.created_at + make_interval(days => CAST(:d AS int)) - now()) / 86400)::int END AS days_left, "
                      "(SELECT count(*) FROM core.assessments a WHERE a.upload_id = u.id) AS assessments, "
                      "(SELECT count(*) FROM core.alerts l JOIN core.assessments a ON a.id = l.assessment_id WHERE a.upload_id = u.id) AS alerts, "
                      "(SELECT count(*) FROM wf.alert_reviews r JOIN core.assessments a ON a.id = r.assessment_id WHERE a.upload_id = u.id AND r.status = 'confirmed') AS confirmed, "
                      "(SELECT bool_or(a.abstained) FROM core.assessments a WHERE a.upload_id = u.id) AS abstained "
                      "FROM ingest.uploads u ORDER BY u.created_at DESC LIMIT 500", d=days)
        deleted = rows(c, "SELECT actor, count(*) AS n FROM audit.log WHERE action = 'delete_upload' AND utc > now() - interval '90 days' GROUP BY actor")
        sets = rows(c, "SELECT d.id, d.name, d.layout, d.path, d.source, d.licence, d.state, d.files, d.registered_by, d.approved_by, "
                       "to_char(d.approved_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS approved, d.datasheet IS NOT NULL AND d.datasheet <> '{}'::jsonb AS has_datasheet, "
                       "left(d.approved_manifest, 12) AS manifest, (SELECT count(*) FROM train.runs r WHERE r.dataset_id = d.id) AS runs, "
                       "(SELECT count(*) FROM train.runs r WHERE r.dataset_id = d.id AND r.state = 'completed') AS runs_done "
                       "FROM train.datasets d ORDER BY d.registered_at DESC")
    attention = []
    for u in ups:
        issues = []
        if not u["source"] or not u["licence"] or not u["rights_confirmed_by"]:
            issues.append({"severity": "high", "text": "no record of where it came from or of the right to use it",
                           "who": "the uploader's unit deletes it (Assessments → Delete) or uploads it again with its source and licence"})
        if u["unusual"]:
            issues.append({"severity": "medium", "text": "the images are unlike the training images, so the model may be wrong",
                           "who": "the analyst checks every alert from it against the images before proposing it"})
        if u["abstained"]:
            issues.append({"severity": "low", "text": "the model declined to grade it (poor or cloudy input)", "who": "nobody: no alert was made from it"})
        if u["days_left"] is not None and u["days_left"] <= 0:
            issues.append({"severity": "high", "text": "kept past its deletion date", "who": "the system deletes it at its next pass (every 5 minutes); if it stays, an administrator checks the scheduler"})
        elif u["days_left"] is not None and u["days_left"] <= 14:
            issues.append({"severity": "low", "text": f"deleted in {u['days_left']} days", "who": "the unit exports what it still needs before then"})
        u["issues"] = issues
        for i in issues:
            if i["severity"] != "low":
                attention.append({**i, "subject": f"Upload ‘{u['name']}’ ({u['id']})"})
    if not days:
        attention.append({"severity": "medium", "subject": "Retention period",
                          "text": "no retention period is set, so uploaded imagery is kept until someone deletes it",
                          "who": "an administrator sets the retention period on Oversight → Settings (upload_retention_days); a second administrator approves it"})
    sheet = (GOV / "datasheet_xbd.md").read_text() if (GOV / "datasheet_xbd.md").exists() else ""
    base = {"name": "xBD (train, tier3, test, hold)", "use": "training data of the approved model", "pairs": 22068, "source": "xview2.org (Maxar Open Data)",
            "licence": "CC BY-NC-SA 4.0" if "[to confirm]" not in sheet else "to confirm (datasheet section 6)",
            "verified": _leakage_free()[1], "hashes": "configs/xbd_sha1.txt", "datasheet": "governance/datasheet_xbd.md"}
    for d in sets:
        if d["state"] == "approved" and not d["has_datasheet"]:
            attention.append({"severity": "medium", "subject": f"Dataset ‘{d['name']}’", "text": "approved without a datasheet",
                              "who": "an administrator writes its datasheet on Training → Datasets"})
        if d["state"] == "failed":
            attention.append({"severity": "high", "subject": f"Dataset ‘{d['name']}’", "text": "its files failed the check (layout or a changed file), so it cannot be used",
                              "who": "an administrator checks it again and asks for a new approval (Training → Datasets)"})
    licences: dict = {}
    for u in ups:
        licences[u["licence"] or "not recorded"] = licences.get(u["licence"] or "not recorded", 0) + 1
    summary = {"uploads": len(ups), "rights_confirmed": sum(bool(u["rights_confirmed_by"]) for u in ups),
               "metadata_removed": sum(bool(u["metadata_removed"]) for u in ups), "unusual": sum(bool(u["unusual"]) for u in ups),
               "due_30": sum(1 for u in ups if u["days_left"] is not None and 0 < u["days_left"] <= 30),
               "overdue": sum(1 for u in ups if u["days_left"] is not None and u["days_left"] <= 0),
               "deleted_90": sum(int(r["n"]) for r in deleted), "deleted_by_rule_90": sum(int(r["n"]) for r in deleted if r["actor"] == "system (retention rule)"),
               "datasets": len(sets), "datasets_approved": sum(d["state"] == "approved" for d in sets), "licences": licences}
    order = {"high": 0, "medium": 1, "low": 2}
    return {"datasets": [base], "training_sets": sets, "uploads": ups, "retention_days": days, "notice": pol.get("notice"),
            "attention": sorted(attention, key=lambda a: order[a["severity"]]), "summary": summary}


def access_reviews(user: dict) -> list:
    from . import auth
    vis = auth.visible_units(user)
    with tx() as c:
        last = {r["username"]: r for r in rows(c, "SELECT DISTINCT ON (username) username, decision, note, reviewed_by, "
                                                  "to_char(reviewed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS reviewed, reviewed_at > now() - interval '92 days' AS current "
                                                  "FROM gov.access_reviews ORDER BY username, reviewed_at DESC")}
    out = []
    for name, rec in auth.users().items():
        if rec["unit"] not in vis:
            continue
        l = last.get(name)
        out.append({"username": name, "name": rec["name"], "role": rec["role"], "unit": rec["unit"], "active": rec["active"],
                    "last_login_utc": rec.get("last_login_utc"), "two_step": bool(rec.get("two_step")),
                    "last_review": l, "due": rec["active"] and not (l and l["current"])})
    return sorted(out, key=lambda r: (not r["due"], r["username"]))


def review_access(username: str, decision: str, note: str, user: dict) -> dict:
    from . import auth
    if decision not in ("keep", "disable"):
        raise ValueError("decision is keep or disable")
    if username == user["username"]:
        raise ValueError("someone else must review your own account")
    rec = auth.get_user(username)
    if not rec or rec["unit"] not in auth.visible_units(user):
        raise KeyError(username)
    if decision == "disable" and len((note or "").strip()) < 5:
        raise ValueError("say why the account is no longer needed")
    with tx() as c:
        run(c, "INSERT INTO gov.access_reviews (username, decision, note, reviewed_by) VALUES (:u, :d, :n, :b)", u=username, d=decision, n=(note or "").strip(), b=user["username"])
    if decision == "disable" and rec["active"]:
        auth.update_user(username, active=False)
    audit.log("access_review", user["username"], None, username=username, decision=decision, note=note)
    return {"username": username, "decision": decision}


IDLE_ACTOR = "system (access review)"


def disable_idle_accounts() -> list:
    """Accounts nobody signed in to for account_idle_days (or never, since creation) are disabled by the system, recorded as an access review;
    re-enabling is a person's decision. The last active administrator is never disabled (the database also refuses it)."""
    from . import auth, notify
    days = semantic.threshold("account_idle_days")
    with tx() as c:
        idle = rows(c, "SELECT username, unit_id, role FROM iam.users WHERE active AND COALESCE(last_login_at, created_at) < now() - (:d * interval '1 day') "
                       "ORDER BY username", d=days)
    done = []
    for u in idle:
        note = f"No sign-in for {days:g} days: disabled by the system"
        try:
            auth.update_user(u["username"], active=False)
        except Exception as e:  # noqa: BLE001  e.g. the last administrator: kept, and said so
            audit.log("access_review_skipped", IDLE_ACTOR, None, username=u["username"], reason=f"{type(e).__name__}: {e}")
            continue
        with tx() as c:
            run(c, "INSERT INTO gov.access_reviews (username, decision, note, reviewed_by) VALUES (:u, 'disable', :n, :b)", u=u["username"], n=note, b=IDLE_ACTOR)
        audit.log("access_review", IDLE_ACTOR, None, username=u["username"], decision="disable", note=note, automatic=True)
        notify.emit("account_auto_disabled", "low", u["unit_id"], f"Account {u['username']} disabled after {days:g} days unused",
                    f"{u['username']} ({u['role']}) has not signed in for {days:g} days and was disabled by the system.",
                    ["An administrator can re-enable it on the Users page if it is still needed."], "users", {"username": u["username"]},
                    dedup=f"idle:{u['username']}")
        done.append(u["username"])
    return done


# ---- technical file -------------------------------------------------------------------------------------------------

def technical_file() -> str:
    reg = register()
    approved = semantic.approved_model()
    mid = approved.get("default_model")
    out = ["# EnviroSense technical file", "",
           f"Produced {reg['checked_utc']} UTC from the live records (api/compliance.py). Structure after EU AI Act Annex IV; the Act is used as a benchmark, "
           "not a legal requirement in Pakistan. Nothing here is typed by hand.", "",
           "## 1. General description and intended use", "", (GOV / "intended_use.md").read_text() if (GOV / "intended_use.md").exists() else "(missing)", "",
           "## 2. The approved model", "",
           f"- Model: `{mid}`, approved {approved.get('approved_utc')} by {approved.get('approved_by')}; checkpoint `{approved.get('checkpoint_sha256')}`.",
           f"- Reason: {approved.get('reason')}", ""]
    if mid and mid in service.models():
        sc = model_registry.scorecard(mid)
        out += ["| Criterion | Pass mark | Measured | Result |", "| --- | --- | --- | --- |"]
        out += [f"| {r['id']} {r['text']} | {r['op']} {r['value']} | {r['measured'] if r['measured'] is not None else '–'} | {r['status']} |" for r in sc["criteria"]]
        out += ["", model_registry.card(mid)["markdown"], ""]
    out += ["## 3. Controls", "", f"{reg['counts']['met']} met, {reg['counts']['partly met']} partly met, {reg['counts']['not met']} not met, "
            f"{reg['counts']['not measured']} not measured, of {len(reg['controls'])}. Tests last run {reg['tests_run_utc'] or 'never recorded'} UTC.", "",
            "| Control | Stage | Rule | Owner | Status | Evidence |", "| --- | --- | --- | --- | --- | --- |"]
    for c in reg["controls"]:
        ev = "; ".join(f"{e.get('ref') or e.get('check')}: {e['detail']}" for e in c["evidence"])
        out.append(f"| {c['id']} {c['name']} | {c['stage']} | {c['rule']} | {c['owner']} | {c['status']} | {ev.replace('|', '/')} |")
    out += ["", "## 4. Frameworks", ""]
    for f in reg["frameworks"]:
        out += [f"### {f['name']}: {f['met']} met, {f['partly']} partly, of {f['total']}", "", f["how"], "",
                "| Requirement | Controls | Status |", "| --- | --- | --- |"]
        out += [f"| {r['id']} {r['title']} | {', '.join(r['controls'])} | {r['status']} |" for r in f["requirements"]]
        out.append("")
    m = monitoring.summary()
    lp = m["live_precision"]["overall"]
    out += ["## 5. Post-release monitoring", "",
            f"- Live precision: {lp['precision'] if lp['precision'] is not None else 'no decided alerts yet'} over {lp['decided']} decided alerts "
            f"(floor {m['live_precision']['floor']}, window {m['live_precision']['window']}).",
            f"- Abstention, last 30 days: {m['abstention']['abstained']} of {m['abstention']['total']} assessments.",
            f"- Unusual uploads, last 30 days: {m['drift']['last_30_days']['unusual']} of {m['drift']['last_30_days']['n']}.",
            f"- Open incidents: {m['incidents']['open']} ({m['incidents']['urgent']} high or serious).", "",
            "## 6. Risk register", "", "| Risk | Stage | Score | Controls | Status | Next review |", "| --- | --- | --- | --- | --- | --- |"]
    out += [f"| {r['id']} {r['risk']} | {r['stage']} | {r['score']} | {', '.join(r['controls'])} | {r['status']} | {r['next_review']} |" for r in risks.list_risks()]
    out += ["", "## 7. Decision log", "", decisions.markdown(), ""]
    return "\n".join(out)


# ---- changing the rulebook ----------------------------------------------------------------------------------------

class ControlError(ValueError):
    pass


EVIDENCE_TYPES = ("test", "live", "record", "document", "file", "file_contains")


def validate_control(ctl: dict) -> dict:
    """Checks one control against the rulebook in force; returns it cleaned. Raises ControlError with a plain reason."""
    book, fws = controls(), frameworks()
    c = {k: ctl.get(k) for k in ("id", "stage", "name", "rule", "owner", "evidence", "frameworks")}
    if not re.fullmatch(r"[A-Z]{1,3}[0-9]{1,2}", str(c["id"] or "")):
        raise ControlError("a control id is 1 to 3 capital letters and a number, for example F8")
    if c["stage"] not in book["stages"]:
        raise ControlError(f"the stage is one of: {', '.join(book['stages'])}")
    if len(str(c["name"] or "").strip()) < 5 or len(str(c["rule"] or "").strip()) < 10:
        raise ControlError("give the control a name (5 characters or more) and a rule (10 or more)")
    owners = sorted({x["owner"] for x in book["controls"]})
    if c["owner"] not in owners:
        raise ControlError(f"the owner is one of: {', '.join(owners)}")
    ev = c["evidence"] if isinstance(c["evidence"], list) else []
    if not ev:
        raise ControlError("a control needs at least one piece of evidence")
    for e in ev:
        t = e.get("type")
        if t not in EVIDENCE_TYPES:
            raise ControlError(f"evidence is one of: {', '.join(EVIDENCE_TYPES)}")
        if t == "live" and e.get("check") not in LIVE:
            raise ControlError(f"unknown live check {e.get('check')!r}; the checks are: {', '.join(sorted(LIVE))}")
        if t == "test":
            path, _, name = str(e.get("ref", "")).partition("::")
            f = _resolve(path) if path else None
            if not f or not f.exists() or f"def {name}(" not in f.read_text():
                raise ControlError(f"the test {e.get('ref')!r} does not exist")
        if t in ("record", "document") and not isinstance(e.get("max_age_days"), int):
            raise ControlError("a record or a document needs max_age_days, the longest time between two reviews")
        if t != "live" and not e.get("ref"):
            raise ControlError(f"{t} evidence needs ref, the file it points at")
    links = c["frameworks"] if isinstance(c["frameworks"], dict) else {}
    known = {f["key"]: {r["id"] for r in f["requirements"]} for f in fws["frameworks"]}
    for k, ids in links.items():
        if k not in known:
            raise ControlError(f"unknown framework {k!r}; the frameworks are: {', '.join(known)}")
        bad = [i for i in ids if i not in known[k]]
        if bad:
            raise ControlError(f"{k} has no article {', '.join(bad)}")
    c["frameworks"] = {k: list(v) for k, v in links.items() if v}
    c["evidence"] = ev
    return c


def apply_control(cid: str, ctl: dict | None, by: str, decision_ref: str, reason: str, conn=None) -> dict:
    """Writes the next version of the controls: this control added, changed, or retired when ctl is None (inside the approval's transaction)."""
    if len((reason or "").strip()) < 5:
        raise ControlError("give the reason for the change (at least 5 characters)")
    book = {k: v for k, v in controls().items() if k in ("version", "note", "stages", "controls")}
    old = next((x for x in book["controls"] if x["id"] == cid), None)
    if ctl is None:
        if not old:
            raise ControlError(f"there is no control {cid}")
        book["controls"] = [x for x in book["controls"] if x["id"] != cid]
        what = "retired"
    else:
        new = validate_control({**ctl, "id": cid})
        book["controls"] = [new if x["id"] == cid else x for x in book["controls"]] if old else book["controls"] + [new]
        what = "changed" if old else "added"
    with using(conn) as c:
        v = one(c, "SELECT max(version) AS v FROM gov.rulebook WHERE part = 'controls'")["v"] + 1
        run(c, "INSERT INTO gov.rulebook (part, version, body, set_by, decision_ref, reason) VALUES ('controls', :v, CAST(:b AS jsonb), :by, :ref, :r)",
            v=v, b=json.dumps(book, ensure_ascii=False), by=by, ref=decision_ref, r=reason.strip())
    invalidate()
    changes = [] if ctl is None or not old else [k for k in ("stage", "name", "rule", "owner", "evidence", "frameworks") if old.get(k) != book["controls"][[x["id"] for x in book["controls"]].index(cid)].get(k)]
    return {"control": cid, "version": v, "what": what, "changes": changes}


def propose_control(cid: str, ctl: dict | None, reason: str, user: dict) -> dict:
    from . import approvals
    if ctl is not None:
        validate_control({**ctl, "id": cid})
    return approvals.submit("control_change", cid, {"control": ctl, "reason": (reason or "").strip()}, user)


# ---- the daily history ---------------------------------------------------------------------------------------------

def snapshot() -> dict | None:
    """Keep today's status of every control and framework, once a day (the scheduler calls this)."""
    with tx() as c:
        if one(c, "SELECT 1 AS x FROM gov.compliance_history WHERE day = current_date"):
            return None
    reg = register()
    with tx() as c:
        prev = one(c, "SELECT controls FROM gov.compliance_history ORDER BY day DESC LIMIT 1")
    with tx() as c:
        run(c, "INSERT INTO gov.compliance_history (day, rulebook, counts, controls, frameworks) VALUES (current_date, CAST(:rb AS jsonb), "
               "CAST(:n AS jsonb), CAST(:c AS jsonb), CAST(:f AS jsonb)) ON CONFLICT (day) DO NOTHING",
            rb=json.dumps({"controls": controls()["rulebook_version"], "frameworks": frameworks()["rulebook_version"]}), n=json.dumps(reg["counts"]),
            c=json.dumps({x["id"]: x["status"] for x in reg["controls"]}), f=json.dumps({f["key"]: f["score"] for f in reg["frameworks"]}))
    if prev:                                    # controls that stopped being met since the last snapshot: the analyst explains them
        newly = [x["id"] for x in reg["controls"] if x["status"] in ("not met", "partly met") and prev["controls"].get(x["id"]) == "met"]
        if newly:
            from . import agent_gateway
            agent_gateway.wake_compliance_on_gaps(newly)
    return reg["counts"]


def history(days: int = 90) -> dict:
    """Each day's counts and scores, and every change of a control's status between kept days, newest first."""
    with tx() as c:
        hs = rows(c, "SELECT day, rulebook, counts, controls, frameworks FROM gov.compliance_history WHERE day > current_date - :d ORDER BY day", d=days)
        book = rows(c, "SELECT part, version, set_by, set_at, decision_ref, reason FROM gov.rulebook ORDER BY set_at DESC, part LIMIT 20")
    changes = []
    for a, b in zip(hs, hs[1:]):
        for cid, st in b["controls"].items():
            was = a["controls"].get(cid)
            if was != st:
                changes.append({"day": str(b["day"]), "control": cid, "from": was or "new", "to": st})
    return {"days": [{"day": str(h["day"]), "counts": h["counts"], "frameworks": h["frameworks"], "rulebook": h["rulebook"]} for h in hs],
            "changes": changes[::-1],
            "rulebook": [{**r, "set_at": str(r["set_at"])[:19]} for r in book]}


def findings(state: str | None = "open", limit: int = 100) -> list:
    with tx() as c:
        return [{**r, "created_at": str(r["created_at"])[:19], "decided_at": str(r["decided_at"])[:19] if r["decided_at"] else None}
                for r in rows(c, "SELECT * FROM gov.compliance_findings WHERE (CAST(:s AS text) IS NULL OR state = :s) ORDER BY id DESC LIMIT :n",
                              s=state, n=limit)]


# ---- deciding findings and corrective actions ---------------------------------------------------------------------

DUE_DAYS = {"Administrators": 14, "Principal investigator": 30, "Supervisor": 30, "Officers": 14, "Analysts": 14}


def _open_action(c, control_id: str, action: str, owner: str, by: str, due_days: int, finding_id: int | None = None, assigned_to: str | None = None) -> int:
    ex = one(c, "SELECT id FROM gov.corrective_actions WHERE control_id = :c AND state = 'open'", c=control_id)
    if ex:
        raise ControlError(f"control {control_id} already has an open corrective action (#{ex['id']})")
    return one(c, "INSERT INTO gov.corrective_actions (control_id, finding_id, action, owner, assigned_to, due_at, created_by) "
                  "VALUES (:c, :f, :a, :o, :t, now() + make_interval(days => :d), :b) RETURNING id",
               c=control_id, f=finding_id, a=action.strip(), o=owner, t=assigned_to, d=int(due_days), b=by)["id"]


def decide_finding(fid: int, user: dict, decision: str, note: str = "", due_days: int | None = None) -> dict:
    """A compliance owner decides an analyst finding: accept (a mapping becomes a control change for a second owner), reject (with a reason),
    or open a corrective action on its control."""
    me = user["username"]
    with tx() as c:
        f = one(c, "SELECT * FROM gov.compliance_findings WHERE id = :i FOR UPDATE", i=fid)
        if not f:
            raise KeyError(f"finding {fid}")
        if f["state"] != "open":
            raise ControlError(f"finding {fid} is already {f['state']}")
        out: dict = {"finding": fid, "decision": decision}
        if decision == "reject":
            if len((note or "").strip()) < 5:
                raise ControlError("give the reason for rejecting (at least 5 characters)")
            state = "rejected"
        elif decision == "action":
            if not f["control_ids"]:
                raise ControlError("this finding names no control to act on")
            cid = f["control_ids"][0]
            ctl = next((x for x in controls()["controls"] if x["id"] == cid), None)
            if not ctl:
                raise ControlError(f"control {cid} is no longer in the rulebook")
            owner = f["owner"] or ctl["owner"]
            out["action"] = _open_action(c, cid, f["action"] or f["statement"], owner, me, due_days or DUE_DAYS.get(owner, 14), fid)
            state = "action"
        elif decision == "accept":
            state = "accepted"
        else:
            raise ControlError("the decision is accept, reject or action")
        run(c, "UPDATE gov.compliance_findings SET state = :s, decided_by = :b, decided_at = now(), note = NULLIF(:n, '') WHERE id = :i",
            s=state, b=me, n=(note or "").strip(), i=fid)
    if decision == "accept" and f["kind"] == "mapping" and f["framework"] and f["article"]:
        reqs = []
        for cid in f["control_ids"]:
            ctl = next((x for x in controls()["controls"] if x["id"] == cid), None)
            if not ctl or f["article"] in (ctl["frameworks"].get(f["framework"]) or []):
                continue
            links = {**ctl["frameworks"], f["framework"]: sorted(set(ctl["frameworks"].get(f["framework"]) or []) | {f["article"]})}
            reqs.append(propose_control(cid, {**ctl, "frameworks": links},
                                        f"Link {cid} to {f['framework'].upper()} {f['article']}, from the compliance analyst's finding {fid}: {f['quote'] or ''}"[:500], user)["id"])
        out["control_change_requests"] = reqs
    audit.log("compliance_finding_decided", me, finding=fid, decision=decision, note=(note or "").strip() or None, action_id=out.get("action"),
              control_change_requests=out.get("control_change_requests"))
    return out


def open_action(control_id: str, action: str, user: dict, due_days: int | None = None) -> dict:
    ctl = next((x for x in controls()["controls"] if x["id"] == control_id), None)
    if not ctl:
        raise ControlError(f"there is no control {control_id}")
    if len((action or "").strip()) < 10:
        raise ControlError("say what must be done (at least 10 characters)")
    with tx() as c:
        aid = _open_action(c, control_id, action, ctl["owner"], user["username"], due_days or DUE_DAYS.get(ctl["owner"], 14))
    audit.log("corrective_action_opened", user["username"], action_id=aid, control=control_id)
    return {"action": aid}


def actions(state: str | None = "open") -> list:
    status = {x["id"]: x["status"] for x in register()["controls"]}
    with tx() as c:
        rs = rows(c, "SELECT *, due_at < now() AS overdue FROM gov.corrective_actions WHERE (CAST(:s AS text) IS NULL OR state = :s) ORDER BY state, due_at", s=state)
    return [{**r, "due_at": str(r["due_at"])[:10], "created_at": str(r["created_at"])[:19], "closed_at": str(r["closed_at"])[:19] if r["closed_at"] else None,
             "control_status": status.get(r["control_id"])} for r in rs]


def close_action(aid: int, user: dict, note: str) -> dict:
    if len((note or "").strip()) < 10:
        raise ControlError("say what was done (at least 10 characters)")
    with tx() as c:
        n = run(c, "UPDATE gov.corrective_actions SET state = 'done', closed_by = :b, closed_at = now(), note = :n WHERE id = :i AND state = 'open'",
                b=user["username"], n=note.strip(), i=aid).rowcount
    if not n:
        raise ControlError(f"corrective action {aid} is not open")
    audit.log("corrective_action_closed", user["username"], action_id=aid, by="person", note=note.strip())
    return {"action": aid, "state": "done"}


def close_actions_by_evidence() -> list:
    """Every scheduler pass: an open corrective action whose control is met again closes itself; the evidence is the proof."""
    with tx() as c:
        open_ = rows(c, "SELECT id, control_id FROM gov.corrective_actions WHERE state = 'open'")
    if not open_:
        return []
    status = {x["id"]: x["status"] for x in register()["controls"]}
    done = []
    for a in open_:
        if status.get(a["control_id"]) == "met":
            with tx() as c:
                if run(c, "UPDATE gov.corrective_actions SET state = 'done', closed_by = 'system (evidence)', closed_at = now(), "
                          "note = 'The control is met again: its evidence holds' WHERE id = :i AND state = 'open'", i=a["id"]).rowcount:
                    done.append(a["id"])
            audit.log("corrective_action_closed", "system (evidence)", action_id=a["id"], control=a["control_id"], by="evidence")
    return done


# ---- measured gains -------------------------------------------------------------------------------------------------

def _median(xs):
    xs = sorted(float(x) for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return round(xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2, 1)


def gains() -> dict:
    """Whether running compliance as a service helps, read live from its own records: how much of the rulebook is proven live, what the
    analyst found and people accepted, how fast changes were reviewed and gaps closed, and what it cost."""
    reg = register()
    cs = reg["controls"]
    kinds = lambda c: {e["type"] for e in c["evidence"]}                                  # noqa: E731
    live = sum(1 for c in cs if kinds(c) & {"live", "record", "document"})
    tested = sum(1 for c in cs if not (kinds(c) & {"live", "record", "document"}) and "test" in kinds(c))
    weak = sum(1 for c in cs if c["weak"])
    with tx() as c:
        f = rows(c, "SELECT skill, kind, state, count(*) AS n FROM gov.compliance_findings GROUP BY skill, kind, state")
        hours = rows(c, "SELECT extract(epoch FROM decided_at - created_at) / 3600 AS h FROM gov.compliance_findings WHERE decided_at IS NOT NULL")
        change_hours = rows(c, "SELECT extract(epoch FROM f.created_at - r.decided_at) / 3600 AS h FROM gov.compliance_findings f "
                               "JOIN wf.approval_requests r ON r.id = (f.subject->>'approval_id')::bigint WHERE f.skill = 'review_change' AND r.decided_at IS NOT NULL")
        acts = rows(c, "SELECT state, closed_by, extract(epoch FROM COALESCE(closed_at, now()) - created_at) / 86400 AS d, due_at < now() AND state = 'open' AS late "
                       "FROM gov.corrective_actions")
        runs = rows(c, "SELECT state, count(*) AS n, sum(COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)) AS tokens FROM agt.runs "
                       "WHERE agent_key = 'compliance_analyst' AND purpose = 'use' GROUP BY state")
        days = one(c, "SELECT count(*) AS n, min(day) AS first FROM gov.compliance_history")
        book = one(c, "SELECT count(*) - 1 AS n FROM gov.rulebook WHERE part = 'controls'")["n"]
    filed = sum(r["n"] for r in f)
    decided = sum(r["n"] for r in f if r["state"] != "open")
    useful = sum(r["n"] for r in f if r["state"] in ("accepted", "action"))
    gaps = sum(r["n"] for r in f if r["state"] in ("accepted", "action") and r["kind"] in ("coverage_gap", "corrective_action", "control_affected"))
    tokens = sum(int(r["tokens"] or 0) for r in runs)
    return {
        "evidence": {"controls": len(cs), "live": live, "tested": tested, "document_only": weak,
                     "share_live": round(live / len(cs), 3) if cs else None},
        "findings": {"filed": filed, "decided": decided, "accepted_or_acted": useful, "open": filed - decided, "gaps_confirmed": gaps,
                     "share_accepted": round(useful / decided, 3) if decided else None,
                     "by_skill": {s: sum(r["n"] for r in f if r["skill"] == s) for s in ("review_change", "explain_gap", "map_framework")}},
        "speed": {"median_hours_finding_to_decision": _median(r["h"] for r in hours),
                  "median_hours_change_to_review": _median(r["h"] for r in change_hours), "n_change_reviews": len(change_hours)},
        "actions": {"opened": len(acts), "open": sum(a["state"] == "open" for a in acts), "overdue": sum(bool(a["late"]) for a in acts),
                    "closed_by_evidence": sum(a["closed_by"] == "system (evidence)" for a in acts),
                    "median_days_open": _median(a["d"] for a in acts if a["state"] == "open"),
                    "median_days_to_close": _median(a["d"] for a in acts if a["state"] == "done")},
        "agent": {"runs": sum(r["n"] for r in runs), "passed": sum(r["n"] for r in runs if r["state"] == "completed"), "tokens": tokens,
                  "tokens_per_useful_finding": round(tokens / useful) if useful else None},
        "history": {"days_kept": days["n"], "since": str(days["first"]) if days["first"] else None, "rulebook_changes": book},
        "about": "Read live from the compliance records. No target is set before enough real use; the first evaluation is in the analyst's scorecard.",
    }
