import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bot, Check, ChevronDown, ChevronRight, FileText, Pause, Play, RefreshCw, Rocket, Settings2, ShieldCheck, Sparkles, X } from "lucide-react";
import {
  AgentConfigBody, AgentConfigInfo, AgentInfo, AgentRegistry, AgentRun, AgentRunRow, AgentStep, AgentVersion, agents, can, openAgentRun, RunState, User,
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
      <div className="kpis small">
        <div className="kpi"><span className="kpi-label">Status</span><strong>{a.suspended ? "Suspended" : a.approved ? "Approved" : "Not released"}</strong>
          <span className="kpi-sub">{a.suspended ? a.suspend_reason : a.approved ? `version ${a.approved.version}` : "evaluation runs only"}</span></div>
        <div className="kpi"><span className="kpi-label">Running code</span><strong>{running?.version ?? "–"}</strong>
          <span className="kpi-sub">{running?.status === "approved" ? "is the approved version" : "differs from the approved version"}</span></div>
        <div className="kpi"><span className="kpi-label">Runs</span><strong>{a.stats.runs}</strong><span className="kpi-sub">{a.stats.passed} passed checks · {a.stats.checks_failed} refused · {a.stats.failed} failed</span></div>
        <div className="kpi"><span className="kpi-label">Tokens</span><strong>{a.stats.tokens.toLocaleString()}</strong><span className="kpi-sub">all runs</span></div>
        <div className="kpi" title="0.6 × share of runs that passed every check + 0.4 × share of outputs people kept, minus 0.1 per tool call refused; over its last 30 runs in real use. A policy stops an agent starting by itself while its score is low.">
          <span className="kpi-label">Trust score</span><strong>{a.trust?.score == null ? "–" : a.trust.score.toFixed(2)}</strong>
          <span className="kpi-sub">{!a.trust || a.trust.runs === 0 ? "no runs in real use yet" : `${a.trust.runs} runs · ${Math.round((a.trust.passed ?? 0) * 100)}% passed${a.trust.accepted == null ? "" : ` · ${Math.round(a.trust.accepted * 100)}% kept`}${a.trust.refused ? ` · ${a.trust.refused} refused calls` : ""}`}</span></div>
      </div>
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
  sensor_change: "sensor", framework_change: "risk framework", agent_version: "agent release", agent_config: "agent configuration" };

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
        subtitle="The change takes effect when a second administrator approves it. Changing the instructions, tools or output is not configuration: it makes a new version that must be evaluated and released."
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

export function AgentsPage({ me }: { me: User }) {
  const reg = useLoad<AgentRegistry>(agents.registry);
  const d = reg.data;
  return (
    <>
      <PageHeader title="Agents" subtitle="Three AI agents draft, investigate and prepare audits. They read through a tool server that checks every call, every number they write is checked against the records, and a person decides on every output."
        actions={<Button icon={RefreshCw} onClick={reg.reload}>Refresh</Button>} />
      {reg.error && <Notice tone="error">{reg.error}</Notice>}
      {d && (
        <>
          <div className="kpis">
            <div className={`kpi tone-${d.enabled ? "green" : "red"}`}><span className="kpi-label">Agents</span><strong>{d.enabled ? "On" : "Off"}</strong><span className="kpi-sub">threshold agents_enabled</span></div>
            <div className={`kpi tone-${d.tokens_today >= d.token_cap ? "red" : "neutral"}`}><span className="kpi-label">Tokens today</span>
              <strong>{d.tokens_today.toLocaleString()}</strong><span className="kpi-sub">cap {d.token_cap.toLocaleString()} (shared GPU server)</span></div>
            <div className="kpi"><span className="kpi-label">Protocol</span><strong>A2A 1.0</strong><span className="kpi-sub">signed agent cards · tools over MCP</span></div>
            <div className="kpi"><span className="kpi-label">Traces</span><strong>{d.trace_ui ? "Jaeger" : "Not exported"}</strong><span className="kpi-sub">{d.trace_ui ?? "the run ledger is complete without them"}</span></div>
          </div>
          {d.agents.map((a) => <AgentCard key={a.key} a={a} me={me} onChange={reg.reload} />)}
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
      {active && <Notice tone="info">The agent is working ({run.tool_calls} tool calls so far). This page updates by itself.</Notice>}
      {run.error && <Notice tone="error">{run.error}</Notice>}
      {!active && (
        <div className="kpis">
          <div className={`kpi tone-${ch.passed ? "green" : "red"}`}><span className="kpi-label">Checks</span><strong>{ch.passed ? "Passed" : "Refused"}</strong>
            <span className="kpi-sub">{ch.attempts ? `${ch.attempts} attempt${ch.attempts > 1 ? "s" : ""}` : ""}</span></div>
          <div className="kpi"><span className="kpi-label">Numbers checked</span><strong>{ch.claims_verified ?? 0} of {ch.numbers ?? 0}</strong><span className="kpi-sub">against the tool server's records</span></div>
          <div className="kpi"><span className="kpi-label">Calls</span><strong>{run.tool_calls} tools · {run.llm_calls} model</strong><span className="kpi-sub">{run.seconds}s</span></div>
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
        <Card flush subtitle="Tool calls are written by the tool server itself; model calls are reported by the agent and written by the gateway. Each row carries its own hash.">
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

export function AgentRuns({ me, runId, onRun }: { me: User; runId: number | null; onRun: (id: number | null) => void }) {
  const [agent, setAgent] = useState("");
  const list = useLoad<AgentRunRow[]>(() => agents.runs(agent || undefined), [agent]);
  useEffect(() => {                                   // keep the list fresh while something runs
    if (runId || !(list.data ?? []).some((r) => r.state === "working" || r.state === "submitted")) return;
    const t = window.setTimeout(list.reload, 4000);
    return () => window.clearTimeout(t);
  }, [list.data, runId]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (runId) return <RunDetail id={runId} onBack={() => { onRun(null); list.reload(); }} />;
  const subject = (r: AgentRunRow) => (r.subject.assessment_id ? String(r.subject.assessment_id) : r.subject.incident_id != null ? `incident ${r.subject.incident_id}`
    : r.subject.question ? "incident handling" : `audit, sample ${r.subject.traceability_sample ?? "–"}`);
  return (
    <>
      <PageHeader title="Agent runs" subtitle="Every run of every agent: what it was asked, whether its numbers passed the checks, and what the person decided. Nothing an agent drafts is used until a person accepts it."
        actions={<span className="row gap">
          <select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent"><option value="">All agents</option>
            <option value="report_drafter">Report drafter</option><option value="incident_investigator">Incident investigator</option><option value="audit_assistant">Audit assistant</option></select>
          {can(me, "audit") && <AgentButton label="Prepare internal audit" start={() => agents.prepareAudit(20)} />}
          <Button icon={RefreshCw} onClick={list.reload}>Refresh</Button></span>} />
      {list.error && <Notice tone="error">{list.error}</Notice>}
      <Card flush>
        {(list.data ?? []).length === 0 ? <Empty icon={Bot} title="No agent runs yet">Start one from an assessment, an incident or this page.</Empty> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Run</th><th>Agent</th><th>About</th><th>State</th><th className="num">Numbers checked</th><th className="num">Tokens</th><th>Asked by</th><th>Decision</th></tr></thead>
            <tbody>{(list.data ?? []).map((r) => (
              <tr key={r.id} className="clickable" onClick={() => onRun(r.id)}>
                <td className="num">{r.id}</td>
                <td>{r.agent_label}<div className="sub">{r.version}{r.purpose === "evaluation" ? " · evaluation" : ""}{r.parent_run_id ? ` · delegated by ${r.parent_run_id}` : ""}</div></td>
                <td className="mono sub-cell">{subject(r)}</td>
                <td><RunBadge s={r.state} /></td>
                <td className="num">{r.checks?.numbers != null ? `${r.checks.claims_verified ?? 0} / ${r.checks.numbers}` : "–"}</td>
                <td className="num">{r.tokens.toLocaleString()}</td>
                <td>{r.requested_by}<div className="sub">{when(r.started_utc)}</div></td>
                <td>{r.decision ? <Badge tone={r.decision === "rejected" ? "amber" : "green"}>{r.decision}</Badge> : r.state === "completed" && r.purpose === "use" ? <Badge tone="blue">waiting</Badge> : "–"}</td>
              </tr>))}</tbody>
          </table></div>)}
      </Card>
      <p className="hint"><ShieldCheck size={14} aria-hidden /> Agents see people only as pseudonyms (person-xxxxxx); auditors can see who is behind each one in a run's ledger.</p>
    </>
  );
}
