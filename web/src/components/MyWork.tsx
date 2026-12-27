import { ArrowRight, CheckCircle2 } from "lucide-react";
import { myWork, User } from "../api";
import { Section, sectionsFor } from "./AppShell";
import { Loading, useLoad } from "./Governance";

/** The landing page of every role: what is waiting for you now, and the few jobs your role exists for. */

const JOBS: Record<string, [string, string, Section][]> = {
  analyst: [["Assess a disaster area", "Upload before and after images, check the alignment, review the alerts", "assessments"],
            ["Look back at past disasters", "How the model graded known events", "events"],
            ["Check the model", "Its grades next to the answer key", "benchmark"],
            ["Report a problem", "Anything wrong with the model, data or system", "incidents"]],
  officer: [["Confirm alerts", "Confirm, send back or retract what analysts propose", "assessments"],
            ["Export for responders", "Confirmed alerts as GeoJSON, CSV or a situation report", "assessments"],
            ["Handle incidents", "Assess, investigate and resolve what is assigned to you", "incidents"],
            ["Watch the model in use", "Live accuracy, abstention and drift", "monitoring"]],
  admin: [["Approve changes", "Every sensitive change waits for a second person", "approvals"],
          ["Manage people and access", "Accounts, units, roles and the quarterly review", "users"],
          ["Release models and agents", "Release gates, training and agent versions", "registry"],
          ["Keep risks current", "Decide proposals, review signals, set policies", "triage"]],
  auditor: [["Check compliance", "Every control from the evidence the system checks", "compliance"],
            ["Verify the records", "Decisions, the audit chain, data and emails", "audit"],
            ["Review risks and policies", "The register, signals and how policies acted", "risks"],
            ["Co-sign when asked", "A policy can ask an auditor to co-sign a request", "approvals"]],
};

export function MyWork({ me, onSection }: { me: User; onSection: (s: Section) => void }) {
  const w = useLoad(myWork);
  const ok = new Set(sectionsFor(me).map((n) => n.id));
  const jobs = (JOBS[me.role] ?? []).filter(([, , s]) => ok.has(s));
  return (
    <div className="my-work">
      <header className="page-head"><div><h1>My work</h1><p>{w.data?.role_line}</p></div></header>
      <Loading l={w} />
      {w.data && (
        <section className="card" aria-labelledby="todo-h">
          <div className="card-head"><div><h2 id="todo-h">Waiting for you</h2></div></div>
          <div className="card-body flush">
            {w.data.items.length === 0 ? (
              <p className="todo-empty"><CheckCircle2 size={18} aria-hidden /> Nothing is waiting for you</p>
            ) : (
              <ul className="todo">
                {w.data.items.map((i) => (
                  <li key={i.key} className={`todo-${i.tone}`}>
                    <span className="todo-count">{i.count}</span>
                    <span className="todo-text"><strong>{i.title}</strong><span>{i.detail}</span></span>
                    <button className="button" onClick={() => onSection(i.section as Section)}>{i.action}</button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}
      {jobs.length > 0 && (
        <section className="jobs" aria-label="What your role is for">
          <h2 className="jobs-title">Your role</h2>
          <div className="jobs-grid">
            {jobs.map(([title, sub, s]) => (
              <button key={title} className="job" onClick={() => onSection(s)}>
                <span><strong>{title}</strong><span>{sub}</span></span><ArrowRight size={16} aria-hidden />
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
