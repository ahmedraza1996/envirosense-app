import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Bell, CheckCheck, Inbox, Mail, Play, RefreshCw, Send } from "lucide-react";
import { Notification, notifications, Outbox, User } from "../api";
import { Badge, Button, Card, Empty, Field, Modal, Notice, PageHeader, Tone, when } from "../ui";

/** Notifications: the in-app inbox (the bell in the top bar), the account's email address, and the outbox page where governance staff see
 *  every message sent, the rules that decide who is told what, and the scheduler. Nothing here decides anything: a message links into the
 *  page where the person acts under the normal rules. */

const msg = (e: unknown) => String(e).replace(/^Error: /, "");
const SEV_TONE: Record<string, Tone> = { low: "neutral", medium: "amber", high: "red", serious: "red" };
const STATUS_TONE: Record<string, Tone> = { sent: "green", delivered: "green", queued: "amber", failed: "red", skipped: "neutral" };
export const EVENT_LABEL: Record<string, string> = {
  alert_proposed: "Alert proposed", alert_reminder: "Alert waiting", alert_confirmed: "Alert confirmed", alert_retracted: "Alert retracted",
  incident_opened: "Incident opened", incident_reminder: "Incident reminder", incident_escalated: "Incident escalated",
  approval_requested: "Approval needed", approval_reminder: "Approval reminder", notify_test: "Test message",
};

export const sectionOf = (link: string | null): string | null => {
  try { return link ? new URL(link).searchParams.get("section") : null; } catch { return null; }
};

export function NotificationBell({ onOpen }: { onOpen: (section: string) => void }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<{ unread: number; items: Notification[] }>({ unread: 0, items: [] });
  const ref = useRef<HTMLDivElement>(null);
  const load = useCallback(() => { notifications.inbox().then(setData).catch(() => undefined); }, []);
  useEffect(() => { load(); const t = window.setInterval(load, 30000); return () => window.clearInterval(t); }, [load]);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  const pick = (n: Notification) => {
    if (!n.read) void notifications.read(n.id).then(load);
    const s = sectionOf(n.link);
    setOpen(false);
    if (s) onOpen(s);
  };
  return (
    <div className="bell" ref={ref}>
      <button className="bell-btn" aria-label={`Notifications, ${data.unread} unread`} aria-expanded={open} onClick={() => { setOpen(!open); if (!open) load(); }}>
        <Bell size={18} aria-hidden />
        {data.unread > 0 && <span className="bell-count">{data.unread > 99 ? "99+" : data.unread}</span>}
      </button>
      {open && (
        <div className="bell-panel" role="dialog" aria-label="Notifications">
          <div className="bell-head">
            <strong>Notifications</strong>
            {data.unread > 0 && <button className="link-btn" onClick={() => void notifications.readAll().then(load)}><CheckCheck size={14} aria-hidden /> Mark all read</button>}
          </div>
          {data.items.length === 0 ? <div className="bell-empty">Nothing yet. Alerts, incidents and approvals that need you appear here and by email.</div> : (
            <ul className="bell-list">
              {data.items.slice(0, 12).map((n) => (
                <li key={n.id}>
                  <button className={n.read ? "bell-item" : "bell-item unread"} onClick={() => pick(n)}>
                    <span className="bell-line"><Badge tone={SEV_TONE[n.severity] ?? "neutral"} dot>{EVENT_LABEL[n.event] ?? n.event}</Badge><span className="bell-time">{when(n.created_utc)}</span></span>
                    <span className="bell-subject">{n.subject.replace(/^\[EnviroSense\] /, "")}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function EmailSettings({ user, onClose, onUser }: { user: User; onClose: () => void; onUser: (u: User) => void }) {
  const [email, setEmail] = useState(user.email ?? "");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ tone: "success" | "error" | "info"; text: string } | null>(null);
  const save = () => {
    setBusy(true);
    notifications.setEmail(email.trim() || null).then((r) => { onUser({ ...user, email: r.email }); setNote({ tone: "success", text: r.email ? "Saved." : "Removed: messages use the default address, if one is set." }); })
      .catch((e) => setNote({ tone: "error", text: msg(e) })).finally(() => setBusy(false));
  };
  const test = () => {
    setBusy(true);
    notifications.test().then((r) => {
      const m = r.email;
      if (!m) setNote({ tone: "error", text: "No email was produced: no address for this account and no default address." });
      else if (m.status === "sent") setNote({ tone: "success", text: r.transport.transport === "smtp" ? `Sent through ${r.transport.smtp_host}. Check the inbox of the address.` : `Written to ${r.transport.outbox_dir}/ (no mail server configured, so nothing left this machine).` });
      else setNote({ tone: "error", text: `${m.status}: ${m.error ?? "see the outbox"}` });
    }).catch((e) => setNote({ tone: "error", text: msg(e) })).finally(() => setBusy(false));
  };
  return (
    <Modal open title="Email for notifications" subtitle="Alerts, incidents and approvals that need you are sent here as well as to your inbox in the app." onClose={onClose}
      footer={<><Button icon={Send} onClick={test} disabled={busy}>Send a test</Button><Button variant="primary" onClick={save} disabled={busy}>Save</Button></>}>
      <Field label="Email address" hint="Leave empty to use the organisation's default address.">
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.org" autoComplete="email" />
      </Field>
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
    </Modal>
  );
}

export function NotificationsView() {
  const [d, setD] = useState<Outbox | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const load = useCallback(() => { setErr(null); notifications.outbox().then(setD).catch((e) => setErr(msg(e))); }, []);
  useEffect(load, [load]);
  const runNow = () => { setBusy(true); notifications.runNow().then(load).catch((e) => setErr(msg(e))).finally(() => setBusy(false)); };
  const t = d?.transport;
  return (
    <>
      <PageHeader title="Notifications" subtitle="Every email the system sent: who was told what, when, and whether it arrived. Who is told is fixed by the rules below; changing them needs a migration, not a screen."
        actions={<><Button icon={Play} onClick={runNow} disabled={busy}>Run checks now</Button><Button icon={RefreshCw} onClick={load}>Refresh</Button></>} />
      {err && <Notice tone="error">{err}</Notice>}
      {d && t && (
        <>
          <div className="kpis">
            <div className="kpi tone-green"><span className="kpi-label">Sent</span><strong>{d.counts.sent ?? 0}</strong><span className="kpi-sub">{t.transport === "smtp" ? `through ${t.smtp_host}` : `written to ${t.outbox_dir}/`}</span></div>
            <div className={`kpi tone-${d.counts.queued ? "amber" : "neutral"}`}><span className="kpi-label">Queued</span><strong>{d.counts.queued ?? 0}</strong><span className="kpi-sub">waiting for delivery</span></div>
            <div className={`kpi tone-${d.counts.failed ? "red" : "neutral"}`}><span className="kpi-label">Failed</span><strong>{d.counts.failed ?? 0}</strong><span className="kpi-sub">after the allowed attempts</span></div>
            <div className="kpi tone-neutral"><span className="kpi-label">Scheduler</span><strong>{d.scheduler.enabled ? "On" : "Off"}</strong>
              <span className="kpi-sub">{d.scheduler.last_run_utc ? `last run ${when(d.scheduler.last_run_utc)}` : d.scheduler.interval_s ? `every ${Math.round(d.scheduler.interval_s / 60)} min` : "runs at the set interval"}</span></div>
          </div>
          {t.transport === "file" && <Notice tone="info">No mail server is configured, so emails are written to <code>{t.outbox_dir}/</code> as .eml files instead of being sent. Set ENVIROSENSE_SMTP_HOST and the related settings in app/.env to send them.</Notice>}
          <Card title="Sent emails" subtitle={`From ${t.sender}. Messages to people without their own address go to the default address and say whom they were meant for.`} flush>
            {d.items.length === 0 ? <Empty icon={Mail} title="No emails yet" /> : (
              <table className="data compact">
                <thead><tr><th>When</th><th>Event</th><th>To</th><th>Subject</th><th>Status</th></tr></thead>
                <tbody>
                  {d.items.map((n) => (
                    <Fragment key={n.id}>
                      <tr className="clickable" onClick={() => setOpen(open === n.id ? null : n.id)}>
                        <td className="nowrap">{when(n.created_utc)}</td>
                        <td><Badge tone={SEV_TONE[n.severity] ?? "neutral"} dot>{EVENT_LABEL[n.event] ?? n.event}</Badge></td>
                        <td>{n.recipient_username ?? (n.body.match(/^Intended for: (.+)$/m)?.[1] ?? "distribution list")}</td>
                        <td className="wrap">{n.subject.replace(/^\[EnviroSense\] /, "")}</td>
                        <td><Badge tone={STATUS_TONE[n.status] ?? "neutral"}>{n.status}{n.transport ? ` · ${n.transport}` : ""}</Badge>{n.error && <div className="sub">{n.error}</div>}</td>
                      </tr>
                      {open === n.id && <tr><td colSpan={5}><pre className="mail-body">{n.body}</pre></td></tr>}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <div className="two-col">
            <Card title="Who is told what" subtitle="gov.notify_rules: read-only for the application.">
              <table className="data compact">
                <thead><tr><th>Event</th><th>Audience</th><th>Channel</th><th>From</th></tr></thead>
                <tbody>{d.rules.map((r, i) => <tr key={i} title={r.note}><td>{EVENT_LABEL[r.event] ?? r.event}</td><td>{r.audience === "permission" ? `holders of “${r.target}”` : r.audience === "list" ? `${r.target} list` : r.audience === "person" ? r.target : "approvers"}</td><td>{r.channel}</td><td>{r.min_severity}</td></tr>)}</tbody>
              </table>
            </Card>
            <Card title="Distribution lists" subtitle="Responders and the supervisor sit outside the application. The nearest list up the unit tree is used; an empty list uses the default address.">
              {d.lists.length === 0 ? <Empty icon={Inbox} title="No lists" /> : (
                <table className="data compact">
                  <thead><tr><th>Unit</th><th>List</th><th className="num">Addresses</th></tr></thead>
                  <tbody>{d.lists.map((l) => <tr key={`${l.unit_id}-${l.kind}`}><td>{l.unit}</td><td>{l.name}</td><td className="num">{l.addresses || "default"}</td></tr>)}</tbody>
                </table>
              )}
            </Card>
          </div>
        </>
      )}
    </>
  );
}
