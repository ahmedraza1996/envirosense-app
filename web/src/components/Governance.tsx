import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertOctagon, BadgeCheck, Check, CheckCircle2, ClipboardList, Database, Download, FileText, Gauge, History, Lock, Plus, RefreshCw, RotateCcw, ShieldAlert,
  ShieldCheck, SlidersHorizontal, Sparkles, UserCheck, UserX, XCircle,
} from "lucide-react";
import {
  AccessRow, accounts, can, CheckStatus, ComplianceFinding, ComplianceGains, CorrectiveAction, ComplianceHistory, Control, ControlRegister, Evidence, Criterion, DataRegister, Decision, FwBand, gov, Incident, Monitoring, Precision, RegistryModel, Risk,
  RiskFramework, RiskProposal, Scorecard, Threshold, ThresholdVersion, titleCase, User,
} from "../api";
import { Avatar, Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader, Tone, useReveal, when } from "../ui";
import { agents, openAgentRun } from "../api";
import { AgentButton } from "./Agents";

/** The governance screens: compliance, model registry, thresholds, monitoring, incidents, risks, data register, decision log and access review.
 *  Every number comes from the server; the server also decides who may change what (iam.route_policy). */

export const msg = (e: unknown) => String(e).replace(/^Error: /, "");
const pct = (x: number | null | undefined, d = 0) => (x == null ? "–" : `${(x * 100).toFixed(d)}%`);

export function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(() => { setLoading(true); setError(null); fn().then(setData).catch((e) => setError(msg(e))).finally(() => setLoading(false)); }, deps);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(reload, [reload]);
  return { data, error, reload, loading };
}

const STATUS_TONE: Record<string, Tone> = { met: "green", "partly met": "amber", "not met": "red", "not measured": "neutral", ok: "green", fail: "red",
  pass: "green", open: "red", assessed: "amber", investigating: "amber", resolved: "blue", closed: "neutral", reduced: "amber", accepted: "blue" };
export const SEV_TONE: Record<string, Tone> = { low: "neutral", medium: "amber", high: "red", serious: "red" };
export const Status = ({ s }: { s: string }) => <Badge tone={STATUS_TONE[s] ?? "neutral"} dot>{s}</Badge>;

export function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: Tone }) {
  return <div className={`kpi tone-${tone ?? "neutral"}`}><span className="kpi-label">{label}</span><strong>{value}</strong>{sub && <span className="kpi-sub">{sub}</span>}</div>;
}

export function Loading({ l }: { l: { loading: boolean; error: string | null } }) {
  if (l.error) return <Notice tone="error">{l.error}</Notice>;
  return l.loading ? <p className="hint">Loading…</p> : null;
}

/* ---------------------------------------------------------------------------------------------- Compliance */

const linksText = (f: Record<string, string[]>) => Object.entries(f).map(([k, v]) => `${k}: ${v.join(", ")}`).join("\n");
const parseLinks = (t: string) => Object.fromEntries(t.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
  const [k, rest] = l.split(":"); return [k.trim().toLowerCase(), (rest ?? "").split(",").map((x) => x.trim()).filter(Boolean)]; }));

function ControlEditor({ c, reg, onClose }: { c: Control | null; reg: ControlRegister; onClose: (msg?: string) => void }) {
  const [id, setId] = useState(c?.id ?? "");
  const [name, setName] = useState(c?.name ?? "");
  const [rule, setRule] = useState(c?.rule ?? "");
  const [stage, setStage] = useState(c?.stage ?? reg.stages[0]);
  const [owner, setOwner] = useState(c?.owner ?? "Administrators");
  const [links, setLinks] = useState(linksText(c?.frameworks ?? {}));
  const [evidence, setEvidence] = useState(JSON.stringify(((c?.evidence ?? [{ type: "live", check: "" }]) as Partial<Evidence>[]).map(({ type, ref, check, ...rest }) => {
    const r = rest as Record<string, unknown>; return { type, ...(ref ? { ref } : {}), ...(check ? { check } : {}), ...(r.max_age_days ? { max_age_days: r.max_age_days } : {}), ...(r.text ? { text: r.text } : {}) }; }), null, 1));
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const owners = [...new Set(reg.controls.map((x) => x.owner))].sort();
  const submit = async (retire: boolean) => {
    setErr(null);
    try {
      const body = retire ? null : { name, rule, stage, owner, frameworks: parseLinks(links), evidence: JSON.parse(evidence) };
      const r = await gov.proposeControl(id, body, reason);
      onClose(r.status === "pending" ? `Sent for approval: a second compliance owner decides (request ${r.id}).` : "Applied: you are the only compliance owner.");
    } catch (e) { setErr(e instanceof SyntaxError ? "The evidence is not valid JSON" : String((e as Error).message ?? e)); }
  };
  return (
    <Modal open width={640} title={c ? `Change control ${c.id}` : "Add a control"} onClose={() => onClose()}>
      <p className="sub">A second compliance owner approves every change; the old version stays in the rulebook's history.</p>
      <div className="control-form">
        {!c && <label>Id<input value={id} onChange={(e) => setId(e.target.value.toUpperCase())} placeholder="F8" /></label>}
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="wide">Rule<textarea rows={2} value={rule} onChange={(e) => setRule(e.target.value)} /></label>
        <label>Stage<select value={stage} onChange={(e) => setStage(e.target.value)}>{reg.stages.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>Owner<select value={owner} onChange={(e) => setOwner(e.target.value)}>{owners.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label className="wide">Framework articles, one framework a line<textarea rows={3} value={links} onChange={(e) => setLinks(e.target.value)} placeholder={"eu: Art. 12, Art. 14\niso: 9.2"} /></label>
        <label className="wide">Evidence (JSON: type and ref, check or max_age_days)<textarea rows={6} className="mono-sm" value={evidence} onChange={(e) => setEvidence(e.target.value)} /></label>
        <label className="wide">Reason<input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why this change" /></label>
      </div>
      {err && <Notice tone="error">{err}</Notice>}
      <div className="actions">
        {c && <Button onClick={() => void submit(true)}>Retire this control</Button>}
        <Button variant="primary" onClick={() => void submit(false)}>Send for approval</Button>
      </div>
    </Modal>
  );
}

const FKIND: Record<string, string> = { control_affected: "Control affected", coverage_gap: "Coverage gap", corrective_action: "Corrective action",
  mapping: "Covers the clause", no_impact: "No impact" };

function MapClause({ frameworks, onClose }: { frameworks: { key: string; name: string; requirements: { id: string; title: string }[] }[]; onClose: () => void }) {
  const [fw, setFw] = useState(frameworks[0]?.key ?? "eu");
  const arts = frameworks.find((f) => f.key === fw)?.requirements ?? [];
  const [art, setArt] = useState(arts[0]?.id ?? "");
  const [text, setText] = useState("");
  return (
    <Modal open width={640} title="Map a framework clause" onClose={onClose}>
      <p className="sub">Paste the clause. The compliance analyst says which controls cover it, quoting the clause, and what nothing covers. You decide each finding.</p>
      <div className="control-form">
        <label>Framework<select value={fw} onChange={(e) => { setFw(e.target.value); setArt(frameworks.find((f) => f.key === e.target.value)?.requirements[0]?.id ?? ""); }}>
          {frameworks.map((f) => <option key={f.key} value={f.key}>{f.name}</option>)}</select></label>
        <label>Article<select value={art} onChange={(e) => setArt(e.target.value)}>{arts.map((r) => <option key={r.id} value={r.id}>{r.id} {r.title}</option>)}</select></label>
        <label className="wide">Clause text<textarea rows={7} value={text} onChange={(e) => setText(e.target.value)} placeholder="The words of the article, as published" /></label>
      </div>
      <div className="actions">
        <AgentButton label="Map with AI" start={() => gov.askAnalyst({ skill: "map_framework", framework: fw, article: art, text })} />
      </div>
    </Modal>
  );
}

function Findings({ list, canDecide, onDone }: { list: ComplianceFinding[]; canDecide: boolean; onDone: (msg: string) => void }) {
  const [err, setErr] = useState<string | null>(null);
  if (!list.length) return null;
  const decide = async (f: ComplianceFinding, d: string) => {
    setErr(null);
    const note = d === "reject" ? window.prompt("Why is this finding wrong? (at least 5 characters)") ?? "" : "";
    if (d === "reject" && note.trim().length < 5) return;
    try {
      const r = await gov.decideFinding(f.id, d, note);
      onDone(d === "action" ? `Corrective action #${r.action} opened on ${f.control_ids[0]}.`
        : d === "accept" && r.control_change_requests?.length ? `Accepted: ${r.control_change_requests.length} control change(s) sent to a second compliance owner.`
          : d === "accept" ? "Accepted." : "Rejected, with your reason.");
    } catch (e) { setErr(String((e as Error).message ?? e)); }
  };
  return (
    <Card flush title="Analyst findings" subtitle={`${list.length} waiting for a compliance owner; the analyst proposes, it never changes the rulebook`}>
      {err && <Notice tone="error">{err}</Notice>}
      <div className="table-wrap"><table className="data compact">
        <thead><tr><th>Finding</th><th>Controls</th><th>What it says</th><th>Action</th>{canDecide && <th></th>}</tr></thead>
        <tbody>{list.map((f) => (
          <tr key={f.id}>
            <td className="nowrap">{FKIND[f.kind] ?? f.kind}{f.framework && <div className="sub">{f.framework.toUpperCase()} {f.article}</div>}</td>
            <td className="nowrap">{f.control_ids.join(", ") || "–"}</td>
            <td>{f.statement}{f.quote && <div className="sub">“{f.quote}”</div>}</td>
            <td>{f.action ?? "–"}{f.owner && <div className="sub">{f.owner}</div>}</td>
            {canDecide && <td className="nowrap">
              {["corrective_action", "coverage_gap"].includes(f.kind) && f.control_ids.length > 0 && <Button size="sm" variant="primary" onClick={() => void decide(f, "action")}>Open action</Button>}
              <Button size="sm" onClick={() => void decide(f, "accept")}>{f.kind === "mapping" ? "Accept link" : "Accept"}</Button>
              <Button size="sm" variant="ghost" onClick={() => void decide(f, "reject")}>Reject</Button>
            </td>}
          </tr>))}</tbody>
      </table></div>
    </Card>
  );
}

function Actions({ list, canClose, onDone }: { list: CorrectiveAction[]; canClose: boolean; onDone: (msg: string) => void }) {
  if (!list.length) return null;
  const close = async (a: CorrectiveAction) => {
    const note = window.prompt("What was done? (at least 10 characters). It also closes by itself once the control is met.") ?? "";
    if (note.trim().length < 10) return;
    await gov.closeAction(a.id, note); onDone(`Corrective action #${a.id} closed.`);
  };
  return (
    <Card flush title="Corrective actions" subtitle="Each closes by itself when its control is met again">
      <div className="table-wrap"><table className="data compact">
        <thead><tr><th>Control</th><th>Action</th><th>Owner</th><th>Due</th>{canClose && <th></th>}</tr></thead>
        <tbody>{list.map((a) => (
          <tr key={a.id}>
            <td className="nowrap"><strong>{a.control_id}</strong><div className="sub">{a.control_status}</div></td>
            <td>{a.action}</td><td className="nowrap">{a.owner}</td>
            <td className="nowrap">{a.overdue ? <Badge tone="red">overdue {a.due_at}</Badge> : a.due_at}</td>
            {canClose && <td><Button size="sm" onClick={() => void close(a)}>Mark done</Button></td>}
          </tr>))}</tbody>
      </table></div>
    </Card>
  );
}

const pct0 = (x: number | null) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const hrs0 = (h: number | null) => (h == null ? "–" : h < 48 ? `${h} h` : `${Math.round(h / 24)} days`);

function GainsCard() {
  const g = useLoad<ComplianceGains>(gov.complianceGains);
  const d = g.data;
  if (!d) return null;
  return (
    <Card title="Measured gains" subtitle={d.about}>
      <div className="kpis">
        <Kpi label="Controls proven live" value={`${d.evidence.live} of ${d.evidence.controls}`} sub={`${d.evidence.tested} by tests, ${d.evidence.document_only} only by a document`} />
        <Kpi label="Analyst findings accepted" value={pct0(d.findings.share_accepted)} sub={`${d.findings.accepted_or_acted} of ${d.findings.decided} decided; ${d.findings.open} waiting`} />
        <Kpi label="Gaps confirmed by people" value={String(d.findings.gaps_confirmed)} sub={`from ${d.findings.filed} findings: ${d.findings.by_skill.review_change ?? 0} change reviews, ${d.findings.by_skill.explain_gap ?? 0} explained gaps, ${d.findings.by_skill.map_framework ?? 0} mapped clauses`} />
        <Kpi label="Change to review" value={hrs0(d.speed.median_hours_change_to_review)} sub={`median, ${d.speed.n_change_reviews} reviews of approved changes`} />
      </div>
      <div className="kpis">
        <Kpi label="Finding to decision" value={hrs0(d.speed.median_hours_finding_to_decision)} sub="median" />
        <Kpi label="Corrective actions" value={`${d.actions.open} open`} sub={`${d.actions.opened} opened, ${d.actions.closed_by_evidence} closed by evidence, ${d.actions.overdue} overdue`} tone={d.actions.overdue ? "red" : undefined} />
        <Kpi label="Days to close an action" value={d.actions.median_days_to_close == null ? "–" : String(d.actions.median_days_to_close)} sub="median, closed actions" />
        <Kpi label="Tokens per useful finding" value={d.agent.tokens_per_useful_finding == null ? "–" : d.agent.tokens_per_useful_finding.toLocaleString()} sub={`${d.agent.runs} analyst runs, ${d.agent.passed} passed their checks`} />
      </div>
      <p className="facts-line"><span>History: <strong>{d.history.days_kept}</strong> daily snapshots{d.history.since ? ` since ${d.history.since}` : ""}</span><span>Rulebook changes approved: <strong>{d.history.rulebook_changes}</strong></span></p>
    </Card>
  );
}

function HistoryLine({ h }: { h: ComplianceHistory | null }) {
  if (!h) return null;
  const last = h.days[h.days.length - 1], first = h.days[0], book = h.rulebook.find((x) => x.part === "controls");
  return (
    <p className="facts-line">
      <span>Rulebook version <strong>{book?.version ?? 1}</strong>{book ? `, set ${when(book.set_at)} by ${book.set_by}` : ""}</span>
      {last && first && last.day !== first.day && <span>Met since {first.day}: <strong>{first.counts.met} → {last.counts.met}</strong></span>}
      {h.changes.length > 0 && <span>Latest change: <strong>{h.changes[0].control}</strong> {h.changes[0].from} → {h.changes[0].to} on {h.changes[0].day}</span>}
      {h.days.length <= 1 && <span>History starts {last?.day ?? "today"}: one snapshot a day</span>}
    </p>
  );
}

function ControlRows({ list, open, setOpen, action, onEdit }: { list: Control[]; open: string | null; setOpen: (id: string | null) => void; action?: boolean; onEdit?: (c: Control) => void }) {
  return (
    <div className="table-wrap"><table className="data compact rows-link">
      <thead><tr><th>Control</th>{action ? <><th>What is wrong</th><th>Next action</th></> : <th>How we know</th>}<th>Owner</th><th>Status</th></tr></thead>
      <tbody>{list.map((c) => (
        <Fragment key={c.id}>
          <tr onClick={() => setOpen(open === c.id ? null : c.id)} tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") setOpen(open === c.id ? null : c.id); }}>
            <td><strong>{c.id}</strong> {c.name}<div className="sub">{c.stage}</div></td>
            {action ? <><td>{c.problem}</td><td>{c.next_action}</td></> : <td className="sub">{c.evidence[0]?.how}{c.evidence.length > 1 ? ` (+${c.evidence.length - 1} more)` : ""}{c.weak ? " · document only" : ""}</td>}
            <td className="nowrap">{c.owner}</td><td><Status s={c.status} /></td>
          </tr>
          {open === c.id && (
            <tr className="detail-row"><td colSpan={action ? 5 : 4}>
              <p className="sub">{c.rule}</p>
              <ul className="evidence">{c.evidence.map((e, i) => <li key={i}><Status s={e.status} /><span>{e.how}</span></li>)}</ul>
              <div className="chips">{Object.entries(c.frameworks).flatMap(([k, v]) => v.map((x) => <span key={k + x} className="chip">{k.toUpperCase()} {x}</span>))}</div>
              <details className="how"><summary>Where the evidence lives</summary><p>{c.evidence.map((e) => e.ref ?? e.check).join(" · ")}</p></details>
              <div className="actions">
                {onEdit && <Button size="sm" onClick={() => onEdit(c)}>Propose a change</Button>}
                {onEdit && c.status !== "met" && <AgentButton label="Explain with AI" title="The compliance analyst explains what is wrong and drafts the corrective action; a compliance owner decides"
                  start={() => gov.askAnalyst({ skill: "explain_gap", control_id: c.id })} />}
              </div>
            </td></tr>
          )}
        </Fragment>
      ))}</tbody>
    </table></div>
  );
}

export function Compliance({ me }: { me: User }) {
  const reg = useLoad<ControlRegister>(gov.controls);
  const [fw, setFw] = useState<string | null>(null);
  const fwDetail = useReveal<HTMLDivElement>(fw);
  const [stage, setStage] = useState("");
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const r = reg.data;
  const f = r?.frameworks.find((x) => x.key === fw) ?? null;
  const inFw = f ? new Set(f.requirements.flatMap((x) => x.controls)) : null;
  const [showAll, setShowAll] = useState(false);
  const hist = useLoad<ComplianceHistory>(gov.complianceHistory);
  const finds = useLoad<{ findings: ComplianceFinding[] }>(() => gov.complianceFindings());
  const acts = useLoad<{ actions: CorrectiveAction[] }>(() => gov.correctiveActions());
  const refresh = (m: string) => { setNote(m); finds.reload(); acts.reload(); reg.reload(); };
  const [mapping, setMapping] = useState(false);
  const [editing, setEditing] = useState<Control | null | undefined>(undefined);
  const edit = can(me, "risk_manage") ? (c: Control | null) => setEditing(c) : undefined;
  const [q, setQ] = useState("");
  const list = (r?.controls ?? []).filter((c) => (!stage || c.stage === stage) && (!status || (status === "weak" ? c.weak : c.status === status)) && (!inFw || inFw.has(c.id))
    && (!q || `${c.id} ${c.name} ${c.rule} ${c.owner}`.toLowerCase().includes(q.toLowerCase())));
  const ORDER: Record<string, number> = { "not met": 0, "partly met": 1, "not measured": 2 };
  const waiting = (c: Control) => (c.next_action ?? "").startsWith("Nothing to do yet");
  const attention = (r?.controls ?? []).filter((c) => c.status !== "met" && !waiting(c)).sort((x, y) => ORDER[x.status] - ORDER[y.status]);
  const idle = (r?.controls ?? []).filter((c) => c.status !== "met" && waiting(c));
  const weak = (r?.controls ?? []).filter((c) => c.weak && c.status === "met").length;
  const run = async () => { const x = await gov.runChecks(); setNote(x.raised.length ? `${x.raised.length} incident(s) raised or updated by the checks.` : "Checks run: nothing to raise."); reg.reload(); };
  return (
    <>
      <PageHeader title="Compliance" subtitle="Which governance controls are met, from evidence the system checks now" how="The rulebook: controls the project team wrote, stored as versioned data. A compliance owner adds or changes a control here (Rulebook), and a second owner approves. A control is met when its evidence holds now: a live check of the records, a passing test, a recent record or a document. Frameworks are scored from the controls; they are alignment targets, not certificates."
        actions={<>{can(me, "audit") && <Button icon={RefreshCw} onClick={() => void run()}>Run checks</Button>}
          {can(me, "risk_manage") && <Button onClick={() => setMapping(true)}>Map a framework clause</Button>}
          {can(me, "audit") && <AgentButton label="Prepare internal audit with AI" title="The audit assistant drafts the internal audit (control G8); you review and sign it" start={() => agents.prepareAudit(20)} />}
          <a className="button primary" href={gov.technicalFileUrl} download><Download size={16} aria-hidden />Technical file</a></>} />
      {note && <Notice tone="info" onClose={() => setNote(null)}>{note}</Notice>}
      {mapping && r && <MapClause frameworks={r.frameworks} onClose={() => setMapping(false)} />}
      {editing !== undefined && r && <ControlEditor c={editing} reg={r} onClose={(m) => { setEditing(undefined); if (m) { setNote(m); reg.reload(); } }} />}
      <Loading l={reg} />
      {r && (
        <>
          <div className="kpis">
            <Kpi label="Controls met" value={`${r.counts.met} of ${r.controls.length}`} />
            <Kpi label="Partly met" value={String(r.counts["partly met"])} />
            <Kpi label="Not met" value={String(r.counts["not met"])} tone={r.counts["not met"] ? "red" : undefined} />
            <Kpi label="Not measured" value={String(r.counts["not measured"])} />
          </div>
          <p className="facts-line">
            <span>Checked <strong>{when(r.checked_utc)}</strong></span>
            <span>Tests last run <strong>{r.tests_run_utc ? when(r.tests_run_utc) : "never"}</strong></span>
            {r.followups && <span>Waiting on people: <strong>{r.followups.incidents_overdue}</strong> overdue incidents, <strong>{r.followups.approvals_pending}</strong> approvals,
              {" "}<strong>{r.followups.proposals_pending}</strong> risk proposals, <strong>{r.followups.risks_overdue}</strong> risks past review, <strong>{r.followups.thresholds_unreviewed}</strong> settings to confirm</span>}
          </p>
          <HistoryLine h={hist.data} />
          <Card flush title="Needs attention" subtitle={attention.length ? `${attention.length} controls, each with what is wrong and the next action` : undefined}>
            {attention.length === 0 ? <p className="todo-empty"><CheckCircle2 size={18} aria-hidden /> Every control is met</p>
              : <ControlRows list={attention} open={open} setOpen={setOpen} action onEdit={edit} />}
          </Card>
          <Findings list={finds.data?.findings ?? []} canDecide={can(me, "risk_manage")} onDone={refresh} />
          <Actions list={acts.data?.actions ?? []} canClose={can(me, "risk_manage")} onDone={refresh} />
          {idle.length > 0 && <p className="hint">{idle.length} more wait for real use before they can be judged: {idle.map((c) => `${c.id} ${c.name.toLowerCase()}`).join(", ")}.</p>}
          {weak > 0 && <p className="hint"><button className="link" onClick={() => { setShowAll(true); setStatus("weak"); }}>{weak} met controls are proven only by a document</button>: weaker than a live check or a test.</p>}
          <Card flush title="Frameworks" subtitle="Scored from the controls; alignment targets, not certificates. Click one to see its requirements">
            <div className="table-wrap"><table className="data rows-link">
              <thead><tr><th>Framework</th><th className="num">Score</th><th className="fw-col">Controls</th></tr></thead>
              <tbody>{r.frameworks.map((x) => {
                const w = (n: number) => `${(100 * n) / Math.max(x.total, 1)}%`;
                return (
                  <tr key={x.key} tabIndex={0} className={fw === x.key ? "row-on" : ""} onClick={() => setFw(fw === x.key ? null : x.key)}
                    onKeyDown={(e) => { if (e.key === "Enter") setFw(fw === x.key ? null : x.key); }}>
                    <td><strong>{x.name}</strong></td><td className="num">{pct(x.score)}</td>
                    <td><span className="fw-bar" aria-hidden><i className="met" style={{ width: w(x.met) }} /><i className="part" style={{ width: w(x.partly) }} /></span>
                      <span className="sub">{x.met} met · {x.partly} partly · {x.total - x.met - x.partly} not met</span></td>
                  </tr>);
              })}</tbody>
            </table></div>
          </Card>
          {f && (
            <div ref={fwDetail} className="reveal-anchor"><Card title={f.name} actions={<Button size="sm" onClick={() => setFw(null)}>Close</Button>} subtitle={<><strong>Role:</strong> {f.role} <strong>How it is applied:</strong> {f.how}</>}>
              <div className="table-wrap"><table className="data compact">
                <thead><tr><th>Requirement</th><th>Controls that carry it</th><th>Status</th></tr></thead>
                <tbody>{f.requirements.map((q) => (
                  <tr key={q.id}><td><strong>{q.id}</strong> <span className="sub">{q.title}</span></td>
                    <td><div className="chips">{q.controls.map((c) => <button key={c} className="chip link-chip" onClick={() => setOpen(c)}>{c}</button>)}</div></td>
                    <td><Status s={q.status} /></td></tr>))}</tbody>
              </table></div>
            </Card></div>
          )}
          <GainsCard />
          <Card flush title={f ? `All controls in ${f.name}` : "All controls"} subtitle="Our rules, each proven by evidence the system checks"
            actions={<>{edit && <Button size="sm" onClick={() => edit(null)}>Add a control</Button>}<Button size="sm" onClick={() => setShowAll(!showAll)}>{showAll ? "Hide" : `Show all ${r.controls.length}`}</Button></>}>
            {(showAll || f) && <>
              <div className="toolbar">
                <input type="search" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search controls" />
                <select value={stage} onChange={(e) => setStage(e.target.value)} aria-label="Stage"><option value="">All stages</option>{r.stages.map((s) => <option key={s}>{s}</option>)}</select>
                <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option>{["met", "partly met", "not met", "not measured", "weak"].map((s) => <option key={s} value={s}>{s === "weak" ? "proven only by a document" : s}</option>)}</select>
                <span className="toolbar-count">{list.length} of {r.controls.length}</span>
              </div>
              <ControlRows list={list} open={open} setOpen={setOpen} onEdit={edit} />
            </>}
          </Card>
        </>
      )}
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Model registry */

const fmt = (v: Criterion["measured"]) => (v == null ? "not measured" : typeof v === "boolean" ? (v ? "yes" : "no") : v.toFixed(3));

function ScorecardTable({ sc }: { sc: Scorecard }) {
  return (
    <div className="table-wrap"><table className="data compact">
      <thead><tr><th>Criterion</th><th>Pass mark</th><th>Measured</th><th>Result</th></tr></thead>
      <tbody>{sc.criteria.map((c) => (
        <tr key={c.id}><td><strong>{c.id}</strong> {c.text}<div className="sub">{c.group}</div></td><td className="nowrap">{c.op} {String(c.value)}</td>
          <td className="nowrap">{fmt(c.measured)}</td><td><Status s={c.status} /></td></tr>))}</tbody>
    </table></div>
  );
}

export function ModelRegistry({ me }: { me: User }) {
  const reg = useLoad(gov.models);
  const approved = useLoad(accounts.approvedModel);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ scorecard: Scorecard } | null>(null);
  const [card, setCard] = useState<{ draft: boolean; markdown: string } | null>(null);
  const [asking, setAsking] = useState<RegistryModel | null>(null);
  const [reason, setReason] = useState(""), [exception, setException] = useState("");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const models = reg.data?.models ?? [];
  const current = models.find((m) => m.id === sel) ?? models[0] ?? null;
  useEffect(() => {
    if (!current) return;
    setDetail(null); setCard(null);
    void gov.model(current.id).then(setDetail).catch(() => undefined);
    void gov.card(current.id).then(setCard).catch(() => undefined);
  }, [current?.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  const mayApprove = can(me, "model_approve");
  const prev = approved.data?.previous;
  const submit = async () => {
    if (!asking) return;
    setError(null);
    try {
      const r = await accounts.approveModel(asking.id, reason, exception);
      setDone(r.approval?.status === "pending" ? `Request ${r.approval.id} filed: a second administrator must approve it (Approvals).` : `${asking.label} is now the approved model.`);
      setAsking(null); setReason(""); setException(""); reg.reload(); approved.reload();
    } catch (e) { setError(msg(e)); }
  };
  return (
    <>
      <PageHeader title="Model registry" subtitle="Which damage models exist, which one is live, and releasing a new one" how="Every model the server can run, checked against the acceptance criteria written before the final runs. A new model comes from Training: a second person approves its data and its run, and the finished model is scored automatically and appears here as a candidate. The release gate opens only when every criterion passes; otherwise a release needs a written exception that the approver sees." />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={reg} />
      <Card flush>
        <div className="table-wrap"><table className="data clickable">
          <thead><tr><th>Model</th><th>Status</th><th className="num">Test</th><th className="num">Hold</th><th>Criteria</th><th>Release gate</th><th>Card</th><th className="end" /></tr></thead>
          <tbody>{models.map((m) => (
            <tr key={m.id} onClick={() => setSel(m.id)} className={current?.id === m.id ? "selected" : ""} tabIndex={0}>
              <td><strong>{m.label}</strong><div className="mono-sm">{m.id} · {m.run}</div></td>
              <td>{m.status === "approved" ? <Badge tone="green" icon={BadgeCheck}>Approved</Badge> : <Badge tone="neutral">Candidate</Badge>}</td>
              <td className="num">{m.test_score?.toFixed(3) ?? "–"}</td><td className="num">{m.hold_score?.toFixed(3) ?? "–"}</td>
              <td className="nowrap">{m.passed} pass{m.failed.length ? ` · ${m.failed.length} fail` : ""}{m.missing.length ? ` · ${m.missing.length} not measured` : ""}</td>
              <td>{m.gate_open ? <Badge tone="green" icon={Check}>Open</Badge> : <Badge tone="red" icon={Lock}>Closed</Badge>}</td>
              <td>{m.card_saved ? <Badge tone="green">Saved</Badge> : <Badge tone="amber">Draft</Badge>}</td>
              <td className="end">{mayApprove && m.status !== "approved" && (
                <Button size="sm" icon={m.id === prev ? RotateCcw : Check} onClick={(e) => { e.stopPropagation(); setError(null); setReason(m.id === prev ? "Roll back to the previous approved model" : ""); setAsking(m); }}>
                  {m.id === prev ? "Roll back" : "Request approval"}</Button>)}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>
      {current && (
        <div className="stack-gap" style={{ marginTop: 20 }}>
          <Card title={`Scorecard: ${current.label}`} subtitle={`Pass marks written ${reg.data?.criteria.written_utc ?? ""}, before the final runs.`}>
            {detail ? <ScorecardTable sc={detail.scorecard} /> : <p className="hint">Loading…</p>}
          </Card>
          <Card title="Model card" subtitle={card?.draft ? "Draft generated now from the run's records: the run has not saved its own card yet (criterion AC-7b)." : "Saved by the training run."}>
            {card ? <pre className="md">{card.markdown}</pre> : <p className="hint">Loading…</p>}
          </Card>
        </div>
      )}
      <Modal open={!!asking} title={asking?.id === prev ? "Roll back the approved model" : "Request approval of a model"} subtitle={asking?.label} width={600} onClose={() => setAsking(null)}
        footer={<><Button onClick={() => setAsking(null)}>Cancel</Button>
          <Button variant="primary" disabled={reason.trim().length < 10 || (!asking?.gate_open && exception.trim().length < 20)} onClick={() => void submit()}>Submit request</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {asking && !asking.gate_open && (
          <Notice tone="warning"><strong>The release gate is closed.</strong> Missed: {asking.failed.join(", ") || "none"}; not measured: {asking.missing.join(", ") || "none"}.
            It can be released only with a written exception; the approver sees it and it is kept in the decision log.</Notice>)}
        <Field label="Reason" hint="At least 10 characters: cite the experiment and its result." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        {asking && !asking.gate_open && <Field label="Written exception" hint="At least 20 characters: why release although the criteria above are not met." wide>
          <textarea rows={3} value={exception} onChange={(e) => setException(e.target.value)} /></Field>}
        <p className="hint">A second eligible administrator must approve before the change takes effect.</p>
      </Modal>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Thresholds */

export function Thresholds({ me }: { me: User }) {
  const list = useLoad(accounts.thresholds);
  const [hist, setHist] = useState<{ key: string; rows: ThresholdVersion[] } | null>(null);
  const [edit, setEdit] = useState<Threshold | null>(null);
  const [review, setReview] = useState<Threshold | null>(null);
  const [value, setValue] = useState(""), [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const submit = async () => {
    if (!edit) return;
    setError(null);
    try {
      const r = await accounts.setThreshold(edit.key, Number(value), reason);
      setDone(r.approval.status === "pending" ? `Request ${r.approval.id} filed: another administrator must approve it.` : `${edit.key} changed.`);
      setEdit(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const confirm = async () => {
    if (!review) return;
    setError(null);
    try { await gov.reviewThreshold(review.key, reason); setDone(`${review.key}: value confirmed.`); setReview(null); list.reload(); } catch (e) { setError(msg(e)); }
  };
  const unreviewed = (list.data ?? []).filter((t) => t.needs_review).length;
  const mayChange = can(me, "model_approve");
  const [open, setOpen] = useState<Threshold | null>(null);
  const [show, setShow] = useState<"all" | "review" | "changed">("all");
  const [q, setQ] = useState("");
  const shown = (list.data ?? []).filter((t) => (show === "all" || (show === "review" ? t.needs_review : t.origin !== "initial"))
    && (!q || `${t.key} ${t.description ?? ""} ${t.used_by ?? ""}`.toLowerCase().includes(q.toLowerCase())));
  return (
    <>
      <PageHeader title="Settings" subtitle="The values that decide what the system flags and when people are reminded" how="Each value has an owner and a reason. A value is never edited: a change is a new version, made only when a second administrator approves it, and the approval writes a decision-log entry. A value still at its installation setting waits for its owner to confirm it." />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={list} />
      {list.data && <>
        <div className="list-tools">
          <span className="seg">{([["all", `All (${list.data.length})`], ["review", `To confirm (${unreviewed})`], ["changed", `Changed (${list.data.filter((t) => t.origin !== "initial").length})`]] as const).map(([k, l]) =>
            <button key={k} className={show === k ? "on" : ""} onClick={() => setShow(k)}>{l}</button>)}</span>
          <input type="search" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search settings" />
        </div>
        <Card flush>
          <div className="table-wrap"><table className="data rows-link">
            <thead><tr><th>Setting</th><th className="num">Value</th><th>Status</th></tr></thead>
            <tbody>{shown.map((t) => (
              <tr key={t.key} tabIndex={0} onClick={() => setOpen(t)} onKeyDown={(e) => { if (e.key === "Enter") setOpen(t); }}>
                <td><strong>{t.description ?? t.key}</strong><div className="mono-sm">{t.key}</div></td>
                <td className="num"><strong>{t.value}</strong></td>
                <td>{t.needs_review ? <Badge tone="amber" dot>To confirm</Badge> : t.origin === "initial" ? <span className="sub">Confirmed</span> : <span className="sub">Changed by {t.set_by}</span>}</td>
              </tr>))}</tbody>
          </table></div>
          {shown.length === 0 && <Empty icon={SlidersHorizontal} title="No settings match" />}
        </Card>
      </>}
      <Modal open={!!open} title={open?.description ?? open?.key ?? ""} subtitle={open?.key} onClose={() => setOpen(null)}
        footer={<>
          <Button icon={History} onClick={() => { const t = open!; setOpen(null); void accounts.thresholdHistory(t.key).then((rows) => setHist({ key: t.key, rows })); }}>History</Button>
          {mayChange && open?.needs_review && <Button icon={Check} onClick={() => { setError(null); setReason(""); setReview(open); setOpen(null); }}>Confirm value</Button>}
          {mayChange && <Button variant="primary" icon={SlidersHorizontal} onClick={() => { setError(null); setValue(String(open!.value)); setReason(""); setEdit(open); setOpen(null); }}>Change</Button>}
        </>}>
        {open && <dl className="facts">
          <dt>Value</dt><dd><strong>{open.value}</strong> <span className="sub">(allowed {open.min ?? "–"} to {open.max ?? "–"})</span></dd>
          <dt>Owner</dt><dd>{open.owner ?? "–"}</dd>
          <dt>Why this value</dt><dd>{open.rationale ?? "–"}</dd>
          <dt>Used by</dt><dd>{open.used_by ?? "–"}</dd>
          <dt>Origin</dt><dd>{open.origin === "initial" ? `Set at installation from ${open.source ?? open.decision_ref}` : `Changed by ${open.set_by}, ${when(open.effective_utc)}${open.decision_ref ? `, ${open.decision_ref}` : ""}`} · version {open.version}</dd>
          <dt>Review</dt><dd>{open.needs_review ? "Not yet confirmed by its owner" : open.reviewed_by ? `Confirmed by ${open.reviewed_by}, ${open.reviewed_utc}${open.review_note ? `: ${open.review_note}` : ""}` : "Reviewed in its approval"}</dd>
        </dl>}
      </Modal>
      <Modal open={!!hist} title={`History of ${hist?.key ?? ""}`} onClose={() => setHist(null)}>
        <table className="data compact"><thead><tr><th>Value</th><th>From</th><th>Set by</th><th>Why</th></tr></thead>
          <tbody>{(hist?.rows ?? []).map((h, i) => <tr key={i}><td>{h.value}</td><td className="nowrap">{h.effective_utc}</td><td>{h.set_by}</td><td className="sub">{h.note}{h.decision_ref ? ` (${h.decision_ref})` : ""}</td></tr>)}</tbody></table>
      </Modal>
      <Modal open={!!edit} title={`Change ${edit?.key ?? ""}`} subtitle={edit?.description} onClose={() => setEdit(null)}
        footer={<><Button onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" disabled={reason.trim().length < 10 || value === ""} onClick={() => void submit()}>Submit change</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="New value" hint={`Between ${edit?.min} and ${edit?.max}. Now ${edit?.value}.`}><input type="number" step="any" value={value} onChange={(e) => setValue(e.target.value)} /></Field>
        <Field label="Reason" hint="At least 10 characters: what was measured that supports the new value." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="hint">A second eligible administrator must approve before the change takes effect; the approval writes a decision-log entry.</p>
      </Modal>
      <Modal open={!!review} title={`Confirm ${review?.key ?? ""} = ${review?.value ?? ""}`} subtitle={review?.rationale ?? undefined} onClose={() => setReview(null)}
        footer={<><Button onClick={() => setReview(null)}>Cancel</Button><Button variant="primary" disabled={reason.trim().length < 5} onClick={() => void confirm()}>Confirm value</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <p>Owner: {review?.owner}. Set at installation from: {review?.source}.</p>
        <Field label="Why the value is still right" hint="At least 5 characters; kept with the threshold and in the audit log." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Monitoring */

const precisionRows = (o: Record<string, Precision>) => Object.entries(o).map(([k, p]) => (
  <tr key={k}><td>{titleCase(k)}</td><td className="num">{p.decided}</td><td className="num">{p.confirmed}</td><td className="num">{p.dismissed}</td><td className="num">{p.retracted}</td><td className="num"><strong>{pct(p.precision)}</strong></td></tr>));

function checkState(c: CheckStatus): [Tone, string] {
  return c.ok === true ? ["green", "Passing"] : c.ok === false ? ["red", "Failing"] : c.last_utc ? ["neutral", "Not enough data"] : ["neutral", "Not run yet"];
}

export function MonitoringView() {
  const m = useLoad<Monitoring>(gov.monitoring);
  const d = m.data;
  const [mtab, setMtab] = useState<"checks" | "accuracy" | "review" | "drift" | "agents">("checks");
  return (
    <>
      <PageHeader title="Monitoring" subtitle="Whether the live model still performs as it did when it was approved" how="Is the system still doing what it was approved to do? Live accuracy comes from what reviewers confirm or dismiss. The checks are the sensors set to open an incident: a risk owner adds or changes them on Risk → Sensors, and a second risk owner approves. A failing check opens an incident, assigns it and starts the incident investigator."
        actions={<Button icon={RefreshCw} onClick={m.reload}>Refresh</Button>} />
      <Loading l={m} />
      {d && (
        <>
          <div className="kpis">
            <Kpi label="Live precision" value={pct(d.live_precision.overall.precision)} tone={d.live_precision.below_floor ? "red" : d.live_precision.enough_data ? "green" : "neutral"}
              sub={d.live_precision.enough_data ? `floor ${pct(d.live_precision.floor)}, last ${d.live_precision.window} decided` : `${d.live_precision.overall.decided} of ${d.live_precision.window} decided alerts needed`} />
            <Kpi label="Field precision" value={pct(d.field_precision.precision)} tone={d.field_precision.precision != null && d.field_precision.precision < 0.7 ? "red" : "neutral"}
              sub={d.field_precision.results ? `${d.field_precision.confirmed_ground} of ${d.field_precision.results} confirmed on the ground` : "no field results from responders yet"} />
            <Kpi label="Abstained (30 days)" value={pct(d.abstention.rate)} sub={`${d.abstention.abstained} of ${d.abstention.total} assessments`} />
            <Kpi label="Unusual uploads (30 days)" value={pct(d.drift.last_30_days.share)} tone={d.drift.rising ? "red" : "neutral"}
              sub={`before: ${pct(d.drift.previous_30_days.share)}`} />
            <Kpi label="Possible rubber stamps" value={pct(d.review_behaviour.share_flagged)} tone={(d.review_behaviour.share_flagged ?? 0) > 0.5 ? "red" : "neutral"}
              sub={`${d.review_behaviour.flagged} of ${d.review_behaviour.measured} confirmations`} />
          </div>
          <div className="tabs" role="tablist">
            {([["checks", `Checks (${d.checks.filter((c) => c.ok === false).length} failing)`], ["accuracy", "Accuracy"], ["review", "Reviewers"], ["drift", "Input"], ["agents", "Agents"]] as const)
              .filter(([k]) => k !== "agents" || d.agents).map(([k, l]) => <button key={k} role="tab" aria-selected={mtab === k} onClick={() => setMtab(k)}>{l}</button>)}
          </div>
          {mtab === "checks" && <Card flush subtitle={`The system runs these every ${Math.round(d.scheduler.interval_s / 60) || 1} minutes${d.scheduler.last_run_utc ? `; last run ${when(d.scheduler.last_run_utc)}` : ""}. A failing check opens an incident by itself`}>
            <div className="table-wrap"><table className="data">
              <thead><tr><th>Check</th><th>Result</th><th>Measured</th><th>Incident</th></tr></thead>
              <tbody>{d.checks.map((c) => { const [tone, label] = checkState(c); return (
                <tr key={c.key}><td><strong>{c.label}</strong><div className="sub">{c.what}</div></td>
                  <td><Badge tone={tone} dot>{label}</Badge><div className="sub nowrap">{c.last_utc ? when(c.last_utc) : ""}</div></td>
                  <td className="sub">{c.measured ?? "–"}</td>
                  <td>{c.incident_id ? <a href="/?section=incidents">#{c.incident_id} {c.incident_state}</a> : <span className="sub">–</span>}</td></tr>); })}</tbody>
            </table></div>
          </Card>}
          {mtab === "accuracy" && <div className="two-col">
            <Card title="Live precision by model" subtitle="Share of decided alerts people confirmed; a retracted alert counts as wrong">
              <table className="data compact"><thead><tr><th>Model</th><th className="num">Decided</th><th className="num">Conf.</th><th className="num">Dism.</th><th className="num">Retr.</th><th className="num">Precision</th></tr></thead>
                <tbody>{precisionRows(d.live_precision.by_model)}</tbody></table>
              {!Object.keys(d.live_precision.by_model).length && <Empty icon={Gauge} title="No decided alerts yet" />}
            </Card>
            <Card title="Live precision by hazard type">
              <table className="data compact"><thead><tr><th>Hazard</th><th className="num">Decided</th><th className="num">Conf.</th><th className="num">Dism.</th><th className="num">Retr.</th><th className="num">Precision</th></tr></thead>
                <tbody>{precisionRows(d.live_precision.by_hazard)}</tbody></table>
            </Card>
            <Card title="Why alerts were dismissed" subtitle="The most recent reasons, to find what the model gets wrong">
              {d.live_precision.dismissal_reasons.length ? <ul className="reasons">{d.live_precision.dismissal_reasons.map((r, i) => <li key={i}><span>{r.note}</span><span className="sub">{r.reviewed_by}, {r.utc}</span></li>)}</ul>
                : <Empty icon={ClipboardList} title="None yet" />}
            </Card>
          </div>}
          {mtab === "review" && <div className="two-col">
            <Card title="Review behaviour" subtitle={`Confirmations decided in under ${d.review_behaviour.seconds} s or without opening the evidence. Median time to confirm: ${d.review_behaviour.median_seconds ?? "–"} s.`}>
              <table className="data compact"><thead><tr><th>Reviewer</th><th className="num">Confirmed</th><th className="num">Flagged</th></tr></thead>
                <tbody>{d.review_behaviour.by_reviewer.map((r) => <tr key={r.actor}><td>{r.actor}</td><td className="num">{r.confirmations}</td><td className="num">{r.flagged}</td></tr>)}</tbody></table>
            </Card>
          </div>}
          {mtab === "drift" && <div className="two-col">
            <Card title="Input drift by month" subtitle="Uploads unlike the training images, blank or cloud share, brightness">
              <table className="data compact"><thead><tr><th>Month</th><th className="num">Uploads</th><th className="num">Unusual</th><th className="num">Blank/cloud</th><th className="num">Brightness</th></tr></thead>
                <tbody>{d.drift.months.map((r) => <tr key={r.month}><td>{r.month}</td><td className="num">{r.uploads}</td><td className="num">{r.unusual}</td><td className="num">{pct(r.empty_share)}</td><td className="num">{r.brightness ?? "–"}</td></tr>)}</tbody></table>
            </Card>
            <Card title="Why the system abstained (30 days)">
              {d.abstention.reasons.length ? <table className="data compact"><tbody>{d.abstention.reasons.map((r) => <tr key={r.reason}><td>{titleCase(r.reason.toLowerCase().replace(/_/g, "-"))}</td><td className="num">{r.n}</td></tr>)}</tbody></table>
                : <Empty icon={Activity} title="No abstentions" />}
            </Card>
          </div>}
          {mtab === "agents" && d.agents && <div className="two-col">
            {d.agents && <Card title="Agents" subtitle="Refused drafts, drafts accepted too quickly, withheld text and GPU load">
              <table className="data compact"><tbody>
                <tr><td>Refused by the checks (last {d.agents.window} runs)</td><td className="num">{d.agents.checks_failed} of {d.agents.runs}</td><td className="num">{pct(d.agents.fail_rate)} (floor {pct(d.agents.fail_floor)})</td></tr>
                <tr><td>Accepted without any edit</td><td className="num">{d.agents.decisions.unedited} of {d.agents.decisions.n}</td><td className="num">{pct(d.agents.unedited_share)} (floor {pct(d.agents.unedited_floor)})</td></tr>
                <tr><td>Accepted in under {d.agents.quick_seconds} s</td><td className="num">{d.agents.decisions.quick}</td><td /></tr>
                <tr><td>Untrusted text withheld (today)</td><td className="num">{d.agents.guard_flags_today}</td><td /></tr>
                <tr><td>Tokens today</td><td className="num">{d.agents.tokens_today.toLocaleString()}</td><td className="num">cap {d.agents.token_cap.toLocaleString()}</td></tr>
              </tbody></table>
            </Card>}
          </div>}
        </>
      )}
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Incidents */

const KINDS = ["wrong_alert", "model_quality", "data_drift", "security", "audit_chain", "access", "other"];

export function ReportIncident({ open, onClose, onDone, assessment, alertId }: { open: boolean; onClose: () => void; onDone?: (i: Incident) => void; assessment?: string; alertId?: string }) {
  const [form, setForm] = useState({ kind: alertId ? "wrong_alert" : "other", severity: "medium", title: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (open) { setError(null); setForm({ kind: alertId ? "wrong_alert" : "other", severity: "medium", title: alertId ? `Problem with alert ${alertId}` : "", description: "" }); } }, [open, alertId]);
  const submit = async () => {
    setError(null);
    try { const i = await gov.openIncident({ ...form, assessment, alert_id: alertId }); onDone?.(i); onClose(); } catch (e) { setError(msg(e)); }
  };
  return (
    <Modal open={open} title="Report an incident" subtitle="A wrong alert, a strange result or a security worry; an officer or administrator follows it up" width={560} onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" icon={AlertOctagon} disabled={form.title.trim().length < 5} onClick={() => void submit()}>Report</Button></>}>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="form-grid">
        <Field label="Kind"><select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>{KINDS.map((k) => <option key={k} value={k}>{titleCase(k.replace(/_/g, "-"))}</option>)}</select></Field>
        <Field label="Severity" hint={form.severity === "serious" ? "Serious: the supervisor must know within 24 hours." : undefined}>
          <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>{["low", "medium", "high", "serious"].map((s) => <option key={s}>{s}</option>)}</select></Field>
        <Field label="Title" wide><input type="text" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <Field label="What happened" wide><textarea rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
      </div>
      {assessment && <p className="hint">Linked to {assessment}{alertId ? `, alert ${alertId}` : ""}.</p>}
    </Modal>
  );
}

const STEPS: { key: string; label: string }[] = [{ key: "open", label: "Reported" }, { key: "assessed", label: "Assessed" }, { key: "investigating", label: "Investigating" },
  { key: "resolved", label: "Resolved" }, { key: "closed", label: "Closed" }];
const URGENT = ["high", "serious"];

function StepBar({ state }: { state: string }) {
  const at = STEPS.findIndex((s) => s.key === state);
  return <ol className="steps">{STEPS.map((s, i) => <li key={s.key} className={i < at ? "done" : i === at ? "current" : ""}><span className="step-dot">{i < at ? <Check size={12} /> : i + 1}</span>{s.label}</li>)}</ol>;
}

const actor = (a: string) => (a.startsWith("system (") ? <Badge tone="violet">{a}</Badge> : a.startsWith("agent.") ? <Badge tone="blue">{a}</Badge> : <strong>{a}</strong>);

type Act = "assess" | "note" | "resolve" | "close" | "reopen" | "assign" | "decline" | "link-risk";

export function Incidents({ me }: { me: User }) {
  const [tab, setTab] = useState("open");
  const list = useLoad(() => gov.incidents(tab === "closed" ? "closed" : undefined), [tab]);
  const riskList = useLoad(() => (can(me, "incident_manage") ? gov.riskOptions() : Promise.resolve([] as { id: string; risk: string }[])), []);
  const [sel, setSel] = useState<Incident | null>(null);
  const [reporting, setReporting] = useState(false);
  const [act, setAct] = useState<Act | null>(null);
  const [form, setForm] = useState({ note: "", severity: "", cause: "", resolution: "", risk_id: "", to: "" });
  const [error, setError] = useState<string | null>(null);
  const manage = can(me, "incident_manage");
  const all = list.data ?? [];
  const rows = all.filter((i) => tab === "open" ? i.state !== "closed" : tab === "mine" ? i.state !== "closed" && i.assignee === me.username
    : tab === "overdue" ? i.overdue : tab === "closed" ? i.state === "closed" : true);
  const counts = { mine: all.filter((i) => i.state !== "closed" && i.assignee === me.username).length, overdue: all.filter((i) => i.overdue).length };
  const openOne = (id: number) => void gov.incident(id).then(setSel).catch((e) => setError(msg(e)));
  const aiBusy = !!sel?.ai?.runs?.[0] && ["working", "submitted"].includes(sel.ai.runs[0].state);
  useEffect(() => {                                   // an investigation is running: follow it until it ends
    if (!sel || !aiBusy) return;
    const t = window.setTimeout(() => void gov.incident(sel.id).then(setSel).catch(() => undefined), 4000);
    return () => window.clearTimeout(t);
  }, [sel, aiBusy]);
  const start = (a: Act) => { setError(null); setForm({ note: "", severity: "", cause: "", resolution: "", risk_id: sel?.risk_id ?? "", to: "" }); setAct(a); };
  const run = async () => {
    if (!sel || !act) return;
    setError(null);
    try {
      setSel(await gov.incidentAction(sel.id, act, { ...form, severity: form.severity || undefined, risk_id: form.risk_id || undefined, to: form.to || undefined }));
      setAct(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const mine = sel?.assignee === me.username;
  const titles: Record<Act, string> = { assess: "Assess the incident", note: "Add a note", resolve: "Record the cause and the fix", close: "Confirm the closure",
    reopen: "Reopen the incident", assign: "Give it to someone", decline: "Pass it on", "link-risk": "Link it to a risk" };
  return (
    <>
      <PageHeader title="Incidents" subtitle="Report a problem, or take the next step on one assigned to you" how="Anyone can report one; checks raise them automatically. The system assigns each incident to an officer or administrator of the unit, sets its due date from its severity, and reminds and escalates when it is late. Nothing is deleted."
        actions={<Button variant="primary" icon={Plus} onClick={() => setReporting(true)}>Report incident</Button>} />
      <div className="tabs" role="tablist">
        {[["open", "Open"], ["mine", `Assigned to me${counts.mine ? ` (${counts.mine})` : ""}`], ["overdue", `Overdue${counts.overdue ? ` (${counts.overdue})` : ""}`], ["closed", "Closed"], ["all", "All"]]
          .map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      <Loading l={list} />
      <div className={sel ? "split incident-split" : ""}>
        <Card flush>
          {rows.length === 0 && !list.loading ? <Empty icon={ShieldCheck} title="No incidents here" /> : (
            <div className="table-wrap"><table className="data clickable">
              <thead><tr><th>#</th><th>Incident</th><th>Severity</th><th>Step</th><th>Assignee</th><th>Due</th></tr></thead>
              <tbody>{rows.map((i) => (
                <tr key={i.id} onClick={() => openOne(i.id)} className={sel?.id === i.id ? "selected" : ""} tabIndex={0}>
                  <td className="mono-sm">{i.id}</td>
                  <td><strong>{i.title}</strong><div className="sub">{titleCase(i.kind.replace(/_/g, "-"))} · {i.source === "check" ? "raised by a check" : `reported by ${i.opened_by}`}{i.risk_id ? ` · risk ${i.risk_id}` : ""}</div></td>
                  <td><Badge tone={SEV_TONE[i.severity]}>{i.severity}</Badge></td><td><Status s={i.state} /></td>
                  <td>{i.assignee ?? <Badge tone="amber">nobody</Badge>}</td>
                  <td className="nowrap sub-cell">{i.state === "closed" ? when(i.closed_utc) : i.overdue ? <Badge tone="red">Overdue</Badge> : i.due_utc ? when(i.due_utc) : "–"}</td>
                </tr>))}</tbody>
            </table></div>
          )}
        </Card>
        {sel && (
          <Card title={`#${sel.id} ${sel.title}`} subtitle={<><Badge tone={SEV_TONE[sel.severity]}>{sel.severity}</Badge> {titleCase(sel.kind.replace(/_/g, "-"))} · {sel.source === "check" ? "raised by a check" : `reported by ${sel.opened_by}`}</>}
            actions={<Button size="sm" icon={XCircle} onClick={() => setSel(null)}>Close panel</Button>}>
            {error && !act && <Notice tone="error">{error}</Notice>}
            <StepBar state={sel.state} />
            <Notice tone={sel.overdue ? "warning" : sel.state === "closed" ? "success" : "info"}>
              <strong>Next step:</strong> {sel.next_step}.{sel.state !== "closed" && sel.due_utc ? <> Due {when(sel.due_utc)}{sel.overdue ? " (overdue: the assignee and the unit's incident managers have been told)" : ""}.</> : null}
            </Notice>
            <dl className="facts">
              <dt>Assignee</dt><dd>{sel.assignee ?? "nobody yet"}{sel.assigned_utc && <span className="sub"> since {when(sel.assigned_utc)}</span>}</dd>
              <dt>Risk</dt><dd>{sel.risk_id ? <><strong>{sel.risk_id}</strong> {sel.risk_text}</> : <span className="sub">not linked</span>}</dd>
              {sel.resolved_by && <><dt>Resolved by</dt><dd>{sel.resolved_by} <span className="sub">{when(sel.resolved_utc)}</span></dd></>}
              {sel.cause && <><dt>Cause</dt><dd>{sel.cause}</dd><dt>Resolution</dt><dd>{sel.resolution}</dd></>}
              {sel.closed_by && <><dt>Closed by</dt><dd>{sel.closed_by}</dd></>}
            </dl>
            {sel.description && <p className="pre-line incident-desc">{sel.description}</p>}
            <AiInvestigation inc={sel} canOpen={manage || can(me, "audit")} />
            {Object.keys(sel.links ?? {}).length > 0 && <p className="sub">Linked: {Object.entries(sel.links).map(([k, v]) => `${k} ${v}`).join(", ")}</p>}
            {manage && (
              <div className="btn-row">
                {sel.state === "open" && <Button variant="primary" onClick={() => start("assess")}>Assess</Button>}
                {["assessed", "investigating"].includes(sel.state) && <Button variant="primary" icon={Check} onClick={() => start("resolve")}>{URGENT.includes(sel.severity) ? "Record cause and fix" : "Record cause and fix, and close"}</Button>}
                {sel.state === "open" && !URGENT.includes(sel.severity) && <Button onClick={() => start("resolve")}>Close with cause</Button>}
                {sel.state === "resolved" && sel.resolved_by !== me.username && <Button variant="primary" icon={Check} onClick={() => start("close")}>Confirm the closure</Button>}
                {sel.state !== "closed" && <Button onClick={() => start("note")}>Add note</Button>}
                {sel.state !== "closed" && <Button onClick={() => start("link-risk")}>{sel.risk_id ? "Change risk" : "Link a risk"}</Button>}
                {sel.state !== "closed" && !mine && <Button onClick={() => void gov.incidentAction(sel.id, "assign", {}).then((x) => { setSel(x); list.reload(); }).catch((e) => setError(msg(e)))}>Take it</Button>}
                {sel.state !== "closed" && (sel.handlers?.length ?? 0) > 1 && <Button onClick={() => start("assign")}>Give to…</Button>}
                {sel.state !== "closed" && mine && <Button onClick={() => start("decline")}>Pass it on</Button>}
                {sel.state !== "closed" && !aiBusy && <AgentButton label={sel.ai?.runs?.length ? "Investigate again" : "Investigate with AI"} title="Run the incident investigator now, for example after new notes" start={() => agents.investigate(sel.id)} />}
                {sel.state === "closed" && <Button icon={RotateCcw} onClick={() => start("reopen")}>Reopen</Button>}
              </div>
            )}
            {sel.state === "resolved" && sel.resolved_by === me.username && <p className="hint">You resolved it: a different officer or administrator confirms the closure.</p>}
            <h3 className="section-label">Timeline</h3>
            <ol className="timeline">{(sel.events ?? []).map((e, i) => <li key={i}><Avatar name={e.actor} size={22} /><div><strong>{e.action.replace(/_/g, " ")}</strong> by {actor(e.actor)} <span className="sub">{e.utc}</span>{e.note && <p className="pre-line">{e.note}</p>}</div></li>)}</ol>
          </Card>
        )}
      </div>
      <ReportIncident open={reporting} onClose={() => setReporting(false)} onDone={(i) => { list.reload(); setSel(i); }} />
      <Modal open={!!act} title={act ? titles[act] : ""} onClose={() => setAct(null)}
        footer={<><Button onClick={() => setAct(null)}>Cancel</Button><Button variant="primary" onClick={() => void run()}>Save</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {act === "resolve" && <>
          {sel && URGENT.includes(sel.severity) && <p className="hint">This incident is {sel.severity}: after you record the cause and the fix, a different officer or administrator confirms the closure.</p>}
          <Field label="Cause" hint="What went wrong (at least 5 characters)." wide><input type="text" value={form.cause} onChange={(e) => setForm({ ...form, cause: e.target.value })} /></Field>
          <Field label="Resolution" hint="What was done about it (at least 10 characters)." wide><textarea rows={3} value={form.resolution} onChange={(e) => setForm({ ...form, resolution: e.target.value })} /></Field>
        </>}
        {act === "close" && sel && <p>Closing incident #{sel.id}, resolved by {sel.resolved_by}. Cause: {sel.cause}. Resolution: {sel.resolution}</p>}
        {act === "assign" && <Field label="Give it to" hint="Officers and administrators of this unit or a unit above it, in rota order." wide>
          <select value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })}><option value="">choose…</option>{(sel?.handlers ?? []).filter((h) => h !== sel?.assignee).map((h) => <option key={h}>{h}</option>)}</select></Field>}
        {(act === "assess" || act === "link-risk") && (riskList.data?.length ? (
          <Field label="Risk" hint={act === "assess" ? (sel?.risk_id ? "The risk this incident belongs to: the system suggested one from the incident's kind; confirm or change it." : "The risk this incident belongs to.") : undefined} wide>
            <select value={form.risk_id} onChange={(e) => setForm({ ...form, risk_id: e.target.value })}><option value="">none</option>{riskList.data.map((r) => <option key={r.id} value={r.id}>{r.id}: {r.risk}</option>)}</select></Field>
        ) : act === "link-risk" ? <Field label="Risk id" hint="For example R02 (Risk register)." wide><input type="text" value={form.risk_id} onChange={(e) => setForm({ ...form, risk_id: e.target.value.toUpperCase() })} /></Field> : null)}
        {(act === "assess" || act === "note" || act === "reopen" || act === "assign" || act === "decline" || act === "link-risk") && (
          <Field label={act === "decline" ? "Why you pass it on" : "Note"} wide><textarea rows={3} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></Field>)}
        {act === "assess" && <Field label="Severity after assessment"><select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
          <option value="">unchanged</option>{["low", "medium", "high", "serious"].map((s) => <option key={s}>{s}</option>)}</select></Field>}
      </Modal>
    </>
  );
}

/** What the incident investigator did on this incident: it starts by itself on every new incident, reads the records (read-only), builds a
 *  timeline, ranks the likely causes and recommends one action from a fixed list. Its draft is used only when the incident manager accepts it. */
function AiInvestigation({ inc, canOpen }: { inc: Incident; canOpen: boolean }) {
  const latest = inc.ai?.runs?.[0];
  return (
    <div className="ai-box">
      <h3 className="section-label"><Sparkles size={14} aria-hidden /> AI investigation</h3>
      {latest ? (
        <div className="ai-run">
          <div><strong>{latest.outcome}</strong>
            <div className="sub">Run {latest.id} · {latest.started_how.toLowerCase().startsWith("by ") ? `started ${latest.started_how.toLowerCase()}` : latest.started_how.toLowerCase()} · {when(latest.started_utc)}</div>
            <div className="sub"><strong>Next:</strong> {latest.next}</div></div>
          {canOpen && <Button size="sm" onClick={() => openAgentRun(latest.id)}>Open the investigation</Button>}
        </div>
      ) : inc.ai?.not_automatic ? (
        <p className="sub">The investigator did not start by itself: {inc.ai.not_automatic}.</p>
      ) : <p className="sub">The investigator starts by itself on new incidents.</p>}
      <p className="hint">It reads the monitoring, review, threshold, decision and audit records (it cannot change anything), builds a timeline, ranks the likely
        causes and recommends one action from a fixed list. Every number it writes is checked against the records. You accept it as a note or reject it.</p>
    </div>
  );
}

/* ---------------------------------------------------------------------------------------------- Risks */

const ORIGIN: Record<Risk["origin"], [Tone, string]> = { initial: ["neutral", "Initial assessment"], person: ["blue", "Added by a person"], agent: ["violet", "Proposed by an agent"],
  system: ["violet", "Proposed by a process"] };
// The scales, the appetite bands and where a risk can sit (A.R.I.S.E. category, component) are the risk framework, read from the server: a risk owner
// changes them on the Risk framework page with a second owner's approval. Bands are coloured by position: lowest green, highest red, the rest amber.
export function bandOf(fw: RiskFramework | null | undefined, score: number): { b: FwBand | null; level: 1 | 2 | 3 } {
  const bands = [...(fw?.appetite ?? [])].sort((x, y) => x.min - y.min);
  const i = bands.findIndex((x) => x.min <= score && score <= x.max);
  if (i < 0) return { b: null, level: 1 };
  return { b: bands[i], level: i === 0 ? 1 : i === bands.length - 1 ? 3 : 2 };
}
export const BAND_TONE: Record<1 | 2 | 3, Tone> = { 1: "green", 2: "amber", 3: "red" };
export const catName = (fw: RiskFramework | null | undefined, id: string | null | undefined) => fw?.categories.find((c) => c.id === id)?.name ?? id ?? "–";
export const subName = (fw: RiskFramework | null | undefined, cat: string | null | undefined, id: string | null | undefined) =>
  fw?.categories.find((c) => c.id === cat)?.subcategories.find((x) => x.id === id)?.name ?? id ?? "";
export const compName = (fw: RiskFramework | null | undefined, id: string | null | undefined) => fw?.components.find((c) => c.id === id)?.name ?? id ?? "–";
const EMPTY_RISK = { category: "", subcategory: "", component: "", risk: "", cause: "", likelihood: 3, severity: 3, owner: "", controlsText: "", reason: "" };

export function RiskRegister({ me }: { me: User }) {
  const list = useLoad(gov.risks);
  const props = useLoad<RiskProposal[]>(() => gov.proposals("pending"));
  const fwl = useLoad(gov.framework);
  const fw = fwl.data?.framework ?? null;
  const LIKELIHOOD = (lv: number) => fw?.likelihood.find((x) => x.level === lv);
  const SEVERITY = (lv: number) => fw?.severity.find((x) => x.level === lv);
  const band = (score: number) => bandOf(fw, score).level;
  const [edit, setEdit] = useState<Risk | null>(null);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<Risk | null>(null);
  const [form, setForm] = useState<Partial<Risk> & { reason: string; controlsText: string }>({ reason: "", controlsText: "" });
  const [nf, setNf] = useState(EMPTY_RISK);
  const [decide, setDecide] = useState<{ p: RiskProposal; accept: boolean } | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const [cell, setCell] = useState<[number, number] | null>(null);
  const rows = (list.data ?? []).filter((r) => !cell || (r.likelihood === cell[0] && r.severity === cell[1]));
  const openRisks = useMemo(() => (list.data ?? []).filter((r) => r.status !== "closed"), [list.data]);
  const lowers = edit ? (form.likelihood ?? edit.likelihood) * (form.severity ?? edit.severity) < edit.score || (form.status === "accepted" && edit.status !== "accepted") : false;
  const save = async () => {
    if (!edit) return;
    setError(null);
    try {
      const r = await gov.updateRisk(edit.id, { likelihood: form.likelihood, severity: form.severity, status: form.status, owner: form.owner, next_review: form.next_review,
        controls: form.controlsText.split(/[\s,]+/).filter(Boolean), reason: form.reason });
      setDone(r.approval?.status === "pending" ? `${edit.id}: lowering the score or accepting the risk waits for a second risk owner (request ${r.approval.id}, on Approvals).` : `${edit.id} saved.`);
      setEdit(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const add = async () => {
    setError(null);
    try {
      const r = await gov.addRisk({ category: nf.category, subcategory: nf.subcategory || null, component: nf.component, risk: nf.risk, cause: nf.cause,
        likelihood: nf.likelihood, severity: nf.severity, owner: nf.owner,
        controls: nf.controlsText.split(/[\s,]+/).filter(Boolean), reason: nf.reason });
      setDone(`${r.id} added.`); setAdding(false); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const decideIt = async () => {
    if (!decide) return;
    setError(null);
    try { await gov.decideProposal(decide.p.id, decide.accept, note); setDone(`Proposal #${decide.p.id} ${decide.accept ? "accepted" : "rejected"}.`); setDecide(null); props.reload(); list.reload(); }
    catch (e) { setError(msg(e)); }
  };
  const mayEdit = can(me, "risk_manage");
  const initial = (list.data ?? []).filter((r) => r.origin === "initial").length;
  return (
    <>
      <PageHeader title="Risk register" subtitle="What can go wrong, how likely and how bad, and who owns each risk" how={<>What can go wrong, where (the component) and of which kind (A.R.I.S.E. category), how likely and how bad, the controls that reduce it, the owner and when it is looked at again. Risks come from the initial assessment, from people, and from <strong>risk signals</strong> that sensors raise while the system runs. The categories, scales and bands are the risk framework {fw ? `(version ${fw.version})` : ""}. Lowering a score or accepting a risk needs a second risk owner.</>}
        actions={mayEdit ? <Button variant="primary" icon={Plus} onClick={() => { setError(null); setNf(EMPTY_RISK); setAdding(true); }}>Add risk</Button> : undefined} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={list} />
      {initial > 0 && <p className="hint">{initial === (list.data ?? []).length
        ? `All ${initial} risks come from the initial risk assessment loaded at installation. New ones are added here by a risk owner, proposed from a risk signal (Risk → Signals), or proposed by the system from incidents.`
        : `${initial} of ${(list.data ?? []).length} risks come from the initial risk assessment loaded at installation; ${(list.data ?? []).length - initial} were added in the application.`}</p>}
      {(props.data ?? []).length > 0 && (
        <Card title={`Proposals waiting for a risk owner (${props.data!.length})`} subtitle="Waiting for a risk owner; nothing changes until one accepts">
          <table className="data compact"><thead><tr><th>#</th><th>Proposal</th><th>Evidence</th><th>From</th><th className="end" /></tr></thead>
            <tbody>{props.data!.map((x) => (
              <tr key={x.id}><td className="mono-sm">{x.id}</td>
                <td>{x.kind === "rescore" ? <><strong>{x.risk_id}</strong> {x.risk_text}: {Object.entries(x.proposal).map(([k, v]) => `${k} to ${v}`).join(", ")}</> : <><strong>New risk:</strong> {String(x.proposal.risk ?? "")}</>}</td>
                <td className="sub">{x.evidence}{x.proposal.category ? <div className="chips"><Badge tone="blue">{catName(fw, String(x.proposal.category))}</Badge><Badge>{compName(fw, String(x.proposal.component ?? ""))}</Badge></div> : null}</td>
                <td><Badge tone="violet">{x.source === "signal" ? `from signal${x.signal_ids.length > 1 ? "s" : ""} ${x.signal_ids.map((i) => "#" + i).join(", ")}` : x.proposed_by}</Badge><div className="sub">{x.source === "signal" ? `${x.proposed_by}, ` : ""}{x.at_utc}</div></td>
                <td className="end">{mayEdit && <div className="row-tools"><Button size="sm" icon={Check} onClick={() => { setNote(""); setError(null); setDecide({ p: x, accept: true }); }}>Accept</Button>
                  <Button size="sm" onClick={() => { setNote(""); setError(null); setDecide({ p: x, accept: false }); }}>Reject</Button></div>}</td></tr>))}</tbody></table>
        </Card>
      )}
      <Card title="Risk matrix" subtitle="Likelihood across, severity up; click a cell to list its risks">
        <div className="matrix-wrap">
          <div className="matrix" role="grid" aria-label="Risk matrix">
            <div className="matrix-ylabel">Severity: how bad if it happens</div>
            {[5, 4, 3, 2, 1].map((sv) => (
              <div className="matrix-row" key={sv} role="row">
                <div className="matrix-axis y"><strong>{sv} {SEVERITY(sv)?.name}</strong><span>{SEVERITY(sv)?.meaning}</span></div>
                {[1, 2, 3, 4, 5].map((lk) => {
                  const here = openRisks.filter((r) => r.likelihood === lk && r.severity === sv), score = lk * sv, on = cell && cell[0] === lk && cell[1] === sv;
                  return (
                    <button key={lk} role="gridcell" className={`matrix-cell b${band(score)}${on ? " on" : ""}`} onClick={() => setCell(on ? null : [lk, sv])}
                      aria-label={`likelihood ${lk}, severity ${sv}, score ${score}: ${here.map((r) => r.id).join(", ") || "no risks"}`}
                      title={here.map((r) => `${r.id}: ${r.risk}`).join("\n") || `score ${score}`}>
                      <span className="matrix-score">{score}</span>
                      <span className="matrix-ids">{here.map((r) => <span key={r.id} className="matrix-id">{r.id}</span>)}</span>
                    </button>
                  );
                })}
              </div>
            ))}
            <div className="matrix-row">
              <div className="matrix-axis y" />
              {[1, 2, 3, 4, 5].map((lk) => <div key={lk} className="matrix-axis x"><strong>{lk} {LIKELIHOOD(lk)?.name}</strong><span>{LIKELIHOOD(lk)?.meaning}</span></div>)}
            </div>
            <div className="matrix-xlabel">Likelihood: how often it could happen</div>
          </div>
          <div className="matrix-legend">
            <h4>What the colour requires</h4>
            {[...(fw?.appetite ?? [])].sort((x, y) => y.min - x.min).map((x) => {
              const lv = bandOf(fw, x.min).level, n = openRisks.filter((r) => r.score >= x.min && r.score <= x.max).length;
              return (
                <div key={x.band} className="legend-row"><span className={`legend-swatch b${lv}`} /><div><strong>{x.name}</strong> <span className="sub">score {x.min} to {x.max}</span><p>{x.requires}</p>
                  <p className="sub">{n} open risk{n === 1 ? "" : "s"}</p></div></div>
              );
            })}
            <p className="sub">From the risk framework, version {fw?.version ?? "–"}.</p>
            {cell && <Button size="sm" onClick={() => setCell(null)}>Show all risks</Button>}
          </div>
        </div>
      </Card>
      <Card flush>
        <div className="table-wrap"><table className="data clickable">
          <thead><tr><th>Risk</th><th>Where and what kind</th><th className="num">L×S</th><th>Incidents</th><th>Owner</th><th>Status</th><th>Review by</th><th className="end" /></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id} onClick={() => void gov.risk(r.id).then(setOpen)} tabIndex={0}>
              <td><strong>{r.id}</strong> {r.risk}<div className="sub">{r.cause}</div>
                <div className="chips"><Badge tone={ORIGIN[r.origin][0]}>{ORIGIN[r.origin][1]}</Badge>{r.pending_proposals > 0 && <Badge tone="violet">proposal waiting</Badge>}{r.pending_changes > 0 && <Badge tone="amber">change waiting for approval</Badge>}</div></td>
              <td>{compName(fw, r.component)}<div className="chips"><Badge tone="blue">{catName(fw, r.category)}</Badge></div>{r.subcategory && <div className="sub">{subName(fw, r.category, r.subcategory)}</div>}</td>
              <td className="num"><Badge tone={BAND_TONE[bandOf(fw, r.score).level]}>{r.likelihood}×{r.severity}={r.score}</Badge></td>
              <td className="nowrap">{r.incidents ? <>{r.incidents}{r.open_incidents ? <span className="sub"> ({r.open_incidents} open)</span> : null}</> : <span className="sub">none</span>}</td>
              <td>{r.owner}</td><td><Status s={r.status} /></td>
              <td className="nowrap">{r.overdue ? <Badge tone="red">Overdue {r.next_review}</Badge> : r.next_review}</td>
              <td className="end">{mayEdit && <Button size="sm" onClick={(e) => { e.stopPropagation(); setError(null); setForm({ ...r, reason: "", controlsText: r.controls.join(", ") }); setEdit(r); }}>Edit</Button>}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>
      <Modal open={!!open} title={`${open?.id ?? ""}: ${open?.risk ?? ""}`} width={640} onClose={() => setOpen(null)}>
        {open && <>
          <dl className="facts"><dt>Where from</dt><dd>{ORIGIN[open.origin][1]}{open.created_by ? ` (${open.created_by})` : ""}</dd>
            <dt>Kind (A.R.I.S.E.)</dt><dd>{catName(fw, open.category)}{open.subcategory ? `: ${subName(fw, open.category, open.subcategory)}` : ""}</dd>
            <dt>Component</dt><dd>{compName(fw, open.component)}</dd>
            <dt>Score</dt><dd>{open.likelihood} {LIKELIHOOD(open.likelihood)?.name} × {open.severity} {SEVERITY(open.severity)?.name} = {open.score} ({bandOf(fw, open.score).b?.name ?? "–"}: {bandOf(fw, open.score).b?.requires ?? ""})</dd><dt>Controls</dt><dd>{open.controls.join(", ") || "–"}{open.planned ? ` · planned: ${open.planned}` : ""}</dd>
            <dt>Owner</dt><dd>{open.owner}</dd><dt>Last change</dt><dd>{open.updated_by === "migration" ? "initial setup" : open.updated_by} {open.updated_utc}</dd></dl>
          <h3 className="section-label">Linked incidents</h3>
          {(open.linked ?? []).length ? <table className="data compact"><tbody>{open.linked!.map((i) => <tr key={i.id}><td className="mono-sm">#{i.id}</td><td>{i.title}</td><td><Badge tone={SEV_TONE[i.severity]}>{i.severity}</Badge></td><td><Status s={i.state} /></td><td className="sub">{i.opened}</td></tr>)}</tbody></table>
            : <p className="sub">No incident has been linked to this risk yet.</p>}
        </>}
      </Modal>
      <Modal open={!!edit} title={`${edit?.id ?? ""}: ${edit?.risk ?? ""}`} width={600} onClose={() => setEdit(null)}
        footer={<><Button onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" disabled={form.reason.trim().length < 10} onClick={() => void save()}>{lowers ? "Request approval" : "Save"}</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {lowers && <Notice tone="info">This lowers the score or accepts the risk: a second risk owner must approve it before it applies.</Notice>}
        <div className="form-grid">
          <Field label="Likelihood (1 to 5)"><input type="number" min={1} max={5} value={form.likelihood ?? ""} onChange={(e) => setForm({ ...form, likelihood: Number(e.target.value) })} /></Field>
          <Field label="Severity (1 to 5)"><input type="number" min={1} max={5} value={form.severity ?? ""} onChange={(e) => setForm({ ...form, severity: Number(e.target.value) })} /></Field>
          <Field label="Status"><select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as Risk["status"] })}>{["open", "reduced", "accepted", "closed"].map((s) => <option key={s}>{s}</option>)}</select></Field>
          <Field label="Next review"><input type="date" value={form.next_review ?? ""} onChange={(e) => setForm({ ...form, next_review: e.target.value })} /></Field>
          <Field label="Owner" wide><input type="text" value={form.owner ?? ""} onChange={(e) => setForm({ ...form, owner: e.target.value })} /></Field>
          <Field label="Controls" hint="Control ids from the Compliance page, e.g. P1, H4." wide><input type="text" value={form.controlsText} onChange={(e) => setForm({ ...form, controlsText: e.target.value })} /></Field>
          <Field label="Reason for the change" hint="At least 10 characters; kept in the audit log with the old and new values." wide><input type="text" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
        </div>
      </Modal>
      <Modal open={adding} title="Add a risk" width={600} onClose={() => setAdding(false)}
        footer={<><Button onClick={() => setAdding(false)}>Cancel</Button><Button variant="primary" disabled={!nf.category || !nf.component || nf.risk.trim().length < 5 || !nf.owner || nf.reason.trim().length < 10} onClick={() => void add()}>Add risk</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <div className="form-grid">
          <Field label="Kind of risk (A.R.I.S.E.)" hint={fw?.categories.find((c) => c.id === nf.category)?.question}>
            <select value={nf.category} onChange={(e) => setNf({ ...nf, category: e.target.value, subcategory: "" })}><option value="">Choose…</option>
              {(fw?.categories ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Sub-category"><select value={nf.subcategory} disabled={!nf.category} onChange={(e) => setNf({ ...nf, subcategory: e.target.value })}><option value="">(none)</option>
            {(fw?.categories.find((c) => c.id === nf.category)?.subcategories ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          <Field label="Component" hint="Where in the system the risk lives."><select value={nf.component} onChange={(e) => setNf({ ...nf, component: e.target.value })}><option value="">Choose…</option>
            {(fw?.components ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Owner"><input type="text" value={nf.owner} onChange={(e) => setNf({ ...nf, owner: e.target.value })} /></Field>
          <Field label="Risk" hint="What could go wrong, and the harm." wide><input type="text" value={nf.risk} onChange={(e) => setNf({ ...nf, risk: e.target.value })} /></Field>
          <Field label="Cause" wide><input type="text" value={nf.cause} onChange={(e) => setNf({ ...nf, cause: e.target.value })} /></Field>
          <Field label="Likelihood" hint={LIKELIHOOD(nf.likelihood)?.meaning}><select value={nf.likelihood} onChange={(e) => setNf({ ...nf, likelihood: Number(e.target.value) })}>
            {(fw?.likelihood ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}</option>)}</select></Field>
          <Field label="Severity" hint={SEVERITY(nf.severity)?.meaning}><select value={nf.severity} onChange={(e) => setNf({ ...nf, severity: Number(e.target.value) })}>
            {(fw?.severity ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}</option>)}</select></Field>
          <Field label="Controls" hint="Control ids, e.g. P1, H4." wide><input type="text" value={nf.controlsText} onChange={(e) => setNf({ ...nf, controlsText: e.target.value })} /></Field>
          <Field label="Why it is added" hint="At least 10 characters, for the audit log." wide><input type="text" value={nf.reason} onChange={(e) => setNf({ ...nf, reason: e.target.value })} /></Field>
        </div>
      </Modal>
      <Modal open={!!decide} title={decide ? `${decide.accept ? "Accept" : "Reject"} proposal #${decide.p.id}` : ""} onClose={() => setDecide(null)}
        footer={<><Button onClick={() => setDecide(null)}>Cancel</Button><Button variant="primary" disabled={!decide?.accept && note.trim().length < 5} onClick={() => void decideIt()}>{decide?.accept ? "Accept" : "Reject"}</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {decide && <p className="sub">{decide.p.evidence}</p>}
        <Field label={decide?.accept ? "Note (optional)" : "Why you reject it"} wide><input type="text" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Data register */

export function DataRegisterView() {
  const d = useLoad<DataRegister>(gov.data);
  const [tab, setTab] = useState<"uploads" | "training">("uploads");
  const [only, setOnly] = useState<"all" | "issues" | "due">("all");
  const r = d.data;
  const ups = (r?.uploads ?? []).filter((u) => only === "all" || (only === "issues" ? u.issues.some((x) => x.severity !== "low") : u.days_left != null && u.days_left <= 30));
  const TONE = { high: "red", medium: "amber", low: "neutral" } as const;
  return (
    <>
      <PageHeader title="Data register" subtitle="Whether we may hold and use each image and dataset, and what needs fixing"
        how="For every upload: where it came from, its licence, who confirmed the right to use it, what personal metadata was removed, how the input check went, what it was used for and when it is deleted. For every training dataset: its source, licence, datasheet, approval and the runs that used it. The retention period is a setting on Oversight → Settings (upload_retention_days); the system deletes expired uploads by itself." />
      <Loading l={d} />
      {r && (
        <>
          <Card title="Needs attention">
            {r.attention.length === 0 ? <p className="todo-empty"><CheckCircle2 size={18} aria-hidden /> Nothing needs attention</p> : (
              <ul className="attention">
                {r.attention.map((a, i) => (
                  <li key={i}><Badge tone={TONE[a.severity]} dot>{a.subject}</Badge>
                    <span><strong>{a.text.charAt(0).toUpperCase() + a.text.slice(1)}</strong><span className="sub">Who acts: {a.who}</span></span></li>
                ))}
              </ul>
            )}
          </Card>
          <div className="kpis">
            <Kpi label="Uploaded images" value={String(r.summary.uploads)} sub={`${r.summary.rights_confirmed} with the right to use confirmed`} />
            <Kpi label="Kept for" value={r.retention_days ? `${r.retention_days} days` : "Until deleted"} sub={r.retention_days ? `${r.summary.due_30} due in the next 30 days` : "no retention period set"} />
            <Kpi label="Deleted in 90 days" value={String(r.summary.deleted_90)} sub={`${r.summary.deleted_by_rule_90} by the retention rule`} />
            <Kpi label="Training datasets" value={String(r.summary.datasets)} sub={`${r.summary.datasets_approved} approved`} />
          </div>
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "uploads"} onClick={() => setTab("uploads")}>Uploaded images ({r.uploads.length})</button>
            <button role="tab" aria-selected={tab === "training"} onClick={() => setTab("training")}>Training data ({r.datasets.length + r.training_sets.length})</button>
          </div>
          {tab === "uploads" && (
            <Card flush title={<span className="seg">{([["all", "All"], ["issues", "Has an issue"], ["due", "Due for deletion"]] as const).map(([k, l]) =>
              <button key={k} className={only === k ? "on" : ""} onClick={() => setOnly(k)}>{l}</button>)}</span>}>
              {ups.length === 0 ? <Empty icon={Database} title={r.uploads.length ? "None match" : "No uploads yet"} /> : (
                <div className="table-wrap"><table className="data compact">
                  <thead><tr><th>Image</th><th>Source and licence</th><th>Right to use</th><th className="num">Alerts</th><th>Deleted</th><th>Issues</th></tr></thead>
                  <tbody>{ups.map((u) => (
                    <tr key={u.id}>
                      <td><strong>{u.name}</strong><div className="sub">{u.created_by} · <span className="nowrap">{u.created}</span></div></td>
                      <td>{u.source ?? <span className="text-bad">not recorded</span>}<div className="sub">{u.licence ?? "no licence"}</div></td>
                      <td>{u.rights_confirmed_by ? <>Confirmed<div className="sub">by {u.rights_confirmed_by}</div></> : <span className="text-bad">Not confirmed</span>}</td>
                      <td className="num">{u.alerts}<div className="sub">{u.confirmed} confirmed</div></td>
                      <td className="nowrap">{u.delete_after ? <>{u.delete_after}<div className="sub">{u.days_left != null && u.days_left < 0 ? "overdue" : `in ${u.days_left} days`}</div></> : <span className="sub">Kept until deleted</span>}</td>
                      <td>{u.issues.length ? u.issues.map((x) => <div key={x.text} className="issue" title={`Who acts: ${x.who}`}><Badge tone={TONE[x.severity]} dot>{x.text.charAt(0).toUpperCase() + x.text.slice(1)}</Badge></div>) : <span className="sub">None</span>}</td>
                    </tr>))}</tbody>
                </table></div>
              )}
            </Card>
          )}
          {tab === "training" && (
            <Card flush>
              <div className="table-wrap"><table className="data compact">
                <thead><tr><th>Dataset</th><th>Source and licence</th><th>State</th><th>Datasheet</th><th className="num">Used by runs</th></tr></thead>
                <tbody>
                  {r.datasets.map((x) => <tr key={x.name}><td><strong>{x.name}</strong><div className="sub">{x.use} · {x.pairs.toLocaleString()} image pairs</div></td>
                    <td>{x.source}<div className="sub">{x.licence}</div></td><td>Approved model's data<div className="sub">{x.verified}</div></td>
                    <td className="mono-sm">{x.datasheet}</td><td className="num">–</td></tr>)}
                  {r.training_sets.map((x) => <tr key={x.id}><td><strong>{x.name}</strong><div className="sub">registered by {x.registered_by}</div></td>
                    <td>{x.source ?? <span className="text-bad">not recorded</span>}<div className="sub">{x.licence ?? "no licence"}</div></td>
                    <td>{x.state === "approved" ? <>Approved<div className="sub">by {x.approved_by} · {x.approved}</div></> : x.state}</td>
                    <td>{x.has_datasheet ? "Written" : <span className="text-bad">Missing</span>}</td><td className="num">{x.runs}<div className="sub">{x.runs_done} finished</div></td></tr>)}
                </tbody>
              </table></div>
            </Card>
          )}
        </>
      )}
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Decision log */

export function DecisionLog() {
  const d = useLoad<Decision[]>(gov.decisions);
  const [show, setShow] = useState<"all" | "app" | "historical">("all");
  const rows = (d.data ?? []).filter((x) => show === "all" || x.origin === show);
  const n = (o: string) => (d.data ?? []).filter((x) => x.origin === o).length;
  return (
    <>
      <PageHeader title="Decision log" subtitle="Every approved change: who asked, who approved and why" how="Nobody types into this log. An entry is written automatically when a second person approves a change (model, threshold, role, agent, risk score), with both names and the reason. The first entries are the historical record kept before the application. Entries cannot be changed or deleted." />
      <div className="tabs" role="tablist">
        {[["all", "All"], ["app", `Decided in the application (${n("app")})`], ["historical", `Historical record (${n("historical")})`]].map(([k, l]) =>
          <button key={k} role="tab" aria-selected={show === k} onClick={() => setShow(k as typeof show)}>{l}</button>)}
      </div>
      <Loading l={d} />
      <Card flush>
        <div className="table-wrap"><table className="data">
          <thead><tr><th>When</th><th>Kind</th><th>Decision</th><th>Decided by</th><th>Approved by</th><th>Record</th></tr></thead>
          <tbody>{rows.map((x) => (
            <tr key={x.id}><td className="nowrap sub-cell">{x.utc.slice(0, 10)}</td><td><Badge tone={x.kind === "model_release" ? "violet" : x.kind === "threshold" ? "amber" : "neutral"}>{x.kind === "imported" ? "historical" : x.kind.replace(/_/g, " ")}</Badge></td>
              <td><strong>{x.decision}</strong><div className="sub">{x.reason}</div></td><td>{x.decided_by}</td><td>{x.approved_by ?? "–"}</td>
              <td className="sub-cell">{x.origin === "historical" ? <Badge tone="neutral">Before the app</Badge> : x.approval_id ? <a href="/?section=approvals">Approval #{x.approval_id}</a> : x.ref?.startsWith("migration") ? "System setup" : x.ref ?? "–"}</td></tr>))}</tbody>
        </table></div>
      </Card>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Access review */

export function AccessReview({ me }: { me: User }) {
  const list = useLoad<AccessRow[]>(gov.accessReviews);
  const [dis, setDis] = useState<AccessRow | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const act = async (u: AccessRow, decision: "keep" | "disable", n = "") => {
    setError(null);
    try { await gov.reviewAccess(u.username, decision, n); setDis(null); list.reload(); } catch (e) { setError(msg(e)); }
  };
  const due = (list.data ?? []).filter((r) => r.due).length;
  return (
    <>
      <PageHeader title="Access review" subtitle="Every 3 months, confirm that each account is still needed" how="Every 3 months an administrator confirms that each active account is still needed. Nobody reviews their own account. Disabling ends the account's sessions at once." />
      {error && !dis && <Notice tone="error" onClose={() => setError(null)}>{error}</Notice>}
      {due > 0 && <Notice tone="warning">{due} account{due === 1 ? "" : "s"} due for review.</Notice>}
      <Loading l={list} />
      <Card flush>
        <div className="table-wrap"><table className="data">
          <thead><tr><th>Account</th><th>Role</th><th>Two-step</th><th>Last sign-in</th><th>Last review</th><th className="end" /></tr></thead>
          <tbody>{(list.data ?? []).map((u) => (
            <tr key={u.username} className={u.active ? "" : "muted"}>
              <td><div className="who"><Avatar name={u.name} /><div><strong>{u.name}</strong><span className="mono-sm">{u.username}</span></div></div></td>
              <td>{u.role}</td><td>{u.two_step ? <Badge tone="green">On</Badge> : <Badge tone="neutral">Off</Badge>}</td>
              <td className="sub-cell nowrap">{when(u.last_login_utc)}</td>
              <td>{u.last_review ? <div className="stack"><span>{u.last_review.decision} on {u.last_review.reviewed}</span><span className="sub">by {u.last_review.reviewed_by}</span></div> : <span className="sub">never</span>}
                {u.due && <div><Badge tone="amber">Due</Badge></div>}</td>
              <td className="end">{u.active && u.username !== me.username && (
                <div className="row-tools">
                  <Button size="sm" icon={UserCheck} onClick={() => void act(u, "keep")}>Still needed</Button>
                  <Button size="sm" variant="danger" icon={UserX} onClick={() => { setNote(""); setError(null); setDis(u); }}>Disable</Button>
                </div>)}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>
      <Modal open={!!dis} title={`Disable ${dis?.name ?? ""}?`} onClose={() => setDis(null)}
        footer={<><Button onClick={() => setDis(null)}>Cancel</Button><Button variant="danger" disabled={note.trim().length < 5} onClick={() => dis && void act(dis, "disable", note)}>Disable</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Why is the account no longer needed?" wide><input type="text" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

export const GOV_ICONS = { compliance: ShieldCheck, registry: FileText, thresholds: SlidersHorizontal, monitoring: Activity, incidents: ShieldAlert, risks: AlertOctagon,
  data: Database, decisions: ClipboardList, access: UserCheck };
