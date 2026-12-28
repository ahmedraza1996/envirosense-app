import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bot, Check, ChevronDown, ChevronRight, FileText, FlaskConical, Pause, Play, RefreshCw, Rocket, Settings2, ShieldCheck, Sparkles, X } from "lucide-react";
import {
  AgentCards, AgentSpec, SpecBody, AgentConfigBody, AgentConfigInfo, AgentInfo, AgentRegistry, AgentRun, AgentRunRow, AgentStep, AgentVersion, agents, can, openAgentRun, RunState, User,
} from "../api";
import { Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader, Tone, when } from "../ui";

/** The agents: who they are, which version runs, what each run did and what a person decided. Every agent output is a draft; every number in it
 *  was checked against the records the tool server kept (the claims table shows each one). The server decides who may start, see and decide. */

const msg = (e: unknown) => String(e).replace(/^Error: /, "");
const STATE_TONE: Record<RunState, Tone> = { submitted: "neutral", working: "blue", completed: "green", checks_failed: "red", failed: "red", rejected: "amber", canceled: "neutral" };
const STATE_LABEL: Record<RunState, string> = { submitted: "queued", working: "working", completed: "checks passed", checks_failed: "checks failed", failed: "failed",
  rejected: "refused", canceled: "cancelled" };
export const RunBadge = ({ s }: { s: RunState }) => <Badge tone={STATE_TONE[s]} dot>{STATE_LABEL[s]}</Badge>;
const short = (h?: string | null) => (h ? h.slice(0, 10) : "–");

function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => { setError(null); fn().then(setData).catch((e) => setError(msg(e))); }, deps);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(reload, [reload]);
  return { data, error, reload };
}

/** A button that starts an agent and opens its run. */
export function AgentButton({ label, start, title }: { label: string; start: () => Promise<{ id: number }>; title?: string }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <span className="agent-button">
      <Button icon={Sparkles} disabled={busy} title={title} onClick={() => { setBusy(true); setErr(null); start().then((r) => openAgentRun(r.id)).catch((e) => setErr(msg(e))).finally(() => setBusy(false)); }}>
        {busy ? "Starting…" : label}
      </Button>
      {err && <span className="error-text">{err}</span>}
    </span>
  );
}

/* ---------------------------------------------------------------------------------------------- Agents (registry) */

function VersionRow({ v }: { v: AgentVersion }) {
  const [open, setOpen] = useState(false);
  const crit = v.scorecard?.criteria ?? [];
  return (
    <>
      <tr>
        <td><button className="link" onClick={() => setOpen(!open)}>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {v.version}</button></td>
        <td><Badge tone={v.status === "approved" ? "green" : v.status === "candidate" ? "blue" : "neutral"}>{v.status}</Badge></td>
        <td className="mono">{v.model}</td>
        <td>{v.gate.open ? <Badge tone="green">open</Badge> : <Badge tone="red">closed</Badge>}<div className="sub">
          {v.gate.failed.length ? `failed: ${v.gate.failed.join(", ")}` : ""}{v.gate.missing.length ? ` not measured: ${v.gate.missing.join(", ")}` : ""}</div></td>
        <td className="sub-cell">{v.approved_by ? `${v.approved_by.split(" ")[0]} · ${when(v.approved_utc)}` : when(v.created_utc)}</td>
      </tr>
      {open && (
        <tr className="detail-row"><td colSpan={5}>
          <div className="hash-grid">
            <span>Prompt</span><code>{short(v.prompt_sha256)}</code><span>Tools</span><code>{short(v.tools_sha256)}</code>
            <span>Output schema</span><code>{short(v.schema_sha256)}</code><span>Agent card</span><code>{short(v.card_sha256)}</code>
          </div>
          <p className="sub">Limits: {Object.entries(v.limits).map(([k, x]) => `${k.replace(/_/g, " ")} ${x}`).join(" · ")}</p>
          {crit.length ? (
            <table className="data compact"><thead><tr><th>Criterion</th><th>Pass mark</th><th>Measured</th><th>Result</th></tr></thead>
              <tbody>{crit.map((c) => (
                <tr key={c.id}><td><strong>{c.id}</strong> {c.text}</td><td>{c.target}</td><td>{c.measured ?? "–"}</td>
                  <td><Badge tone={c.result === "pass" ? "green" : c.result === "fail" ? "red" : "neutral"} dot>{c.result}</Badge></td></tr>))}</tbody></table>
          ) : <p className="hint">Not evaluated yet (agents/evals/run_evals.py writes the scorecard).</p>}
        </td></tr>
      )}
    </>
  );
}

function AgentCard({ a, me, onChange }: { a: AgentInfo; me: User; onChange: () => void }) {
  const [act, setAct] = useState<"suspend" | "release" | "resume" | null>(null);
  const [reason, setReason] = useState("");
  const [exception, setException] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const running = a.versions[0];
  const manage = can(me, "agent_manage");
  const submit = () => {
    setErr(null);
    const p = act === "suspend" ? agents.suspend(a.key, reason).then(() => "Suspended.")
      : act === "release" ? agents.release(a.key, reason, exception).then((r) => (r.status === "pending" ? "Release filed: a second administrator must approve it." : "Released."))
      : agents.resume(a.key, reason).then((r) => (r.status === "pending" ? "Resume filed: a second administrator must approve it." : "Resumed."));
    p.then((m) => { setDone(m); setAct(null); setReason(""); setException(""); onChange(); }).catch((e) => setErr(msg(e)));
  };
  return (
    <Card title={<span className="row gap"><Bot size={18} aria-hidden /> {a.label}</span>}
      subtitle={a.description}
      actions={manage && (
        <span className="row gap">
          {a.suspended ? <Button icon={Play} size="sm" onClick={() => setAct("resume")}>Resume</Button>
            : <Button icon={Pause} size="sm" variant="danger" onClick={() => setAct("suspend")}>Suspend</Button>}
          {running && running.status === "candidate" && <Button icon={Rocket} size="sm" onClick={() => setAct("release")}>Release {running.version}</Button>}
        </span>
      )}>
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <details className="who-defines">
        <summary>Who defines this agent, and how it gets here</summary>
        <ol>
          <li><strong>Written by the development team</strong> in the code: <code>app/agents/{a.key}.py</code>, its instructions in <code>app/agents/prompts/</code>, its card in <code>app/governance/agents/{a.key}.md</code>. Nobody can create or change an agent from this screen.</li>
          <li><strong>Registered by the system</strong> when the code is deployed: the instructions, tool list, output format and card are hashed, and any change becomes a new candidate version (the hashes are in the version table below).</li>
          <li><strong>Evaluated</strong> against pass marks written before the evaluation (<code>agent_acceptance_criteria.json</code>); the result is the version's release gate.</li>
          <li><strong>Released by two administrators</strong>: one requests, a different one approves. Only an approved version runs for users.</li>
          <li><strong>Watched while it runs</strong>: every run is in the ledger, and the system suspends the agent by itself if its runs fail the output checks too often. Resuming needs two administrators again.</li>
        </ol>
      </details>
      <ConfigPanel a={a} manage={manage} onChange={onChange} />
      <h4>Tools it may call <span className="sub">(read-only; checked by the tool server for every call)</span></h4>
      <div className="chips">{a.tools.map((t) => <span key={t.tool_name} className="chip" title={t.description}>{t.tool_name}</span>)}</div>
      <h4>Versions</h4>
      <table className="data compact"><thead><tr><th>Version</th><th>Status</th><th>Model</th><th>Release gate</th><th>Approved / made</th></tr></thead>
        <tbody>{a.versions.map((v) => <VersionRow key={v.id} v={v} />)}</tbody></table>
      <Modal open={act !== null} onClose={() => setAct(null)} title={act === "suspend" ? `Suspend ${a.label}` : act === "release" ? `Release ${a.label} ${running?.version}` : `Resume ${a.label}`}
        subtitle={act === "suspend" ? "Takes effect at once; no new run starts. Resuming needs a second administrator." : act === "release"
          ? "The release takes effect only when a second administrator approves it." : "A second administrator must approve the resume."}
        footer={<><Button onClick={() => setAct(null)}>Cancel</Button><Button variant={act === "suspend" ? "danger" : "primary"} onClick={submit}
          disabled={reason.trim().length < (act === "suspend" ? 5 : 10)}>Confirm</Button></>}>
        {err && <Notice tone="error">{err}</Notice>}
        {act === "release" && running && !running.gate.open && (
          <Notice tone="warning">The release gate is closed ({[...running.gate.failed.map((x) => `failed ${x}`), ...running.gate.missing.map((x) => `not measured ${x}`)].join(", ")}).
            It can be released only with a written exception, which the approver sees and the decision log keeps.</Notice>)}
        <Field label="Reason" wide><textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        {act === "release" && running && !running.gate.open &&
          <Field label="Written exception" hint="At least 20 characters: why release although the criteria are not all met." wide>
            <textarea rows={3} value={exception} onChange={(e) => setException(e.target.value)} /></Field>}
      </Modal>
    </Card>
  );
}

const WAKE_LABEL: Record<string, string> = { on_incident: "When an incident opens", on_signals: "When new risk signals arrive", min_signals: "At least this many signals",
  interval_minutes: "At most once every (minutes)", min_severity: "Signals of at least this severity", on_change: "After an approved change of these kinds" };
const CHANGE_LABEL: Record<string, string> = { model_approval: "model release", threshold_change: "threshold", role_permissions: "role permissions",
  sensor_change: "sensor", framework_change: "risk framework", agent_version: "agent release", agent_config: "agent configuration", control_change: "compliance control",
  agent_spec: "agent definition", agent_create: "new agent" };

function wakeText(w: Record<string, unknown>): string {
  const bits: string[] = [];
  if (w.on_incident) bits.push("on each new incident");
  if (w.on_signals) bits.push(`on new risk signals (${w.min_severity ?? "low"} or worse, at least ${w.min_signals ?? 1}, at most every ${w.interval_minutes ?? 60} min)`);
  if (Array.isArray(w.on_change) && w.on_change.length) bits.push(`after an approved ${(w.on_change as string[]).map((k) => CHANGE_LABEL[k] ?? k).join(", ")} change`);
  return bits.length ? bits.join("; ") : "only when a person starts it";
}

function ConfigPanel({ a, manage, onChange }: { a: AgentInfo; manage: boolean; onChange: () => void }) {
  const [info, setInfo] = useState<AgentConfigInfo | null>(null);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<AgentConfigBody | null>(null);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const load = () => agents.config(a.key).then(setInfo).catch(() => setInfo(null));
  useEffect(() => { if (manage) load(); }, [a.key, manage]);  // eslint-disable-line react-hooks/exhaustive-deps
  const cfg = a.config;
  if (!cfg) return null;
  const start = () => { if (info) { setDraft(JSON.parse(JSON.stringify(info.current.config))); setOpen(true); setErr(null); setReason(""); } };
  const setWake = (k: string, v: unknown) => setDraft((d) => d && ({ ...d, wake: { ...d.wake, [k]: v } }));
  const submit = () => {
    if (!draft) return;
    agents.proposeConfig(a.key, draft, reason).then((r) => {
      setDone(r.status === "pending" ? "Change filed: a second administrator must approve it (Approvals)." : "Changed."); setOpen(false); load(); onChange();
    }).catch((e) => setErr(msg(e)));
  };
  return (
    <div className="config-panel">
      <h4>Configuration <span className="sub">(version {cfg.version}; a change needs a second administrator)</span>
        {manage && info && <Button size="sm" icon={Settings2} onClick={start} disabled={!!info.pending}>Change</Button>}</h4>
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      {info?.pending && <Notice tone="warning">A change to this configuration is waiting for a second administrator (request {info.pending.id}).</Notice>}
      <dl className="kv">
        <dt>Skills</dt><dd><div className="chips">{a.skills.map((sk) => <span key={sk.id} className={`chip${cfg.skills_on.includes(sk.id) ? "" : " chip-off"}`}
          title={cfg.skills_on.includes(sk.id) ? "on" : "switched off"}>{sk.name}{cfg.skills_on.includes(sk.id) ? "" : " (off)"}</span>)}</div></dd>
        <dt>Starts</dt><dd>{wakeText(cfg.wake)}</dd>
        <dt>Limits</dt><dd>{cfg.limits.max_tool_calls || cfg.limits.max_seconds
          ? `${cfg.limits.max_tool_calls ? `${cfg.limits.max_tool_calls} tool calls` : ""}${cfg.limits.max_tool_calls && cfg.limits.max_seconds ? ", " : ""}${cfg.limits.max_seconds ? `${cfg.limits.max_seconds} s` : ""} per run`
          : "the released version's own limits"}</dd>
      </dl>
      <Modal open={open} onClose={() => setOpen(false)} title={`Configure ${a.label}`} width={640}
        subtitle="Takes effect when a second administrator approves it"
        footer={<><Button onClick={() => setOpen(false)}>Cancel</Button><Button variant="primary" onClick={submit} disabled={reason.trim().length < 10}>Request approval</Button></>}>
        {err && <Notice tone="error">{err}</Notice>}
        {info && draft && <>
          <h4>Skills</h4>
          <div className="pick-list">{info.skills.map((sk) => (
            <label key={sk.id} className="pick"><input type="checkbox" checked={draft.skills_on.includes(sk.id)} onChange={(e) => setDraft({ ...draft,
              skills_on: e.target.checked ? [...draft.skills_on, sk.id] : draft.skills_on.filter((x) => x !== sk.id) })} />
              <span><strong>{sk.name}</strong><br /><span className="sub">{sk.description}</span></span></label>))}</div>
          {Object.keys(info.wake_options).length > 0 && <h4>What starts it without a person</h4>}
          {Object.entries(info.wake_options).filter(([, t]) => t === "bool").map(([k]) => (
            <label key={k} className="pick"><input type="checkbox" checked={!!draft.wake[k]} onChange={(e) => setWake(k, e.target.checked)} /><span>{WAKE_LABEL[k] ?? k}</span></label>))}
          <div className="row gap wrap">
            {Object.entries(info.wake_options).filter(([k, t]) => t === "int" || k === "min_severity").map(([k, t]) => (
              <Field key={k} label={WAKE_LABEL[k] ?? k}>
                {t === "int" ? <input type="number" value={String(draft.wake[k] ?? "")} onChange={(e) => setWake(k, e.target.value === "" ? undefined : Number(e.target.value))} />
                  : <select value={String(draft.wake[k] ?? "low")} onChange={(e) => setWake(k, e.target.value)}>{info.severities.map((x) => <option key={x}>{x}</option>)}</select>}
              </Field>))}
          </div>
          {"on_change" in info.wake_options && <>
            <p className="sub">{WAKE_LABEL.on_change}:</p>
            <div className="chip-picks">{info.change_kinds.map((ck) => {
              const cur = (draft.wake.on_change as string[] | undefined) ?? [];
              return <label key={ck} className="pick inline"><input type="checkbox" checked={cur.includes(ck)}
                onChange={(e) => setWake("on_change", e.target.checked ? [...cur, ck] : cur.filter((x) => x !== ck))} /><span>{CHANGE_LABEL[ck] ?? ck}</span></label>;
            })}</div></>}
          <h4>Limits per run <span className="sub">(no higher than the released version's)</span></h4>
          <div className="row gap">
            <Field label={`Tool calls (at most ${info.max_limits.max_tool_calls})`}><input type="number" min={1} max={info.max_limits.max_tool_calls} value={draft.limits.max_tool_calls ?? ""}
              placeholder={String(info.max_limits.max_tool_calls)} onChange={(e) => setDraft({ ...draft, limits: { ...draft.limits, max_tool_calls: e.target.value ? Number(e.target.value) : undefined } })} /></Field>
            <Field label={`Seconds (at most ${info.max_limits.max_seconds})`}><input type="number" min={1} max={info.max_limits.max_seconds} value={draft.limits.max_seconds ?? ""}
              placeholder={String(info.max_limits.max_seconds)} onChange={(e) => setDraft({ ...draft, limits: { ...draft.limits, max_seconds: e.target.value ? Number(e.target.value) : undefined } })} /></Field>
          </div>
          <Field label="Reason" wide><textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          {info.history.length > 0 && <details><summary>Earlier versions ({info.history.length})</summary>
            <table className="data compact"><thead><tr><th>Version</th><th>Set</th><th>By</th><th>Approved by</th><th>Reason</th></tr></thead>
              <tbody>{info.history.map((h) => <tr key={h.version}><td>{h.version}</td><td className="nowrap">{h.set_utc}</td><td>{h.set_by === "migration" ? "System setup" : h.set_by}</td>
                <td>{h.approved_by ?? "–"}</td><td>{h.reason}</td></tr>)}</tbody></table></details>}
        </>}
      </Modal>
    </div>
  );
}

type AgentTab = "definition" | "a2a" | "governance" | "prompt" | "manage" | "ask";

const ASK_LABEL: Record<string, string> = { view: "everyone who can see assessments (view)", approve: "approving officers (approve)", export: "officers who export (export)",
  audit: "auditors (audit)", risk_manage: "risk owners (risk_manage)", incident_manage: "incident managers (incident_manage)",
  agent_manage: "administrators (agent_manage)", admin_users: "account administrators (admin_users)" };

function SpecEditor({ a, start, onDone, onCancel }: { a: AgentInfo | null; start: AgentSpec | null; onDone: (m: string) => void; onCancel: () => void }) {
  const template = !a || a.kind === "template";
  const [tools, setTools] = useState<{ name: string; description: string }[]>([]);
  const [f, setF] = useState({
    key: "", ask_permission: "approve", label: start?.label ?? "", description: start?.description ?? "", prompt: start?.prompt ?? "",
    tools: start?.tools ?? [], max_tool_calls: start?.limits.max_tool_calls ?? 8, max_seconds: start?.limits.max_seconds ?? 180,
    practice: (start?.extra.practice ?? []).join("\n"), pass_mark: Math.round((start?.extra.pass_mark ?? 0.8) * 100), reason: "",
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { agents.studioTools().then(setTools).catch((e) => setErr(msg(e))); }, []);
  const set = (k: string, v: unknown) => setF((x) => ({ ...x, [k]: v }));
  const readable = new Set(tools.map((t) => t.name));
  const own = (start?.tools ?? []).filter((t) => !readable.has(t));        // a note-writing tool stays with the agent it was made for
  const submit = () => {
    setBusy(true); setErr(null);
    const body: SpecBody = { label: f.label, description: f.description, prompt: f.prompt, tools: f.tools, reason: f.reason,
      limits: { max_tool_calls: Number(f.max_tool_calls), max_seconds: Number(f.max_seconds) },
      ...(template ? { practice: f.practice.split("\n").map((x) => x.trim()).filter(Boolean), pass_mark: Number(f.pass_mark) / 100 } : {}) };
    const p = a ? agents.proposeSpec(a.key, body) : agents.newAgent({ ...body, key: f.key, ask_permission: f.ask_permission });
    p.then((r) => onDone(r.status === "pending" ? "Filed: a second administrator decides it on Approvals. Once approved it becomes a new version, which runs only after its evaluation and release."
      : "Applied (no other administrator could approve it). It runs only after its evaluation and release."))
      .catch((e) => setErr(msg(e))).finally(() => setBusy(false));
  };
  return (
    <div className="spec-editor">
      {!a && (
        <div className="form-grid">
          <Field label="Key" hint="Lower-case letters and underscores, e.g. flood_briefer. Can't be changed later."><input type="text" value={f.key} onChange={(e) => set("key", e.target.value.toLowerCase())} /></Field>
          <Field label="Who may ask it"><select value={f.ask_permission} onChange={(e) => set("ask_permission", e.target.value)}>{Object.entries(ASK_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
        </div>
      )}
      <Field label="Name" wide><input type="text" value={f.label} maxLength={60} onChange={(e) => set("label", e.target.value)} /></Field>
      <Field label="Description" hint="What it is for and who uses its drafts, in your own words (20 to 600 characters). This is what its cards show." wide>
        <textarea rows={3} value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
      <Field label="Prompt" hint={template ? "What the agent should do. EnviroSense adds its house rules (facts only from tool results, every number checked, no names, a person decides)." : "The instructions the agent's model gets on every run."} wide>
        <textarea rows={12} className="mono-area" value={f.prompt} onChange={(e) => set("prompt", e.target.value)} /></Field>
      <h4>Tools it may call <span className="sub">(read-only; the tool server refuses any other)</span></h4>
      <div className="tool-picks">
        {own.map((t) => <label key={t} className="check"><input type="checkbox" checked disabled /> <code>{t}</code> <span className="sub">its own note tool, kept</span></label>)}
        {tools.map((t) => (
          <label key={t.name} className="check" title={t.description}>
            <input type="checkbox" checked={f.tools.includes(t.name)} onChange={(e) => set("tools", e.target.checked ? [...f.tools, t.name] : f.tools.filter((x) => x !== t.name))} />
            <code>{t.name}</code> <span className="sub">{t.description.slice(0, 110)}</span>
          </label>
        ))}
      </div>
      <div className="form-grid">
        <Field label="Most tool calls per run" hint="1 to 20"><input type="number" min={1} max={20} value={f.max_tool_calls} onChange={(e) => set("max_tool_calls", e.target.value)} /></Field>
        <Field label="Most seconds per run" hint="30 to 600"><input type="number" min={30} max={600} value={f.max_seconds} onChange={(e) => set("max_seconds", e.target.value)} /></Field>
      </div>
      {template && (
        <>
          <Field label="Practice questions" hint="3 to 10, one per line. The evaluation asks each one before the agent can be released; write them now, before any evaluation." wide>
            <textarea rows={4} value={f.practice} onChange={(e) => set("practice", e.target.value)} /></Field>
          <Field label="Pass mark (%)" hint="Share of practice questions that must get a draft passing every check (60 to 100)."><input type="number" min={60} max={100} value={f.pass_mark} onChange={(e) => set("pass_mark", e.target.value)} /></Field>
        </>
      )}
      <Field label="Reason" hint="Why this change; the approver and the decision log see it (at least 10 characters)." wide><textarea rows={2} value={f.reason} onChange={(e) => set("reason", e.target.value)} /></Field>
      {err && <Notice tone="error">{err}</Notice>}
      <div className="row gap">
        <Button variant="primary" disabled={busy || f.reason.trim().length < 10} onClick={submit}>{a ? "File the change" : "File the new agent"}</Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function DefinitionTab({ a, me, onChange }: { a: AgentInfo; me: User; onChange: () => void }) {
  const manage = can(me, "agent_manage");
  const [hist, setHist] = useState<AgentSpec[] | null>(null);
  const [edit, setEdit] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => { agents.specs(a.key).then(setHist).catch((e) => setErr(msg(e))); }, [a.key]);
  useEffect(load, [load]);
  const cur = hist?.[0];
  const adopt = () => cur && agents.proposeSpec(a.key, { label: cur.label, description: cur.description, prompt: cur.prompt, tools: cur.tools, limits: cur.limits,
    reason: "Read the text drafted during development and adopted it as written" })
    .then(() => setDone("Filed: when a second administrator approves it, the text carries your name instead of 'drafted with an AI assistant'. The version stays the same."))
    .catch((e) => setErr(msg(e)));
  const evaluate = () => agents.evaluate(a.key).then((r) => { setDone(`Evaluation started: ${r.questions} practice questions on version ${r.version}. The result appears under Versions when they finish (a few minutes); then release it.`); onChange(); })
    .catch((e) => setErr(msg(e)));
  if (!hist) return <p className="hint">{err ?? "Loading…"}</p>;
  if (edit) return <SpecEditor a={a} start={cur ?? null} onCancel={() => setEdit(false)} onDone={(m) => { setEdit(false); setDone(m); load(); onChange(); }} />;
  return (
    <div className="definition">
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      {err && <Notice tone="error">{err}</Notice>}
      {cur?.ai_drafted && (
        <Notice tone="warning">This text was drafted with an AI assistant while EnviroSense was built, and no person has adopted it yet. Read it; then rewrite it or adopt it as written, so a named person stands behind it.</Notice>
      )}
      {cur && (
        <dl className="kv">
          <dt>Definition</dt><dd>{cur.rev}{a.spec?.released_rev && a.spec.released_rev !== cur.rev ? <> · <Badge tone="amber">running definition {a.spec.released_rev} until this one is evaluated and released</Badge></> : ""}</dd>
          <dt>Written by</dt><dd>{cur.authored_by}</dd>
          <dt>Approved by</dt><dd>{cur.approved_by ?? (cur.ai_drafted ? "– (the code's text)" : "–")}</dd>
          <dt>Since</dt><dd>{cur.created_utc} UTC</dd>
          <dt>Why</dt><dd>{cur.reason}</dd>
          <dt>Description</dt><dd>{cur.description}</dd>
          <dt>Tools</dt><dd><div className="chips">{cur.tools.map((t) => <span key={t} className="chip">{t}</span>)}</div></dd>
          <dt>Limits</dt><dd>{cur.limits.max_tool_calls} tool calls, {cur.limits.max_seconds} s per run</dd>
          {a.kind === "template" && <><dt>Who may ask</dt><dd>{ASK_LABEL[a.ask_permission ?? ""] ?? a.ask_permission}</dd>
            <dt>Practice questions</dt><dd><ol className="plain-list">{(cur.extra.practice ?? []).map((q) => <li key={q}>{q}</li>)}</ol>Pass mark {Math.round((cur.extra.pass_mark ?? 0.8) * 100)}%</dd></>}
        </dl>
      )}
      {manage && (
        <div className="row gap">
          <Button icon={Settings2} onClick={() => setEdit(true)}>Edit the definition</Button>
          {cur?.ai_drafted && <Button onClick={() => void adopt()}>Adopt as written</Button>}
          {a.kind === "template" && <Button icon={FlaskConical} onClick={() => void evaluate()}>Evaluate the newest version</Button>}
        </div>
      )}
      <p className="hint">{a.kind === "template" ? "Made in the agent studio" + (a.created_by ? ` by ${a.created_by}` : "") + "."
        : "A built-in agent: its code and output format stay in the code; its name, description, prompt, tools and limits are this definition."}
        {" "}Every change needs a second administrator, becomes a new version, and runs only after its evaluation and release.
        {a.kind !== "template" && " A built-in agent's evaluation sets run on the test database (scripts/agents_eval.sh)."}</p>
      <h4>History</h4>
      <table className="data compact"><thead><tr><th>Definition</th><th>Written by</th><th>Approved by</th><th>When</th><th>Why</th></tr></thead>
        <tbody>{hist.map((h) => <tr key={h.rev}><td>{h.rev}</td><td>{h.ai_drafted ? <span className="sub">{h.authored_by}</span> : h.authored_by}</td><td>{h.approved_by ?? "–"}</td>
          <td className="nowrap">{h.created_utc}</td><td>{h.reason}</td></tr>)}</tbody></table>
    </div>
  );
}

function AskTab({ a, me }: { a: AgentInfo; me: User }) {
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const allowed = can(me, a.ask_permission ?? "");
  if (!allowed) return <p className="hint">Asking {a.label} needs the permission {a.ask_permission}.</p>;
  return (
    <div className="spec-editor">
      <p className="hint">The released version answers from the records it can read. Its answer is a draft: you accept, edit or reject it on its run page.</p>
      <Field label="Your question" wide><textarea rows={3} value={q} maxLength={1000} onChange={(e) => setQ(e.target.value)} /></Field>
      {err && <Notice tone="error">{err}</Notice>}
      <Button variant="primary" icon={Sparkles} disabled={q.trim().length < 5} onClick={() => agents.ask(a.key, q).then((r) => openAgentRun(r.id)).catch((e) => setErr(msg(e)))}>Ask</Button>
    </div>
  );
}

function AgentWindow({ a, me, onChange, onClose }: { a: AgentInfo; me: User; onChange: () => void; onClose: () => void }) {
  const [tab, setTab] = useState<AgentTab>("definition");
  const [c, setC] = useState<AgentCards | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { agents.cards(a.key).then(setC).catch((e) => setErr(msg(e))); }, [a.key]);
  const tabs: [AgentTab, string][] = [["definition", "Definition"], ["a2a", "A2A card"], ["governance", "Governance card"], ["prompt", "Prompt"],
    ["manage", "Tools, configuration and versions"], ...(a.kind === "template" ? [["ask", "Ask"] as [AgentTab, string]] : [])];
  return (
    <Modal open title={a.label} subtitle={a.description} onClose={onClose} width={980} footer={<Button onClick={onClose}>Close</Button>}>
      <div className="tabs" role="tablist">
        {tabs.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {err && <Notice tone="error">{err}</Notice>}
      {tab === "definition" ? <DefinitionTab a={a} me={me} onChange={onChange} />
        : tab === "ask" ? <AskTab a={a} me={me} />
        : tab === "manage" ? <AgentCard a={a} me={me} onChange={onChange} />
        : !c ? <p className="hint">{err ? "" : "Loading the cards…"}</p>
        : tab === "a2a" ? <A2ACardView c={c} />
        : tab === "governance" ? (c.governance_card ? <>{c.governance_card_ai_drafted && <Notice tone="warning">This card was written with an AI assistant while EnviroSense was built (app/governance/agents/{a.key}.md); no person has signed it off.</Notice>}<Markdown md={c.governance_card} /></> : <p className="hint">No governance card.</p>)
        : <><p className="hint">The instructions the agent's model gets on every run. Part of the version: changing it makes a new, unreleased version.</p><pre className="prompt-text">{c.prompt}</pre></>}
    </Modal>
  );
}

function A2ACardView({ c }: { c: AgentCards }) {
  const [raw, setRaw] = useState(false);
  const k = c.card;
  const iface = k.supportedInterfaces?.[0];
  const sec = Object.entries(k.securitySchemes ?? {});
  return (
    <div className="a2a-card">
      <p className="hint">What this agent publishes about itself under the A2A protocol, at <code>{c.url.replace(/^http:\/\/[^/]+/, "")}</code>. The gateway checks this card's signature before sending it any task.</p>
      <div className="a2a-status">
        {c.live ? <Badge tone="green" dot>Live: served by the agent now</Badge> : <Badge tone="amber" dot>Service not answering: the card from the code</Badge>}
        {c.signature.valid ? <Badge tone="green" dot>Signature verified ({c.signature.alg}, key {c.signature.kid})</Badge>
          : c.signature.present ? <Badge tone="red" dot>Signature does not verify</Badge> : <Badge tone="neutral" dot>Not signed</Badge>}
        {c.released ? (c.released.matches ? <Badge tone="green" dot>Same card as released version {c.released.version}</Badge>
          : <Badge tone="amber" dot>Differs from released version {c.released.version}</Badge>) : <Badge tone="neutral" dot>No released version</Badge>}
      </div>
      <dl className="kv">
        <dt>Name</dt><dd>{k.name}</dd>
        <dt>Version</dt><dd>{k.version ?? "–"}</dd>
        <dt>Description</dt><dd>{k.description}</dd>
        <dt>Provider</dt><dd>{k.provider?.organization ?? "–"}</dd>
        <dt>Endpoint</dt><dd>{iface ? <><code>{iface.url}</code> · {iface.protocolBinding} · A2A {iface.protocolVersion}</> : "–"}</dd>
        <dt>Capabilities</dt><dd>{Object.entries(k.capabilities ?? {}).map(([n, v]) => `${n.replace(/([A-Z])/g, " $1").toLowerCase()}: ${v ? "yes" : "no"}`).join(" · ") || "–"}</dd>
        <dt>Takes</dt><dd>{(k.defaultInputModes ?? []).join(", ")}</dd>
        <dt>Returns</dt><dd>{(k.defaultOutputModes ?? []).join(", ")}</dd>
        <dt>Authentication</dt><dd>{sec.map(([n, s]) => <span key={n}>{s.httpAuthSecurityScheme?.scheme} token: {s.httpAuthSecurityScheme?.bearerFormat}. {s.httpAuthSecurityScheme?.description}</span>)}</dd>
        <dt>Card hash</dt><dd><code>{c.card_sha256.slice(0, 16)}…</code> (SHA-256 of the card without its signature; part of the version)</dd>
      </dl>
      <h4>Skills ({k.skills?.length ?? 0})</h4>
      <div className="a2a-skills">
        {(k.skills ?? []).map((s) => (
          <div key={s.id} className="a2a-skill">
            <div><strong>{s.name}</strong> <code className="sub">{s.id}</code></div>
            {s.description && <p>{s.description}</p>}
            {!!s.tags?.length && <div className="chips">{s.tags.map((t) => <span key={t} className="chip">{t}</span>)}</div>}
            {!!s.examples?.length && <div className="sub">Example request: <code>{s.examples[0]}</code></div>}
          </div>
        ))}
      </div>
      <button type="button" className="linkish" onClick={() => setRaw(!raw)}>{raw ? "Hide" : "Show"} the card as JSON</button>
      {raw && <pre className="prompt-text">{JSON.stringify(k, null, 2)}</pre>}
    </div>
  );
}

export function AgentsPage({ me }: { me: User }) {
  const reg = useLoad<AgentRegistry>(agents.registry);
  const d = reg.data;
  const [sel, setSel] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Agents" subtitle="Release, pause or configure the AI assistants" how="Six AI agents draft reports, investigate incidents, prepare audits, find and score risks, and check compliance. The development team writes each one (its instructions, tools and card) and deploys it; it then appears here as an unreleased candidate, and two administrators release it once its evaluation meets the pass marks. Its configuration (skills, when it starts by itself, limits) changes only with a second administrator's approval. Agents only read, through a tool server that checks every call, and a person decides on every output."
        actions={<span className="row gap">{can(me, "agent_manage") && <Button icon={Bot} onClick={() => setCreating(true)}>New agent</Button>}<Button icon={RefreshCw} onClick={reg.reload}>Refresh</Button></span>} />
      {created && <Notice tone="success" onClose={() => setCreated(null)}>{created}</Notice>}
      <Modal open={creating} title="New agent" subtitle="Made from the EnviroSense agent template: it reads the records through read-only tools and answers one question at a time as a checked draft. A second administrator approves it; it can be used only after its evaluation and release."
        onClose={() => setCreating(false)} width={860}>
        {creating && <SpecEditor a={null} start={null} onCancel={() => setCreating(false)} onDone={(m) => { setCreating(false); setCreated(m); reg.reload(); }} />}
      </Modal>
      {reg.error && <Notice tone="error">{reg.error}</Notice>}
      {d && (
        <>
          <p className="facts-line">
            <span>Agents are <strong>{d.enabled ? "on" : "off"}</strong></span>
            <span>Tokens today <strong>{d.tokens_today.toLocaleString()}</strong> of {d.token_cap.toLocaleString()}</span>
            <span>Protocol A2A 1.0, tools over MCP</span>
          </p>
          <Card flush title="Registered agents" subtitle="Click an agent to open its A2A card, governance card, prompt, tools, configuration and versions">
            <div className="table-wrap"><table className="data rows-link">
              <thead><tr><th>Agent</th><th>Status</th><th>Release gate</th><th className="num">Runs</th><th className="num">Trust</th></tr></thead>
              <tbody>{d.agents.map((a) => {
                const v = a.versions[0];
                return (
                  <tr key={a.key} tabIndex={0} aria-selected={sel === a.key} className={sel === a.key ? "row-on" : ""}
                    onClick={() => setSel(sel === a.key ? null : a.key)} onKeyDown={(e) => { if (e.key === "Enter") setSel(sel === a.key ? null : a.key); }}>
                    <td><strong>{a.label}</strong>{a.kind === "template" && <> <Badge tone="blue">Template</Badge></>}{a.spec?.ai_drafted && <> <Badge tone="amber">AI-drafted text</Badge></>}
                      <div className="sub">{a.description}</div></td>
                    <td>{a.suspended ? <Badge tone="red" dot>Suspended</Badge> : a.approved ? <Badge tone="green" dot>Released</Badge> : <span className="sub nowrap">Not released</span>}</td>
                    <td>{!v ? "–" : v.status === "approved" ? <span className="sub">Released {v.version}</span> : v.gate.open ? <Badge tone="green">Open</Badge> : <Badge tone="amber">Closed: {[...v.gate.failed, ...v.gate.missing].join(", ")}</Badge>}</td>
                    <td className="num">{a.stats.runs}<div className="sub">{a.stats.passed} passed</div></td>
                    <td className="num">{a.trust?.score == null ? "–" : a.trust.score.toFixed(2)}</td>
                  </tr>);
              })}</tbody>
            </table></div>
          </Card>
          {d.agents.filter((a) => a.key === sel).map((a) => <AgentWindow key={a.key} a={a} me={me} onChange={reg.reload} onClose={() => setSel(null)} />)}
        </>
      )}
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Agent runs */

function Markdown({ md }: { md: string }) {
  const html = useMemo(() => {
    const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const inline = (s: string) => esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`(.+?)`/g, "<code>$1</code>");
    const out: string[] = [];
    let table: string[][] = [];
    const flush = () => {
      if (!table.length) return;
      const [head, ...body] = table.filter((r) => !r.every((c) => /^-+$/.test(c.trim())));
      out.push(`<table class="data compact"><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      table = [];
    };
    for (const line of md.split("\n")) {
      if (line.startsWith("|")) { table.push(line.slice(1, -1).split("|")); continue; }
      flush();
      if (line.startsWith("# ")) out.push(`<h2>${inline(line.slice(2))}</h2>`);
      else if (line.startsWith("## ")) out.push(`<h3>${inline(line.slice(3))}</h3>`);
      else if (line.startsWith("> ")) out.push(`<blockquote>${inline(line.slice(2))}</blockquote>`);
      else if (line.startsWith("- ")) out.push(`<li>${inline(line.slice(2))}</li>`);
      else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
    }
    flush();
    return out.join("");
  }, [md]);
  return <div className="markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}

function StepRow({ s, pseudo }: { s: AgentStep; pseudo: Record<string, string> }) {
  const [open, setOpen] = useState(false);
  const show = (x: unknown) => {
    let t = JSON.stringify(x, null, 1) ?? "";
    for (const [p, u] of Object.entries(pseudo)) t = t.split(p).join(`${p} (${u})`);
    return t.length > 8000 ? t.slice(0, 8000) + "\n…" : t;
  };
  const kindTone: Record<string, Tone> = { llm_call: "violet", tool_call: "blue", a2a_call: "amber", guard: "neutral" };
  return (
    <>
      <tr className={s.ok ? "" : "row-warn"}>
        <td className="num">{s.id}</td>
        <td><button className="link" onClick={() => setOpen(!open)}>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {s.name}</button></td>
        <td><Badge tone={kindTone[s.kind] ?? "neutral"}>{s.kind.replace("_", " ")}</Badge></td>
        <td className="sub-cell">{s.source.replace("_", " ")}</td>
        <td>{s.ok ? <Check size={15} aria-label="ok" /> : <span className="error-text">{s.error ?? "no"}</span>}</td>
        <td className="num">{s.ms ?? "–"}</td>
        <td className="num">{s.prompt_tokens != null ? `${s.prompt_tokens} / ${s.completion_tokens}` : "–"}</td>
        <td><code title={s.sha256}>{short(s.sha256)}</code></td>
      </tr>
      {open && <tr className="detail-row"><td colSpan={8}><div className="two-col"><div><h5>Input</h5><pre>{show(s.input)}</pre></div><div><h5>Output</h5><pre>{show(s.output)}</pre></div></div></td></tr>}
    </>
  );
}

function Decide({ run, onDone }: { run: AgentRun; onDone: (r: AgentRun) => void }) {
  const opened = useRef(Date.now());
  const [mode, setMode] = useState<"edit" | "reject" | null>(null);
  const [text, setText] = useState(run.output_md ?? "");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const what = run.agent_key === "report_drafter" ? "Accepting issues the report (recorded as an export)."
    : run.agent_key === "incident_investigator" ? "Accepting adds the investigation to the incident as a note; you still assess and close the incident."
    : "Accepting signs the internal audit: it becomes the record of control G8, under your name.";
  const go = (decision: "accepted" | "edited" | "rejected") => {
    setErr(null);
    agents.decide(run.id, { decision, reason, edited_md: decision === "edited" ? text : undefined, seconds: Math.round((Date.now() - opened.current) / 1000) })
      .then(onDone).catch((e) => setErr(msg(e)));
  };
  return (
    <Card title="Your decision" subtitle={`${what} The time you take and the size of your edits are recorded, so over-reliance on drafts can be seen.`}>
      {err && <Notice tone="error">{err}</Notice>}
      {mode === "edit" && <Field label="Edited text" wide><textarea rows={16} className="mono" value={text} onChange={(e) => setText(e.target.value)} /></Field>}
      {mode === "reject" && <Field label="Why you reject it" hint="At least 5 characters" wide><textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>}
      <div className="row gap">
        {mode === null && <><Button variant="primary" icon={Check} onClick={() => go("accepted")}>Accept as drafted</Button>
          <Button icon={FileText} onClick={() => setMode("edit")}>Edit, then accept</Button><Button variant="danger" icon={X} onClick={() => setMode("reject")}>Reject</Button></>}
        {mode === "edit" && <><Button variant="primary" icon={Check} onClick={() => go("edited")}>Accept my edited version</Button><Button onClick={() => setMode(null)}>Back</Button></>}
        {mode === "reject" && <><Button variant="danger" icon={X} disabled={reason.trim().length < 5} onClick={() => go("rejected")}>Reject</Button><Button onClick={() => setMode(null)}>Back</Button></>}
      </div>
    </Card>
  );
}

function RunDetail({ id, onBack }: { id: number; onBack: () => void }) {
  const [run, setRun] = useState<AgentRun | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<"draft" | "claims" | "steps">("draft");
  const load = useCallback(() => agents.run(id).then(setRun).catch((e) => setErr(msg(e))), [id]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {                                   // a running agent: poll until it ends
    if (!run || (run.state !== "working" && run.state !== "submitted")) return;
    const t = window.setTimeout(load, 3000);
    return () => window.clearTimeout(t);
  }, [run, load]);
  if (err) return <Notice tone="error">{err}</Notice>;
  if (!run) return <p className="hint">Loading…</p>;
  const ch = run.checks ?? {};
  const active = run.state === "working" || run.state === "submitted";
  return (
    <>
      <PageHeader title={`${run.agent_label} · run ${run.id}`}
        subtitle={<>{run.purpose === "evaluation" ? "Evaluation run · " : ""}version {run.version} · {run.model_used ?? run.version_model} · asked by {run.requested_by} {when(run.started_utc)}
          {run.parent_run_id ? ` · delegated by run ${run.parent_run_id}` : ""}</>}
        actions={<span className="row gap"><RunBadge s={run.state} /><Button onClick={onBack}>All runs</Button></span>} />
      <Card title="What happened">
        <dl className="facts">
          <dt>Asked to</dt><dd>{run.task}</dd>
          <dt>Started</dt><dd>{run.started_how}</dd>
          <dt>Result</dt><dd><strong>{run.outcome}</strong></dd>
          <dt>Next</dt><dd>{run.next}</dd>
        </dl>
        <p className="hint">The agent only reads, through its own tools; it cannot change a record. The gateway checks every number it writes against the
          records and refuses the output if one is wrong. Nothing it drafts is used until a person accepts it.</p>
      </Card>
      {active && <Notice tone="info">The agent is working ({run.tool_calls} tool calls so far). This page updates by itself.</Notice>}
      {run.error && <Notice tone="error">{run.error}</Notice>}
      {!active && (
        <div className="kpis">
          <div className={`kpi tone-${ch.passed ? "green" : "red"}`}><span className="kpi-label">Checks</span><strong>{ch.passed ? "Passed" : "Refused"}</strong>
            <span className="kpi-sub">{ch.attempts ? `${ch.attempts} attempt${ch.attempts > 1 ? "s" : ""}` : ""}</span></div>
          <div className="kpi"><span className="kpi-label">Numbers checked</span><strong>{ch.claims_verified ?? 0} of {ch.numbers ?? 0}</strong><span className="kpi-sub">against the tool server's records</span></div>
          <div className="kpi"><span className="kpi-label">Calls</span><strong>{run.tool_calls} tools · {run.llm_calls} model</strong><span className="kpi-sub">{run.seconds != null ? `${run.seconds} s` : ""}</span></div>
          <div className="kpi"><span className="kpi-label">Tokens</span><strong>{(run.prompt_tokens + run.completion_tokens).toLocaleString()}</strong><span className="kpi-sub">{run.prompt_tokens} in · {run.completion_tokens} out</span></div>
          <div className={`kpi tone-${run.steps_verified.ok ? "green" : "red"}`}><span className="kpi-label">Ledger</span><strong>{run.steps_verified.ok ? "Intact" : "Changed"}</strong>
            <span className="kpi-sub" title={run.steps_sha256 ?? ""}>steps hash {short(run.steps_sha256)}{run.trace_id ? ` · trace ${run.trace_id.slice(0, 8)}` : ""}</span></div>
        </div>
      )}
      {(ch.errors ?? []).length > 0 && <Notice tone="warning"><strong>Why the checks refused this output</strong><ul>{(ch.errors ?? []).slice(0, 20).map((e, i) => <li key={i}>{e}</li>)}</ul></Notice>}
      {run.decision && <Notice tone={run.decision.decision === "rejected" ? "warning" : "success"}>
        {run.decision.decision === "rejected" ? "Rejected" : run.decision.decision === "edited" ? "Edited and accepted" : "Accepted"} by {run.decision.decided_by} {when(run.decision.decided_utc)}
        {run.decision.seconds_to_decide != null ? ` after ${run.decision.seconds_to_decide}s` : ""}{run.decision.edit_chars ? `, ${run.decision.edit_chars} characters changed` : ""}
        {run.decision.reason ? `: ${run.decision.reason}` : "."}</Notice>}
      {run.can_decide && <Decide run={run} onDone={setRun} />}
      <div className="segmented" role="tablist">
        {(["draft", "claims", "steps"] as const).map((t) => <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{t === "draft" ? "Draft" : t === "claims" ? `Claims (${run.claims.length})` : `Ledger (${run.steps.length} steps)`}</button>)}
      </div>
      {tab === "draft" && <Card>{run.decision?.edited_md ? <Markdown md={run.decision.edited_md} /> : run.output_md ? <Markdown md={run.output_md} /> : <Empty icon={FileText} title="No output" />}</Card>}
      {tab === "claims" && (
        <Card flush><div className="table-wrap"><table className="data compact">
          <thead><tr><th>#</th><th>Sentence</th><th>Number</th><th>Source</th><th>Recorded</th><th>Checked</th></tr></thead>
          <tbody>{run.claims.map((c) => (
            <tr key={c.claim_no} className={c.verified ? "" : "row-warn"}><td className="num">{c.claim_no}</td><td>{c.text}</td><td className="mono">{c.value || "–"}</td>
              <td className="mono sub-cell">step {c.step_id ?? "–"} · {c.field_path}</td><td className="mono">{c.recorded ?? "–"}</td>
              <td>{c.verified ? <Badge tone="green" dot>yes</Badge> : <span className="sub">{c.reason}</span>}</td></tr>))}</tbody>
        </table></div></Card>
      )}
      {tab === "steps" && (
        <Card flush subtitle="Every tool and model call, each with its own hash">
          <div className="table-wrap"><table className="data compact">
            <thead><tr><th>#</th><th>Step</th><th>Kind</th><th>Written by</th><th>OK</th><th className="num">ms</th><th className="num">Tokens in / out</th><th>Hash</th></tr></thead>
            <tbody>{run.steps.map((s) => <StepRow key={s.id} s={s} pseudo={run.pseudonyms} />)}</tbody>
          </table></div>
          {run.children.length > 0 && <p className="sub">Delegated over A2A: {run.children.map((c) => <Fragment key={c.id}><button className="link" onClick={() => openAgentRun(c.id)}>run {c.id} ({c.agent_key.replace("_", " ")})</button> </Fragment>)}</p>}
        </Card>
      )}
    </>
  );
}

const AGENT_KEYS: [string, string][] = [["report_drafter", "Report drafter"], ["incident_investigator", "Incident investigator"], ["audit_assistant", "Audit assistant"],
  ["risk_identifier", "Risk identifier"], ["risk_assessor", "Risk assessor"], ["compliance_analyst", "Compliance analyst"]];

export function AgentRuns({ me, runId, onRun }: { me: User; runId: number | null; onRun: (id: number | null) => void }) {
  const [agent, setAgent] = useState("");
  const list = useLoad<AgentRunRow[]>(() => agents.runs(agent || undefined), [agent]);
  useEffect(() => {                                   // keep the list fresh while something runs
    if (runId || !(list.data ?? []).some((r) => r.state === "working" || r.state === "submitted")) return;
    const t = window.setTimeout(list.reload, 4000);
    return () => window.clearTimeout(t);
  }, [list.data, runId]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (runId) return <RunDetail id={runId} onBack={() => { onRun(null); list.reload(); }} />;
  return (
    <>
      <PageHeader title="Agent runs" subtitle="Every job an AI agent did: what it was asked, what came of it, and who acts next" how="Agents start by themselves (a new incident, new risk signals, an approved change) or when a person presses an AI button. Each one only reads the records; the gateway checks its numbers, and nothing it drafts is used until a person accepts it. Open a run to see its draft, the numbers checked and every step it took."
        actions={<span className="row gap">
          <select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent"><option value="">All agents</option>
            {AGENT_KEYS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          {can(me, "audit") && <AgentButton label="Prepare internal audit" start={() => agents.prepareAudit(20)} />}
          <Button icon={RefreshCw} onClick={list.reload}>Refresh</Button></span>} />
      {list.error && <Notice tone="error">{list.error}</Notice>}
      <Card flush>
        {(list.data ?? []).length === 0 ? <Empty icon={Bot} title="No agent runs yet">Start one from an assessment, an incident or this page.</Empty> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Run</th><th>What the agent was asked</th><th>Started</th><th>Result</th><th>Next</th></tr></thead>
            <tbody>{(list.data ?? []).map((r) => (
              <tr key={r.id} className="clickable" onClick={() => onRun(r.id)}>
                <td className="num">{r.id}</td>
                <td><strong>{r.agent_label}</strong><div>{r.task}</div></td>
                <td className="sub-cell">{r.started_how}<div className="sub">{when(r.started_utc)}</div></td>
                <td><RunBadge s={r.state} /><div className="sub">{r.outcome}</div></td>
                <td className="sub-cell">{r.next}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>
      <p className="hint"><ShieldCheck size={14} aria-hidden /> Agents see people only as pseudonyms (person-xxxxxx); auditors can see who is behind each one in a run's ledger.</p>
    </>
  );
}
