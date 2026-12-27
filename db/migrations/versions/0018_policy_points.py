"""Policies: a notify mode, conditions on the person deciding, and two new decision points (routes and agent tools)

  gov.policy_hits    outcome 'notified' (a notify policy told the holders of the permission it names)
  gov.notify_rules   event policy_notice, to the people a notify policy names (inbox and email)
  gov.policies       four more policies, versioned like the rest (a risk owner changes them with a second one):
                       fast_approver_cosign          approval:any, cosign: someone whose approvals are mostly decided within 30 seconds of
                                                     being filed needs an auditor's co-signature first (rubber-stamping)
                       training_notify_on_algorithm_risk   approval:training_run, notify: risk owners are told when a training run is asked
                                                     for while a medium or higher Algorithm risk on training is live
                       uploads_blocked_by_intake_risk route POST /api/uploads, block: no new uploads while a high Infrastructure risk on image
                                                     intake is live (storage or the intake service failing)
                       agent_tools_blocked_by_agent_security_risk  agent_tool (tools that read people's decisions), block: closed while a
                                                     high Security risk on the agents is live

Revision ID: 0018
Revises: 0017
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"

POLICIES = [
    {"id": "fast_approver_cosign", "name": "An approver who approves within seconds needs a co-signature", "point": "approval:any", "mode": "cosign",
     "endorse_permission": "audit", "enabled": True,
     "condition": {"behaviour": {"metric": "fast_approvals", "seconds": 30, "share_above": 0.6, "min_n": 5, "days": 30}},
     "message": "{share} of your {n} approvals in the last {days} days were decided within {seconds} seconds of being filed: an independent "
                "co-signature is needed before you approve this one."},
    {"id": "training_notify_on_algorithm_risk", "name": "Tell the risk owners when training is asked for while an Algorithm risk on training is live",
     "point": "approval:training_run", "mode": "notify", "notify_permission": "risk_manage", "enabled": True,
     "condition": {"risk": {"category": "algorithm", "component": "training", "min_band": "medium", "names_subject": False, "statuses": ["open"]}},
     "message": "A training run ({subject}) was asked for while these Algorithm risks on training are live: {risks}."},
    {"id": "uploads_blocked_by_intake_risk", "name": "No new uploads while a high Infrastructure risk on image intake is live", "point": "route",
     "mode": "block", "enabled": True, "match": {"method": "POST", "path": "^/api/uploads$"},
     "condition": {"risk": {"category": "infrastructure", "component": "image_intake", "min_band": "high", "names_subject": False, "statuses": ["open"]}},
     "message": "New uploads are paused while a high Infrastructure risk on image intake is live ({risks}), for example storage or the intake "
                "service failing. Ask a risk owner."},
    {"id": "agent_tools_blocked_by_agent_security_risk", "name": "Agents may not read people's decisions while a high Security risk on the agents is live",
     "point": "agent_tool", "mode": "block", "enabled": True, "match": {"tool": "^(review_behaviour|recent_decisions|audit_search)$"},
     "condition": {"risk": {"category": "security", "component": "agents", "min_band": "high", "names_subject": False, "statuses": ["open"]}},
     "message": "This tool reads people's decisions; it is closed to agents while a high Security risk on the agents is live ({risks})."},
]


def upgrade():
    c = op.get_bind()
    c.exec_driver_sql("ALTER TABLE gov.policy_hits DROP CONSTRAINT policy_hits_outcome_check")
    c.exec_driver_sql("ALTER TABLE gov.policy_hits ADD CONSTRAINT policy_hits_outcome_check CHECK (outcome IN ('blocked', 'warned', 'cosign_required', 'notified'))")
    c.exec_driver_sql("ALTER TABLE gov.policies DROP CONSTRAINT body_shape")
    c.exec_driver_sql("ALTER TABLE gov.policies ADD CONSTRAINT body_shape CHECK (body ? 'point' AND body ? 'mode' AND body ? 'condition' "
                      "AND body->>'mode' IN ('block', 'warn', 'cosign', 'notify'))")
    c.execute(sa.text("INSERT INTO gov.notify_rules (event, audience, target, channel, min_severity, note) VALUES ('policy_notice', 'person', 'policy', "
                      "'both', 'low', 'The holders of the permission a notify policy names')"))
    for p in POLICIES:
        body = {k: v for k, v in p.items() if k != "id"}
        c.execute(sa.text("INSERT INTO gov.policies (id, version, body, set_by, decision_ref, reason) VALUES (:i, 1, CAST(:b AS jsonb), 'migration', "
                          "'Policy points (0018)', 'A policy the application starts with')"), dict(i=p["id"], b=json.dumps(body)))


def downgrade():
    c = op.get_bind()
    for t in ("gov.policies", "gov.policy_hits", "gov.notify_rules"):
        c.exec_driver_sql(f"ALTER TABLE {t} DISABLE TRIGGER USER")
    ids = [p["id"] for p in POLICIES]
    c.execute(sa.text("DELETE FROM gov.policy_hits WHERE policy_id = ANY(:i) OR outcome = 'notified'"), dict(i=ids))
    c.execute(sa.text("DELETE FROM gov.policies WHERE id = ANY(:i)"), dict(i=ids))
    c.exec_driver_sql("DELETE FROM gov.notify_rules WHERE event = 'policy_notice'")
    c.exec_driver_sql("DELETE FROM gov.policies WHERE body->>'mode' = 'notify'")
    c.exec_driver_sql("ALTER TABLE gov.policies DROP CONSTRAINT body_shape")
    c.exec_driver_sql("ALTER TABLE gov.policies ADD CONSTRAINT body_shape CHECK (body ? 'point' AND body ? 'mode' AND body ? 'condition' "
                      "AND body->>'mode' IN ('block', 'warn', 'cosign'))")
    c.exec_driver_sql("ALTER TABLE gov.policy_hits DROP CONSTRAINT policy_hits_outcome_check")
    c.exec_driver_sql("ALTER TABLE gov.policy_hits ADD CONSTRAINT policy_hits_outcome_check CHECK (outcome IN ('blocked', 'warned', 'cosign_required'))")
    for t in ("gov.policies", "gov.policy_hits", "gov.notify_rules"):
        c.exec_driver_sql(f"ALTER TABLE {t} ENABLE TRIGGER USER")
