"""Agents: the agent registry, versions, tool allow-lists and the run ledger (schema agt); approval kinds for agent versions and resuming a
suspended agent; thresholds for the agents; route rules; the agents' risks and the scope decision

The agents (report drafter, incident investigator, audit assistant) are not users: they cannot sign in and hold no role. What an agent can do is
the list of tools it may call (agt.agent_tools), and a tool is by construction either read-only or writes only an agent's own note
(agt.tools.effect). Every run, step, claim and human decision is a row that is never edited once the run has ended.

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

AGENTS = [
    ("report_drafter", "Situation-report drafter", "Drafts a situation report for an assessment from stored results; every number is checked before a person sees it", 8101),
    ("incident_investigator", "Incident investigator", "Investigates an incident from the records and recommends an action; writes notes only", 8102),
    ("audit_assistant", "Audit assistant", "Prepares the internal audit (SMACTR) of the governance controls; the human auditor signs it", 8103),
]

# (name, effect, description); effect is 'read' or 'note' only, so no tool can approve, export, review, change a setting or manage a user
TOOLS = [
    ("get_assessment_summary", "read", "Facts of one assessment: hazard, date, coverage, counts, model, abstention"),
    ("list_alerts", "read", "Area alerts of an assessment with severity, area and review status"),
    ("get_limits_statement", "read", "The intended use, excluded uses and limits that every report must state"),
    ("get_model_card", "read", "Model card facts of a model: scores and limits"),
    ("get_incident", "read", "One incident with its history"),
    ("list_open_incidents", "read", "Open incidents (id, kind, severity, title)"),
    ("live_precision", "read", "Share of decided alerts confirmed, overall and by model and hazard"),
    ("dismissal_reasons", "read", "The most recent reasons reviewers gave for dismissing alerts"),
    ("drift_statistics", "read", "Share of unusual uploads now and in the period before"),
    ("review_behaviour", "read", "Quick confirmations and confirmations without opening the evidence, per reviewer (pseudonymised)"),
    ("threshold_history", "read", "Versions of a threshold with who set them and when"),
    ("recent_decisions", "read", "Recent rows of the decision log"),
    ("audit_search", "read", "Audit-log entries filtered by action (pseudonymised)"),
    ("verify_audit_chain", "read", "Recomputes the hash chain of the audit log"),
    ("list_controls", "read", "The governance controls with their live status and evidence"),
    ("get_control_evidence", "read", "One control: rule, owner, frameworks, evidence and the result of its check"),
    ("sample_alerts", "read", "A random sample of decided alerts (ids only)"),
    ("trace_alert", "read", "Rebuilds one alert from the records: input hash, model, checkpoint, rule version, reviewer decisions"),
    ("read_governance_document", "read", "One governance document from an allow-list"),
    ("list_access_reviews", "read", "When each account was last reviewed"),
    ("list_agent_runs", "read", "Recent agent runs with their checks and the human decision"),
    ("add_investigation_note", "note", "Appends a checked investigation to an incident, marked as written by the agent (used by the gateway after the checks pass)"),
]

ALLOW = {
    "report_drafter": ["get_assessment_summary", "list_alerts", "get_limits_statement", "get_model_card"],
    "incident_investigator": ["get_incident", "list_open_incidents", "live_precision", "dismissal_reasons", "drift_statistics", "review_behaviour",
                              "threshold_history", "recent_decisions", "audit_search"],
    "audit_assistant": ["list_controls", "get_control_evidence", "sample_alerts", "trace_alert", "read_governance_document", "list_access_reviews",
                        "verify_audit_chain", "list_agent_runs", "recent_decisions", "list_open_incidents"],
}

POLICY = [
    ("agent_version", "model_approve", 7, "Release of an agent version (model, prompt, tools, limits) to live use"),
    ("agent_resume", "model_approve", 7, "Resuming a suspended agent"),
]

PERMISSIONS = [("agent_manage", "Suspend an agent and file agent releases", True)]
GRANTS = [("admin", "agent_manage")]

THRESHOLDS = [
    ("agents_enabled", 1, "Agents may run (1) or not (0)"),
    ("agent_daily_token_cap", 2000000, "An incident is raised when the agents use more tokens than this in a day; runs stop for the day"),
    ("agent_check_fail_rate", 0.1, "An incident is raised when more than this share of the last agent runs failed their checks"),
    ("agent_check_window", 20, "Number of recent agent runs the check-failure rate uses"),
    ("agent_unedited_share", 0.8, "Possible over-reliance when more than this share of recent drafts were accepted without any edit"),
    ("agent_quick_accept_seconds", 20, "An agent output accepted faster than this (s) counts as a possible rubber stamp"),
]

RULES = [
    ("GET", "/api/agents(/runs(/[^/]+)?)?", "any"),
    ("POST", "/api/agents/report-drafts", "export"),
    ("POST", "/api/agents/investigations", "incident_manage"),
    ("POST", "/api/agents/audits", "audit"),
    ("POST", "/api/agents/runs/[^/]+/decision", "any"),
    ("POST", "/api/agents/[^/]+/(suspend|release|resume)", "agent_manage"),
]

RISKS = [
    ("R16", "agents", "An agent states a number or fact that is not in the records (confabulation)", "Language models generate fluent text that may not match the data",
     2, 4, ["Claim checker against tool-server records", "Field-path claims", "Draft-only outputs"], "Evaluation on all stored assessments before release"),
    ("R17", "agents", "Instructions hidden in upload names, notes or map data steer an agent (prompt injection)", "Untrusted text reaches the model",
     3, 4, ["Guard model on untrusted text", "Read-only tools", "Allow-list per agent"], "Injection test suite before each release"),
    ("R18", "agents", "People accept agent drafts without reading them (automation bias)", "Drafts look finished and save time",
     3, 3, ["Human decision recorded with time and edit size", "Unedited-share and quick-accept measures"], "Review of the measures every quarter"),
    ("R19", "agents", "An agent acts beyond its purpose (excessive agency)", "Broad tools or credentials",
     2, 5, ["No sign-in, no role; tools are read or note only (database)", "Requester's unit scope applied to every tool"], "Audit of the allow-lists every quarter"),
    ("R20", "agents", "Agents crowd the shared GPU server", "Long loops or many runs",
     2, 2, ["Per-task limits", "Daily token cap with an incident"], "Usage review every month"),
]

DDL = """
CREATE SCHEMA agt;

CREATE TABLE agt.agents (
  key              text PRIMARY KEY CHECK (key ~ '^[a-z][a-z_]{2,40}$'),
  label            text NOT NULL,
  description      text NOT NULL,
  port             integer NOT NULL UNIQUE,
  suspended        boolean NOT NULL DEFAULT false,
  suspended_by     text,
  suspended_at     timestamptz,
  suspend_reason   text,
  CONSTRAINT suspension_named CHECK (NOT suspended OR (suspended_by IS NOT NULL AND char_length(btrim(coalesce(suspend_reason, ''))) >= 5))
);

CREATE TABLE agt.tools (
  name         text PRIMARY KEY,
  effect       text NOT NULL CHECK (effect IN ('read', 'note')),
  description  text NOT NULL
);

CREATE TABLE agt.agent_tools (
  agent_key  text NOT NULL REFERENCES agt.agents (key),
  tool_name  text NOT NULL REFERENCES agt.tools (name),
  PRIMARY KEY (agent_key, tool_name)
);

-- a version is what was evaluated and approved: model, prompt, tools, output schema and limits, by their hashes
CREATE TABLE agt.agent_versions (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  agent_key      text NOT NULL REFERENCES agt.agents (key),
  version        text NOT NULL,
  model          text NOT NULL,
  prompt_sha256  text NOT NULL,
  tools_sha256   text NOT NULL,
  schema_sha256  text NOT NULL,
  card_sha256    text NOT NULL,
  limits         jsonb NOT NULL DEFAULT '{}',
  status         text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'approved', 'retired')),
  scorecard      jsonb NOT NULL DEFAULT '{}',
  created_at     timestamptz NOT NULL DEFAULT now(),
  approved_by    text,
  approved_at    timestamptz,
  UNIQUE (agent_key, version),
  CONSTRAINT approved_named CHECK (status <> 'approved' OR approved_by IS NOT NULL)
);
CREATE UNIQUE INDEX one_approved_version ON agt.agent_versions (agent_key) WHERE status = 'approved';

CREATE TABLE agt.runs (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  task_id            text NOT NULL UNIQUE,
  context_id         text NOT NULL,
  agent_key          text NOT NULL REFERENCES agt.agents (key),
  version_id         bigint NOT NULL REFERENCES agt.agent_versions (id),
  purpose            text NOT NULL CHECK (purpose IN ('use', 'evaluation')),
  trigger            text NOT NULL CHECK (trigger IN ('person', 'incident', 'schedule', 'evaluation', 'delegation')),
  requested_by       text NOT NULL,
  requested_unit     text,
  subject            jsonb NOT NULL DEFAULT '{}',
  parent_run_id      bigint REFERENCES agt.runs (id),
  state              text NOT NULL DEFAULT 'submitted' CHECK (state IN ('submitted', 'working', 'completed', 'checks_failed', 'failed', 'rejected', 'canceled')),
  started_at         timestamptz NOT NULL DEFAULT now(),
  finished_at        timestamptz,
  model_used         text,
  prompt_tokens      integer NOT NULL DEFAULT 0,
  completion_tokens  integer NOT NULL DEFAULT 0,
  llm_calls          integer NOT NULL DEFAULT 0,
  tool_calls         integer NOT NULL DEFAULT 0,
  checks             jsonb NOT NULL DEFAULT '{}',
  output             jsonb,
  output_md          text,
  error              text,
  trace_id           text,
  steps_sha256       text,
  CONSTRAINT finished_when_ended CHECK (state IN ('submitted', 'working') OR finished_at IS NOT NULL)
);
CREATE INDEX runs_agent_time ON agt.runs (agent_key, started_at DESC);

-- a run changes while it is running; once it has ended it is a record
CREATE FUNCTION agt.run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'an agent run cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF OLD.state NOT IN ('submitted', 'working') THEN
    RAISE EXCEPTION 'an ended agent run is a record and cannot be changed' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER run_guard BEFORE UPDATE OR DELETE ON agt.runs FOR EACH ROW EXECUTE FUNCTION agt.run_guard();

-- every model call, tool call, delegation and guard check of a run. Tool calls are written by the tool server itself, so an agent cannot
-- invent the evidence its claims rest on; model calls are reported by the agent and written by the gateway
CREATE TABLE agt.steps (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id             bigint NOT NULL REFERENCES agt.runs (id),
  kind               text NOT NULL CHECK (kind IN ('llm_call', 'tool_call', 'a2a_call', 'guard')),
  source             text NOT NULL CHECK (source IN ('tool_server', 'agent_report', 'gateway')),
  name               text NOT NULL,
  input              jsonb NOT NULL DEFAULT '{}',
  output             jsonb,
  ok                 boolean NOT NULL DEFAULT true,
  error              text,
  ms                 integer,
  prompt_tokens      integer,
  completion_tokens  integer,
  at                 timestamptz NOT NULL DEFAULT now(),
  sha256             text NOT NULL
);
CREATE INDEX steps_run ON agt.steps (run_id, id);

CREATE TABLE agt.claims (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id      bigint NOT NULL REFERENCES agt.runs (id),
  claim_no    integer NOT NULL,
  text        text NOT NULL,
  value       text NOT NULL,
  step_id     bigint REFERENCES agt.steps (id),
  field_path  text NOT NULL,
  recorded    text,
  verified    boolean NOT NULL,
  reason      text NOT NULL DEFAULT ''
);

-- what a person did with an agent's output
CREATE TABLE agt.output_decisions (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id             bigint NOT NULL REFERENCES agt.runs (id),
  decision           text NOT NULL CHECK (decision IN ('accepted', 'edited', 'rejected')),
  reason             text NOT NULL DEFAULT '',
  edited_md          text,
  edit_chars         integer NOT NULL DEFAULT 0,
  seconds_to_decide  numeric,
  decided_by         text NOT NULL CHECK (decided_by NOT LIKE 'agent.%%'),
  decided_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT rejection_reason CHECK (decision <> 'rejected' OR char_length(btrim(reason)) >= 5)
);
CREATE UNIQUE INDEX one_decision_per_run ON agt.output_decisions (run_id);

CREATE TRIGGER steps_fixed BEFORE UPDATE OR DELETE ON agt.steps FOR EACH ROW EXECUTE FUNCTION gov.no_change();
CREATE TRIGGER claims_fixed BEFORE UPDATE OR DELETE ON agt.claims FOR EACH ROW EXECUTE FUNCTION gov.no_change();
CREATE TRIGGER output_decisions_fixed BEFORE UPDATE OR DELETE ON agt.output_decisions FOR EACH ROW EXECUTE FUNCTION gov.no_change();
CREATE TRIGGER agent_tools_fixed BEFORE UPDATE OR DELETE ON agt.agent_tools FOR EACH ROW EXECUTE FUNCTION gov.no_change();
CREATE TRIGGER tools_fixed BEFORE UPDATE OR DELETE ON agt.tools FOR EACH ROW EXECUTE FUNCTION gov.no_change();

-- an approved or retired version is a record: only a candidate becomes approved, only an approved one is retired
CREATE FUNCTION agt.version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'an agent version cannot be deleted' USING ERRCODE = '42501';
  END IF;
  IF NOT ((OLD.status = 'candidate' AND NEW.status IN ('candidate', 'approved')) OR (OLD.status = 'approved' AND NEW.status = 'retired'))
     OR NEW.model <> OLD.model OR NEW.prompt_sha256 <> OLD.prompt_sha256 OR NEW.tools_sha256 <> OLD.tools_sha256
     OR NEW.schema_sha256 <> OLD.schema_sha256 OR NEW.card_sha256 <> OLD.card_sha256 OR NEW.limits <> OLD.limits THEN
    RAISE EXCEPTION 'an agent version changes only from candidate to approved to retired, and never in what it is' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER version_guard BEFORE UPDATE OR DELETE ON agt.agent_versions FOR EACH ROW EXECUTE FUNCTION agt.version_guard();

GRANT USAGE ON SCHEMA agt TO envirosense_app;
GRANT SELECT, UPDATE ON agt.agents TO envirosense_app;
GRANT SELECT ON agt.tools, agt.agent_tools TO envirosense_app;
GRANT SELECT, INSERT, UPDATE ON agt.agent_versions, agt.runs TO envirosense_app;
GRANT SELECT, INSERT ON agt.steps, agt.claims, agt.output_decisions TO envirosense_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA agt TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql(DDL)
    for key, label, desc, port in AGENTS:
        c.execute(sa.text("INSERT INTO agt.agents (key, label, description, port) VALUES (:k, :l, :d, :p)"), dict(k=key, l=label, d=desc, p=port))
    for name, effect, desc in TOOLS:
        c.execute(sa.text("INSERT INTO agt.tools VALUES (:n, :e, :d)"), dict(n=name, e=effect, d=desc))
    for agent, tools in ALLOW.items():
        for t in tools:
            c.execute(sa.text("INSERT INTO agt.agent_tools VALUES (:a, :t)"), dict(a=agent, t=t))
    for kind, perm, days, desc in POLICY:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    for key, desc, sens in PERMISSIONS:
        c.execute(sa.text("INSERT INTO iam.permissions (key, description, sensitive) VALUES (:k, :d, :s)"), dict(k=key, d=desc, s=sens))
    c.exec_driver_sql("ALTER TABLE iam.role_permissions DISABLE TRIGGER builtin_role_permissions_fixed")
    for role, perm in GRANTS:
        c.execute(sa.text("INSERT INTO iam.role_permissions (role_key, permission_key) VALUES (:r, :p)"), dict(r=role, p=perm))
    c.exec_driver_sql("ALTER TABLE iam.role_permissions ENABLE TRIGGER builtin_role_permissions_fixed")
    for key, value, note in THRESHOLDS:
        c.execute(sa.text("INSERT INTO sem.thresholds (key, value, set_by, decision_ref, note) VALUES (:k, :v, 'migration', 'migration 0008', :n)"),
                  dict(k=key, v=value, n=note))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(RULES, start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))
    for rid, stage, risk, cause, lik, sev, controls, planned in RISKS:
        c.execute(sa.text("INSERT INTO gov.risks (id, stage, risk, cause, likelihood, severity, controls, planned, owner, residual, status, next_review) "
                          "VALUES (:i, :st, :r, :c, :l, :s, :ctl, :p, 'PI', '', 'reduced', current_date + 90) ON CONFLICT (id) DO NOTHING"),
                  dict(i=rid, st=stage, r=risk, c=cause, l=lik, s=sev, ctl=controls, p=planned))
    c.execute(sa.text("INSERT INTO gov.decisions (kind, decision, reason, decided_by, ref) VALUES ('scope', :d, :r, :b, 'docs/agentic_ai_plan.md')"),
              dict(d="Agents added to scope: situation-report drafter, incident investigator and audit assistant, over A2A, on the project's own GPU server",
                   r="The proposal listed LLM agents as out of scope; the owner asked for them on 4 December 2026. They are drafting and investigating aids only: "
                     "read or note tools, every number checked, every output decided by a person, every run recorded",
                   b="Owner (Ahmed Raza)"))


def downgrade():
    c = op.get_bind()
    c.exec_driver_sql("DELETE FROM iam.route_policy WHERE path LIKE '/api/agents%%'")
    c.exec_driver_sql("ALTER TABLE iam.role_permissions DISABLE TRIGGER builtin_role_permissions_fixed")
    c.exec_driver_sql("DELETE FROM iam.role_permissions WHERE permission_key = 'agent_manage'")
    c.exec_driver_sql("ALTER TABLE iam.role_permissions ENABLE TRIGGER builtin_role_permissions_fixed")
    c.exec_driver_sql("DELETE FROM iam.permissions WHERE key = 'agent_manage'")
    c.exec_driver_sql("ALTER TABLE sem.thresholds DISABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DELETE FROM sem.thresholds WHERE decision_ref = 'migration 0008'")
    c.exec_driver_sql("ALTER TABLE sem.thresholds ENABLE TRIGGER thresholds_fixed")
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind IN ('agent_version', 'agent_resume')")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind IN ('agent_version', 'agent_resume')")
    c.exec_driver_sql("DELETE FROM gov.risks WHERE id IN ('R16', 'R17', 'R18', 'R19', 'R20')")
    c.exec_driver_sql("DROP SCHEMA agt CASCADE")
