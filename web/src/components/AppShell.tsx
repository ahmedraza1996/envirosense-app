import { ReactNode, useCallback, useEffect, useState } from "react";
import {
  Activity, AlertOctagon, BadgeCheck, Bot, ClipboardCheck, ClipboardList, Cpu, Database, FlaskConical, Gauge, Globe2, Layers, LucideIcon, Mail, Network, Radar, ScrollText, Shapes,
  ShieldAlert, ShieldCheck, SlidersHorizontal, Sparkles, UserCheck, Users as UsersIcon, ListChecks, Inbox, Siren,
} from "lucide-react";
import { accounts, can, User } from "../api";
import { AccountChip } from "./Account";
import { NotificationBell } from "./Notifications";

/** One frame for every role: the same navigation, top bar and account menu. Each role sees only the sections it may use;
 *  the server still decides what each request may do. */

export type Section = "home" | "assessments" | "events" | "benchmark" | "compliance" | "registry" | "thresholds" | "monitoring" | "incidents" | "risks" | "training" | "triage" | "signals" | "policies" | "sensors" | "framework" | "data"
  | "decisions" | "approvals" | "notifications" | "audit" | "agents" | "agent-runs" | "users" | "units" | "roles" | "access" | "dispatch";

interface NavItem { id: Section; label: string; icon: LucideIcon; group: string; show: (u: User) => boolean; full?: boolean }

const admin = (u: User) => can(u, "users");
const oversee = (u: User) => can(u, "audit") || can(u, "model_approve");
export const NAV: NavItem[] = [
  { id: "home", label: "To do", icon: Inbox, group: "My work", show: () => true },
  { id: "assessments", label: "Assessments", icon: Layers, group: "Damage assessment", show: (u) => can(u, "view"), full: true },
  { id: "events", label: "Events", icon: Globe2, group: "Damage assessment", show: (u) => can(u, "view"), full: true },
  { id: "benchmark", label: "Model check", icon: FlaskConical, group: "Damage assessment", show: (u) => can(u, "view") && can(u, "approve"), full: true },   // officers: where the model is weak, before they trust its alerts
  { id: "compliance", label: "Compliance", icon: ShieldCheck, group: "Governance", show: (u) => can(u, "audit") },
  { id: "registry", label: "Model registry", icon: Cpu, group: "Governance", show: oversee },
  { id: "training", label: "Training", icon: FlaskConical, group: "Governance", show: oversee },
  { id: "thresholds", label: "Settings", icon: SlidersHorizontal, group: "Governance", show: oversee },
  { id: "monitoring", label: "Monitoring", icon: Activity, group: "Governance", show: (u) => oversee(u) || can(u, "approve") },
  { id: "dispatch", label: "Dispatch", icon: Siren, group: "Damage assessment", show: (u) => can(u, "approve") },
  { id: "incidents", label: "Incidents", icon: ShieldAlert, group: "Governance", show: () => true },
  { id: "data", label: "Data register", icon: Database, group: "Governance", show: (u) => can(u, "audit") },
  { id: "decisions", label: "Decision log", icon: ClipboardList, group: "Governance", show: (u) => can(u, "audit") },
  { id: "approvals", label: "Approvals", icon: ClipboardCheck, group: "Governance", show: (u) => admin(u) || can(u, "model_approve") || can(u, "audit") },
  { id: "notifications", label: "Notifications", icon: Mail, group: "Governance", show: (u) => can(u, "audit") },
  { id: "audit", label: "Audit log", icon: ScrollText, group: "Governance", show: (u) => admin(u) || can(u, "audit") },
  { id: "risks", label: "Risk register", icon: AlertOctagon, group: "Risk", show: (u) => can(u, "audit") },
  { id: "triage", label: "Risk triage", icon: ListChecks, group: "Risk", show: (u) => can(u, "audit") },
  { id: "signals", label: "Signals", icon: Radar, group: "Risk", show: (u) => can(u, "audit") },
  { id: "policies", label: "Policies", icon: ShieldAlert, group: "Risk", show: (u) => can(u, "audit") },
  { id: "sensors", label: "Sensors", icon: Gauge, group: "Risk", show: (u) => can(u, "audit") },
  { id: "framework", label: "Risk framework", icon: Shapes, group: "Risk", show: (u) => can(u, "audit") },
  { id: "agents", label: "Agents", icon: Bot, group: "Agents", show: (u) => oversee(u) || can(u, "agent_manage") },
  { id: "agent-runs", label: "Agent runs", icon: Sparkles, group: "Agents", show: (u) => can(u, "export") || can(u, "incident_manage") || can(u, "audit") },
  { id: "users", label: "Users", icon: UsersIcon, group: "Access", show: admin },
  { id: "units", label: "Units", icon: Network, group: "Access", show: admin },
  { id: "roles", label: "Roles", icon: BadgeCheck, group: "Access", show: admin },
  { id: "access", label: "Access review", icon: UserCheck, group: "Access", show: admin },
];

export function sectionsFor(u: User): NavItem[] { return NAV.filter((n) => n.show(u)); }

/** The menu: a few entries by job; pages that belong together are tabs of one entry. An entry with one page the role may open shows that
 *  page's name. */
interface Hub { id: string; label: string; icon: LucideIcon; group: "Work" | "Governance"; tabs: [Section, string][] }
export const HUBS: Hub[] = [
  { id: "home", label: "My work", icon: Inbox, group: "Work", tabs: [["home", "To do"], ["approvals", "Approvals"]] },
  { id: "assessments", label: "Assessments", icon: Layers, group: "Work", tabs: [["assessments", "Assessments"]] },
  { id: "events", label: "Events", icon: Globe2, group: "Work", tabs: [["events", "Events"]] },
  { id: "benchmark", label: "Model check", icon: FlaskConical, group: "Work", tabs: [["benchmark", "Model check"]] },
  { id: "dispatch", label: "Dispatch", icon: Siren, group: "Work", tabs: [["dispatch", "Dispatch"]] },
  { id: "incidents", label: "Incidents", icon: ShieldAlert, group: "Work", tabs: [["incidents", "Incidents"]] },
  { id: "oversight", label: "Oversight", icon: ShieldCheck, group: "Governance", tabs: [["compliance", "Compliance"], ["monitoring", "Monitoring"], ["thresholds", "Settings"]] },
  { id: "risk", label: "Risk", icon: AlertOctagon, group: "Governance", tabs: [["risks", "Register"], ["triage", "To decide"], ["signals", "Signals"], ["policies", "Policies"], ["sensors", "Sensors"], ["framework", "Framework"]] },
  { id: "models", label: "Models", icon: Cpu, group: "Governance", tabs: [["registry", "Registry"], ["training", "Training"]] },
  { id: "agents", label: "Agents", icon: Bot, group: "Governance", tabs: [["agents", "Agents"], ["agent-runs", "Runs"]] },
  { id: "records", label: "Records", icon: ScrollText, group: "Governance", tabs: [["decisions", "Decisions"], ["audit", "Audit log"], ["data", "Data"], ["notifications", "Emails"]] },
  { id: "people", label: "People", icon: UsersIcon, group: "Governance", tabs: [["users", "Users"], ["units", "Units"], ["roles", "Roles"], ["access", "Access review"]] },
];

export function hubsFor(u: User) {
  const ok = new Set(sectionsFor(u).map((n) => n.id));
  return HUBS.map((h) => ({ ...h, tabs: h.tabs.filter(([s]) => ok.has(s)) })).filter((h) => h.tabs.length)
    .map((h) => ({ ...h, label: h.tabs.length === 1 && h.id !== "home" ? NAV.find((n) => n.id === h.tabs[0][0])?.label ?? h.label : h.label }));
}

export default function AppShell({ user, onUser, onSignOut, section, onSection, crumb, children }: {
  user: User; onUser: (u: User) => void; onSignOut: () => void; section: Section; onSection: (s: Section) => void;
  crumb?: ReactNode; children: ReactNode;
}) {
  const items = sectionsFor(user);
  const hubs = hubsFor(user);
  const groups = [...new Set(hubs.map((h) => h.group))];
  const current = items.find((n) => n.id === section);
  const hub = hubs.find((h) => h.tabs.some(([s]) => s === section));
  const [waiting, setWaiting] = useState(0);
  const refresh = useCallback(() => {
    if (items.some((n) => n.id === "approvals")) accounts.approvals("pending").then((r) => setWaiting(r.filter((x) => x.can_decide || x.can_endorse).length)).catch(() => undefined);
  }, [items.length]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(refresh, [refresh, section]);

  return (
    <div className="console">
      <aside className="nav">
        <div className="brand"><span className="logo"><BadgeCheck size={20} aria-hidden /></span><div><strong>EnviroSense</strong><span>Damage assessment</span></div></div>
        <nav aria-label="Sections">
          {groups.map((g) => (
            <div key={g} className="nav-group">
              <span className="nav-title">{g}</span>
              {hubs.filter((h) => h.group === g).map((h) => (
                <button key={h.id} className="nav-item" title={h.label} aria-current={hub?.id === h.id ? "page" : undefined} onClick={() => onSection(h.tabs[0][0])}>
                  <h.icon size={18} aria-hidden /><span>{h.label}</span>
                  {h.id === "home" && waiting > 0 && <span className="nav-badge" aria-label={`${waiting} approvals waiting`}>{waiting}</span>}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="nav-foot"><span>Decision support only: every alert is a draft until a person confirms it.</span></div>
      </aside>
      <div className="console-main">
        <div className="topbar">
          <nav className="crumbs" aria-label="Location">
            {crumb ? <button className="crumb-link" onClick={() => onSection(section)}>{hub?.label}</button> : <span>{hub?.label}</span>}
            {hub && hub.tabs.length > 1 && <><span className="slash">/</span><span>{hub.tabs.find(([s]) => s === section)?.[1]}</span></>}
            {crumb && <><span className="slash">/</span><span>{crumb}</span></>}
          </nav>
          <div className="spacer" />
          <NotificationBell onOpen={(s) => { if (items.some((n) => n.id === s)) onSection(s as Section); }} />
          <AccountChip user={user} onSignOut={onSignOut} onUser={onUser} />
        </div>
        {current?.full ? <main className="work">{children}</main> : <main className="page"><div className="page-inner">
          {hub && hub.tabs.length > 1 && <div className="hub-tabs" role="tablist" aria-label={hub.label}>
            {hub.tabs.map(([s, label]) => <button key={s} role="tab" aria-selected={s === section} onClick={() => onSection(s)}>{label}
              {s === "approvals" && waiting > 0 && <span className="tab-count">{waiting}</span>}</button>)}
          </div>}
          {children}</div></main>}
      </div>
    </div>
  );
}
