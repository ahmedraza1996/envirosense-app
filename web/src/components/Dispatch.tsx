import { useEffect, useState } from "react";
import { CheckCircle2, Siren } from "lucide-react";
import { api, Dispatch, DispatchBoard, DispatchDetail, DispatchStatus, FieldView, User } from "../api";
import { Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader } from "../ui";
import { Kpi } from "./Governance";

// Dispatch: every confirmed alert sent to the responders, how fast they acknowledged it, and what they found on the ground.
// The responders answer through the link in their email (FieldPage, no sign-in); an officer can record an answer given by phone.

export const STATUS: Record<DispatchStatus, { label: string; tone: "blue" | "amber" | "green" | "red" | "neutral" }> = {
  sent: { label: "Waiting for acknowledgement", tone: "amber" }, received: { label: "Received", tone: "blue" }, team_sent: { label: "Team sent", tone: "blue" },
  confirmed_ground: { label: "Confirmed on the ground", tone: "green" }, not_as_described: { label: "Not as described", tone: "red" },
  stood_down: { label: "Stood down", tone: "neutral" },
};
const ACTIONS: [string, string][] = [["received", "Received"], ["team_sent", "Team sent"], ["confirmed_ground", "Damage confirmed on the ground"],
  ["not_as_described", "Not as described on the ground"], ["note", "Add a note only"]];
const pct = (x: number | null) => (x == null ? "–" : `${Math.round(x * 100)}%`);

function StatusBadge({ d }: { d: Dispatch }) {
  if (d.overdue) return <Badge tone="red" dot>Overdue{d.level ? `, escalated ${d.level}×` : ""}</Badge>;
  const s = STATUS[d.status];
  return <Badge tone={s.tone} dot>{s.label}{d.status === "sent" && d.level ? `, escalated ${d.level}×` : ""}</Badge>;
}

function DispatchModal({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const [d, setD] = useState<DispatchDetail | null>(null);
  const [action, setAction] = useState("received");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.dispatch(id).then(setD).catch((e) => setError(String(e))); }, [id]);
  const final = d && ["confirmed_ground", "not_as_described", "stood_down"].includes(d.status);
  const save = () => api.dispatchUpdate(id, action, note).then((x) => { setD(x); setNote(""); setError(null); onChanged(); })
    .catch((e) => setError(String(e).replace(/^Error: /, "")));
  return (
    <Modal open title={d ? `${d.name} · ${d.alert_id}` : "Dispatch"} subtitle={d ? `${d.severity} severity · sent ${d.sent_utc} UTC by ${d.sent_by}` : undefined} onClose={onClose} width={620}
      footer={<Button onClick={onClose}>Close</Button>}>
      {!d ? <p className="empty-note">{error ?? "Loading…"}</p> : (
        <>
          <ul className="plain-list">{d.lines.map((l) => <li key={l}>{l}</li>)}</ul>
          <h3 className="sub-head">What happened</h3>
          <ol className="timeline">
            {d.timeline.map((e, i) => (
              <li key={i}><strong>{e.at}</strong> · {ACTIONS.find(([k]) => k === e.action)?.[1] ?? e.action.replace("_", " ")}
                {" "}<span className="subtle">by {e.actor}{e.via === "link" ? " (response link)" : e.via === "system" ? "" : " (recorded in the app)"}</span>
                {e.note && <div className="subtle">“{e.note}”</div>}</li>
            ))}
          </ol>
          {!final && (
            <>
              <h3 className="sub-head">Record what the responders told you (by phone or radio)</h3>
              <div className="form-grid">
                <Field label="Response"><select value={action} onChange={(e) => setAction(e.target.value)}>{ACTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
                <Field label="Note"><input type="text" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="Who called, what they found" /></Field>
              </div>
              <Button variant="primary" onClick={() => void save()}>Record</Button>
            </>
          )}
          {error && <Notice tone="error">{error}</Notice>}
        </>
      )}
    </Modal>
  );
}

export function DispatchBoardView({ me }: { me: User }) {
  void me;
  const [b, setB] = useState<DispatchBoard | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [filter, setFilter] = useState<"open" | "all">("open");
  const load = () => api.dispatchBoard().then(setB).catch(() => setB({ dispatches: [], counts: {}, field: { results: 0, confirmed_ground: 0, not_as_described: 0, precision: null, window: 30 } }));
  useEffect(() => { void load(); const t = setInterval(() => void load(), 30000); return () => clearInterval(t); }, []);
  const list = (b?.dispatches ?? []).filter((d) => filter === "all" || !["confirmed_ground", "not_as_described", "stood_down"].includes(d.status));
  const acked = (b?.dispatches ?? []).filter((d) => d.ack_minutes != null);
  const median = acked.length ? [...acked].map((d) => d.ack_minutes as number).sort((x, y) => x - y)[Math.floor(acked.length / 2)] : null;
  return (
    <div className="page-inner">
      <PageHeader title="Dispatch" subtitle="Confirmed alerts sent to the responders: whether they acknowledged them and what they found on the ground."
        how="When an officer confirms an alert, the unit's responders get an email with the place, the damage, what is nearby and a link to report back (no sign-in). If nobody acknowledges in time (30 minutes for high, 2 hours for medium; settings), it goes again one unit up and to the officers. A retraction tells them to stand down. Field results are ground truth: they give the field precision and feed the false-alarm sensor." />
      {b && (
        <div className="kpis">
          <Kpi label="Waiting for acknowledgement" value={String(b.counts.sent ?? 0)} tone={(b.counts.overdue ?? 0) > 0 ? "red" : "neutral"} sub={`${b.counts.overdue ?? 0} overdue`} />
          <Kpi label="Teams on the way" value={String((b.counts.received ?? 0) + (b.counts.team_sent ?? 0))} sub={`${b.counts.team_sent ?? 0} team sent`} />
          <Kpi label="Median time to acknowledge" value={median == null ? "–" : `${median} min`} sub={`${acked.length} acknowledged`} />
          <Kpi label="Field precision" value={pct(b.field.precision)} tone={b.field.precision != null && b.field.precision < 0.7 ? "red" : "neutral"}
            sub={`${b.field.confirmed_ground} confirmed, ${b.field.not_as_described} not as described`} />
        </div>
      )}
      <Card flush title={`${list.length} ${filter === "open" ? "open" : ""} ${list.length === 1 ? "dispatch" : "dispatches"}`}
        actions={<div className="segmented" role="group" aria-label="Show"><button aria-pressed={filter === "open"} onClick={() => setFilter("open")}>Open</button><button aria-pressed={filter === "all"} onClick={() => setFilter("all")}>All</button></div>}>
        {!b ? <p className="empty-note" style={{ padding: 20 }}>Loading…</p> : list.length === 0 ? (
          <Empty icon={Siren} title={filter === "open" ? "Nothing waiting" : "No dispatches yet"}>An alert is dispatched when an officer confirms it.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="data clickable">
              <thead><tr><th>Area</th><th>Severity</th><th>Sent</th><th>Status</th><th className="end">Acknowledged after</th><th className="end">Damaged</th></tr></thead>
              <tbody>
                {list.map((d) => (
                  <tr key={d.id} onClick={() => setOpen(d.id)} tabIndex={0} onKeyDown={(k) => { if (k.key === "Enter") setOpen(d.id); }}>
                    <td><strong>{d.name}</strong><div className="subtle">{d.alert_id}{d.facts.event ? ` · ${d.facts.event}` : ""}</div></td>
                    <td>{d.severity === "high" ? <Badge tone="red">High</Badge> : <Badge tone="amber">Medium</Badge>}</td>
                    <td className="nowrap">{d.sent_utc}</td>
                    <td><StatusBadge d={d} /></td>
                    <td className="end">{d.ack_minutes == null ? "–" : `${d.ack_minutes} min`}</td>
                    <td className="end">{d.facts.severe ?? "–"} of {d.facts.structures ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {open !== null && <DispatchModal id={open} onClose={() => setOpen(null)} onChanged={() => void load()} />}
    </div>
  );
}

/** The responders' page behind the link in a dispatch email: no sign-in, one alert, four answers. */
export function FieldPage({ token }: { token: string }) {
  const [v, setV] = useState<FieldView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [who, setWho] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.field(token).then(setV).catch(() => setError("This link is not valid. Call the officer who sent the alert.")); }, [token]);
  const send = (action: string) => {
    setBusy(true); setError(null);
    api.fieldRespond(token, action, note, who).then((x) => { setV(x); setNote(""); }).catch((e) => setError(String(e).replace(/^Error: /, ""))).finally(() => setBusy(false));
  };
  return (
    <main className="field-page">
      <header><strong>EnviroSense</strong> · damage alert</header>
      {!v ? <p>{error ?? "Loading…"}</p> : (
        <>
          <h1>{v.name}</h1>
          <p className="subtle">Alert {v.alert_id} · {v.severity} severity · sent {v.sent}</p>
          {v.status === "stood_down" && <Notice tone="warning">This alert was withdrawn. Do not act on it.</Notice>}
          {v.expired && v.status !== "stood_down" && <Notice tone="warning">This link has expired. Call the officer who sent the alert.</Notice>}
          <ul className="plain-list">{v.facts.map((l) => <li key={l}>{l.startsWith("Map: ") ? <a href={l.slice(5)} target="_blank" rel="noreferrer">Open the map</a> : l}</li>)}</ul>
          {v.crops && v.status !== "stood_down" && !v.expired && (
            <div className="pair field-crops"><figure><img src={api.fieldCropUrl(token, "pre")} alt="Before" /><figcaption>Before</figcaption></figure>
              <figure><img src={api.fieldCropUrl(token, "post")} alt="After" /><figcaption>After</figcaption></figure></div>
          )}
          {v.open ? (
            <section className="card field-answer">
              <h2>Report back</h2>
              <p className="subtle">Please acknowledge by {v.due}. If nobody answers, the alert goes one level up.</p>
              <label className="field"><span>Your name or team</span><input type="text" value={who} maxLength={80} onChange={(e) => setWho(e.target.value)} placeholder="e.g. Rescue 1122, Korangi station" /></label>
              <label className="field"><span>Note (needed for “Not as described”)</span><input type="text" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="What you found" /></label>
              <div className="field-buttons">
                {Object.entries(v.responses).map(([k, l]) => (
                  <Button key={k} variant={k === "confirmed_ground" ? "primary" : k === "not_as_described" ? "danger" : "secondary"} disabled={busy} onClick={() => send(k)}>{l}</Button>
                ))}
              </div>
            </section>
          ) : v.status !== "stood_down" && !v.expired && <Notice tone="success"><CheckCircle2 size={14} aria-hidden /> Thank you: the result is recorded.</Notice>}
          {error && <Notice tone="error">{error}</Notice>}
          {v.timeline.length > 0 && (
            <>
              <h3 className="sub-head">So far</h3>
              <ol className="timeline">{v.timeline.map((e, i) => <li key={i}><strong>{e.at}</strong> · {e.what}{e.note && <span className="subtle"> “{e.note}”</span>}</li>)}</ol>
            </>
          )}
          <p className="subtle small">{v.limits}</p>
        </>
      )}
    </main>
  );
}
