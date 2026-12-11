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
    """Follow a field path such as result.alerts[2].severe_roof_m2 into a recorded tool output."""
    p = re.sub(r"^result\.?", "", (path or "").strip())
    cur = output
    for name, idx, key, val in re.findall(r"([^.\[\]]+)|\[(\d+)\]|\[(\w+)=([^\]]+)\]", p):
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


RULES = {"report_drafter": rules_report, "incident_investigator": rules_investigation, "audit_assistant": rules_audit}


def check(agent: str, output: dict, steps: list, run_id: int, request: dict, people: list) -> dict:
    computed = audit_computed(steps) if agent == "audit_assistant" else {}
    cl = check_claims(output, steps, run_id, computed)
    priv = check_privacy(output, people)
    rules = RULES[agent](output, steps, request)
    errors = cl["errors"] + priv + rules
    return {"passed": not errors, "errors": errors, "claims": cl["claims"], "numbers": cl["numbers"], "claims_total": len(cl["claims"]),
            "claims_verified": cl["verified"], "privacy_errors": len(priv), "rule_errors": len(rules)}
