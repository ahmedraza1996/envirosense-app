"""The risk engine, part 2: governed agents find and assess risks; people triage them

  agt.agents             two new agents over A2A: the risk identifier (finds risks from signals, scans a component, reviews an approved change)
                         and the risk assessor (suggests scores on the written scales and links between risks), called by the identifier
  agt.tools              read-only tools for them (signals, risks, framework, a component's inventory, a change, a signal's history)
  agt.agent_config       what each agent does, configured in the agent registry: which skills are on, what wakes it, limits no higher than its
                         released version; one row per version, never edited. A change is an approval request (agent_config) a second
                         administrator decides
  agt.runs               two new triggers: 'signal' (new risk signals woke the identifier) and 'change' (an approved change woke it)
  gov.risk_proposals     two more kinds (a new cause of an existing risk, "not a risk"), the agent run behind a proposal, the qualification card
                         (statement, evidence, beyond normal variation, who the harm reaches, risks already covering it, scores and their reasons,
                         links) and what the risk owner chose
  gov.risk_links         links between risks (a fairness risk that also raises a regulatory one); added only by a risk owner's triage decision

An agent proposes; it never writes to the register. Every proposal waits for a risk owner, and the decision is an audit entry.

Revision ID: 0014
Revises: 0013
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"

SETUP = "Initial setup of the risk agents"

AGENTS = [
    ("risk_identifier", "Risk identifier",
     "Finds risks while the system runs: groups open risk signals and matches them to the register, scans one component against every A.R.I.S.E. "
     "sub-category, and reviews an approved change for what it could break. It drafts proposals with a qualification card; a risk owner decides "
     "each. It asks the risk assessor for scores over A2A.", 8105),
    ("risk_assessor", "Risk assessor",
     "Suggests a likelihood and a severity on the framework's written scales for each draft risk, from how often its signals and incidents occur "
     "and whom the harm reaches, and proposes links to existing risks. Called by the risk identifier; it never writes anything.", 8106),
]

TOOLS = [
    ("list_risk_signals", "read", "Open risk signals with their sensor, kind, component, measured value, limit, occurrences and summary"),
    ("list_risks", "read", "The risk register in short: id, kind, component, risk, score, band and status"),
    ("get_risk", "read", "One risk with its cause, controls, linked incidents and links to other risks"),
    ("get_risk_framework", "read", "The A.R.I.S.E. kinds of risk and sub-categories, the components, the 1 to 5 scales with their meanings and the bands"),
    ("component_inventory", "read", "What one component has: its sensors, risks, open signals, thresholds and governance controls"),
    ("get_change", "read", "One approval request (a model release, threshold, role, sensor, framework or agent change) with its payload and decision"),
    ("signal_history", "read", "How often one sensor tripped in the last 7, 30 and 90 days, and the incidents it opened"),
]

ALLOW = {
    "risk_identifier": ["list_risk_signals", "list_risks", "get_risk", "get_risk_framework", "component_inventory", "get_change", "signal_history",
                        "live_precision", "drift_statistics", "review_behaviour", "list_open_incidents", "get_model_card", "recent_decisions"],
    "risk_assessor": ["list_risks", "get_risk", "get_risk_framework", "signal_history", "list_open_incidents", "list_risk_signals"],
}

CONFIGS = {
    "report_drafter": {"skills_on": ["draft_situation_report"], "wake": {}, "limits": {}},
    "incident_investigator": {"skills_on": ["investigate_incident"], "wake": {"on_incident": True}, "limits": {}},
    "audit_assistant": {"skills_on": ["prepare_internal_audit"], "wake": {}, "limits": {}},
    "risk_identifier": {"skills_on": ["identify_from_signals", "scan_component", "review_change"],
                        "wake": {"on_signals": True, "min_signals": 1, "interval_minutes": 60, "min_severity": "low",
                                 "on_change": ["model_approval", "threshold_change", "role_permissions", "sensor_change", "framework_change", "agent_version"]},
                        "limits": {}},
    "risk_assessor": {"skills_on": ["score_risk", "correlate"], "wake": {}, "limits": {}},
}

POLICIES = [("agent_config", "agent_manage", 14, "A change of an agent's configuration in the registry: skills on or off, what wakes it, its limits")]

ROUTES = [("GET", "/api/agents/[^/]+/config", "agent_manage"),
          ("POST", "/api/agents/[^/]+/config", "agent_manage"),
          ("POST", "/api/agents/risk-scans", "risk_manage"),
          ("GET", "/api/gov/risk-triage", "audit"),
          ("POST", "/api/gov/risk-proposals/[^/]+/decide", "risk_manage")]

DDL = r"""
INSERT INTO agt.agents (key, label, description, port) VALUES
  ('risk_identifier', :l1, :d1, 8105), ('risk_assessor', :l2, :d2, 8106);
"""

TABLES = r"""
CREATE TABLE agt.agent_config (
  agent_key     text NOT NULL REFERENCES agt.agents (key),
  version       integer NOT NULL CHECK (version >= 1),
  config        jsonb NOT NULL,
  set_by        text NOT NULL,
  approved_by   text,
  decision_ref  text,
  reason        text NOT NULL CHECK (char_length(btrim(reason)) >= 10),
  set_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (agent_key, version)
);
CREATE TRIGGER agent_config_fixed BEFORE UPDATE OR DELETE ON agt.agent_config FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();
CREATE VIEW agt.agent_config_current AS
  SELECT DISTINCT ON (agent_key) * FROM agt.agent_config ORDER BY agent_key, version DESC;

ALTER TABLE agt.runs DROP CONSTRAINT runs_trigger_check;
ALTER TABLE agt.runs ADD CONSTRAINT runs_trigger_check
  CHECK (trigger IN ('person', 'incident', 'schedule', 'evaluation', 'delegation', 'signal', 'change'));

ALTER TABLE gov.risk_proposals DROP CONSTRAINT risk_proposals_kind_check;
ALTER TABLE gov.risk_proposals ADD CONSTRAINT risk_proposals_kind_check CHECK (kind IN ('rescore', 'new_risk', 'new_cause', 'not_a_risk'));
ALTER TABLE gov.risk_proposals DROP CONSTRAINT rescore_names_risk;
ALTER TABLE gov.risk_proposals ADD CONSTRAINT rescore_names_risk CHECK (kind NOT IN ('rescore', 'new_cause') OR risk_id IS NOT NULL);
ALTER TABLE gov.risk_proposals
  ADD COLUMN run_id bigint REFERENCES agt.runs (id),
  ADD COLUMN card jsonb NOT NULL DEFAULT '{}',
  ADD COLUMN outcome text CHECK (outcome IN ('new_risk', 'new_cause', 'rescore', 'not_a_risk')),
  ADD COLUMN result_risk text;

CREATE TABLE gov.risk_links (
  risk_id      text NOT NULL REFERENCES gov.risks (id),
  linked_id    text NOT NULL REFERENCES gov.risks (id),
  why          text NOT NULL CHECK (char_length(btrim(why)) >= 10),
  proposal_id  bigint REFERENCES gov.risk_proposals (id),
  added_by     text NOT NULL,
  added_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (risk_id, linked_id),
  CONSTRAINT not_itself CHECK (risk_id <> linked_id)
);
CREATE TRIGGER risk_links_fixed BEFORE UPDATE OR DELETE ON gov.risk_links FOR EACH ROW EXECUTE FUNCTION gov.refuse_change();

GRANT SELECT, INSERT ON agt.agent_config, gov.risk_links TO envirosense_app;
GRANT SELECT ON agt.agent_config_current TO envirosense_app;
"""


def upgrade():
    c = op.get_bind()
    c.execute(sa.text(DDL), dict(l1=AGENTS[0][1], d1=AGENTS[0][2], l2=AGENTS[1][1], d2=AGENTS[1][2]))
    for name, effect, desc in TOOLS:
        c.execute(sa.text("INSERT INTO agt.tools VALUES (:n, :e, :d)"), dict(n=name, e=effect, d=desc))
    for agent, tools in ALLOW.items():
        for t in tools:
            c.execute(sa.text("INSERT INTO agt.agent_tools VALUES (:a, :t)"), dict(a=agent, t=t))
    c.exec_driver_sql(TABLES)
    for key, cfg in CONFIGS.items():
        c.execute(sa.text("INSERT INTO agt.agent_config (agent_key, version, config, set_by, decision_ref, reason) "
                          "VALUES (:k, 1, CAST(:c AS jsonb), 'migration', :d, :r)"),
                  dict(k=key, c=json.dumps(cfg), d=SETUP, r="The configuration the agent starts with"))
    for kind, perm, days, desc in POLICIES:
        c.execute(sa.text("INSERT INTO wf.approval_policy VALUES (:k, :p, :d, :t)"), dict(k=kind, p=perm, d=days, t=desc))
    start = c.execute(sa.text("SELECT max(position) FROM iam.route_policy")).scalar()
    for i, (m, p, perm) in enumerate(ROUTES, start=start + 1):
        c.execute(sa.text("INSERT INTO iam.route_policy VALUES (:i, :m, :p, :x)"), dict(i=i, m=m, p=p, x=perm))


def downgrade():
    c = op.get_bind()
    for _, p, _ in ROUTES:
        c.execute(sa.text("DELETE FROM iam.route_policy WHERE path = :p"), dict(p=p))
    c.exec_driver_sql("DELETE FROM wf.approval_requests WHERE kind = 'agent_config'")
    c.exec_driver_sql("DELETE FROM wf.approval_policy WHERE kind = 'agent_config'")
    c.exec_driver_sql("DROP TABLE gov.risk_links")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals DROP COLUMN run_id, DROP COLUMN card, DROP COLUMN outcome, DROP COLUMN result_risk")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals DROP CONSTRAINT rescore_names_risk")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals ADD CONSTRAINT rescore_names_risk CHECK (kind <> 'rescore' OR risk_id IS NOT NULL)")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals DROP CONSTRAINT risk_proposals_kind_check")
    c.exec_driver_sql("ALTER TABLE gov.risk_proposals ADD CONSTRAINT risk_proposals_kind_check CHECK (kind IN ('rescore', 'new_risk'))")
    c.exec_driver_sql("ALTER TABLE agt.runs DROP CONSTRAINT runs_trigger_check")
    c.exec_driver_sql("ALTER TABLE agt.runs ADD CONSTRAINT runs_trigger_check CHECK (trigger IN ('person', 'incident', 'schedule', 'evaluation', 'delegation'))")
    c.exec_driver_sql("DROP VIEW agt.agent_config_current; DROP TABLE agt.agent_config")
    c.exec_driver_sql("ALTER TABLE agt.agent_tools DISABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.agent_tools WHERE agent_key IN ('risk_identifier', 'risk_assessor')")
    c.exec_driver_sql("ALTER TABLE agt.agent_tools ENABLE TRIGGER agent_tools_fixed")
    c.exec_driver_sql("ALTER TABLE agt.tools DISABLE TRIGGER tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.tools WHERE name IN (" + ", ".join(f"'{t[0]}'" for t in TOOLS) + ")")
    c.exec_driver_sql("ALTER TABLE agt.tools ENABLE TRIGGER tools_fixed")
    c.exec_driver_sql("DELETE FROM agt.agents WHERE key IN ('risk_identifier', 'risk_assessor')")
