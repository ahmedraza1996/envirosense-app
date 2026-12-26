"""Pseudonyms: agents never see who a person is.

Every account name and full name in a tool result is replaced by a stable pseudonym (person-1a2b3c), the same for the same person in every run, so an
agent can still say "the same reviewer dismissed five alerts" without knowing who. The pseudonym is an HMAC of the account name under the agents' key,
so only the application, which knows the accounts, can map it back (for an auditor reading a run). The accounts are read on every call, so an
account created a moment ago is covered too.
"""
import hashlib
import hmac
import re

from ...db.engine import rows, tx
from ..common import config



def pseudonym(username: str) -> str:
    return "person-" + hmac.new(config.secret(), username.encode(), hashlib.sha256).hexdigest()[:6]


def _people() -> dict:
    """{account name or full name: pseudonym}, read fresh on every call (no cache, so a new account is never missed)."""
    with tx() as c:
        us = rows(c, "SELECT username, full_name FROM iam.users")
    m = {}
    for u in us:
        p = pseudonym(u["username"])
        m[u["username"]] = p
        if len(u["full_name"].strip()) >= 4:
            m[u["full_name"].strip()] = p
    return m


def reverse() -> dict:
    """{pseudonym: account name}, for the application only."""
    return {pseudonym(u): u for u in _people() if "@" not in u and " " not in u}


PERSON_KEYS = {"actor", "reviewed_by", "opened_by", "closed_by", "decided_by", "approved_by", "requested_by", "username", "created_by", "made_by",
               "set_by", "reviewer", "by", "user", "name", "requester", "suspended_by", "assignee", "resolved_by", "proposed_by",
               "incident_assignee", "handlers"}


def _text(s: str, people: dict, rx) -> str:
    return rx.sub(lambda m: people[m.group(0)], s) if rx else s


def pseudonymise(obj, people: dict | None = None, rx=None, key: str | None = None):
    """Exact names under person keys (actor, reviewed_by, ...) are replaced wherever they are; inside free text only distinctive names are replaced
    (full names and account names with a dot or digit), so a word like 'admin' in a sentence or a role stays as it is."""
    if people is None:
        people = _people()
        distinctive = sorted((n for n in people if " " in n or "." in n or any(ch.isdigit() for ch in n)), key=len, reverse=True)
        rx = re.compile(r"(?<![\w.-])(" + "|".join(re.escape(n) for n in distinctive) + r")(?![\w-])") if distinctive else None
    if isinstance(obj, dict):
        return {k: pseudonymise(v, people, rx, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [pseudonymise(v, people, rx, key) for v in obj]
    if isinstance(obj, str):
        if key in PERSON_KEYS and obj in people:
            return people[obj]
        return _text(obj, people, rx)
    return obj
