import { useEffect, useState } from "react";
import { ArrowLeft, FileText, Globe2, Plus, Upload as UploadIcon } from "lucide-react";
import { api, can, DISASTER_TYPES, EventDetail, EventReport, EventSample, EventSummary, NewEvent, titleCase, Upload, User } from "../api";
import { Badge, Button, Card, Empty, Field, IconButton, Modal, Notice, PageHeader, when } from "../ui";
import { StatusBadge } from "./AssessmentList";

// Events: a disaster an analyst records, and the before/after image pairs uploaded for it in one ZIP. Each pair is assessed as soon as it
// arrives (the background worker, approved model); the analyst opens a pair to review its alerts like any assessment.

const waiting = (a: Partial<EventDetail["alerts"]>) => (a.pending ?? 0) + (a.needs_info ?? 0);

function EventList({ events, onOpen, onNew, canCreate }: { events: EventSummary[] | null; onOpen: (id: string) => void; onNew: () => void; canCreate: boolean }) {
  return (
    <div className="page-inner">
      <PageHeader title="Events" subtitle="A disaster and the image pairs uploaded for it. Each pair is assessed when it arrives; you review the alerts."
        how="An analyst creates the event and uploads its before/after pairs as one ZIP. The approved model assesses every pair in the background, one at a time. Alerts stay drafts until an analyst proposes them and a different officer confirms them."
        actions={canCreate ? <Button variant="primary" icon={Plus} onClick={onNew}>New event</Button> : undefined} />
      <Card flush title={events === null ? "Events" : `${events.length} ${events.length === 1 ? "event" : "events"}`}>
        {events === null ? <p className="empty-note" style={{ padding: 20 }}>Loading events…</p> : events.length === 0 ? (
          <Empty icon={Globe2} title="No events yet">{canCreate ? <>Create one with <strong>New event</strong>, then upload its image pairs.</> : "An analyst creates events."}</Empty>
        ) : (
          <div className="table-wrap">
            <table className="data clickable">
              <thead><tr><th>Event</th><th>Hazard</th><th>Date</th><th className="end">Pairs</th><th>Progress</th><th className="end">Alerts</th><th className="end">To review</th><th className="end">Confirmed</th></tr></thead>
              <tbody>
                {events.map((e) => (
                  <tr key={e.id} onClick={() => onOpen(e.id)} tabIndex={0} onKeyDown={(k) => { if (k.key === "Enter") onOpen(e.id); }}>
                    <td><strong>{e.name}</strong>{e.place && <div className="subtle">{e.place}</div>}</td>
                    <td>{titleCase(e.disaster_type)}</td>
                    <td className="nowrap">{e.event_date ?? "–"}</td>
                    <td className="end">{e.pairs}</td>
                    <td>{e.pairs === 0 ? <span className="subtle">No pairs yet</span> : e.processing > 0 ? <Badge tone="blue" dot>Assessing {e.processing}</Badge>
                      : (e.states.failed ?? 0) > 0 ? <Badge tone="red" dot>{e.states.failed} failed</Badge> : (e.states.review ?? 0) > 0 ? <Badge tone="amber" dot>Check alignment</Badge> : <Badge tone="green" dot>Done</Badge>}</td>
                    <td className="end">{e.alerts.alerts}</td>
                    <td className="end">{waiting(e.alerts) || "–"}</td>
                    <td className="end">{e.alerts.confirmed || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function ReportDialog({ id, canIssue, onClose }: { id: string; canIssue: boolean; onClose: () => void }) {
  const [r, setR] = useState<EventReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.eventReport(id).then(setR).catch((e) => setError(String(e))); }, [id]);
  const issue = () => { setBusy(true); api.issueEventReport(id).then(setR).catch((e) => setError(String(e).replace(/^Error: /, ""))).finally(() => setBusy(false)); };
  return (
    <Modal open title="Situation report" subtitle={r?.last_issued ? `Last issued ${r.last_issued.at} UTC by ${r.last_issued.issued_by}` : "Not issued yet"} onClose={onClose} width={720}
      footer={<><Button onClick={onClose}>Close</Button>{canIssue && <Button variant="primary" disabled={!r || busy || r.issued !== undefined} onClick={issue}>{r?.issued !== undefined ? "Issued" : busy ? "Issuing…" : "Issue to responders"}</Button>}</>}>
      {r?.issued !== undefined && <Notice tone="success">Issued to the responders ({r.emails ?? 0} {r.emails === 1 ? "email" : "emails"}); a copy is kept with its hash.</Notice>}
      {!r ? <p className="empty-note">{error ?? "Building the report…"}</p> : <pre className="report-text">{r.body}</pre>}
      {!canIssue && <p className="subtle">An approving officer issues the report.</p>}
      {error && r && <Notice tone="error">{error}</Notice>}
    </Modal>
  );
}

function EventPage({ id, onBack, onOpenPair, onAdd, canAdd, canIssue, refreshKey, onChanged }: {
  id: string; onBack: () => void; onOpenPair: (uploadId: string) => void; onAdd: () => void; canAdd: boolean; canIssue: boolean; refreshKey: number; onChanged: () => void;
}) {
  const [report, setReport] = useState(false);
  const [ev, setEv] = useState<EventDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => api.event(id).then((d) => { setEv(d); setError(null); }).catch((e) => setError(String(e)));
  useEffect(() => { void load(); }, [id, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {                                     // while pairs are being assessed, refresh every 4 s
    if (!ev || ev.processing === 0) return;
    const t = setTimeout(() => { void load().then(onChanged); }, 4000);
    return () => clearTimeout(t);
  }, [ev]); // eslint-disable-line react-hooks/exhaustive-deps
  if (error) return <div className="page-inner"><Notice tone="error">{error}</Notice></div>;
  if (!ev) return <div className="page-inner"><p className="empty-note">Loading the event…</p></div>;
  const done = ev.states.done ?? 0;
  return (
    <div className="page-inner">
      <div className="work-title row" style={{ marginBottom: 12 }}>
        <IconButton icon={ArrowLeft} label="All events" onClick={onBack} />
        <div>
          <h1>{ev.name}</h1>
          <p>{titleCase(ev.disaster_type)}{ev.event_date ? ` · ${ev.event_date}` : ""}{ev.place ? ` · ${ev.place}` : ""} · created by {ev.created_by}, {when(ev.created_utc)}</p>
        </div>
        <Button icon={FileText} onClick={() => setReport(true)}>Situation report</Button>
        {canAdd && <Button variant="primary" icon={UploadIcon} onClick={onAdd}>Add image pairs</Button>}
      </div>
      <div className="kpis">
        <div className="kpi"><span className="kpi-label">Pairs assessed</span><strong>{done} of {ev.pairs}</strong>{ev.processing > 0 && <small className="kpi-sub">{ev.processing} in progress</small>}</div>
        <div className="kpi"><span className="kpi-label">Alerts</span><strong>{ev.alerts.alerts}</strong><small className="kpi-sub">{ev.alerts.high} high, {ev.alerts.medium} medium</small></div>
        <div className="kpi"><span className="kpi-label">To review</span><strong>{waiting(ev.alerts)}</strong><small className="kpi-sub">{ev.alerts.proposed} proposed, waiting for an officer</small></div>
        <div className="kpi"><span className="kpi-label">Confirmed</span><strong>{ev.alerts.confirmed}</strong><small className="kpi-sub">{ev.alerts.dismissed} dismissed</small></div>
      </div>
      <Card flush title="Image pairs" subtitle={`Imagery: ${ev.source} · ${ev.licence} · rights confirmed by ${ev.rights_confirmed_by}`}>
        {ev.items.length === 0 ? (
          <Empty icon={UploadIcon} title="No image pairs yet">{canAdd ? <>Use <strong>Add image pairs</strong> to upload a ZIP of before/after pairs. Each is assessed as soon as it arrives.</> : "The event's unit uploads its pairs."}</Empty>
        ) : (
          <div className="table-wrap">
            <table className="data clickable">
              <thead><tr><th>Pair</th><th>Status</th><th className="end">Alerts</th><th className="end">High</th><th className="end">To review</th><th className="end">Proposed</th><th className="end">Confirmed</th><th>Uploaded</th></tr></thead>
              <tbody>
                {ev.items.map((p) => (
                  <tr key={p.id} onClick={() => onOpenPair(p.id)} tabIndex={0} onKeyDown={(k) => { if (k.key === "Enter") onOpenPair(p.id); }}>
                    <td><strong>{p.name.startsWith(`${ev.name} · `) ? p.name.slice(ev.name.length + 3) : p.name}</strong></td>
                    <td>{p.status.state === "running" ? <Badge tone="blue" dot>{p.status.step || "Assessing"}</Badge> : <StatusBadge u={{ status: p.status } as Upload} />}</td>
                    <td className="end">{p.status.state === "done" ? (p.reviews.high ?? 0) + (p.reviews.medium ?? 0) : "–"}</td>
                    <td className="end">{p.status.state === "done" ? p.reviews.high ?? 0 : "–"}</td>
                    <td className="end">{waiting(p.reviews) || "–"}</td>
                    <td className="end">{p.reviews.proposed || "–"}</td>
                    <td className="end">{p.reviews.confirmed || "–"}</td>
                    <td className="nowrap">{when(p.created_utc)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {report && <ReportDialog id={ev.id} canIssue={canIssue} onClose={() => setReport(false)} />}
    </div>
  );
}

function NewEventDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (e: EventDetail) => void }) {
  const [f, setF] = useState<NewEvent>({ name: "", disaster_type: "flooding", event_date: "", place: "", source: "", licence: "", rights_confirmed: false });
  const [samples, setSamples] = useState<EventSample[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.eventSamples().then(setSamples).catch(() => undefined); }, []);
  const set = (k: keyof NewEvent, v: string | boolean) => setF((x) => ({ ...x, [k]: v }));
  const fromSample = (s: EventSample) => setF({ name: s.name, disaster_type: s.disaster_type, event_date: s.event_date, place: s.place, source: s.source, licence: s.licence, rights_confirmed: false });
  const ok = f.name.trim().length >= 3 && f.source.trim().length >= 3 && f.licence.trim().length >= 2 && f.rights_confirmed;
  const submit = () => {
    setBusy(true); setError(null);
    api.createEvent(f).then(onCreated).catch((e) => setError(String(e).replace(/^Error: /, ""))).finally(() => setBusy(false));
  };
  return (
    <Modal open title="New event" subtitle="Record the disaster once; its image pairs are uploaded next." onClose={onClose} width={560}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ok || busy} onClick={submit}>{busy ? "Creating…" : "Create event"}</Button></>}>
      {samples.length > 0 && (
        <p className="subtle">To try it, fill this from a sample event:{" "}
          {samples.map((s) => <button key={s.id} type="button" className="link" onClick={() => fromSample(s)}>{s.name}</button>)}
        </p>
      )}
      <div className="form-grid">
        <Field label="Name" wide><input type="text" value={f.name} maxLength={80} autoFocus onChange={(e) => set("name", e.target.value)} placeholder="e.g. Karachi urban flood, August 2026" /></Field>
        <Field label="Hazard"><select value={f.disaster_type} onChange={(e) => set("disaster_type", e.target.value)}>{DISASTER_TYPES.map((t) => <option key={t} value={t}>{titleCase(t)}</option>)}</select></Field>
        <Field label="Date of the event"><input type="date" value={f.event_date} onChange={(e) => set("event_date", e.target.value)} /></Field>
        <Field label="Place" wide><input type="text" value={f.place} maxLength={120} onChange={(e) => set("place", e.target.value)} placeholder="District or area" /></Field>
        <Field label="Where the imagery comes from" wide hint="Every pair uploaded for this event carries this."><input type="text" value={f.source} maxLength={200} onChange={(e) => set("source", e.target.value)} placeholder="e.g. Maxar Open Data Program" /></Field>
        <Field label="Licence or agreement" wide><input type="text" value={f.licence} maxLength={200} onChange={(e) => set("licence", e.target.value)} placeholder="e.g. CC BY-NC 4.0" /></Field>
      </div>
      <label className="check"><input type="checkbox" checked={f.rights_confirmed} onChange={(e) => set("rights_confirmed", e.target.checked)} /> My unit has the right to process this imagery.</label>
      {error && <Notice tone="error">{error}</Notice>}
    </Modal>
  );
}

function AddPairsDialog({ event, onClose, onAdded }: { event: EventDetail; onClose: () => void; onAdded: (r: { added: string[]; skipped: { pair: string; why: string }[] }) => void }) {
  const [zip, setZip] = useState<File | null>(null);
  const [samples, setSamples] = useState<EventSample[]>([]);
  const [sample, setSample] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.eventSamples().then(setSamples).catch(() => undefined); }, []);
  const submit = () => {
    setBusy(true); setError(null);
    api.addEventPairs(event.id, sample ? null : zip, sample || undefined).then(onAdded).catch((e) => setError(String(e).replace(/^Error: /, ""))).finally(() => setBusy(false));
  };
  return (
    <Modal open title="Add image pairs" subtitle={event.name} onClose={onClose} width={580}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={(!zip && !sample) || busy} onClick={submit}>{busy ? "Uploading…" : "Upload and assess"}</Button></>}>
      <Field label="ZIP of image pairs" hint="Up to 50 pairs and 1 GB. Each pair is assessed as soon as it arrives, one at a time.">
        <input type="file" accept=".zip,application/zip" onChange={(e) => { setZip(e.target.files?.[0] ?? null); setSample(""); }} />
      </Field>
      {samples.length > 0 && (
        <Field label="Or use a sample event on the server">
          <select value={sample} onChange={(e) => { setSample(e.target.value); setZip(null); }}>
            <option value="">None</option>
            {samples.map((s) => <option key={s.id} value={s.id}>{s.name}{s.pairs ? ` (${s.pairs} pairs)` : ""}</option>)}
          </select>
        </Field>
      )}
      <details className="about">
        <summary>How to lay out the ZIP</summary>
        <p>One folder per pair. In each folder put the <code>before</code> and <code>after</code> image (also read: <code>pre</code>/<code>post</code>, <code>*_pre_disaster</code>/<code>*_post_disaster</code>).</p>
        <pre>{"block-01/before.tif\nblock-01/after.tif\nblock-02/before.jpg\nblock-02/after.jpg\nblock-02/metadata.json"}</pre>
        <p>GeoTIFFs carry their own map position. JPEG or PNG pairs need <code>metadata.json</code> with <code>after_corners</code> (west, south, east, north in degrees), and <code>before_corners</code> if they differ. A pair without a before image is still assessed. The event's source, licence and your rights confirmation apply to every pair; camera metadata is removed.</p>
      </details>
      {error && <Notice tone="error">{error}</Notice>}
    </Modal>
  );
}

export default function EventsPage({ user, eventId, onEvent, onOpenPair, onUploadsChanged }: {
  user: User; eventId: string | null; onEvent: (id: string | null) => void; onOpenPair: (uploadId: string) => void; onUploadsChanged: () => void;
}) {
  const [events, setEvents] = useState<EventSummary[] | null>(null);
  const [dialog, setDialog] = useState<"new" | "add" | null>(null);
  const [current, setCurrent] = useState<EventDetail | null>(null);
  const [result, setResult] = useState<{ added: string[]; skipped: { pair: string; why: string }[] } | null>(null);
  const [tick, setTick] = useState(0);
  const canCreate = can(user, "upload");
  useEffect(() => { if (!eventId) api.events().then(setEvents).catch(() => setEvents([])); }, [eventId, tick]);
  useEffect(() => { setResult(null); if (eventId) api.event(eventId).then(setCurrent).catch(() => undefined); }, [eventId]);

  return (
    <>
      {eventId ? (
        <>
          {result && (
            <div className="page-inner" style={{ paddingBottom: 0 }}>
              <Notice tone={result.skipped.length ? "warning" : "success"} onClose={() => setResult(null)}>
                {result.added.length} {result.added.length === 1 ? "pair" : "pairs"} added and queued for assessment.
                {result.skipped.length > 0 && <> Skipped: {result.skipped.map((s) => `${s.pair} (${s.why})`).join("; ")}.</>}
              </Notice>
            </div>
          )}
          <EventPage id={eventId} onBack={() => onEvent(null)} onOpenPair={onOpenPair} onAdd={() => setDialog("add")} canAdd={canCreate && current?.unit === user.unit} canIssue={can(user, "export")}
            refreshKey={tick} onChanged={onUploadsChanged} />
        </>
      ) : (
        <EventList events={events} onOpen={onEvent} onNew={() => setDialog("new")} canCreate={canCreate} />
      )}
      {dialog === "new" && <NewEventDialog onClose={() => setDialog(null)} onCreated={(e) => { setDialog("add"); setCurrent(e); onEvent(e.id); setTick((t) => t + 1); }} />}
      {dialog === "add" && current && <AddPairsDialog event={current} onClose={() => setDialog(null)}
        onAdded={(r) => { setDialog(null); setResult(r); setTick((t) => t + 1); onUploadsChanged(); }} />}
    </>
  );
}
