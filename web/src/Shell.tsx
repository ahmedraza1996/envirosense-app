import { useEffect, useState } from "react";
import { accounts, User } from "./api";
import { ChangePassword, Login } from "./components/Account";
import AppShell, { Section, sectionsFor } from "./components/AppShell";
import { Approvals, AuditView, Roles, Units, Users } from "./components/Admin";
import { AccessReview, Compliance, DataRegisterView, DecisionLog, Incidents, ModelRegistry, MonitoringView, RiskRegister, Thresholds } from "./components/Governance";
import { AgentRuns, AgentsPage } from "./components/Agents";
import { NotificationsView } from "./components/Notifications";
import { Policies, RiskFrameworkView, Sensors, Signals, Triage } from "./components/Risk";
import { Training } from "./components/Training";
import { Workspace } from "./App";
import { MyWork } from "./components/MyWork";
import { DispatchBoardView, FieldPage } from "./components/Dispatch";

/** Signed-out, first-sign-in and the one application frame for every role. The server decides what each role may do; this only
 *  chooses which sections to show. */
export default function Shell() {
  const field = new URLSearchParams(window.location.search).get("field");      // a responder's link from a dispatch email: no sign-in
  return field ? <FieldPage token={field} /> : <SignedIn />;
}

function SignedIn() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [section, setSection] = useState<Section | null>(() => (new URLSearchParams(window.location.search).get("section") as Section | null));   // a link in an email opens its page
  const [visit, setVisit] = useState(0);            // a click on the current section (or its crumb) goes back to that section's start
  const [crumb, setCrumb] = useState<string | null>(null);
  const [runId, setRunId] = useState<number | null>(null);
  useEffect(() => {                                    // an agent button anywhere opens its run
    const open = (e: Event) => { setRunId((e as CustomEvent<number>).detail); setSection("agent-runs"); };
    window.addEventListener("open-agent-run", open);
    return () => window.removeEventListener("open-agent-run", open);
  }, []);
  useEffect(() => {
    accounts.me().then(setUser).catch(() => setUser(null));
    const out = () => setUser(null);
    window.addEventListener("auth-expired", out);
    return () => window.removeEventListener("auth-expired", out);
  }, []);
  const signOut = () => { void accounts.logout().finally(() => { setUser(null); setSection(null); }); };

  if (user === undefined) return <main className="auth-page"><p className="hint">Loading…</p></main>;
  if (user === null) return <Login onUser={setUser} />;
  if (user.must_change_password) return <ChangePassword user={user} forced onDone={() => void accounts.me().then(setUser)} />;
  const allowed = sectionsFor(user).map((n) => n.id);
  const current = section && allowed.includes(section) ? section : allowed[0];
  if (!current) return <main className="auth-page"><p className="hint">This account has no sections. Ask an administrator for a role.</p></main>;
  const go = (s: Section) => { setSection(s); setVisit((v) => v + 1); setCrumb(null); setRunId(null); };
  const work = current === "assessments" || current === "events" || current === "benchmark";

  return (
    <AppShell user={user} onUser={setUser} onSignOut={signOut} section={current} onSection={go} crumb={crumb}>
      {work && <Workspace user={user} section={current} visit={visit} onSection={go} onCrumb={setCrumb} />}
      {current === "home" && <MyWork me={user} onSection={go} />}
      {current === "users" && <Users me={user} />}
      {current === "units" && <Units />}
      {current === "roles" && <Roles />}
      {current === "approvals" && <Approvals me={user} onChange={() => undefined} />}
      {current === "audit" && <AuditView />}
      {current === "notifications" && <NotificationsView />}
      {current === "compliance" && <Compliance me={user} />}
      {current === "registry" && <ModelRegistry me={user} />}
      {current === "thresholds" && <Thresholds me={user} />}
      {current === "monitoring" && <MonitoringView />}
      {current === "incidents" && <Incidents me={user} />}
      {current === "dispatch" && <DispatchBoardView me={user} />}
      {current === "risks" && <RiskRegister me={user} />}
      {current === "triage" && <Triage me={user} />}
      {current === "signals" && <Signals me={user} />}
      {current === "policies" && <Policies me={user} />}
      {current === "training" && <Training me={user} />}
      {current === "sensors" && <Sensors me={user} />}
      {current === "framework" && <RiskFrameworkView me={user} />}
      {current === "data" && <DataRegisterView />}
      {current === "decisions" && <DecisionLog />}
      {current === "access" && <AccessReview me={user} />}
      {current === "agents" && <AgentsPage me={user} />}
      {current === "agent-runs" && <AgentRuns me={user} runId={runId} onRun={setRunId} />}
    </AppShell>
  );
}
