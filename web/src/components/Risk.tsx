import { useMemo, useState } from "react";
import { Activity, FlaskConical, ListChecks, Plus, Power, RefreshCw, Trash2, X } from "lucide-react";
import {
  agents, can, DryRun, EventRule, FrameworkBody, gov, MeasureRule, Num, openAgentRun, Policy, PolicyBody, PolicyMode, ProposalKind, Risk, RiskFramework, RiskSignal,
  Sensor, SensorCatalogue, SensorDef, TriageItem, User,
} from "../api";
import { Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader } from "../ui";
import { BAND_TONE, bandOf, catName, compName, Kpi, Loading, msg, SEV_TONE, subName, useLoad } from "./Governance";

/** The risk engine's screens: risk signals (what the sensors noticed), the sensors (what is watched, as configuration) and the risk framework
 *  (the A.R.I.S.E. categories, components, scales and appetite). Every change to a sensor or the framework is a request a second risk owner
 *  approves; the server refuses anything else (iam.route_policy, wf.approval_policy). */

const SEVERITIES = ["low", "medium", "high", "serious"] as const;
const OP_WORDS: Record<string, string> = { above: "above", at_least: "at least", below: "below", at_most: "at most", "<": "under", "<=": "at most", ">": "over",
  ">=": "at least", "=": "is", "!=": "is not", is_true: "is yes", is_false: "is no", contains: "contains" };
const numText = (x: Num | undefined, unit?: string) => x == null ? "–" : typeof x === "object" ? `threshold ${x.threshold}` : unit === "share" ? `${Math.round(x * 1000) / 10}%` : String(x);
const lc = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^([0-9])/, "s_$1").slice(0, 40);

function useFramework() {
  const l = useLoad(gov.framework);
  return { ...l, fw: l.data?.framework ?? null };
}

function Arise({ fw, cat, sub }: { fw: RiskFramework | null; cat: string; sub?: string | null }) {
  return <span className="arise"><Badge tone="blue">{catName(fw, cat)}</Badge>{sub && <span className="sub"> {subName(fw, cat, sub)}</span>}</span>;
}

/** The rule of a sensor in one plain sentence. */
export function ruleText(s: Pick<SensorDef, "kind" | "source" | "rule">, cat?: SensorCatalogue): string {
  if (s.kind === "measure") {
    const r = s.rule as MeasureRule, m = cat?.measures.find((x) => x.key === s.source);
    const what = m?.label ?? s.source, min = r.min_n && r.min_n !== 0 ? `, once there are at least ${numText(r.min_n)} cases` : "";
    if (m?.unit === "flag" && r.compare === "fixed") return `${what}: ${(r.op === "below" || r.op === "at_most") ? "no" : "yes"}`;
    if (r.compare === "previous") return `${what} ${OP_WORDS[r.op]} ${numText(r.factor)}× its previous period${r.when_no_baseline != null ? ` (or ${OP_WORDS[r.op]} ${numText(r.when_no_baseline, m?.unit)} when there is none)` : ""}${min}`;
    if (r.compare === "rest") return `${what} for any one ${r.segment} ${r.op === "below" || r.op === "at_most" ? `at 1/${numText(r.factor)} of` : `at ${numText(r.factor)}× of`} the rest${min}`;
    return `${what} ${OP_WORDS[r.op]} ${numText(r.limit, m?.unit)}${min}`;
  }
  const r = s.rule as EventRule, e = cat?.events.find((x) => x.key === s.source);
  const conds = r.match.length ? ` where ${r.match.map((c) => `${c.field} ${OP_WORDS[c.op] ?? c.op}${c.value != null ? ` ${c.value}` : ""}`).join(" and ")}` : "";
  const many = r.count > 1 ? `${r.count} times within ${r.within_minutes} minutes${r.group_by ? ` for the same ${r.group_by}` : ""}` : "once";
  return `${e?.label ?? s.source}${conds}: ${many}`;
}

function LastResult({ s }: { s: Pick<Sensor, "ok" | "measured" | "last_utc" | "enabled"> }) {
  if (!s.enabled) return <Badge tone="neutral">switched off</Badge>;
  if (!s.last_utc) return <span className="sub">not run yet</span>;
  return <><Badge tone={s.ok === false ? "red" : s.ok ? "green" : "neutral"} dot>{s.ok === false ? "tripped" : s.ok ? "passing" : "not enough data"}</Badge>
    <div className="sub">{s.measured}</div><div className="sub">{s.last_utc} UTC</div></>;
}

/* ---------------------------------------------------------------------------------------------- Signals */

export function Signals({ me }: { me: User }) {
  const [tab, setTab] = useState<"open" | "proposed" | "dismissed" | "all">("open");
  const list = useLoad(() => gov.signals(tab), [tab]);
  const { fw } = useFramework();
  const risks = useLoad(gov.risks);
  const [view, setView] = useState<RiskSignal | null>(null);
  const [dismiss, setDismiss] = useState<RiskSignal | null>(null);
  const [propose, setPropose] = useState<RiskSignal | null>(null);
  const [note, setNote] = useState("");
  const [mode, setMode] = useState<"new" | "rescore">("new");
  const [pf, setPf] = useState({ risk: "", cause: "", subcategory: "", likelihood: 3, severity: 3, owner: "", risk_id: "" });
  const [extra, setExtra] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const mayAct = can(me, "risk_manage");
  const sigs = list.data?.signals ?? [];
  const openSameKind = (g: RiskSignal) => sigs.filter((x) => x.id !== g.id && x.state === "open" && x.category === g.category);
  const run = async () => {
    setBusy(true); setError(null);
    try { const r = await gov.runSensors(); setDone(`Sensors ran: ${r.signals.open} open signal(s)${r.incidents.length ? `, ${r.incidents.length} incident(s) raised or noted` : ""}.`); list.reload(); }
    catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };
  const doDismiss = async () => {
    if (!dismiss) return;
    setError(null);
    try { await gov.dismissSignal(dismiss.id, note); setDone(`Signal #${dismiss.id} dismissed: ${note}`); setDismiss(null); list.reload(); } catch (e) { setError(msg(e)); }
  };
  const doPropose = async () => {
    if (!propose) return;
    setError(null);
    try {
      const b = mode === "rescore" ? { risk_id: pf.risk_id, likelihood: pf.likelihood, severity: pf.severity, note, signal_ids: extra }
        : { risk: pf.risk, cause: pf.cause, category: propose.category, subcategory: pf.subcategory || undefined, component: propose.component, likelihood: pf.likelihood,
          severity: pf.severity, owner: pf.owner, note, signal_ids: extra };
      const r = await gov.proposeFromSignal(propose.id, b);
      setDone(`Proposal #${r.proposal} filed from signal${r.signals.length > 1 ? "s" : ""} ${r.signals.map((i) => "#" + i).join(", ")}. A risk owner accepts or rejects it on the Risk register page.`);
      setPropose(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const startPropose = (g: RiskSignal) => {
    setError(null); setNote(""); setExtra([]); setMode("new");
    setPf({ risk: "", cause: "", subcategory: g.subcategory ?? "", likelihood: 3, severity: 3, owner: "", risk_id: "" });
    setPropose(g);
  };
  const score = pf.likelihood * pf.severity, pb = bandOf(fw, score);
  const c = list.data?.counts;
  return (
    <>
      <PageHeader title="Risk signals" subtitle={<>What the sensors noticed while the system runs, with the evidence behind it. A signal is not yet a risk: a risk owner either <strong>turns it into a risk proposal</strong> (a new risk, or a new score for an existing one) or <strong>dismisses it</strong> with a reason. Which sensors exist and what trips them is configuration, on the Sensors page.</>}
        actions={mayAct ? <Button icon={RefreshCw} disabled={busy} onClick={() => void run()}>{busy ? "Running…" : "Run sensors now"}</Button> : undefined} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      {error && !dismiss && !propose && <Notice tone="error">{error}</Notice>}
      {c && <div className="kpis"><Kpi label="Open signals" value={String(c.open)} tone={c.open ? "amber" : "green"} sub="waiting for a risk owner" />
        <Kpi label="High or serious" value={String(c.urgent)} tone={c.urgent ? "red" : "green"} /><Kpi label="All signals so far" value={String(c.total)} /></div>}
      <div className="tabs" role="tablist">
        {(["open", "proposed", "dismissed", "all"] as const).map((t) => <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>
          {{ open: "Open", proposed: "Turned into proposals", dismissed: "Dismissed", all: "All" }[t]}</button>)}
      </div>
      <Loading l={list} />
      {!list.loading && !sigs.length && <Empty icon={Activity} title={tab === "open" ? "No open signals" : "Nothing here"}>
        {tab === "open" ? "The sensors run on every scheduler pass (and when you press Run sensors now). A signal appears here when one trips." : null}</Empty>}
      {sigs.length > 0 && <Card flush><div className="table-wrap"><table className="data">
        <thead><tr><th>Signal</th><th>Kind (A.R.I.S.E.)</th><th>Component</th><th className="num">Times</th><th>Seen</th><th>State</th><th className="end" /></tr></thead>
        <tbody>{sigs.map((g) => (
          <tr key={g.id}>
            <td><Badge tone={SEV_TONE[g.severity]}>{g.severity}</Badge> <strong>#{g.id} {g.sensor_name}</strong>{g.segment && <span className="sub"> · {g.segment}</span>}
              <div className="sub">{g.summary}</div>{g.incident_id && <div className="sub">Also opened incident #{g.incident_id}</div>}</td>
            <td><Arise fw={fw} cat={g.category} sub={g.subcategory} /></td>
            <td>{compName(fw, g.component)}</td>
            <td className="num">{g.occurrences}</td>
            <td className="nowrap sub">first {g.first_utc}<br />last {g.last_utc}</td>
            <td>{g.state === "open" ? <Badge tone="amber" dot>open</Badge> : g.state === "proposed" ? <><Badge tone="violet">proposal #{g.proposal_id}</Badge><div className="sub">{g.decided_by}</div></>
              : <><Badge>dismissed</Badge><div className="sub">{g.decided_by}: {g.note}</div></>}</td>
            <td className="end"><div className="row-tools">
              <Button size="sm" onClick={() => setView(g)}>Evidence</Button>
              {mayAct && g.state === "open" && <><Button size="sm" variant="primary" onClick={() => startPropose(g)}>Propose risk</Button>
                <Button size="sm" onClick={() => { setError(null); setNote(""); setDismiss(g); }}>Not a risk</Button></>}
            </div></td>
          </tr>))}</tbody>
      </table></div></Card>}

      <Modal open={!!view} width={880} title={view ? `Signal #${view.id}: ${view.sensor_name}` : ""} subtitle={view ? `Sensor ${view.sensor_id}, version ${view.sensor_version}` : undefined} onClose={() => setView(null)}>
        {view && <>
          <p>{view.summary}</p>
          <dl className="facts"><dt>Kind</dt><dd>{catName(fw, view.category)}{view.subcategory ? `: ${subName(fw, view.category, view.subcategory)}` : ""}</dd>
            <dt>Component</dt><dd>{compName(fw, view.component)}</dd>
            {view.sensor_kind === "measure" && <><dt>Measured</dt><dd>{view.measured ?? "–"}{view.limit_value != null ? ` (limit ${Math.round(view.limit_value * 1000) / 1000})` : ""}{view.baseline != null ? `, compared with ${Math.round(view.baseline * 1000) / 1000}` : ""}{view.n != null ? `, ${view.n} cases` : ""}</dd></>}
            <dt>Times seen</dt><dd>{view.occurrences} (first {view.first_utc}, last {view.last_utc} UTC)</dd></dl>
          <h3 className="section-label">Evidence</h3>
          {view.evidence.entries ? <div className="table-wrap"><table className="data compact evidence"><thead><tr>{Object.keys(view.evidence.entries[0] ?? {}).map((k) => <th key={k}>{k === "seq" ? "audit entry" : k === "utc" ? "when (UTC)" : k.replace(/_/g, " ")}</th>)}</tr></thead>
            <tbody>{view.evidence.entries.map((e, i) => <tr key={i}>{Object.entries(e).map(([k, v]) => <td key={k} className={k === "seq" ? "mono-sm nowrap" : "nowrap"}>{typeof v === "number" ? Math.round(v * 100) / 100 : typeof v === "boolean" ? (v ? "yes" : "no") : String(v ?? "–").replace(/_/g, " ")}</td>)}</tr>)}</tbody></table></div>
            : <table className="data compact"><tbody>{Object.entries(view.evidence).map(([k, v]) => <tr key={k}><td>{k.replace(/_/g, " ")}</td><td className="mono-sm">{typeof v === "object" ? JSON.stringify(v) : String(v)}</td></tr>)}</tbody></table>}
          <p className="sub">Audit-log entries are hash-chained; the Audit log page shows each one in full.</p>
        </>}
      </Modal>

      <Modal open={!!dismiss} title={dismiss ? `Not a risk: signal #${dismiss.id}` : ""} onClose={() => setDismiss(null)}
        footer={<><Button onClick={() => setDismiss(null)}>Cancel</Button><Button variant="primary" disabled={note.trim().length < 5} onClick={() => void doDismiss()}>Dismiss</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {dismiss && <p className="sub">{dismiss.summary}</p>}
        <Field label="Why this is not a risk" hint="At least 5 characters. Kept with the signal and in the audit log; the same ongoing trip will not be raised again." wide>
          <input type="text" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Modal>

      <Modal open={!!propose} width={680} title={propose ? `Propose a risk from signal #${propose.id}` : ""} subtitle="The proposal waits for a risk owner on the Risk register page; nothing enters the register until then."
        onClose={() => setPropose(null)}
        footer={<><Button onClick={() => setPropose(null)}>Cancel</Button><Button variant="primary"
          disabled={mode === "new" ? pf.risk.trim().length < 5 || !pf.owner.trim() : !pf.risk_id} onClick={() => void doPropose()}>File the proposal</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {propose && <>
          <p className="sub">{propose.summary}</p>
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={mode === "new"} onClick={() => setMode("new")}>A new risk</button>
            <button role="tab" aria-selected={mode === "rescore"} onClick={() => setMode("rescore")}>A new score for an existing risk</button>
          </div>
          <div className="form-grid">
            {mode === "new" ? <>
              <Field label="Risk" hint="Because of [cause], [event] may happen, leading to [harm]." wide><input type="text" value={pf.risk} onChange={(e) => setPf({ ...pf, risk: e.target.value })} /></Field>
              <Field label="Cause" wide><input type="text" value={pf.cause} onChange={(e) => setPf({ ...pf, cause: e.target.value })} /></Field>
              <Field label="Kind (from the sensor)"><input type="text" disabled value={catName(fw, propose.category)} /></Field>
              <Field label="Sub-category"><select value={pf.subcategory} onChange={(e) => setPf({ ...pf, subcategory: e.target.value })}><option value="">(none)</option>
                {(fw?.categories.find((x) => x.id === propose.category)?.subcategories ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
              <Field label="Component (from the sensor)"><input type="text" disabled value={compName(fw, propose.component)} /></Field>
              <Field label="Owner"><input type="text" value={pf.owner} onChange={(e) => setPf({ ...pf, owner: e.target.value })} /></Field>
            </> : <Field label="Risk" wide><select value={pf.risk_id} onChange={(e) => {
              const r = (risks.data ?? []).find((x) => x.id === e.target.value); setPf({ ...pf, risk_id: e.target.value, likelihood: r?.likelihood ?? 3, severity: r?.severity ?? 3 });
            }}><option value="">Choose…</option>{(risks.data ?? []).filter((r: Risk) => r.status !== "closed").map((r) => <option key={r.id} value={r.id}>{r.id} ({r.likelihood}×{r.severity}) {r.risk}</option>)}</select></Field>}
            <Field label="Likelihood" hint={fw?.likelihood.find((x) => x.level === pf.likelihood)?.meaning}><select value={pf.likelihood} onChange={(e) => setPf({ ...pf, likelihood: Number(e.target.value) })}>
              {(fw?.likelihood ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}</option>)}</select></Field>
            <Field label="Severity" hint={fw?.severity.find((x) => x.level === pf.severity)?.meaning}><select value={pf.severity} onChange={(e) => setPf({ ...pf, severity: Number(e.target.value) })}>
              {(fw?.severity ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}</option>)}</select></Field>
            <Field label="Score" wide><div><Badge tone={BAND_TONE[pb.level]}>{pf.likelihood}×{pf.severity}={score} {pb.b?.name}</Badge> <span className="sub">{pb.b?.requires}</span></div></Field>
            {openSameKind(propose).length > 0 && <Field label="Other open signals of the same kind to include" wide><div className="pick-list">
              {openSameKind(propose).map((x) => <label key={x.id} className="pick"><input type="checkbox" checked={extra.includes(x.id)}
                onChange={(e) => setExtra(e.target.checked ? [...extra, x.id] : extra.filter((i) => i !== x.id))} /> #{x.id} {x.sensor_name}{x.segment ? ` (${x.segment})` : ""}</label>)}</div></Field>}
            <Field label="Note for the risk owner (optional)" wide><input type="text" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
          </div>
        </>}
      </Modal>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Sensors */

const NEW_SENSOR: SensorDef = { id: "", name: "", description: "", component: "", category: "", subcategory: null, kind: "event", source: "",
  rule: { match: [], count: 1 }, severity: "medium", action: "signal", enabled: true };

export function Sensors({ me }: { me: User }) {
  const list = useLoad(gov.sensors);
  const { fw } = useFramework();
  const [edit, setEdit] = useState<{ def: SensorDef; isNew: boolean } | null>(null);
  const [toggle, setToggle] = useState<Sensor | null>(null);
  const [reason, setReason] = useState("");
  const [group, setGroup] = useState<"component" | "category">("component");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const mayEdit = can(me, "risk_manage");
  const cat = list.data?.catalogue;
  const sensors = list.data?.sensors ?? [];
  const groups = useMemo(() => {
    const key = (s: Sensor) => (group === "component" ? s.component : s.category);
    const order = group === "component" ? (fw?.components ?? []).map((c) => c.id) : (fw?.categories ?? []).map((c) => c.id);
    return order.map((k) => ({ k, items: sensors.filter((s) => key(s) === k) })).filter((g) => g.items.length);
  }, [sensors, group, fw]);
  const doToggle = async () => {
    if (!toggle) return;
    setError(null);
    try {
      const { version: _v, set_by: _b, set_utc: _u, decision_ref: _d, reason: _r, origin: _o, last_utc: _l, ok: _ok, measured: _m, value: _val, n: _n, incident_id: _i,
        open_signals: _os, signals: _s, pending_change: _p, pending_by: _pb, ...def } = toggle;
      const r = await gov.proposeSensor({ ...def, enabled: !toggle.enabled }, reason);
      setDone(r.status === "pending" ? `Switching ${toggle.id} ${toggle.enabled ? "off" : "on"} waits for a second risk owner (request ${r.id}, on Approvals).` : `${toggle.id} switched ${toggle.enabled ? "off" : "on"}.`);
      setToggle(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };
  const tripped = sensors.filter((s) => s.enabled && s.ok === false).length;
  return (
    <>
      <PageHeader title="Sensors" subtitle={<>What EnviroSense watches for risk, in every component. A sensor is a rule over something the platform measures, or over the audit log that every component writes; when it trips it records a <strong>risk signal</strong> with its evidence (and, if set, opens an incident). Adding, changing or switching off a sensor is a request a <strong>second risk owner</strong> approves. Only <em>how</em> something is measured is code (the catalogue below); <em>what counts as a risk</em> is set here.</>}
        actions={mayEdit ? <Button variant="primary" icon={Plus} onClick={() => { setError(null); setEdit({ def: { ...NEW_SENSOR, rule: { match: [], count: 1 } }, isNew: true }); }}>Add sensor</Button> : undefined} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={list} />
      {list.data && <div className="kpis"><Kpi label="Sensors on" value={String(sensors.filter((s) => s.enabled).length)} sub={`of ${sensors.length}`} />
        <Kpi label="Tripped now" value={String(tripped)} tone={tripped ? "red" : "green"} />
        <Kpi label="Open signals" value={String(sensors.reduce((a, s) => a + s.open_signals, 0))} tone="amber" />
        <Kpi label="Set up in the application" value={String(sensors.filter((s) => s.origin === "approved").length)} sub="the rest come from the initial setup" /></div>}
      {(list.data?.proposed ?? []).length > 0 && <Card title="New sensors waiting for a second risk owner">
        <table className="data compact"><tbody>{list.data!.proposed.map((p) => <tr key={p.id}><td><strong>{p.name ?? p.id}</strong> <span className="mono-sm">{p.id}</span>
          {p.kind && p.source && p.rule && <div className="sub">{ruleText(p as SensorDef, cat)}</div>}</td><td className="sub">{p.reason}</td><td><Badge tone="amber">request {p.pending_change} by {p.pending_by}</Badge></td></tr>)}</tbody></table>
      </Card>}
      {list.data && <div className="tabs" role="tablist">
        <button role="tab" aria-selected={group === "component"} onClick={() => setGroup("component")}>By component</button>
        <button role="tab" aria-selected={group === "category"} onClick={() => setGroup("category")}>By kind of risk (A.R.I.S.E.)</button>
      </div>}
      {groups.map((g) => (
        <Card key={g.k} flush title={group === "component" ? compName(fw, g.k) : catName(fw, g.k)} subtitle={group === "category" ? fw?.categories.find((c) => c.id === g.k)?.question : undefined}>
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Sensor</th><th>Rule</th><th>{group === "component" ? "Kind" : "Component"}</th><th>On a trip</th><th>Last result</th><th className="num">Signals</th><th className="end" /></tr></thead>
            <tbody>{g.items.map((s) => (
              <tr key={s.id} className={s.enabled ? undefined : "muted"}>
                <td><strong>{s.name}</strong><div className="mono-sm">{s.id} · v{s.version}</div><div className="sub">{s.description}</div>
                  <div className="chips"><Badge tone={s.origin === "initial" ? "neutral" : "blue"}>{s.origin === "initial" ? "Initial setup" : `Set by ${s.set_by} (${s.decision_ref})`}</Badge>
                    {s.pending_change && <Badge tone="amber">change waiting: request {s.pending_change}</Badge>}</div></td>
                <td className="sub">{ruleText(s, cat)}</td>
                <td>{group === "component" ? <Arise fw={fw} cat={s.category} sub={s.subcategory} /> : compName(fw, s.component)}</td>
                <td><Badge tone={SEV_TONE[s.severity]}>{s.severity}</Badge><div className="sub">{s.action === "incident" ? "signal and incident" : "signal"}</div></td>
                <td><LastResult s={s} /></td>
                <td className="num">{s.open_signals ? <Badge tone="amber">{s.open_signals} open</Badge> : null}<div className="sub">{s.signals} in all</div></td>
                <td className="end">{mayEdit && !s.pending_change && <div className="row-tools">
                  <Button size="sm" onClick={() => { setError(null); setEdit({ def: { id: s.id, name: s.name, description: s.description, component: s.component, category: s.category,
                    subcategory: s.subcategory, kind: s.kind, source: s.source, rule: s.rule, severity: s.severity, action: s.action, enabled: s.enabled }, isNew: false }); }}>Edit</Button>
                  <Button size="sm" icon={Power} onClick={() => { setError(null); setReason(""); setToggle(s); }}>{s.enabled ? "Switch off" : "Switch on"}</Button></div>}</td>
              </tr>))}</tbody>
          </table></div>
        </Card>
      ))}
      {cat && <Card title="The catalogue: what the platform can measure and read" subtitle="Each component publishes these. A new kind of measurement is a code change; a new sensor over them is not.">
        <div className="two-col">
          <div><h3 className="section-label">Measures</h3><table className="data compact"><tbody>{cat.measures.map((m) => <tr key={m.key}><td><strong>{m.label}</strong><div className="mono-sm">{m.key}</div></td>
            <td className="sub">{m.what}{m.segments.length ? ` · per ${m.segments.join(", ")}` : ""}{m.baseline ? " · has a previous period" : ""}</td></tr>)}</tbody></table></div>
          <div><h3 className="section-label">Audit events</h3><table className="data compact"><tbody>{cat.events.map((e) => <tr key={e.key}><td><strong>{e.label}</strong><div className="mono-sm">{e.key}</div></td>
            <td className="sub">fields: {Object.keys(e.fields).join(", ")}</td></tr>)}</tbody></table></div>
        </div>
      </Card>}
      {edit && cat && fw && <SensorEditor key={edit.def.id || "new"} start={edit.def} isNew={edit.isNew} cat={cat} fw={fw} existing={sensors.map((s) => s.id)}
        onClose={() => setEdit(null)} onDone={(t) => { setDone(t); setEdit(null); list.reload(); }} />}
      <Modal open={!!toggle} title={toggle ? `Switch ${toggle.enabled ? "off" : "on"}: ${toggle.name}` : ""} onClose={() => setToggle(null)}
        footer={<><Button onClick={() => setToggle(null)}>Cancel</Button><Button variant="primary" disabled={reason.trim().length < 5} onClick={() => void doToggle()}>Request approval</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <p className="sub">{toggle?.enabled ? "While it is off, nothing it watches raises a signal. " : ""}A second risk owner approves this; the change is a new version of the sensor and a decision-log entry.</p>
        <Field label="Reason" hint="At least 5 characters." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

function NumInput({ value, onChange, unit, thresholds = true }: { value: Num | undefined; onChange: (v: Num | undefined) => void; unit?: string; thresholds?: boolean }) {
  const isT = typeof value === "object" && value !== null;
  const pctUnit = unit === "share" && !isT;
  return (
    <div className="num-input">
      <input type="number" step="any" disabled={isT} value={isT ? "" : value == null ? "" : pctUnit ? Math.round((value as number) * 1000) / 10 : (value as number)}
        onChange={(e) => onChange(e.target.value === "" ? undefined : pctUnit ? Number(e.target.value) / 100 : Number(e.target.value))} />
      {pctUnit && <span className="sub">%</span>}
      {thresholds && <input type="text" className="mono-sm" placeholder="or a threshold key" value={isT ? (value as { threshold: string }).threshold : ""}
        onChange={(e) => onChange(e.target.value ? { threshold: e.target.value.trim() } : undefined)} />}
    </div>
  );
}

function SensorEditor({ start, isNew, cat, fw, existing, onClose, onDone }: { start: SensorDef; isNew: boolean; cat: SensorCatalogue; fw: RiskFramework; existing: string[];
  onClose: () => void; onDone: (text: string) => void }) {
  const [d, setD] = useState<SensorDef>(start);
  const [reason, setReason] = useState("");
  const [test, setTest] = useState<DryRun | null>(null);
  const [error, setError] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const m = cat.measures.find((x) => x.key === d.source), ev = cat.events.find((x) => x.key === d.source);
  const mr = d.rule as MeasureRule, er = d.rule as EventRule;
  const fields = ev ? { actor: "text", ...ev.fields } as Record<string, string> : {};
  const set = (p: Partial<SensorDef>) => { setTest(null); setD({ ...d, ...p }); };
  const setRule = (p: Record<string, unknown>) => set({ rule: { ...d.rule, ...p } as SensorDef["rule"] });
  const pickSource = (key: string) => {
    if (d.kind === "measure") {
      const mm = cat.measures.find((x) => x.key === key);
      set({ source: key, component: d.component || mm?.component || "", rule: { op: "above", compare: "fixed", limit: undefined, min_n: 0 } });
    } else {
      const ee = cat.events.find((x) => x.key === key);
      set({ source: key, component: d.component || ee?.component || "", rule: { match: [], count: 1 } });
    }
  };
  const id = isNew ? (d.id || slug(d.name)) : d.id;
  const clash = isNew && existing.includes(id);
  const full = { ...d, id };
  const ready = d.name.trim().length >= 5 && !!d.source && !!d.component && !!d.category && !clash;
  const runTest = async () => { setBusy(true); setError(null); try { setTest(await gov.testSensor(full)); } catch (e) { setError(msg(e)); } finally { setBusy(false); } };
  const submit = async () => {
    setBusy(true); setError(null);
    try {
      const r = await gov.proposeSensor(full, reason);
      onDone(r.status === "pending" ? `Sensor ${id}: the ${isNew ? "new sensor" : "change"} waits for a second risk owner (request ${r.id}, on Approvals). Nothing is watched differently until then.`
        : `Sensor ${id} saved (you are the only risk owner, so it applied at once).`);
    } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };
  const sub = fw.categories.find((c) => c.id === d.category);
  return (
    <Modal open width={760} title={isNew ? "Add a sensor" : `Change sensor ${d.id}`} subtitle="A second risk owner approves it before it runs. Test it first: the test records nothing."
      onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button icon={FlaskConical} disabled={!ready || busy} onClick={() => void runTest()}>Test this rule</Button>
        <Button variant="primary" disabled={!ready || reason.trim().length < 5 || busy} onClick={() => void submit()}>Request approval</Button></>}>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="form-grid">
        <Field label="Name" hint="What it notices, in plain words." wide><input type="text" value={d.name} onChange={(e) => set({ name: e.target.value })} /></Field>
        {isNew && <Field label="Id" hint={clash ? "A sensor with this id exists already." : "Made from the name; you can change it."}><input type="text" className="mono-sm" value={id} onChange={(e) => set({ id: slug(e.target.value) })} /></Field>}
        <Field label="What it watches"><select value={d.kind} disabled={!isNew} onChange={(e) => set({ kind: e.target.value as SensorDef["kind"], source: "", rule: e.target.value === "measure" ? { op: "above", compare: "fixed", min_n: 0 } : { match: [], count: 1 } })}>
          <option value="event">An event in the audit log</option><option value="measure">A measurement</option></select></Field>
        <Field label={d.kind === "measure" ? "Measure" : "Event"} hint={m?.what ?? (ev ? `Fields: ${Object.keys(fields).join(", ")}` : undefined)} wide>
          <select value={d.source} disabled={!isNew} onChange={(e) => pickSource(e.target.value)}><option value="">Choose…</option>
            {(d.kind === "measure" ? cat.measures : cat.events).map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</select></Field>
        <Field label="Description" wide><input type="text" value={d.description} onChange={(e) => set({ description: e.target.value })} /></Field>
      </div>
      {d.source && d.kind === "measure" && m && <>
        <h3 className="section-label">When it trips</h3>
        <div className="form-grid">
          <Field label="Compare with"><select value={mr.compare} onChange={(e) => setRule({ compare: e.target.value, limit: undefined, factor: e.target.value === "fixed" ? undefined : 2, segment: e.target.value === "rest" ? m.segments[0] : undefined })}>
            <option value="fixed">a fixed limit</option>{m.baseline && <option value="previous">its previous period</option>}{m.segments.length > 0 && <option value="rest">the rest of the system, per {m.segments.join(" or ")}</option>}</select></Field>
          <Field label="Trips when the value is"><select value={mr.op} onChange={(e) => setRule({ op: e.target.value })}>{cat.measure_ops.map((o) => <option key={o} value={o}>{OP_WORDS[o]}</option>)}</select></Field>
          {mr.compare === "fixed" && <Field label="Limit" hint={m.unit === "share" ? "A share, in %. Or the key of a threshold (it then follows the threshold)." : "Or the key of a threshold."}><NumInput value={mr.limit} unit={m.unit} onChange={(v) => setRule({ limit: v })} /></Field>}
          {mr.compare !== "fixed" && <Field label={mr.compare === "rest" ? "How many times worse than the rest" : "How many times the previous period"}><NumInput value={mr.factor} onChange={(v) => setRule({ factor: v })} /></Field>}
          {mr.compare === "rest" && <Field label="Per"><select value={mr.segment} onChange={(e) => setRule({ segment: e.target.value })}>{m.segments.map((x) => <option key={x}>{x}</option>)}</select></Field>}
          <Field label="Minimum number of cases" hint="Fewer than this is noise, not a pattern."><NumInput value={mr.min_n} onChange={(v) => setRule({ min_n: v ?? 0 })} /></Field>
          {m.window && <Field label="Window (most recent cases)" hint="Empty: the measure's usual window."><NumInput value={mr.window} onChange={(v) => setRule({ window: v })} /></Field>}
        </div>
      </>}
      {d.source && d.kind === "event" && ev && <>
        <h3 className="section-label">Which entries count</h3>
        {er.match.map((c, i) => (
          <div key={i} className="cond-row">
            <select value={c.field} onChange={(e) => setRule({ match: er.match.map((x, j) => j === i ? { ...x, field: e.target.value } : x) })}>{Object.keys(fields).map((f) => <option key={f}>{f}</option>)}</select>
            <select value={c.op} onChange={(e) => setRule({ match: er.match.map((x, j) => j === i ? { ...x, op: e.target.value } : x) })}>
              {cat.event_ops.filter((o) => fields[c.field] === "number" || !["<", "<=", ">", ">="].includes(o)).filter((o) => fields[c.field] === "bool" ? ["is_true", "is_false"].includes(o) : true)
                .map((o) => <option key={o} value={o}>{OP_WORDS[o]}</option>)}</select>
            {!["is_true", "is_false"].includes(c.op) && <input type={fields[c.field] === "number" ? "number" : "text"} value={c.value ?? ""}
              onChange={(e) => setRule({ match: er.match.map((x, j) => j === i ? { ...x, value: fields[c.field] === "number" ? Number(e.target.value) : e.target.value } : x) })} />}
            <Button size="sm" icon={Trash2} onClick={() => setRule({ match: er.match.filter((_, j) => j !== i) })}>Remove</Button>
          </div>))}
        <Button size="sm" icon={Plus} onClick={() => { const f = Object.keys(fields).find((k) => k !== "actor") ?? "actor"; setRule({ match: [...er.match, { field: f, op: fields[f] === "bool" ? "is_true" : fields[f] === "number" ? "<" : "=", value: fields[f] === "bool" ? undefined : "" }] }); }}>Add a condition</Button>
        {!er.match.length && <p className="sub">No condition: every entry of this event counts.</p>}
        <div className="form-grid">
          <Field label="How many entries"><input type="number" min={1} max={100} value={er.count} onChange={(e) => setRule({ count: Number(e.target.value), within_minutes: Number(e.target.value) > 1 ? er.within_minutes ?? 10 : undefined })} /></Field>
          {er.count > 1 && <Field label="Within (minutes)"><input type="number" min={1} value={er.within_minutes ?? 10} onChange={(e) => setRule({ within_minutes: Number(e.target.value) })} /></Field>}
          <Field label="Counted per"><select value={er.group_by ?? ""} onChange={(e) => setRule({ group_by: e.target.value || undefined })}><option value="">the whole system</option>
            {Object.keys(fields).map((f) => <option key={f} value={f}>same {f}</option>)}</select></Field>
        </div>
      </>}
      <h3 className="section-label">Where it sits and what a trip does</h3>
      <div className="form-grid">
        <Field label="Kind of risk (A.R.I.S.E.)" hint={sub?.question}><select value={d.category} onChange={(e) => set({ category: e.target.value, subcategory: null })}><option value="">Choose…</option>
          {fw.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Sub-category"><select value={d.subcategory ?? ""} onChange={(e) => set({ subcategory: e.target.value || null })}><option value="">(none)</option>
          {(sub?.subcategories ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
        <Field label="Component"><select value={d.component} onChange={(e) => set({ component: e.target.value })}><option value="">Choose…</option>
          {fw.components.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Severity of a signal"><select value={d.severity} onChange={(e) => set({ severity: e.target.value as SensorDef["severity"] })}>{SEVERITIES.map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="On a trip" wide><select value={d.action} onChange={(e) => set({ action: e.target.value as SensorDef["action"] })}>
          <option value="signal">Raise a risk signal for the risk owners</option><option value="incident">Raise a signal and open an incident</option></select></Field>
      </div>
      {d.source && <Notice tone="info"><strong>In plain words:</strong> raise a {d.severity} {catName(fw, d.category) || "…"} signal in {compName(fw, d.component) || "…"} when {lc(ruleText(d, cat))}.</Notice>}
      {test && <Notice tone={test.would_raise.length ? "warning" : "success"}>
        <strong>Test ({test.period}):</strong> {test.text}. {test.would_raise.length ? <>It would raise {test.would_raise.length} signal(s): {test.would_raise.map((w) => w.summary).join("; ")}</> : "It would raise nothing."}</Notice>}
      <Field label="Why this sensor is needed, or why it changes" hint="At least 5 characters; the second risk owner reads it, and it goes in the decision log." wide>
        <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </Modal>
  );
}

/* ---------------------------------------------------------------------------------------------- Risk framework */

export function RiskFrameworkView({ me }: { me: User }) {
  const l = useFramework();
  const risks = useLoad(gov.risks);
  const sens = useLoad(gov.sensors);
  const [edit, setEdit] = useState<FrameworkBody | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const fw = l.fw;
  const mayEdit = can(me, "risk_manage");
  const used = (k: "category" | "component", id: string) => ({
    risks: (risks.data ?? []).filter((r) => r.status !== "closed" && r[k] === id).length,
    sensors: (sens.data?.sensors ?? []).filter((s) => s[k] === id).length });
  const subUsed = (cat: string, id: string) => (risks.data ?? []).some((r) => r.status !== "closed" && r.category === cat && r.subcategory === id)
    || (sens.data?.sensors ?? []).some((s) => s.category === cat && s.subcategory === id);
  const start = () => {
    if (!fw) return;
    setError(null); setReason("");
    setEdit(JSON.parse(JSON.stringify({ categories: fw.categories, components: fw.components, likelihood: fw.likelihood, severity: fw.severity, appetite: fw.appetite })));
  };
  const submit = async () => {
    if (!edit) return;
    setError(null);
    try {
      const r = await gov.proposeFramework(edit, reason);
      setDone(r.status === "pending" ? `The change waits for a second risk owner (request ${r.id}, on Approvals). The framework stays at version ${fw?.version} until then.` : "The framework was changed.");
      setEdit(null); l.reload();
    } catch (e) { setError(msg(e)); }
  };
  return (
    <>
      <PageHeader title="Risk framework" subtitle={<>How EnviroSense classifies and scores risk: the <strong>A.R.I.S.E.</strong> kinds of risk (Algorithm, Regulatory, Infrastructure, Security, Ethical) and their sub-categories, the components a risk can live in, the 1 to 5 scales and the risk appetite. It lists no risks: the sensors find them and people decide. Every sensor and every risk points at it. A change is a request a second risk owner approves, and every version is kept.</>}
        actions={mayEdit && fw && !l.data?.pending ? <Button variant="primary" onClick={start}>Propose a change</Button> : undefined} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={l} />
      {l.data?.pending && <Notice tone="warning">A change by {l.data.pending.requested_by} waits for a second risk owner (request {l.data.pending.id}): {l.data.pending.reason}</Notice>}
      {fw && <>
        <p className="hint">Version {fw.version}, {fw.set_by === "migration" ? "from the initial setup" : `proposed by ${fw.set_by}, ${fw.decision_ref}`} ({fw.set_utc} UTC).</p>
        <Card title="Kinds of risk (A.R.I.S.E.)" subtitle="From the AI Risk lectures. Over-reliance, the hidden risk, sits under both Algorithm and Ethical so it is never missed.">
          <div className="arise-grid">{fw.categories.map((c) => { const u = used("category", c.id); return (
            <div key={c.id} className="arise-card"><h4>{c.name}</h4><p className="sub">{c.question}</p>
              <div className="chips">{c.subcategories.map((x) => <Badge key={x.id}>{x.name}</Badge>)}</div>
              <p className="sub">{u.risks} open risk(s), {u.sensors} sensor(s)</p></div>); })}</div>
        </Card>
        <Card title="Components" subtitle="Where a risk can live. Each sensor and each risk names one.">
          <div className="chips">{fw.components.map((c) => { const u = used("component", c.id); return <Badge key={c.id} tone={u.sensors ? "blue" : "neutral"}>{c.name} · {u.sensors} sensor(s), {u.risks} risk(s)</Badge>; })}</div>
        </Card>
        <div className="two-col">
          {(["likelihood", "severity"] as const).map((k) => <Card key={k} title={k === "likelihood" ? "Likelihood: how often" : "Severity: how bad"}>
            <table className="data compact"><tbody>{fw[k].map((x) => <tr key={x.level}><td className="num"><strong>{x.level}</strong></td><td><strong>{x.name}</strong></td><td className="sub">{x.meaning}</td></tr>)}</tbody></table></Card>)}
        </div>
        <Card title="Risk appetite: what each score requires" subtitle="Score = likelihood × severity. The application enforces it: a risk in a band that may not be accepted cannot be accepted.">
          <table className="data compact"><thead><tr><th>Band</th><th>Score</th><th>Required</th><th>May be accepted</th></tr></thead>
            <tbody>{[...fw.appetite].sort((a, b) => b.min - a.min).map((b) => <tr key={b.band}><td><Badge tone={BAND_TONE[bandOf(fw, b.min).level]}>{b.name}</Badge></td><td>{b.min} to {b.max}</td>
              <td>{b.requires}{b.act_within_days ? <span className="sub"> (within {b.act_within_days} days)</span> : null}</td><td>{b.may_accept ? "yes, with a second risk owner" : "no"}</td></tr>)}</tbody></table>
        </Card>
        <Card title="Versions" flush><table className="data compact"><thead><tr><th>Version</th><th>Set by</th><th>Decision</th><th>Reason</th><th>When (UTC)</th></tr></thead>
          <tbody>{(l.data?.history ?? []).map((h) => <tr key={h.version}><td className="num">{h.version}</td><td>{h.set_by === "migration" ? "Initial setup" : h.set_by}</td><td>{h.decision_ref}</td>
            <td className="sub">{h.reason}</td><td className="nowrap sub">{h.set_utc}</td></tr>)}</tbody></table></Card>
      </>}
      {edit && <Modal open width={860} title="Propose a change to the risk framework" subtitle={`From version ${fw?.version}. A second risk owner approves it; anything a sensor or an open risk uses cannot be removed.`}
        onClose={() => setEdit(null)} footer={<><Button onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" disabled={reason.trim().length < 5} onClick={() => void submit()}>Request approval</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <h3 className="section-label">Kinds of risk and sub-categories</h3>
        {edit.categories.map((c, ci) => (
          <div key={c.id} className="fw-edit">
            <div className="form-grid"><Field label={`${c.id}: name`}><input type="text" value={c.name} onChange={(e) => { const n = { ...edit }; n.categories[ci].name = e.target.value; setEdit({ ...n }); }} /></Field>
              <Field label="The question it asks" wide><input type="text" value={c.question} onChange={(e) => { const n = { ...edit }; n.categories[ci].question = e.target.value; setEdit({ ...n }); }} /></Field></div>
            <div className="chips">{c.subcategories.map((x, si) => <span key={x.id} className="chip-edit">
              <input type="text" value={x.name} onChange={(e) => { const n = { ...edit }; n.categories[ci].subcategories[si].name = e.target.value; setEdit({ ...n }); }} />
              {!subUsed(c.id, x.id) && <button type="button" aria-label={`Remove ${x.name}`} onClick={() => { const n = { ...edit }; n.categories[ci].subcategories.splice(si, 1); setEdit({ ...n }); }}><X size={12} /></button>}</span>)}
              <Button size="sm" icon={Plus} onClick={() => { const name = window.prompt(`New sub-category of ${c.name}`); if (!name) return; const n = { ...edit };
                n.categories[ci].subcategories.push({ id: slug(name), name }); setEdit({ ...n }); }}>Sub-category</Button></div>
          </div>))}
        <Button size="sm" icon={Plus} onClick={() => { const name = window.prompt("Name of the new kind of risk"); if (!name) return;
          setEdit({ ...edit, categories: [...edit.categories, { id: slug(name), name, question: "", subcategories: [{ id: "general", name: "General" }] }] }); }}>Kind of risk</Button>
        <h3 className="section-label">Components</h3>
        <div className="chips">{edit.components.map((c, i) => <span key={c.id} className="chip-edit"><input type="text" value={c.name} onChange={(e) => { const n = { ...edit }; n.components[i].name = e.target.value; setEdit({ ...n }); }} />
          {!used("component", c.id).sensors && !used("component", c.id).risks && <button type="button" aria-label={`Remove ${c.name}`} onClick={() => setEdit({ ...edit, components: edit.components.filter((_, j) => j !== i) })}><X size={12} /></button>}</span>)}
          <Button size="sm" icon={Plus} onClick={() => { const name = window.prompt("Name of the new component"); if (!name) return; setEdit({ ...edit, components: [...edit.components, { id: slug(name), name }] }); }}>Component</Button></div>
        <h3 className="section-label">Scales</h3>
        <div className="two-col">{(["likelihood", "severity"] as const).map((k) => <table key={k} className="data compact"><thead><tr><th>{k}</th><th>Name</th><th>Meaning</th></tr></thead><tbody>
          {edit[k].map((x, i) => <tr key={x.level}><td className="num">{x.level}</td><td><input type="text" value={x.name} onChange={(e) => { const n = { ...edit }; n[k][i].name = e.target.value; setEdit({ ...n }); }} /></td>
            <td><input type="text" value={x.meaning} onChange={(e) => { const n = { ...edit }; n[k][i].meaning = e.target.value; setEdit({ ...n }); }} /></td></tr>)}</tbody></table>)}</div>
        <h3 className="section-label">Appetite bands (they must cover 1 to 25 without gaps)</h3>
        <table className="data compact"><thead><tr><th>Band</th><th>From</th><th>To</th><th>Required</th><th>May be accepted</th><th>Act within days</th></tr></thead><tbody>
          {edit.appetite.map((b, i) => <tr key={b.band}><td><input type="text" value={b.name} onChange={(e) => { const n = { ...edit }; n.appetite[i].name = e.target.value; setEdit({ ...n }); }} /></td>
            <td><input type="number" min={1} max={25} value={b.min} onChange={(e) => { const n = { ...edit }; n.appetite[i].min = Number(e.target.value); setEdit({ ...n }); }} /></td>
            <td><input type="number" min={1} max={25} value={b.max} onChange={(e) => { const n = { ...edit }; n.appetite[i].max = Number(e.target.value); setEdit({ ...n }); }} /></td>
            <td><input type="text" value={b.requires} onChange={(e) => { const n = { ...edit }; n.appetite[i].requires = e.target.value; setEdit({ ...n }); }} /></td>
            <td><input type="checkbox" checked={b.may_accept} onChange={(e) => { const n = { ...edit }; n.appetite[i].may_accept = e.target.checked; setEdit({ ...n }); }} /></td>
            <td><input type="number" min={0} value={b.act_within_days ?? ""} onChange={(e) => { const n = { ...edit }; n.appetite[i].act_within_days = e.target.value === "" ? null : Number(e.target.value); setEdit({ ...n }); }} /></td></tr>)}</tbody></table>
        <Field label="Why the framework changes" hint="At least 5 characters; the second risk owner reads it, and it goes in the decision log." wide>
          <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>}
    </>
  );
}

// ---- risk triage ----------------------------------------------------------------------------------------------------

const OUTCOME_TEXT: Record<ProposalKind, string> = { new_risk: "Add a new risk", new_cause: "Add a cause to an existing risk", rescore: "Re-score an existing risk",
  not_a_risk: "Not a risk" };
const REACH_TEXT: Record<string, string> = { nobody: "nobody", analyst: "an analyst (caught in review)", officer: "an approving officer", responders: "responders",
  people: "the people affected" };
const SOURCE_TEXT: Record<string, string> = { agent: "Risk identifier (AI agent)", signal: "a person, from signals", person: "a person", process: "the system (incidents)" };

function headline(p: TriageItem): string {
  const k = p.kind;
  return k === "new_risk" ? "New risk" : k === "new_cause" ? `New cause of ${p.risk_id}` : k === "rescore" ? `New score for ${p.risk_id}` : "Not a risk";
}

/** The Risk triage queue: every proposal (from the risk identifier agent, from signals, from people or from the system) as a qualification card that
 *  asks the same questions every time; a risk owner chooses one of four outcomes, or sends it back. Nothing enters the register any other way. */
export function Triage({ me }: { me: User }) {
  const q = useLoad(gov.triage);
  const { fw } = useFramework();
  const risks = useLoad(gov.risks);
  const [d, setD] = useState<TriageItem | null>(null);
  const [outcome, setOutcome] = useState<ProposalKind>("new_risk");
  const [f, setF] = useState({ risk: "", cause: "", owner: "", likelihood: 3, severity: 3, risk_id: "", category: "", subcategory: "", component: "" });
  const [note, setNote] = useState("");
  const [comp, setComp] = useState("");
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const mayAct = can(me, "risk_manage");
  const pend = q.data?.pending ?? [];
  const open = (p: TriageItem) => {
    const c = p.card ?? {}, pr = p.proposal as Record<string, unknown>;
    const s = c.assessor ?? c.suggested;
    setError(null); setNote(""); setOutcome(p.kind); setD(p);
    setF({ risk: String(pr.risk ?? c.statement ?? ""), cause: String(pr.cause ?? (p.kind === "new_cause" ? c.statement ?? "" : "")), owner: String(pr.owner ?? ""),
      likelihood: Number(pr.likelihood ?? s?.likelihood ?? 3), severity: Number(pr.severity ?? s?.severity ?? 3), risk_id: p.risk_id ?? "",
      category: String(p.category ?? ""), subcategory: String(c.subcategory ?? pr.subcategory ?? ""), component: String(p.component ?? "") });
  };
  const decide = async (accept: boolean) => {
    if (!d) return;
    setError(null);
    const fields: Record<string, unknown> = outcome === "new_risk" ? { risk: f.risk, cause: f.cause, owner: f.owner, likelihood: f.likelihood, severity: f.severity,
      category: f.category, subcategory: f.subcategory || null, component: f.component }
      : outcome === "rescore" ? { risk_id: f.risk_id, likelihood: f.likelihood, severity: f.severity } : outcome === "new_cause" ? { risk_id: f.risk_id, cause: f.cause } : {};
    try {
      const r = await gov.triageDecide(d.id, { accept, outcome: accept ? outcome : undefined, note, fields });
      setDone(accept ? `Proposal #${d.id}: ${OUTCOME_TEXT[r.outcome as ProposalKind].toLowerCase()}${r.risk ? ` (${r.risk.id})` : ""}.` : `Proposal #${d.id} sent back; its signals are open again.`);
      setD(null); q.reload(); risks.reload();
    } catch (e) { setError(msg(e)); }
  };
  const review = useLoad(() => agents.registerReview("initial"));
  const start = async (what: "identify" | "scan" | "review") => {
    setBusy(true); setError(null);
    try {
      const r = what === "identify" ? await agents.identify() : what === "review" ? await agents.reviewRegister("initial") : await agents.scan(comp);
      if (what === "review") review.reload();
      setDone(`The risk identifier started (agent run ${r.id}). Its proposals appear here when its checks pass.`);
      openAgentRun(r.id);
    } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  };
  const score = f.likelihood * f.severity, band = bandOf(fw, score);
  const regRisks = risks.data ?? [];
  return (
    <>
      <PageHeader title="Risk triage" subtitle={<>Every proposed risk waits here as a <strong>qualification card</strong>: the same questions every time, so two owners judge alike. Proposals come from the <strong>risk identifier agent</strong> (from signals, a component scan or an approved change), from signals a person turned into a proposal, and from the system. A risk owner chooses one of four outcomes or sends it back; nothing enters the register otherwise.</>} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      {error && !d && <Notice tone="error">{error}</Notice>}
      <div className="kpis">
        <Kpi label="Waiting for a decision" value={String(pend.length)} tone={pend.length ? "amber" : "green"} />
        <Kpi label="From the risk identifier" value={String(pend.filter((p) => p.source === "agent").length)} sub="AI-drafted, numbers checked" />
        <Kpi label="Decided" value={String(q.data?.decided.length ?? 0)} sub="most recent 30" />
      </div>
      <Gains />
      {mayAct && <Card title="Ask the risk identifier" subtitle="It also starts by itself on new signals and after approved changes, as its configuration on the Agents page says. Only its approved version runs.">
        <div className="row gap wrap">
          <Button icon={Activity} disabled={busy} onClick={() => void start("identify")}>Find risks in the open signals</Button>
          <span className="sub">or scan one component against every A.R.I.S.E. kind:</span>
          <select value={comp} onChange={(e) => setComp(e.target.value)}><option value="">Choose a component…</option>
            {(fw?.components ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <Button disabled={busy || !comp} onClick={() => void start("scan")}>Scan</Button>
        </div>
        {review.data && <div className="row gap wrap" style={{ marginTop: 10 }}>
          <Button icon={RefreshCw} disabled={busy || !review.data.next.length} onClick={() => void start("review")}>
            {review.data.next.length ? `Review the initial risks against the evidence (${review.data.next.join(", ")})` : "Every initial risk was reviewed"}</Button>
          <span className="sub">{Object.keys(review.data.reviewed).length} of the {review.data.total} hand-written initial risks reviewed against the evidence in the last {review.data.days} days.
            A risk that holds gets nothing; one the evidence no longer supports gets a re-score proposal here.</span>
        </div>}
      </Card>}
      {q.loading ? <Loading l={q} /> : !pend.length ? <Card><Empty icon={ListChecks} title="Nothing to triage">Proposals appear here when the risk identifier drafts them, or when someone turns signals into a proposal.</Empty></Card>
        : pend.map((p) => {
          const c = p.card ?? {};
          return (
            <Card key={p.id} title={<span className="row gap"><strong>#{p.id}</strong> {headline(p)} {p.category && <Arise fw={fw} cat={p.category} sub={c.subcategory} />}
              {p.component && <span className="sub">in {compName(fw, p.component)}</span>}</span>}
              subtitle={<>From {SOURCE_TEXT[p.source] ?? p.source}{p.run_id ? <> · <button className="link" onClick={() => openAgentRun(p.run_id as number)}>agent run {p.run_id}</button></> : null} · {p.at_utc} UTC</>}
              actions={!mayAct ? undefined : p.proposed_by === me.username ? <span className="sub">You filed this: another risk owner decides it</span>
                : <Button variant="primary" onClick={() => open(p)}>Decide</Button>}>
              <ol className="qcard">
                <li><strong>The risk:</strong> {c.statement || String((p.proposal as Record<string, unknown>).risk ?? p.risk_text ?? "–")}</li>
                <li><strong>Evidence:</strong> {c.evidence || p.evidence}
                  {p.signals.length > 0 && <ul className="sig-list">{p.signals.map((g) => <li key={g.id}><Badge tone={SEV_TONE[g.severity] ?? "neutral"}>{g.severity}</Badge> signal #{g.id} {g.sensor_name}: {g.summary}</li>)}</ul>}</li>
                <li><strong>Beyond normal variation?</strong> {c.beyond_normal || "–"}</li>
                <li><strong>Whom would the harm reach?</strong> {c.reaches ? REACH_TEXT[c.reaches] : "–"}</li>
                <li><strong>Already covered?</strong> {p.covered.length ? p.covered.map((r) => <span key={r.id} className="chip" title={r.risk}>{r.id}{r.named ? " (named)" : ""} · score {r.score}</span>) : "nothing in the register of this kind and component"}</li>
                <li><strong>Suggested score:</strong> {p.score != null ? <>{p.score} <Badge tone={BAND_TONE[bandOf(fw, p.score).level]}>{bandOf(fw, p.score).b?.name}</Badge></> : "–"}
                  {c.assessor && <span className="sub"> Risk assessor: likelihood {c.assessor.likelihood} × severity {c.assessor.severity}. {c.assessor.reason}</span>}
                  {c.suggested && <span className="sub"> Identifier: {c.suggested.likelihood} × {c.suggested.severity}. {c.suggested.reason}</span>}</li>
                {(c.links ?? []).length > 0 && <li><strong>Linked risks:</strong> {(c.links ?? []).map((l) => <span key={l} className="chip" title={(c.link_reasons ?? []).find((x) => x.risk_id === l)?.why}>{l}</span>)}</li>}
              </ol>
            </Card>);
        })}
      {(q.data?.decided.length ?? 0) > 0 && <Card title="Recently decided">
        <table className="data compact"><thead><tr><th>#</th><th>Proposed</th><th>Outcome</th><th>Risk</th><th>From</th><th>Decided by</th><th>When</th><th>Note</th></tr></thead>
          <tbody>{q.data!.decided.map((x) => <tr key={x.id}><td>{x.id}</td><td>{x.kind.replace(/_/g, " ")}</td>
            <td>{x.state === "rejected" ? <Badge tone="amber">sent back</Badge> : <Badge tone={x.outcome === "not_a_risk" ? "neutral" : "green"}>{OUTCOME_TEXT[(x.outcome ?? x.kind) as ProposalKind]}</Badge>}</td>
            <td>{x.result_risk ?? x.risk_id ?? "–"}</td><td>{SOURCE_TEXT[x.source] ?? x.source}</td><td>{x.decided_by}</td><td className="nowrap">{x.decided_utc}</td><td>{x.note ?? ""}</td></tr>)}</tbody></table>
      </Card>}
      <Modal open={!!d} onClose={() => setD(null)} width={720} title={d ? `Decide proposal #${d.id}` : ""}
        subtitle="Choose what this is. The register changes only through this decision; lowering a score or accepting a risk still needs a second risk owner."
        footer={<><Button onClick={() => setD(null)}>Cancel</Button><Button onClick={() => void decide(false)} disabled={note.trim().length < 5}>Send back</Button>
          <Button variant="primary" onClick={() => void decide(true)}>Decide</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <div className="pick-list">{(Object.keys(OUTCOME_TEXT) as ProposalKind[]).map((k) => (
          <label key={k} className="pick"><input type="radio" name="outcome" checked={outcome === k} onChange={() => setOutcome(k)} />
            <span>{OUTCOME_TEXT[k]}{d?.kind === k ? <span className="sub"> (proposed)</span> : null}</span></label>))}</div>
        {outcome === "new_risk" && <>
          <Field label="The risk" hint="Because of [cause], [event] may happen, leading to [harm]." wide><textarea rows={2} value={f.risk} onChange={(e) => setF({ ...f, risk: e.target.value })} /></Field>
          <Field label="Cause" wide><textarea rows={2} value={f.cause} onChange={(e) => setF({ ...f, cause: e.target.value })} /></Field>
          <div className="row gap wrap">
            <Field label="Kind (A.R.I.S.E.)"><select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value, subcategory: "" })}>
              {(fw?.categories ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Sub-category"><select value={f.subcategory} onChange={(e) => setF({ ...f, subcategory: e.target.value })}><option value="">–</option>
              {(fw?.categories.find((c) => c.id === f.category)?.subcategories ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            <Field label="Component"><select value={f.component} onChange={(e) => setF({ ...f, component: e.target.value })}>
              {(fw?.components ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Owner"><input value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} placeholder="who owns this risk" /></Field>
          </div>
        </>}
        {(outcome === "rescore" || outcome === "new_cause") && <Field label="Existing risk" wide><select value={f.risk_id} onChange={(e) => setF({ ...f, risk_id: e.target.value })}>
          <option value="">Choose…</option>{regRisks.map((r: Risk) => <option key={r.id} value={r.id}>{r.id}: {r.risk.slice(0, 90)}</option>)}</select></Field>}
        {outcome === "new_cause" && <Field label="The new cause" wide><textarea rows={2} value={f.cause} onChange={(e) => setF({ ...f, cause: e.target.value })} /></Field>}
        {(outcome === "new_risk" || outcome === "rescore") && <div className="row gap wrap">
          <Field label="Likelihood"><select value={f.likelihood} onChange={(e) => setF({ ...f, likelihood: Number(e.target.value) })}>
            {(fw?.likelihood ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}: {x.meaning}</option>)}</select></Field>
          <Field label="Severity"><select value={f.severity} onChange={(e) => setF({ ...f, severity: Number(e.target.value) })}>
            {(fw?.severity ?? []).map((x) => <option key={x.level} value={x.level}>{x.level} {x.name}: {x.meaning}</option>)}</select></Field>
          <div className="sub">Score {score} <Badge tone={BAND_TONE[band.level]}>{band.b?.name}</Badge> {band.b?.requires}</div>
        </div>}
        <Field label={outcome === "not_a_risk" ? "Why it is not a risk (required)" : "Note (required to send back)"} wide>
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

// ---- policies (governance as a service) -----------------------------------------------------------------------------

const MODE_TONE: Record<PolicyMode, "red" | "amber" | "blue" | "violet"> = { block: "red", warn: "amber", cosign: "blue", notify: "violet" };
const MODE_TEXT: Record<PolicyMode, string> = { block: "Block", warn: "Warn", cosign: "Co-sign", notify: "Notify" };
const MODE_HELP: Record<PolicyMode, string> = { block: "Coercive: the action is refused while the condition holds.",
  warn: "Normative: the action goes ahead; the warning travels with it and is recorded.",
  cosign: "Adaptive: an independent person co-signs before the second approver may decide.",
  notify: "Informative: the action goes ahead and the holders of the named permission are told (inbox and email)." };
const OUTCOME_TONE: Record<string, "red" | "amber" | "blue" | "violet"> = { blocked: "red", warned: "amber", cosign_required: "blue", notified: "violet" };
const COND: Record<string, PolicyBody["condition"]> = {
  risk: { risk: { category: null, component: null, min_band: "high", names_subject: false, statuses: ["open"] } },
  trust: { trust: { below: 0.6, min_runs: 5 } },
  behaviour: { behaviour: { metric: "fast_approvals", seconds: 30, share_above: 0.6, min_n: 5, days: 30 } } };
const EMPTY_POLICY: PolicyBody = { name: "", point: "approval:model_approval", mode: "warn", message: "", enabled: true, endorse_permission: null,
  condition: { risk: { category: null, component: null, min_band: "high", names_subject: false, statuses: ["open"] } } };

function conditionText(p: PolicyBody, fw: RiskFramework | null): string {
  const r = p.condition.risk, t = p.condition.trust, v = p.condition.behaviour;
  const where = p.match?.path ? ` (${p.match.method ?? "*"} ${p.match.path})` : p.match?.tool ? ` (tools matching ${p.match.tool})` : "";
  if (t) return `the agent's trust score is below ${t.below} over at least ${t.min_runs} runs`;
  if (v) return `more than ${Math.round(v.share_above * 100)}% of the deciding person's approvals in the last ${v.days} days (at least ${v.min_n}) were decided within ${v.seconds} seconds of being filed`;
  if (r && where) return `${where.trim()}: ` + riskText(r, fw);
  if (!r) return "–";
  return riskText(r, fw);
}

function riskText(r: NonNullable<PolicyBody["condition"]["risk"]>, fw: RiskFramework | null): string {
  const band = fw?.appetite.find((b) => b.band === r.min_band)?.name ?? r.min_band;
  return `a live (${r.statuses.join(" or ")}) ${r.category ? catName(fw, r.category) : "any kind of"} risk ${r.component ? `in ${compName(fw, r.component)} ` : ""}of band ${band} or above${r.names_subject ? " whose text names the subject" : ""}`;
}

/** Policies: what the application does when a live risk matches, at each decision point. Versioned; a change needs a second risk owner. */
export function Policies({ me }: { me: User }) {
  const q = useLoad(gov.policies);
  const { fw } = useFramework();
  const [ed, setEd] = useState<{ id: string | null; body: PolicyBody } | null>(null);
  const [reason, setReason] = useState("");
  const [check, setCheck] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null), [done, setDone] = useState<string | null>(null);
  const mayAct = can(me, "risk_manage");
  const d = q.data;
  const open = (p: Policy | null) => {
    setError(null); setCheck(null); setReason("");
    setEd(p ? { id: p.id, body: { name: p.name, point: p.point, mode: p.mode, message: p.message, enabled: p.enabled, endorse_permission: p.endorse_permission ?? null,
      notify_permission: p.notify_permission ?? null, match: p.match ?? null, condition: p.condition } }
      : { id: null, body: structuredClone(EMPTY_POLICY) });
  };
  const setB = (b: Partial<PolicyBody>) => setEd((e) => e && { ...e, body: { ...e.body, ...b } });
  const setR = (r: Partial<NonNullable<PolicyBody["condition"]["risk"]>>) => setEd((e) => e && e.body.condition.risk ? { ...e, body: { ...e.body, condition: { risk: { ...e.body.condition.risk, ...r } } } } : e);
  const save = async () => {
    if (!ed) return;
    setError(null);
    try { const r = await gov.proposePolicy(ed.id, ed.body, reason); setDone(r.status === "pending" ? `Request ${r.id} filed: a second risk owner approves it on Approvals.` : "Policy saved."); setEd(null); q.reload(); }
    catch (e) { setError(msg(e)); }
  };
  const test = async () => { if (!ed) return; setError(null); try { setCheck((await gov.checkPolicy(ed.body)).summary); } catch (e) { setError(msg(e)); } };
  const b = ed?.body;
  return (
    <>
      <PageHeader title="Policies" subtitle={<>What EnviroSense does when a live risk (or an agent's trust score, or an approver's behaviour) matches, at each decision point, from approvals and exports to any page or action and any agent tool: <strong>block</strong> the action, let it through with a <strong>warning</strong> that travels with it, ask for an independent <strong>co-signature</strong>, or <strong>notify</strong> the people who should know. Policies are versioned settings, not code: a change needs a second risk owner, and every time a policy acts it is recorded below and in the audit log.</>}
        actions={mayAct ? <Button variant="primary" icon={Plus} onClick={() => open(null)}>Add policy</Button> : undefined} />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      {error && !ed && <Notice tone="error">{error}</Notice>}
      {q.loading || !d ? <Loading l={q} /> : <>
        <div className="kpis">
          <Kpi label="Policies on" value={String(d.policies.filter((p) => p.enabled).length)} sub={`of ${d.policies.length}`} />
          <Kpi label="Blocked (30 days)" value={String(d.hits.filter((h) => h.outcome === "blocked").length)} tone={d.hits.some((h) => h.outcome === "blocked") ? "red" : "green"} />
          <Kpi label="Warnings (30 days)" value={String(d.hits.filter((h) => h.outcome === "warned").length)} />
          <Kpi label="Co-signatures asked" value={String(d.hits.filter((h) => h.outcome === "cosign_required").length)} />
          <Kpi label="Notices sent" value={String(d.hits.filter((h) => h.outcome === "notified").length)} />
        </div>
        {d.policies.map((p) => (
          <Card key={p.id} title={<span className="row gap"><Badge tone={MODE_TONE[p.mode]}>{MODE_TEXT[p.mode]}</Badge> {p.name} {!p.enabled && <Badge>off</Badge>}</span>}
            subtitle={<>At: {d.points[p.point] ?? p.point} · version {p.version}, {p.set_by === "migration" ? "initial setting" : `set by ${p.set_by}`}{p.approved_by ? `, approved by ${p.approved_by}` : ""} on {p.set_at}</>}
            actions={mayAct ? (p.pending ? <span className="sub">Change waiting (request {p.pending})</span> : <Button onClick={() => open(p)}>Change</Button>) : undefined}>
            <p><strong>When</strong> {conditionText(p, fw)}{p.mode === "cosign" && p.endorse_permission ? <>, a holder of the <strong>{p.endorse_permission}</strong> permission co-signs</> : null}
              {p.mode === "notify" && p.notify_permission ? <>, the holders of the <strong>{p.notify_permission}</strong> permission are told</> : null}.</p>
            <p className="sub">{MODE_HELP[p.mode]} Message template: “{p.message}”</p>
            <p className="sub">Acted {p.hits_30d} time(s) in the last 30 days.</p>
          </Card>))}
        <Card title="Agent trust scores" subtitle="0.6 × share of runs that passed every check + 0.4 × share of outputs people kept, minus 0.1 per refused tool call, over each agent's last 30 runs in real use. Used by the agent-autonomy policy.">
          <table className="data compact"><thead><tr><th>Agent</th><th>Score</th><th>Runs</th><th>Passed checks</th><th>Kept by people</th><th>Refused calls</th></tr></thead>
            <tbody>{d.trust.map((t) => <tr key={t.agent}><td>{t.agent.replace(/_/g, " ")}</td><td>{t.score == null ? "–" : t.score.toFixed(2)}</td><td>{t.runs}</td>
              <td>{t.passed == null ? "–" : `${Math.round(t.passed * 100)}%`}</td><td>{t.accepted == null ? "–" : `${Math.round(t.accepted * 100)}%`}</td><td>{t.refused}</td></tr>)}</tbody></table>
        </Card>
        <Card title="When policies acted">
          {!d.hits.length ? <Empty icon={ListChecks} title="No policy has acted yet">Each block, warning and co-signature request appears here with the risks behind it.</Empty>
            : <div className="table-wrap"><table className="data compact"><thead><tr><th>When</th><th>Policy</th><th>Outcome</th><th>At</th><th>Subject</th><th>Risks</th><th>By</th></tr></thead>
              <tbody>{d.hits.map((h) => <tr key={h.id}><td className="nowrap">{h.at_utc}</td><td>{d.policies.find((p) => p.id === h.policy_id)?.name ?? h.policy_id} <span className="sub">v{h.policy_version}</span></td>
                <td><Badge tone={OUTCOME_TONE[h.outcome]}>{h.outcome.replace("_", " ")}</Badge></td><td>{d.points[h.point] ?? h.point}</td><td className="mono-sm">{h.subject}</td>
                <td>{h.risks.join(", ") || "–"}</td><td>{h.actor}</td></tr>)}</tbody></table></div>}
        </Card>
      </>}
      <Modal open={!!ed} onClose={() => setEd(null)} width={720} title={ed?.id ? "Change policy" : "Add a policy"}
        subtitle="The policy takes effect when a second risk owner approves the request."
        footer={<><Button onClick={() => setEd(null)}>Cancel</Button><Button onClick={() => void test()}>What would it act on now?</Button>
          <Button variant="primary" disabled={reason.trim().length < 10} onClick={() => void save()}>Request approval</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {check && <Notice tone="info">{check}</Notice>}
        {b && d && <>
          <Field label="Name" wide><input value={b.name} onChange={(e) => setB({ name: e.target.value })} /></Field>
          <div className="row gap wrap">
            <Field label="Decision point"><select value={b.point} onChange={(e) => { const pt = e.target.value; setB({ point: pt,
              match: pt === "route" ? { method: "POST", path: "^/api/uploads$" } : pt === "agent_tool" ? { tool: "^review_behaviour$" } : null,
              ...(pt === "agent_autonomy" ? { condition: COND.trust, mode: "block" as PolicyMode } : !pt.startsWith("approval:") && b.condition.behaviour ? { condition: COND.risk } : b.condition.trust ? { condition: COND.risk } : {}),
              ...(b.mode === "cosign" && !pt.startsWith("approval:") ? { mode: "warn" as PolicyMode, endorse_permission: null } : {}) }); }}>
              {Object.entries(d.points).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></Field>
            <Field label="Mode"><select value={b.mode} onChange={(e) => setB({ mode: e.target.value as PolicyMode, endorse_permission: e.target.value === "cosign" ? (b.endorse_permission || "audit") : null,
              notify_permission: e.target.value === "notify" ? (b.notify_permission || "risk_manage") : null })}>
              {(Object.keys(MODE_TEXT) as PolicyMode[]).filter((m) => m !== "cosign" || b.point.startsWith("approval:")).map((m) => <option key={m} value={m}>{MODE_TEXT[m]}</option>)}</select></Field>
            {b.mode === "notify" && <Field label="Tell the holders of"><select value={b.notify_permission ?? "risk_manage"} onChange={(e) => setB({ notify_permission: e.target.value })}>
              {d.permissions.map((x) => <option key={x}>{x}</option>)}</select></Field>}
            {b.mode === "cosign" && <Field label="Co-signer holds"><select value={b.endorse_permission ?? "audit"} onChange={(e) => setB({ endorse_permission: e.target.value })}>
              {d.permissions.map((x) => <option key={x}>{x}</option>)}</select></Field>}
            <Field label="On"><select value={b.enabled ? "on" : "off"} onChange={(e) => setB({ enabled: e.target.value === "on" })}><option value="on">on</option><option value="off">off</option></select></Field>
          </div>
          <p className="sub">{MODE_HELP[b.mode]}</p>
          {b.point === "route" && <div className="row gap wrap">
            <Field label="Method"><select value={b.match?.method ?? "*"} onChange={(e) => setB({ match: { ...b.match, method: e.target.value } })}>
              {["*", "GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => <option key={m}>{m}</option>)}</select></Field>
            <Field label="Path pattern" hint="A regular expression, for example ^/api/uploads$. Sign-in, approvals, governance, notifications and health can never be blocked."><input value={b.match?.path ?? ""} onChange={(e) => setB({ match: { ...b.match, path: e.target.value } })} /></Field>
          </div>}
          {b.point === "agent_tool" && <Field label="Tool-name pattern" hint="A regular expression over the tool names on the Agents page, for example ^(review_behaviour|recent_decisions)$." wide>
            <input value={b.match?.tool ?? ""} onChange={(e) => setB({ match: { tool: e.target.value } })} /></Field>}
          {b.point.startsWith("approval:") && <Field label="Condition on"><select value={b.condition.behaviour ? "behaviour" : "risk"} onChange={(e) => setB({ condition: COND[e.target.value] })}>
            <option value="risk">live risks in the register</option><option value="behaviour">the person deciding (rubber-stamping)</option></select></Field>}
          {b.condition.behaviour && <div className="row gap wrap">
            <Field label="Decided within (seconds)"><input type="number" min="5" max="3600" value={b.condition.behaviour.seconds} onChange={(e) => setB({ condition: { behaviour: { ...b.condition.behaviour!, seconds: Number(e.target.value) } } })} /></Field>
            <Field label="Share above"><input type="number" step="0.05" min="0.05" max="0.95" value={b.condition.behaviour.share_above} onChange={(e) => setB({ condition: { behaviour: { ...b.condition.behaviour!, share_above: Number(e.target.value) } } })} /></Field>
            <Field label="Of at least (approvals)"><input type="number" min="1" max="100" value={b.condition.behaviour.min_n} onChange={(e) => setB({ condition: { behaviour: { ...b.condition.behaviour!, min_n: Number(e.target.value) } } })} /></Field>
            <Field label="In the last (days)"><input type="number" min="1" max="365" value={b.condition.behaviour.days} onChange={(e) => setB({ condition: { behaviour: { ...b.condition.behaviour!, days: Number(e.target.value) } } })} /></Field>
          </div>}
          {b.condition.risk && <div className="row gap wrap">
            <Field label="Kind of risk"><select value={b.condition.risk.category ?? ""} onChange={(e) => setR({ category: e.target.value || null })}><option value="">any</option>
              {(fw?.categories ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Component"><select value={b.condition.risk.component ?? ""} onChange={(e) => setR({ component: e.target.value || null })}><option value="">any</option>
              {(fw?.components ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Band at least"><select value={b.condition.risk.min_band} onChange={(e) => setR({ min_band: e.target.value })}>
              {(fw?.appetite ?? []).map((x) => <option key={x.band} value={x.band}>{x.name} ({x.min}–{x.max})</option>)}</select></Field>
            <Field label="Only risks naming the subject"><select value={b.condition.risk.names_subject ? "yes" : "no"} onChange={(e) => setR({ names_subject: e.target.value === "yes" })}>
              <option value="no">no</option><option value="yes">yes</option></select></Field>
          </div>}
          {b.condition.trust && <div className="row gap wrap">
            <Field label="Trust score below"><input type="number" step="0.05" min="0.05" max="0.95" value={b.condition.trust.below} onChange={(e) => setB({ condition: { trust: { ...b.condition.trust!, below: Number(e.target.value) } } })} /></Field>
            <Field label="Over at least (runs)"><input type="number" min="1" max="100" value={b.condition.trust.min_runs} onChange={(e) => setB({ condition: { trust: { ...b.condition.trust!, min_runs: Number(e.target.value) } } })} /></Field>
          </div>}
          <Field label="Message people see" hint="{subject}, {risks}, {trust}, {runs}, {share}, {n}, {seconds} and {days} are filled in." wide><textarea rows={2} value={b.message} onChange={(e) => setB({ message: e.target.value })} /></Field>
          <Field label="Reason for the change (required)" wide><textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        </>}
      </Modal>
    </>
  );
}

/* ------------------------------------------------------------------------------------------- Measured gains */
const pct = (x: number | null) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const hrs = (h: number | null) => (h == null ? "–" : h < 48 ? `${h} h` : `${Math.round(h / 24)} days`);

function Gains() {
  const g = useLoad(gov.riskGains);
  const d = g.data;
  return (
    <Card title="Measured gains of the risk engine" subtitle={d?.about ?? "Read live from the engine's own records."}>
      <Loading l={g} />
      {d && <>
        <div className="kpis">
          <Kpi label="Risks beyond the first assessment" value={String(d.register.added)} sub={`${d.register.initial} hand-written at the start; ${d.register.new_from_evidence} of the new ones came from evidence`} tone={d.register.new_from_evidence ? "green" : "neutral"} />
          <Kpi label="Existing risks changed by evidence" value={String(d.register.existing_changed_by_evidence)} sub="re-scored, or given a new cause" />
          <Kpi label="Signals from sensors" value={String(d.signals.total)} sub={`${pct(d.signals.share_proposed)} became proposals, ${pct(d.signals.share_dismissed)} dismissed as noise`} />
          <Kpi label="Proposals accepted" value={pct(d.proposals.share_accepted)} sub={`${d.proposals.accepted} of ${d.proposals.decided} decided; ${d.proposals.pending} waiting`} />
        </div>
        <div className="kpis">
          <Kpi label="Signal to decision" value={hrs(d.speed.median_hours_signal_to_decision)} sub={`median, ${d.speed.n_signal_decisions} decisions`} />
          <Kpi label="Proposal to decision" value={hrs(d.speed.median_hours_proposal_to_decision)} sub="median" />
          <Kpi label="Times a policy acted" value={String(d.policies.hits)} sub={Object.entries(d.policies.by_outcome).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ") || "none yet"} />
          <Kpi label="Tokens per accepted agent proposal" value={d.agents.tokens_per_accepted_proposal == null ? "–" : d.agents.tokens_per_accepted_proposal.toLocaleString()}
            sub={`${d.agents.runs} risk agent runs, ${d.agents.completed} passed their checks`} />
        </div>
        {Object.keys(d.proposals.by_source).length > 0 && <div className="table-wrap"><table className="data">
          <thead><tr><th>Proposals from</th><th className="num">Filed</th><th className="num">Decided</th><th className="num">Accepted</th></tr></thead>
          <tbody>{Object.entries(d.proposals.by_source).map(([k, v]) => <tr key={k}><td>{({ agent: "Risk identifier agent", signal: "A signal a person proposed", person: "A person", process: "The system" } as Record<string, string>)[k] ?? k}</td>
            <td className="num">{v.filed}</td><td className="num">{v.decided}</td><td className="num">{v.accepted}</td></tr>)}</tbody></table></div>}
      </>}
    </Card>
  );
}
