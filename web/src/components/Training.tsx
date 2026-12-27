import { useEffect, useMemo, useState } from "react";
import { Archive, Database, History, Play, Plus, RefreshCw, Send, XCircle } from "lucide-react";
import { can, User } from "../api";
import { Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader, Tone, when } from "../ui";
import { Kpi, Loading, msg, useLoad } from "./Governance";
import {
  Dataset, DatasetState, Epoch, NewDataset, ParamSpec, PendingRun, Recipe, RunState, SplitCounts, training, TrainingApproval, TrainingOverview,
  TrainingRun,
} from "../trainingApi";

/** Model training: datasets are checked and approved by a second person; a run is a recipe with checked values, approved by a second person,
 *  and started by the runner when the server has room. The server decides who may do what (iam.route_policy, api/training.py). */

const DS_TONE: Record<DatasetState, Tone> = { checking: "neutral", ready: "blue", failed: "red", approved: "green", retired: "neutral" };
const DS_LABEL: Record<DatasetState, string> = { checking: "Checking", ready: "Checked, not approved", failed: "Check failed", approved: "Approved", retired: "Retired" };
const RUN_TONE: Record<RunState, Tone> = { historical: "violet", queued: "amber", running: "blue", completed: "green", failed: "red", cancelled: "neutral" };
const RUN_LABEL: Record<RunState, string> = { historical: "Before the application", queued: "Queued", running: "Running", completed: "Completed", failed: "Failed", cancelled: "Cancelled" };
const num = (x: number | null | undefined, d = 3) => (x == null ? "–" : x.toFixed(d));
const short = (h: string | null | undefined) => (h ? h.slice(0, 12) : "–");
const splits = (d: Dataset) => Object.entries(d.counts).filter(([k]) => !k.startsWith("_")) as [string, SplitCounts][];
const approved = (outcome: TrainingApproval, what: string) =>
  outcome.status === "pending" ? `Request ${outcome.id} filed: another person with the approving permission must approve it before ${what}.` : `Approved at once (request ${outcome.id}): you are the only person who may approve this.`;

export function Training({ me }: { me: User }) {
  const ov = useLoad(training.overview);
  const [tab, setTab] = useState<"datasets" | "runs">("runs");
  const [done, setDone] = useState<string | null>(null);
  const o = ov.data;
  const mayAsk = !!o?.can_request || can(me, "model_approve");
  return (
    <>
      <PageHeader title="Training" subtitle="Datasets and training runs of the damage model. Nothing trains until a second person approves both the data and the run." />
      {done && <Notice tone="success" onClose={() => setDone(null)}>{done}</Notice>}
      <Loading l={ov} />
      {o && (
        <div className="kpis">
          <Kpi label="Runner" value={o.runner.active ? "On" : "Off"} tone={o.runner.active ? "green" : "amber"}
            sub={o.runner.active ? `${o.runner.host ?? ""} · ${o.runner.state ?? ""}` : o.runner.last_seen_utc ? `last seen ${when(o.runner.last_seen_utc)}` : "not started (app/scripts/trainer.sh start)"} />
          <Kpi label="Queued" value={String(o.runs.queued ?? 0)} tone={(o.runs.queued ?? 0) ? "amber" : "neutral"} />
          <Kpi label="Running" value={String(o.runs.running ?? 0)} tone={(o.runs.running ?? 0) ? "blue" : "neutral"} sub="at most one" />
          <Kpi label="Completed" value={String(o.runs.completed ?? 0)} sub={`${o.runs.historical ?? 0} from before the application`} />
          <Kpi label="Approved datasets" value={String(o.datasets.approved ?? 0)} sub={`${o.datasets.ready ?? 0} waiting for approval`} />
        </div>
      )}
      <WhoDoesWhat o={o} />
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "runs"} onClick={() => setTab("runs")}>Training runs</button>
        <button role="tab" aria-selected={tab === "datasets"} onClick={() => setTab("datasets")}>Datasets</button>
      </div>
      {tab === "datasets" ? <Datasets mayAsk={mayAsk} onDone={(t) => { setDone(t); ov.reload(); }} />
        : <Runs me={me} o={o} mayAsk={mayAsk} onDone={(t) => { setDone(t); ov.reload(); }} />}
    </>
  );
}

function WhoDoesWhat({ o }: { o: TrainingOverview | null }) {
  const perm = o?.approver_permission ?? "model_approve";
  return (
    <Card title="Who does what">
      <div className="two-col">
        <ol style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }}>
          <li><strong>Requester</strong> (holds <code>{perm}</code>): registers a dataset folder with its source, licence and rights, and asks for a run: a recipe, a dataset and values within the recipe's limits.</li>
          <li><strong>Second approver</strong> (a different person with <code>{perm}</code>): approves the dataset, then the run. Whoever registered a dataset cannot approve it.{o ? ` Other approvers now: ${o.other_approvers}.` : ""}</li>
          <li><strong>Runner</strong> (no person): starts approved runs one at a time, records each epoch and the result. The requester or an approver can cancel.</li>
        </ol>
        <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }} className="sub">
          <li>Only the recipes listed below run; no free commands.</li>
          <li>At most {Math.round((o?.caps.gpu_mem_frac ?? 0.6) * 100)}% of one GPU, and only when that much is free.</li>
          <li>No start with less than {o?.caps.min_free_ram_gb ?? 2} GB of free memory; the run waits instead.</li>
          <li>A failed run is not retried by itself. The dataset's files are checked against the approved manifest before every run.</li>
          <li>Every step is in the audit log; approvals are in the decision log.</li>
        </ul>
      </div>
    </Card>
  );
}

/* ---------------------------------------------------------------------------------------------- Datasets */

function Datasets({ mayAsk, onDone }: { mayAsk: boolean; onDone: (t: string) => void }) {
  const list = useLoad(training.datasets);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState<NewDataset>({ id: "", name: "", path: "", source: "", licence: "", rights_note: "" });
  const [asking, setAsking] = useState<{ d: Dataset; kind: "approve" | "retire" } | null>(null);
  const guide = useLoad(training.layout);
  const [mode, setMode] = useState<"folder" | "upload">("folder");
  const [file, setFile] = useState<File | null>(null);
  const [sheetFor, setSheetFor] = useState<Dataset | null>(null);
  const [sheet, setSheet] = useState<Record<string, string>>({});
  const [fb, setFb] = useState<{ id: string; name: string } | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof NewDataset) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  const register = async () => {
    setError(null); setBusy("register");
    try {
      const d = mode === "upload" && file ? await training.uploadDataset({ id: form.id, name: form.name, source: form.source, licence: form.licence, rights_note: form.rights_note }, file)
        : await training.registerDataset(form);
      setAdding(false); list.reload();
      onDone(d.state === "ready" ? `${d.id}: checked, ${d.files} files. Ask for approval before it is used.` : `${d.id}: the check failed. ${d.error ?? ""}`);
    } catch (e) { setError(msg(e)); } finally { setBusy(null); }
  };
  const check = async (d: Dataset) => {
    setError(null); setBusy(d.id);
    try { const r = await training.checkDataset(d.id); list.reload(); onDone(`${d.id}: ${DS_LABEL[r.state].toLowerCase()}, manifest ${short(r.manifest_sha256)}.`); }
    catch (e) { setError(msg(e)); } finally { setBusy(null); }
  };
  const saveSheet = async () => {
    if (!sheetFor) return;
    setError(null);
    try { await training.setDatasheet(sheetFor.id, sheet); setSheetFor(null); list.reload(); onDone(`${sheetFor.id}: datasheet saved.`); } catch (e) { setError(msg(e)); }
  };
  const buildFeedback = async () => {
    if (!fb) return;
    setError(null); setBusy("feedback");
    try { const d = await training.feedbackDataset(fb.id, fb.name); setFb(null); list.reload(); onDone(`${d.id}: ${d.files} files from reviewed alerts. Write its datasheet, then ask for approval.`); }
    catch (e) { setError(msg(e)); } finally { setBusy(null); }
  };
  const hasSheet = (d: Dataset) => (guide.data?.datasheet_required ?? ["composition", "collection", "uses", "limits"]).every((k) => (d.datasheet?.[k] ?? "").length >= 10);
  const decide = async () => {
    if (!asking) return;
    setError(null);
    try {
      if (asking.kind === "approve") onDone(approved((await training.requestDatasetApproval(asking.d.id, reason)).approval, "the dataset can be used"));
      else { await training.retireDataset(asking.d.id, reason); onDone(`${asking.d.id} retired.`); }
      setAsking(null); list.reload();
    } catch (e) { setError(msg(e)); }
  };

  return (
    <>
      {error && !adding && !asking && !sheetFor && !fb && <Notice tone="error" onClose={() => setError(null)}>{error}</Notice>}
      <Card title="How to organise a dataset" subtitle="The layout the training script reads (the xBD layout). An xBD download can be registered as it is.">
        {guide.data ? <>
          <pre className="layout-tree">{guide.data.tree}</pre>
          <ul className="sub">{guide.data.rules.map((r) => <li key={r}>{r}</li>)}</ul>
          <p className="sub">Register a folder inside <code>data/</code> on the server, or upload it as .zip, .tar or .tar.gz (up to {guide.data.archive_limit_gb} GB). Then write its datasheet and ask for approval. The full guide is <code>app/docs/training_data.md</code>.</p>
        </> : <Loading l={guide} />}
      </Card>
      <Card flush title="Datasets" subtitle="Folders in the xBD layout (<split>/images, labels, targets). The manifest is a hash of every file's name and size and of every label file's content."
        actions={mayAsk && <div className="row gap"><Button icon={History} onClick={() => { setError(null); setFb({ id: "", name: "" }); }}>Build from reviewed alerts</Button>
          <Button variant="primary" icon={Plus} onClick={() => { setError(null); setAdding(true); }}>Register dataset</Button></div>}>
        <Loading l={list} />
        {(list.data ?? []).length === 0 && !list.loading ? <Empty icon={Database} title="No dataset registered">Register the folder of an xBD-layout dataset to start.</Empty> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Dataset</th><th>State</th><th>Pairs per split</th><th>Manifest</th><th>Source and rights</th><th className="end" /></tr></thead>
            <tbody>{(list.data ?? []).map((d) => (
              <tr key={d.id}>
                <td><strong>{d.name}</strong>{d.layout === "feedback" && <> <Badge tone="violet">feedback: for checking, not training</Badge></>}<div className="mono-sm">{d.id}</div><div className="mono-sm sub">{d.path}</div>
                  <div className="sub">Registered by {d.registered_by}, {when(d.registered_utc)}</div></td>
                <td><Badge tone={DS_TONE[d.state]} dot>{DS_LABEL[d.state]}</Badge>
                  {d.pending_approval && <div className="sub">Approval asked (request {d.pending_approval.id}) by {d.pending_approval.requested_by}</div>}
                  {d.approved_by && d.state !== "retired" && <div className="sub">Approved by {d.approved_by}{d.self_approved ? " (only approver)" : ""}, {when(d.approved_utc)}</div>}
                  {d.error && <div className="sub" style={{ color: "var(--red, #B3261E)" }}>{d.error}</div>}</td>
                <td>{splits(d).length ? <div className="stack">{splits(d).map(([s, c]) => <span key={s} className="nowrap">{s}: <strong>{c.pairs}</strong>
                  <span className="sub"> ({c.images} images, {c.labels} labels, {c.with_targets === c.pairs ? "masks" : `${c.with_targets} with masks`})</span></span>)}</div> : "–"}
                  {d.notes.map((n, i) => <div key={i} className="sub">{n}</div>)}</td>
                <td className="mono-sm" title={d.manifest_sha256 ?? ""}>{short(d.manifest_sha256)}<div className="sub">{d.files ?? 0} files{d.checked_utc ? `, checked ${when(d.checked_utc)}` : ""}</div></td>
                <td><div className="stack"><span>{d.source}</span><span className="sub">Licence: {d.licence}</span><span className="sub">{d.rights_note}</span></div></td>
                <td className="end">{mayAsk && d.state !== "retired" && <div className="row-tools">
                  <Button size="sm" icon={RefreshCw} disabled={busy === d.id} onClick={() => void check(d)}>{busy === d.id ? "Checking…" : "Check again"}</Button>
                  {d.state !== "approved" && <Button size="sm" onClick={() => { setError(null); setSheet({ ...(d.datasheet ?? {}) }); setSheetFor(d); }}>{hasSheet(d) ? "Datasheet" : "Write datasheet"}</Button>}
                  {d.state === "ready" && !d.pending_approval && <Button size="sm" icon={Send} disabled={!hasSheet(d)} title={hasSheet(d) ? "" : "Write the datasheet first"} onClick={() => { setError(null); setReason(""); setAsking({ d, kind: "approve" }); }}>Request approval</Button>}
                  <Button size="sm" icon={Archive} onClick={() => { setError(null); setReason(""); setAsking({ d, kind: "retire" }); }}>Retire</Button>
                </div>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      <Modal open={adding} title="Register a dataset" subtitle="The folder is checked and hashed now. It cannot be used for training until a second person approves it." onClose={() => setAdding(false)} width={640}
        footer={<><Button onClick={() => setAdding(false)}>Cancel</Button><Button variant="primary" disabled={!!busy || form.rights_note.trim().length < 10 || !form.id || (mode === "folder" ? !form.path : !file)}
          onClick={() => void register()}>{busy ? "Checking the files…" : "Register and check"}</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        <div className="form-grid">
          <Field label="Id" hint="Lower case, digits and _ (for example xbd_2024)."><input type="text" value={form.id} onChange={set("id")} /></Field>
          <Field label="Name"><input type="text" value={form.name} onChange={set("name")} /></Field>
          <Field label="Where the files are" wide><select value={mode} onChange={(e) => setMode(e.target.value as "folder" | "upload")}>
            <option value="folder">A folder on the server</option><option value="upload">Upload an archive (.zip, .tar, .tar.gz)</option></select></Field>
          {mode === "folder" ? <Field label="Folder" hint="On the server, inside the data folder (for example data/xbd). The layout is shown on this tab." wide><input type="text" value={form.path} onChange={set("path")} /></Field>
            : <Field label="Archive" hint="One folder in the layout shown on this tab, packed as .zip or .tar.gz." wide><input type="file" accept=".zip,.tar,.gz,.tgz" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>}
          <Field label="Source" hint="Where the data comes from."><input type="text" value={form.source} onChange={set("source")} /></Field>
          <Field label="Licence"><input type="text" value={form.licence} onChange={set("licence")} /></Field>
          <Field label="Rights" hint="Why we may train on it (at least 10 characters)." wide><textarea rows={2} value={form.rights_note} onChange={set("rights_note")} /></Field>
        </div>
      </Modal>
      <Modal open={!!sheetFor} title={`Datasheet of ${sheetFor?.id ?? ""}`} subtitle="Required before the dataset is put forward for approval; fixed once it is approved (after Gebru et al., Datasheets for Datasets)."
        onClose={() => setSheetFor(null)} width={720} footer={<><Button onClick={() => setSheetFor(null)}>Cancel</Button><Button variant="primary" onClick={() => void saveSheet()}>Save datasheet</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {Object.entries(guide.data?.datasheet ?? {}).map(([k, label]) => <Field key={k} label={`${label}${guide.data?.datasheet_required.includes(k) ? " (required)" : ""}`} wide>
          <textarea rows={2} value={sheet[k] ?? ""} onChange={(e) => setSheet({ ...sheet, [k]: e.target.value })} /></Field>)}
      </Modal>
      <Modal open={!!fb} title="Build a feedback dataset from reviewed alerts" subtitle="Every alert people confirmed, dismissed or retracted, with its outline, hazard, model and reason. For checking and calibrating the model; it cannot train it (no building outlines)."
        onClose={() => setFb(null)} footer={<><Button onClick={() => setFb(null)}>Cancel</Button><Button variant="primary" disabled={!fb?.id || (fb?.name ?? "").length < 3 || busy === "feedback"} onClick={() => void buildFeedback()}>Build</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {fb && <div className="form-grid"><Field label="Id"><input type="text" value={fb.id} onChange={(e) => setFb({ ...fb, id: e.target.value })} /></Field>
          <Field label="Name"><input type="text" value={fb.name} onChange={(e) => setFb({ ...fb, name: e.target.value })} /></Field></div>}
      </Modal>
      <Modal open={!!asking} title={asking?.kind === "approve" ? `Request approval of ${asking?.d.id}` : `Retire ${asking?.d.id ?? ""}`} onClose={() => setAsking(null)}
        footer={<><Button onClick={() => setAsking(null)}>Cancel</Button><Button variant="primary" disabled={reason.trim().length < 10} onClick={() => void decide()}>
          {asking?.kind === "approve" ? "Send request" : "Retire"}</Button></>}>
        {error && <Notice tone="error">{error}</Notice>}
        {asking?.kind === "approve" && <p className="hint">The approval is for exactly these files (manifest {short(asking.d.manifest_sha256)}). If they change, the dataset stops being usable.</p>}
        <Field label="Reason" hint="At least 10 characters." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>
    </>
  );
}

/* ---------------------------------------------------------------------------------------------- Runs */

function Runs({ me, o, mayAsk, onDone }: { me: User; o: TrainingOverview | null; mayAsk: boolean; onDone: (t: string) => void }) {
  const list = useLoad(training.runs);
  const datasets = useLoad(training.datasets);
  const [asking, setAsking] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const active = (list.data?.runs ?? []).some((r) => r.state === "running" || r.state === "queued");
  useEffect(() => {                                     // a queued or running run changes by itself: look again every 10 s
    if (!active) return;
    const t = window.setInterval(list.reload, 10000);
    return () => window.clearInterval(t);
  }, [active, list.reload]);
  const runs = list.data?.runs ?? [];
  const history = async () => {
    setError(null);
    try { const r = await training.importHistory(); list.reload(); onDone(r.imported.length ? `Imported ${r.imported.length} run(s) made before the application.` : "Nothing new to import."); }
    catch (e) { setError(msg(e)); }
  };
  return (
    <>
      {error && <Notice tone="error" onClose={() => setError(null)}>{error}</Notice>}
      {(list.data?.pending ?? []).length > 0 && <Card title="Waiting for approval" subtitle="Open Approvals to decide; you cannot approve your own request.">
        <div className="table-wrap"><table className="data compact">
          <thead><tr><th>Run</th><th>Recipe</th><th>Dataset</th><th>Values</th><th>Asked by</th></tr></thead>
          <tbody>{(list.data?.pending ?? []).map((p: PendingRun) => (
            <tr key={p.request}><td><strong>{p.name}</strong><div className="sub">request {p.request} · {p.reason}</div></td>
              <td>{o?.recipes[p.recipe]?.label ?? p.recipe}</td><td className="mono-sm">{p.dataset_id}</td>
              <td className="mono-sm">{Object.entries(p.params ?? {}).map(([k, v]) => `${k}=${v}`).join(" ")}{p.base_run ? ` · from ${p.base_run}` : ""}</td>
              <td>{p.requested_by}<div className="sub">{when(p.requested_utc)}</div></td></tr>))}</tbody>
        </table></div>
      </Card>}
      <Card flush title="Training runs" subtitle="Click a run for its curves, epochs and log."
        actions={mayAsk && <div className="row-tools">
          <Button icon={History} onClick={() => void history()}>Import earlier runs</Button>
          <Button variant="primary" icon={Play} onClick={() => setAsking(true)}>Request a run</Button></div>}>
        <Loading l={list} />
        {runs.length === 0 && !list.loading ? <Empty icon={Play} title="No training runs yet">Import the runs made by hand before the application, or request one.</Empty> : (
          <div className="table-wrap"><table className="data clickable">
            <thead><tr><th>Run</th><th>State</th><th>Dataset</th><th className="num">Epochs</th><th className="num">Best validation</th><th className="num">Test score</th><th>Asked and approved</th></tr></thead>
            <tbody>{runs.map((r) => (
              <tr key={r.id} onClick={() => setOpen(r.id)} tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") setOpen(r.id); }}>
                <td><strong>{r.name}</strong> {r.smoke && <Badge tone="amber">Smoke test, trains nothing</Badge>}<div className="sub">{r.recipe_label}{r.base_run ? ` · continues ${r.base_run}` : ""}</div></td>
                <td><Badge tone={RUN_TONE[r.state]} dot>{RUN_LABEL[r.state]}</Badge>{r.note && <div className="sub">{r.note}</div>}
                  {r.error && <div className="sub" style={{ color: "var(--red, #B3261E)" }}>{r.error.slice(0, 160)}</div>}</td>
                <td className="mono-sm">{r.dataset_id ?? "–"}</td>
                <td className="num">{r.epochs_done}</td><td className="num">{num(r.val_best)}</td><td className="num"><strong>{num(r.test_score)}</strong></td>
                <td>{r.origin === "historical" ? <span className="sub">Trained by hand</span> : <div className="stack"><span>{r.requested_by}</span>
                  <span className="sub">approved by {r.approved_by}{r.self_approved ? " (only approver)" : ""}</span><span className="sub">{when(r.finished_utc ?? r.started_utc ?? r.queued_utc)}</span></div>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
      </Card>
      {o && <RequestRun open={asking} o={o} datasets={(datasets.data ?? []).filter((d) => d.state === "approved")} runs={runs} onClose={() => setAsking(false)}
        onDone={(t) => { setAsking(false); list.reload(); onDone(t); }} />}
      {open !== null && <RunDetail id={open} me={me} mayAsk={mayAsk} onClose={() => setOpen(null)} onChanged={() => list.reload()} />}
    </>
  );
}

function RequestRun({ open, o, datasets, runs, onClose, onDone }:
  { open: boolean; o: TrainingOverview; datasets: Dataset[]; runs: TrainingRun[]; onClose: () => void; onDone: (t: string) => void }) {
  const keys = Object.keys(o.recipes);
  const [rk, setRk] = useState(keys.find((k) => !o.recipes[k].smoke) ?? keys[0]);
  const r: Recipe | undefined = o.recipes[rk];
  const [values, setValues] = useState<Record<string, string>>({});
  const [ds, setDs] = useState(""), [name, setName] = useState(""), [base, setBase] = useState(""), [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (r) setValues(Object.fromEntries(Object.entries(r.params).map(([k, s]) => [k, String(s.default)]))); setBase(""); }, [rk]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!ds && datasets[0]) setDs(datasets[0].id); }, [datasets, ds]);
  const bases = runs.filter((x) => (x.state === "completed" || x.state === "historical") && x.has_last);
  const submit = async () => {
    setError(null);
    try {
      const params = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, r?.params[k].type === "choice" ? v : Number(v)]));
      onDone(approved((await training.requestRun({ recipe: rk, dataset_id: ds, name: name.trim(), reason, base_run: base || null, params })).approval, "the run is queued"));
    } catch (e) { setError(msg(e)); }
  };
  const input = (k: string, s: ParamSpec) => s.type === "choice"
    ? <select value={values[k] ?? ""} onChange={(e) => setValues({ ...values, [k]: e.target.value })}>{(s.choices ?? []).map((c) => <option key={String(c)} value={String(c)}>{String(c)}</option>)}</select>
    : <input type="number" min={s.min} max={s.max} step={s.type === "int" ? 1 : "any"} value={values[k] ?? ""} onChange={(e) => setValues({ ...values, [k]: e.target.value })} />;
  return (
    <Modal open={open} title="Request a training run" subtitle="A second person approves it; the runner then starts it when the server has room." onClose={onClose} width={720}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ds || name.trim().length < 3 || reason.trim().length < 10} onClick={() => void submit()}>Send request</Button></>}>
      {error && <Notice tone="error">{error}</Notice>}
      {datasets.length === 0 && <Notice tone="warning">No approved dataset yet. Register one under Datasets and have it approved first.</Notice>}
      <div className="form-grid">
        <Field label="Recipe" wide><select value={rk} onChange={(e) => setRk(e.target.value)}>{keys.map((k) => <option key={k} value={k}>{o.recipes[k].label}</option>)}</select></Field>
        {r && <p className="hint" style={{ gridColumn: "1 / -1", margin: 0 }}>{r.smoke && <><Badge tone="amber">Trains nothing</Badge> </>}{r.about}
          {r.needs_gpu ? " Needs a GPU." : " Runs without a GPU."} Script <code>{r.script}</code>{r.fixed_args.length ? <> with <code>{r.fixed_args.join(" ")}</code></> : null}.</p>}
        <Field label="Dataset" hint="Approved datasets only."><select value={ds} onChange={(e) => setDs(e.target.value)}>{datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.id})</option>)}</select></Field>
        <Field label="Run name" hint="Letters, digits, _ or -; becomes runs/<name>."><input type="text" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {r?.base_run && <Field label="Continue from" hint="Optional: starts from that run's last checkpoint." wide>
          <select value={base} onChange={(e) => setBase(e.target.value)}><option value="">Start from scratch</option>{bases.map((b) => <option key={b.id} value={b.name}>{b.name}</option>)}</select></Field>}
        {r && Object.entries(r.params).map(([k, s]) => (
          <Field key={k} label={s.label ?? k} hint={s.hint ?? (s.type === "choice" ? undefined : `${s.min} to ${s.max}`)}>{input(k, s)}</Field>))}
        <Field label="Reason" hint="What the run is for (at least 10 characters)." wide><input type="text" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

function RunDetail({ id, me, mayAsk, onClose, onChanged }: { id: number; me: User; mayAsk: boolean; onClose: () => void; onChanged: () => void }) {
  const d = useLoad(() => training.run(id), [id]);
  const [error, setError] = useState<string | null>(null);
  const r = d.data;
  const live = r?.state === "running" || r?.state === "queued";
  useEffect(() => {
    if (!live) return;
    const t = window.setInterval(d.reload, 5000);
    return () => window.clearInterval(t);
  }, [live, d.reload]);
  const cancel = async () => {
    setError(null);
    try { await training.cancelRun(id, ""); d.reload(); onChanged(); } catch (e) { setError(msg(e)); }
  };
  const loss = useMemo(() => (r?.epochs ?? []).filter((e) => e.loss != null).map((e) => [e.epoch, e.loss as number] as [number, number]), [r]);
  const val = useMemo(() => (r?.epochs ?? []).map((e) => [e.epoch, valScore(e)] as [number, number | null]).filter((p): p is [number, number] => p[1] != null), [r]);
  const mayCancel = !!r && live && !r.cancel_requested_by && (r.requested_by === me.username || mayAsk);
  return (
    <Modal open title={r ? `Run ${r.name}` : "Run"} subtitle={r ? `${r.recipe_label}${r.smoke ? " · smoke test, trains nothing" : ""}` : undefined} onClose={onClose} width={980}
      footer={<>{mayCancel && <Button variant="danger" icon={XCircle} onClick={() => void cancel()}>{r?.state === "running" ? "Stop the run" : "Cancel the run"}</Button>}<Button onClick={onClose}>Close</Button></>}>
      <Loading l={d} />
      {error && <Notice tone="error">{error}</Notice>}
      {r && <>
        {r.origin === "historical" && <Notice tone="info">Trained by hand before the application. Imported from {r.run_dir ? `runs/${r.run_dir.split(/[\\/]runs[\\/]/).pop()}` : "its run folder"} for the record; it was not requested or approved here.</Notice>}
        {r.cancel_requested_by && live && <Notice tone="warning">Stop asked by {r.cancel_requested_by}; the runner ends it within seconds.</Notice>}
        <div className="two-col">
          <dl className="facts">
            <dt>State</dt><dd><Badge tone={RUN_TONE[r.state]} dot>{RUN_LABEL[r.state]}</Badge>{r.note ? <div className="sub">{r.note}</div> : null}</dd>
            <dt>Dataset</dt><dd className="mono-sm">{r.dataset_id ?? "–"}</dd>
            {r.base_run && <><dt>Continues</dt><dd>{r.base_run}</dd></>}
            <dt>Reason</dt><dd>{r.reason}</dd>
            <dt>Asked by</dt><dd>{r.requested_by}{r.approval_id ? ` (request ${r.approval_id})` : ""}</dd>
            {r.approved_by && <><dt>Approved by</dt><dd>{r.approved_by}{r.self_approved ? " (only approver)" : ""}</dd></>}
          </dl>
          <dl className="facts">
            <dt>Queued</dt><dd>{r.queued_utc ?? "–"}</dd><dt>Started</dt><dd>{r.started_utc ?? "–"}{r.host ? ` on ${r.host}` : ""}</dd>
            <dt>Finished</dt><dd>{r.finished_utc ?? "–"}{r.exit_code != null ? ` (exit ${r.exit_code})` : ""}</dd>
            <dt>Best validation</dt><dd>{num(r.val_best)}</dd><dt>Test score</dt><dd><strong>{num(r.test_score)}</strong></dd>
            {r.candidate && <><dt>Model candidate</dt><dd className="mono-sm">{String(r.candidate.id)}</dd></>}
          </dl>
        </div>
        {r.error && <Notice tone="error">{r.error}</Notice>}
        {r.epochs.length > 0 ? <div className="two-col">
          <LineChart title="Training loss" points={loss} digits={3} />
          <LineChart title="Validation score" points={val} digits={3} markers />
        </div> : <p className="hint">No epochs recorded yet.</p>}
        {r.epochs.length > 0 && <details><summary>Epochs ({r.epochs.length})</summary>
          <div className="table-wrap"><table className="data compact">
            <thead><tr><th className="num">Epoch</th><th className="num">Loss</th><th className="num">Learning rate</th><th className="num">Validation</th><th className="num">Localisation F1</th><th className="num">Damage F1</th><th className="num">GPU GB</th><th className="num">Minutes</th></tr></thead>
            <tbody>{r.epochs.map((e) => <tr key={e.epoch}><td className="num">{e.epoch}</td><td className="num">{num(e.loss, 4)}</td><td className="num">{e.lr == null ? "–" : e.lr.toExponential(2)}</td>
              <td className="num">{num(valScore(e), 4)}</td><td className="num">{num(e.val?.loc_f1 ?? null, 4)}</td><td className="num">{num(e.val?.dmg_f1 ?? null, 4)}</td>
              <td className="num">{num(e.gpu_peak_gb, 1)}</td><td className="num">{num(e.minutes, 1)}</td></tr>)}</tbody>
          </table></div></details>}
        {r.argv.length > 0 && <details><summary>Command</summary><pre className="md">{r.argv.join(" ")}</pre></details>}
        {r.log_tail.length > 0 && <details open={live}><summary>Log (last {r.log_tail.length} lines)</summary><pre className="md">{r.log_tail.join("\n")}</pre></details>}
        {r.config && <details><summary>Configuration written by the run</summary><pre className="md">{JSON.stringify(r.config, null, 2)}</pre></details>}
      </>}
    </Modal>
  );
}

const valScore = (e: Epoch): number | null => (e.val ? (e.val.score ?? e.val.macro_f1 ?? null) : null);

/** One measure per chart (never two scales on one axis). Hover shows the epoch and value; the epoch table below is the table view. */
function LineChart({ title, points, digits = 3, markers }: { title: string; points: [number, number][]; digits?: number; markers?: boolean }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 440, H = 180, L = 46, R = 12, T = 12, B = 28;
  if (points.length === 0) return <div><h4 style={{ margin: "8px 0" }}>{title}</h4><p className="hint">Not measured yet.</p></div>;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1);
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y1 - y0 < 1e-9) { y0 -= 0.5; y1 += 0.5; }
  const pad = (y1 - y0) * 0.08;
  y0 -= pad; y1 += pad;
  const sx = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const path = points.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join(" ");
  const ticks = [y0 + pad, (y0 + y1) / 2, y1 - pad];
  const near = (clientX: number, rect: DOMRect) => {
    const x = x0 + ((clientX - rect.left) / rect.width * W - L) / (W - L - R) * (x1 - x0);
    return points.reduce((b, p, i) => (Math.abs(p[0] - x) < Math.abs(points[b][0] - x) ? i : b), 0);
  };
  const h = hover != null ? points[hover] : null;
  return (
    <figure style={{ margin: 0 }}>
      <figcaption style={{ fontWeight: 600, margin: "8px 0 4px" }}>{title}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={`${title} by epoch, from ${ys[0].toFixed(digits)} to ${ys[ys.length - 1].toFixed(digits)}`}
        onMouseMove={(e) => setHover(near(e.clientX, e.currentTarget.getBoundingClientRect()))} onMouseLeave={() => setHover(null)} style={{ overflow: "visible" }}>
        {ticks.map((t, i) => <g key={i}>
          <line x1={L} x2={W - R} y1={sy(t)} y2={sy(t)} stroke="var(--line)" strokeWidth={1} />
          <text x={L - 6} y={sy(t) + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)">{t.toFixed(digits)}</text></g>)}
        <text x={sx(x0)} y={H - 8} fontSize={11} fill="var(--ink-3)" textAnchor="start">epoch {x0}</text>
        <text x={sx(x1)} y={H - 8} fontSize={11} fill="var(--ink-3)" textAnchor="end">{Math.max(...xs)}</text>
        <path d={path} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {(markers || points.length === 1) && points.map((p) => <circle key={p[0]} cx={sx(p[0])} cy={sy(p[1])} r={4} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />)}
        {h && <g pointerEvents="none">
          <line x1={sx(h[0])} x2={sx(h[0])} y1={T} y2={H - B} stroke="var(--ink-3)" strokeWidth={1} strokeDasharray="3 3" />
          <circle cx={sx(h[0])} cy={sy(h[1])} r={5} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
          <text x={Math.min(sx(h[0]) + 8, W - R - 90)} y={T + 12} fontSize={12} fill="var(--ink)">epoch {h[0]}: {h[1].toFixed(digits)}</text></g>}
      </svg>
    </figure>
  );
}
