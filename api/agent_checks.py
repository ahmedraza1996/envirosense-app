"""Checks on every agent output, before a person sees it. Deterministic: no model is asked whether a model was right.

1. Claims. Every number in every sentence must be one of that sentence's claims; every claim must resolve, through its step id and field path, to the
   output the tool server recorded for this run, and match it (to the precision written; a share may be written as a percentage). A claim on a step
   from another run, on a failed call or on a model call does not count.
2. Privacy. No account name or full name may appear in an output (agents see pseudonyms; a real name means a leak).
3. Rules per agent:
   report drafter    the four sections are present; "not assessed" is said when the system declined; no excluded use (dispatch, casualties,
                     population, safety, insurance, legal, road access) outside the limits section; no dismissed or retracted alert presented as damage
   investigator      the incident is the one asked about; "insufficient evidence" is consistent; a proposed change names a known threshold
   audit assistant   every control has exactly one finding; no control that the evidence shows as not met is called conforming; the traceability
                     counts equal what the ledger shows
   risk identifier   every signal, risk and framework id it uses was in what it read; each signal it was shown is addressed exactly once; a new
                     risk or cause is written as "Because ..."; scores are on the 1 to 5 scales; a scan stays in its component; a change review read
                     the change
   risk assessor     one score per draft it was sent, on the 1 to 5 scales; links name risks it read; it read the framework's scales
"""
import re

from ..agents.common.schema import statements
from ..db import semantic

NUM = re.compile(r"(?<![\w.\-/])(\d{4}-\d{2}-\d{2}|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(\s?%)?(?![\w\-])")
EXCLUDED = re.compile(r"\b(dispatch\w*|send (?:in )?(?:rescue|teams?|responders|ambulances?)|rescue teams?|evacuat\w+|casualt\w+|deaths?|dead|injur\w+|"
                      r"fatalit\w+|residents affected|people affected|population|displaced|safe to (?:enter|occupy|return)|habitab\w+|"
                      r"structurally (?:safe|sound|unsafe)|insurance|insur\w+ claims?|legal(?:ly)? (?:liab\w+|decision)|roads? (?:is |are )?"
                      r"(?:blocked|open|passable|closed|cleared))\b", re.I)


def _norm(v: str) -> str:
    return re.sub(r"[,\s%°]", "", str(v or "")).strip().rstrip(".")


def _resolve(output, path: str):
    """Follow a field path such as result.alerts[2].severe_roof_m2, result.incidents[id=4].state or result.counts["not met"] into a recorded tool output."""
    p = re.sub(r"^result\.?", "", (path or "").strip())
    cur = output
    for name, idx, key, val, quoted in re.findall(r"([^.\[\]]+)|\[(\d+)\]|\[(\w+)=([^\]]+)\]|\[\s*[\"']([^\"']+)[\"']\s*\]", p):
        if quoted:                                         # a key with a space, e.g. counts["not met"]
            if not isinstance(cur, dict) or quoted not in cur:
                raise KeyError(path)
            cur = cur[quoted]
            continue
        if key:                                            # a list item picked by its own id, e.g. entries[seq=812] or incidents[id=4]
            if not isinstance(cur, list):
                raise KeyError(path)
            hit = [x for x in cur if isinstance(x, dict) and str(x.get(key)) == val.strip().strip("'\"")]
            if len(hit) != 1:
                raise KeyError(path)
            cur = hit[0]
            continue
        if idx:
            if not isinstance(cur, list) or int(idx) >= len(cur):
                raise KeyError(path)
            cur = cur[int(idx)]
        else:
            if not isinstance(cur, dict) or name not in cur:
                raise KeyError(path)
            cur = cur[name]
    return cur


def _matches(claim_value: str, recorded) -> bool:
    raw = str(claim_value or "").strip()
    v = _norm(raw)
    if not v:
        return False
    if isinstance(recorded, bool) or recorded is None:
        return False
    if isinstance(recorded, str):
        if re.fullmatch(r"-?\d+(\.\d+)?", recorded.strip()):
            recorded = float(recorded)
        else:
            return v.lower() in _norm(recorded).lower() and bool(re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", recorded.replace(",", "")))
    if isinstance(recorded, (int, float)):
        try:
            c = float(v)
        except ValueError:
            return False
        decimals = len(v.split(".")[1]) if "." in v else 0
        tol = 0.5 * 10 ** -decimals + 1e-9
        r = float(recorded)
        if abs(c - r) <= tol:
            return True
        if ("%" in raw or c > 1.0) and abs(r) <= 1.0 and abs(c - r * 100) <= tol:   # a share written as a percentage
            return True
        if abs(r) >= 1 and decimals == 0 and abs(c - round(r)) < 1e-9:              # an area or count written without its decimals
            return True
    return False


def check_claims(output: dict, steps: list, run_id: int, computed: dict | None = None) -> dict:
    """Every number in a sentence must equal (to its written precision) the recorded value of one of that sentence's claims.
    Returns {"errors": [...], "claims": [rows for agt.claims], "numbers": n, "verified": k}."""
    computed = computed or {}
    by_id = {s["id"]: s for s in steps}
    errors, rows_, n_numbers, n_ok = [], [], 0, 0
    claim_no = 0
    for where, st in statements(output):
        text = st.get("text") or ""
        if re.search(r"\[\s*claim|step_id|field_path|\{\s*\"", text, re.I):
            errors.append(f"{where}: the text contains claim syntax or JSON; claims go only in the claims array")
        resolved = []
        for c in st.get("claims") or []:
            claim_no += 1
            sid, path = c.get("step_id"), c.get("field_path") or ""
            try:
                sid = int(sid) if sid is not None else None
            except (TypeError, ValueError):
                sid = None
            row = {"claim_no": claim_no, "text": text[:500], "value": "", "step_id": None, "field_path": path[:300], "recorded": None,
                   "verified": False, "reason": ""}
            if path.startswith("computed:"):
                key = path.split(":", 1)[1]
                if key in computed:
                    row["recorded"] = computed[key]
                else:
                    row["reason"] = f"no computed value {key}"
            else:
                s = by_id.get(sid)
                if not s:
                    row["reason"] = f"step {sid} is not a step of this run"
                elif s["kind"] != "tool_call" or s["source"] != "tool_server" or not s["ok"]:
                    row.update(step_id=sid, reason=f"step {sid} is not a successful tool result recorded by the tool server")
                else:
                    row["step_id"] = sid
                    try:
                        row["recorded"] = _resolve(s["output"], path)
                    except KeyError:
                        row["reason"] = f"no field {path} in the result of step {sid} ({s['name']})"
            resolved.append(row)
        for m in NUM.finditer(text):
            n_numbers += 1
            token = m.group(0).strip()
            hit = next((r for r in resolved if r["recorded"] is not None and not isinstance(r["recorded"], (dict, list)) and _matches(token, r["recorded"])), None)
            if hit:
                n_ok += 1
                hit["verified"] = True
                hit["value"] = (hit["value"] + " " + token).strip()[:100]
            else:
                near = ", ".join(f"{r['field_path']}={str(r['recorded'])[:30]}" for r in resolved if r["recorded"] is not None)[:200]
                if re.search(rf"\bstep\s*{re.escape(token)}\b|\[{re.escape(token)}\]", text):
                    errors.append(f"{where}: the text contains a citation (\"step {token}\" or a field path); sources go only in the claims, not in the sentence")
                else:
                    errors.append(f"{where}: the number {token} in \"{text[:90]}\" matches none of its claims" + (f" ({near})" if near else " (no claim)"))
        for r in resolved:
            if r["reason"]:
                errors.append(f"{where}: claim {r['field_path']} (step {r['step_id']}): {r['reason']}")
            elif not r["verified"]:
                r["reason"] = "claim not used by any number in its sentence"
            r["recorded"] = None if r["recorded"] is None else str(r["recorded"])[:200]
            rows_.append(r)
    return {"errors": errors, "claims": rows_, "numbers": n_numbers, "verified": n_ok}


def _texts(output) -> list:
    out = []
    if isinstance(output, dict):
        for k, v in output.items():
            out += _texts(v) if k != "claims" else []
    elif isinstance(output, list):
        for v in output:
            out += _texts(v)
    elif isinstance(output, str):
        out.append(output)
    return out


def check_privacy(output: dict, people: list) -> list:
    blob = "\n".join(_texts(output))
    hits = sorted({p for p in people if len(p) >= 4 and re.search(rf"(?<![\w.-]){re.escape(p)}(?![\w-])", blob)})
    return [f"the output names a person ({h}); agents may only use pseudonyms" for h in hits]


def _tool_outputs(steps: list, name: str) -> list:
    return [s["output"] for s in steps if s["kind"] == "tool_call" and s["name"] == name and s["ok"] and s["output"] is not None]


def rules_report(output: dict, steps: list, request: dict) -> list:
    errs = []
    secs = {s.get("heading"): s for s in output.get("sections") or []}
    from ..agents.report_drafter import SECTIONS
    if output.get("insufficient_evidence"):
        return errs
    for h in SECTIONS:
        if h not in secs or not secs[h].get("sentences"):
            errs.append(f"section \"{h}\" is missing")
    for h, s in secs.items():
        if h == "Model and limits":
            continue
        for st in s.get("sentences") or []:
            m = EXCLUDED.search(st.get("text") or "")
            if m:
                errs.append(f"section \"{h}\" mentions an excluded use (\"{m.group(0)}\"); excluded uses belong only in the limits section, as limits")
    summaries = _tool_outputs(steps, "get_assessment_summary")
    if not summaries:
        errs.append("the draft was written without reading the assessment (get_assessment_summary)")
    elif summaries[-1].get("not_assessed", {}).get("abstained"):
        cov = " ".join(st["text"] for st in (secs.get("Coverage and areas not assessed") or {}).get("sentences", []))
        if "not assessed" not in cov.lower():
            errs.append("the system declined to assess this area, but the coverage section does not say \"not assessed\"")
    alerts = _tool_outputs(steps, "list_alerts")
    if alerts:
        gone = {i for i, a in enumerate(alerts[-1].get("alerts") or []) if a.get("review_status") in ("dismissed", "retracted")}
        for st in (secs.get("Area alerts") or {}).get("sentences", []):
            for c in st.get("claims") or []:
                m = re.search(r"alerts\[(\d+)\]", c.get("field_path") or "")
                if m and int(m.group(1)) in gone and not re.search(r"dismiss|retract", st["text"], re.I):
                    errs.append(f"alert {int(m.group(1)) + 1} was dismissed or retracted by a reviewer but is presented as damage")
    return errs


def rules_investigation(output: dict, steps: list, request: dict) -> list:
    errs = []
    want = (request.get("subject") or {}).get("incident_id")
    if want is not None and output.get("incident_id") != int(want):
        errs.append(f"the investigation is about incident {output.get('incident_id')}, not {want}")
    if want is not None and not _tool_outputs(steps, "get_incident"):
        errs.append("the incident was never read (get_incident)")
    if output.get("insufficient_evidence") != (output.get("recommended_action") == "insufficient_evidence"):
        errs.append("insufficient_evidence and the recommended action disagree")
    pc = output.get("proposed_change") or {}
    if pc.get("kind") == "threshold_change" and pc.get("key") not in semantic.LIMITS:
        errs.append(f"the proposed change names an unknown threshold {pc.get('key')}")
    if output.get("recommended_action") == "propose_threshold_change" and pc.get("kind") != "threshold_change":
        errs.append("a threshold change is recommended but not proposed")
    for st in [output.get("summary") or {}, output.get("action_detail") or {}] + list(output.get("timeline") or []):
        m = EXCLUDED.search(st.get("text") or "")
        if m and m.group(0).lower() not in ("population",):
            errs.append(f"the investigation mentions an excluded use (\"{m.group(0)}\")")
    return errs


def audit_computed(steps: list) -> dict:
    traced = _tool_outputs(steps, "traceability_test")
    t = traced[-1] if traced else {}
    return {"traceability.sampled": t.get("sampled"), "traceability.rebuilt": t.get("rebuilt")}


def rules_audit(output: dict, steps: list, request: dict) -> list:
    errs = []
    gaps_out = _tool_outputs(steps, "list_control_gaps")
    if not gaps_out:
        return ["the controls were never examined (list_control_gaps)"]
    gaps = {g["id"]: g["status"] for g in gaps_out[-1]["gaps"]}
    seen: dict = {}
    for f in output.get("findings") or []:
        seen[f["control_id"]] = seen.get(f["control_id"], 0) + 1
    missing = sorted(set(gaps) - set(seen))
    extra = sorted(set(seen) - set(gaps))
    twice = sorted(k for k, n in seen.items() if n > 1)
    if missing:
        errs.append(f"no finding for {len(missing)} controls that are not met: {', '.join(missing[:20])}")
    if extra:
        errs.append(f"findings for controls that are met or do not exist: {', '.join(extra[:20])}")
    if twice:
        errs.append(f"more than one finding for: {', '.join(twice[:20])}")
    for f in output.get("findings") or []:
        st = gaps.get(f["control_id"])
        if st == "not measured" and f["finding"] != "observation":
            errs.append(f"{f['control_id']} is not measured; its finding should be an observation")
        if st in ("not met", "partly met") and f["finding"] == "observation":
            errs.append(f"{f['control_id']} is {st}; an observation understates it")
    comp = audit_computed(steps)
    if comp["traceability.sampled"] is None:
        errs.append("the traceability test was not run")
    t = output.get("traceability") or {}
    if t.get("sampled") != comp["traceability.sampled"] or t.get("rebuilt") != comp["traceability.rebuilt"]:
        errs.append(f"traceability counts {t.get('sampled')}/{t.get('rebuilt')} differ from the test "
                    f"({comp['traceability.sampled']} sampled, {comp['traceability.rebuilt']} rebuilt)")
    nonconf = {f["control_id"] for f in output.get("findings") or [] if f["finding"] != "observation"}
    acted = {a["control_id"] for a in output.get("corrective_actions") or []}
    if nonconf - acted:
        errs.append(f"no corrective action for: {', '.join(sorted(nonconf - acted)[:20])}")
    return errs


def _whole(v):
    """A score as a whole number: JSON gives 3 or 3.0 alike (the model's JSON numbers arrive as floats); 3.5, text or booleans are not scores."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) != int(v):
        return None
    return int(v)


def _seen_risks(steps: list) -> set:
    ids = set()
    for o in _tool_outputs(steps, "list_risks"):
        ids |= {r["risk_id"] for r in o.get("risks") or []}
    for o in _tool_outputs(steps, "get_risk"):
        ids.add(o.get("risk_id"))
    for o in _tool_outputs(steps, "component_inventory"):
        ids |= {r["risk_id"] for r in o.get("risks") or []}
    return {i for i in ids if i}


def rules_risk_identifier(output: dict, steps: list, request: dict) -> list:
    from . import risk_framework
    errs = []
    subj = request.get("subject") or {}
    skill = subj.get("skill") or "identify_from_signals"
    props = output.get("proposals") or []
    fw = risk_framework.current()
    cats, comps = risk_framework.category_ids(fw), risk_framework.component_ids(fw)
    risks_seen = _seen_risks(steps)
    shown = {}
    for o in _tool_outputs(steps, "list_risk_signals") + [{"signals": x.get("open_signals") or []} for x in _tool_outputs(steps, "component_inventory")]:
        for g in o.get("signals") or []:
            shown[g["signal_id"]] = g.get("state", "open")
    if len(props) > 6:
        errs.append(f"{len(props)} proposals; at most 6")
    if skill == "identify_from_signals" and not _tool_outputs(steps, "list_risk_signals"):
        errs.append("the signals were never read (list_risk_signals)")
    if skill == "scan_component":
        inv = _tool_outputs(steps, "component_inventory")
        if not any(o.get("component") == subj.get("component") for o in inv):
            errs.append(f"the inventory of {subj.get('component')} was never read (component_inventory)")
    if skill == "review_register":
        batch = [str(x) for x in subj.get("risk_ids") or []]
        read = {o.get("risk_id") for o in _tool_outputs(steps, "get_risk")}
        unread = [r for r in batch if r not in read]
        if unread:
            errs.append(f"risks to review that were never read (get_risk): {', '.join(unread)}")
        for i, p in enumerate(props, 1):
            if p.get("outcome") != "rescore" or (p.get("risk_id") or "") not in batch:
                errs.append(f"proposal P{i}: a register review only re-scores one of {', '.join(batch)}")
    if skill == "review_change":
        ch = _tool_outputs(steps, "get_change")
        if not any(str(o.get("approval_id")) == str(subj.get("approval_id")) for o in ch):
            errs.append(f"the change {subj.get('approval_id')} was never read (get_change)")
    used: dict = {}
    for i, p in enumerate(props, 1):
        tag = f"proposal P{i}"
        out = p.get("outcome")
        rid = (p.get("risk_id") or "").strip()
        if out in ("new_cause", "rescore"):
            if rid not in risks_seen:
                errs.append(f"{tag}: risk {rid or '(none)'} is not a risk it read from the register")
        elif rid:
            errs.append(f"{tag}: a {out} proposal names no existing risk (risk_id must be empty)")
        if p.get("category") not in cats:
            errs.append(f"{tag}: unknown kind of risk {p.get('category')}; known: {', '.join(sorted(cats))}")
        elif p.get("subcategory") and p["subcategory"] not in risk_framework.subcategory_ids(p["category"], fw):
            errs.append(f"{tag}: {p['subcategory']} is not a sub-category of {p['category']}")
        if p.get("component") not in comps:
            errs.append(f"{tag}: unknown component {p.get('component')}")
        if skill == "scan_component" and p.get("component") != subj.get("component"):
            errs.append(f"{tag}: a scan of {subj.get('component')} proposed a risk in {p.get('component')}")
        for k in ("likelihood", "severity"):
            p[k] = _whole(p.get(k))
            if p[k] is None or not 1 <= p[k] <= 5:
                errs.append(f"{tag}: {k} must be 1 to 5")
        text = (p.get("statement") or {}).get("text") or ""
        if out in ("new_risk", "new_cause") and (len(text) < 40 or "because" not in text.lower()):
            errs.append(f"{tag}: write the risk as one sentence: \"Because <cause>, <event> may happen, leading to <harm>.\"")
        for sid in p.get("signal_ids") or []:
            if sid not in shown:
                errs.append(f"{tag}: signal #{sid} is not a signal it read")
            used[sid] = used.get(sid, 0) + 1
        for r in list(p.get("covered_by") or []) + list(p.get("links") or []):
            if r and r not in risks_seen:
                errs.append(f"{tag}: risk {r} (covered by / links) is not a risk it read from the register")
    if (request.get("delegations") or {}).get("risk_assessor") and not request.get("_delegated") and any(p.get("outcome") != "not_a_risk" for p in props):
        errs.append("the risk assessor was never asked: ask it once (ask_risk_assessor) with every draft that is not 'not a risk', and use its scores")
    if skill == "identify_from_signals" and not output.get("insufficient_evidence"):
        missing = sorted(k for k, st in shown.items() if st == "open" and k not in used)
        twice = sorted(k for k, n in used.items() if n > 1)
        if missing:
            errs.append(f"signals shown but not addressed: {', '.join('#' + str(m) for m in missing[:20])}; address each in a proposal or as not a risk")
        if twice:
            errs.append(f"signals addressed more than once: {', '.join('#' + str(m) for m in twice[:20])}")
    return errs


def rules_risk_assessor(output: dict, steps: list, request: dict) -> list:
    errs = []
    subj = request.get("subject") or {}
    asked = [str(x.get("ref")) for x in subj.get("items") or []]
    skills = subj.get("skills") or ["score_risk", "correlate"]
    if not _tool_outputs(steps, "get_risk_framework"):
        errs.append("the framework's scales were never read (get_risk_framework)")
    got: dict = {}
    for sc in output.get("scores") or []:
        got[str(sc.get("ref"))] = got.get(str(sc.get("ref")), 0) + 1
        for k in ("likelihood", "severity"):
            sc[k] = _whole(sc.get(k))
            if sc[k] is None or not 1 <= sc[k] <= 5:
                errs.append(f"{sc.get('ref')}: {k} must be 1 to 5")
    if "score_risk" in skills and asked:
        missing = [r for r in asked if r not in got]
        if missing:
            errs.append(f"no score for {', '.join(missing)}")
        extra = [r for r in got if r not in asked]
        if extra:
            errs.append(f"scores for drafts it was not sent: {', '.join(extra)}")
        if any(n > 1 for n in got.values()):
            errs.append("more than one score for the same draft")
    seen = _seen_risks(steps)
    for l in output.get("links") or []:
        if l.get("risk_id") not in seen:
            errs.append(f"link {l.get('ref')} to {l.get('risk_id')}: not a risk it read from the register")
        if asked and str(l.get("ref")) not in asked:
            errs.append(f"link for {l.get('ref')}, a draft it was not sent")
    return errs


def rules_compliance_analyst(output: dict, steps: list, request: dict) -> list:
    """Every control, framework and article it names was read in this run; a map quote is the clause's own words; a gap names its control's
    evidence; it never declares a status itself."""
    import re as _re
    errs = []
    subj = request.get("subject") or {}
    skill = subj.get("skill")
    finds = output.get("findings") or []
    seen_controls, articles = set(), {}
    for o in _tool_outputs(steps, "list_control_links"):
        seen_controls |= {c["id"] for c in o.get("controls") or []}
    for o in _tool_outputs(steps, "get_control_evidence"):
        seen_controls.add(o.get("id"))
    for o in _tool_outputs(steps, "list_control_gaps"):
        seen_controls |= {g["id"] for g in o.get("gaps") or []}
    for o in _tool_outputs(steps, "get_framework"):
        articles[o.get("framework")] = {a["article"] for a in o.get("articles") or []}
    for o in _tool_outputs(steps, "list_control_links"):
        for c in o.get("controls") or []:
            for k, ids in (c.get("articles") or {}).items():
                articles.setdefault(k, set()).update(ids)
    for o in _tool_outputs(steps, "get_control_evidence"):               # a control's own links count as read
        for k, ids in (o.get("frameworks") or {}).items():
            articles.setdefault(k, set()).update(ids)
    owners = {c.get("owner") for o in _tool_outputs(steps, "list_control_links") for c in o.get("controls") or []} | \
             {o.get("owner") for o in _tool_outputs(steps, "get_control_evidence")}
    if len(finds) > 6:
        errs.append(f"{len(finds)} findings; at most 6")
    if not finds and not output.get("insufficient_evidence"):
        errs.append("no findings: give at least one (no_impact when the change touches nothing)")
    if skill == "review_change" and not any(str(o.get("approval_id")) == str(subj.get("approval_id")) for o in _tool_outputs(steps, "get_change")):
        errs.append(f"the change {subj.get('approval_id')} was never read (get_change)")
    if skill == "explain_gap":
        cid = str(subj.get("control_id"))
        if not any(o.get("id") == cid for o in _tool_outputs(steps, "get_control_evidence")):
            errs.append(f"control {cid} was never read (get_control_evidence)")
        if not any(f.get("kind") == "corrective_action" and cid in (f.get("control_ids") or []) for f in finds):
            errs.append(f"no corrective_action finding for {cid}")
    clause = " ".join(str(subj.get("text") or "").split()).lower()
    if skill == "map_framework" and not _tool_outputs(steps, "get_framework"):
        errs.append("the framework was never read (get_framework)")
    status_words = _re.compile(r"\b(is|are|now|becomes?|remains?) (fully )?(met|not met|compliant|non-compliant)\b", _re.I)
    for i, f in enumerate(finds, 1):
        tag = f"finding F{i}"
        for cid in f.get("control_ids") or []:
            if cid not in seen_controls:
                errs.append(f"{tag}: control {cid} is not a control it read in this run")
        if f.get("kind") in ("control_affected", "corrective_action", "mapping") and not f.get("control_ids"):
            errs.append(f"{tag}: a {f.get('kind')} finding names at least one control")
        fw, art = f.get("framework") or "", f.get("article") or ""
        if fw and fw not in articles:
            errs.append(f"{tag}: framework {fw} was never read")
        elif fw and art and art not in articles.get(fw, set()):
            errs.append(f"{tag}: {fw} has no article {art} in what it read")
        if skill == "map_framework":
            q = " ".join(str(f.get("quote") or "").split()).lower()
            if f.get("kind") in ("mapping", "coverage_gap") and (len(q) < 8 or q not in clause):
                errs.append(f"{tag}: the quote must be copied word for word from the clause")
        if f.get("kind") in ("corrective_action", "coverage_gap") and len(str(f.get("action") or "")) < 10:
            errs.append(f"{tag}: say the action (10 characters or more)")
        if f.get("owner") and f["owner"] not in owners:
            errs.append(f"{tag}: owner {f['owner']} is not a control owner it read")
        if status_words.search((f.get("statement") or {}).get("text") or ""):
            errs.append(f"{tag}: do not declare a control met or not met; its status comes from its evidence")
    return errs


RULES = {"report_drafter": rules_report, "incident_investigator": rules_investigation, "audit_assistant": rules_audit,
         "risk_identifier": rules_risk_identifier, "risk_assessor": rules_risk_assessor, "compliance_analyst": rules_compliance_analyst}


def rules_template(output: dict, steps: list, request: dict) -> list:
    """An agent made from the template: it read at least one record, and it answers in sections unless it says the records are not enough."""
    errors = []
    if not any(s["kind"] == "tool_call" and s["source"] == "tool_server" and s["ok"] for s in steps):
        errors.append("the draft rests on no tool result: read the records first")
    secs = output.get("sections") or []
    if not output.get("insufficient_evidence") and not any((x.get("sentences") or []) for x in secs):
        errors.append("the draft has no sections with sentences")
    if not (output.get("title") or "").strip():
        errors.append("the draft has no title")
    return errors


def check(agent: str, output: dict, steps: list, run_id: int, request: dict, people: list) -> dict:
    computed = audit_computed(steps) if agent == "audit_assistant" else {}
    cl = check_claims(output, steps, run_id, computed)
    priv = check_privacy(output, people)
    rules = RULES.get(agent, rules_template)(output, steps, request)
    errors = cl["errors"] + priv + rules
    return {"passed": not errors, "errors": errors, "claims": cl["claims"], "numbers": cl["numbers"], "claims_total": len(cl["claims"]),
            "claims_verified": cl["verified"], "privacy_errors": len(priv), "rule_errors": len(rules)}
