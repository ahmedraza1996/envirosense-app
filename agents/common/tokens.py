"""Capability tokens: the gateway gives each agent run one short-lived token, signed with its Ed25519 key.

The token names the agent, the run and the person who asked. The agent shows it to its A2A server (a call without a valid one is refused) and forwards it
to the tool server, which uses it to decide what the agent may see: the agent's own allow-list and nothing outside the requester's units. Agents and the
tool server hold only the public key, so they can check a token but cannot make one; a token for one agent is refused by another, and it expires with
the run's time limit.
"""
import base64
import json
import time
import uuid

from cryptography.exceptions import InvalidSignature

from . import config


class TokenError(PermissionError):
    pass


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issue(agent: str, run_id: int, requester: str, purpose: str, ttl_s: int, **extra) -> str:
    claims = {"agent": agent, "run_id": run_id, "requester": requester, "purpose": purpose, "exp": int(time.time()) + int(ttl_s),
              "jti": uuid.uuid4().hex, **extra}
    body = _b64(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
    return f"{body}.{_b64(config.signing_key().sign(body.encode()))}"


def verify(token: str | None, agent: str | None = None) -> dict:
    """The claims of a valid token; TokenError otherwise. With `agent`, the token must have been issued to that agent."""
    if not token or "." not in token:
        raise TokenError("no agent token")
    body, sig = token.rsplit(".", 1)
    try:
        config.verify_key().verify(_unb64(sig), body.encode())
    except (InvalidSignature, ValueError) as e:
        raise TokenError("agent token signature does not match") from e
    claims = json.loads(_unb64(body))
    if claims.get("exp", 0) < time.time():
        raise TokenError("agent token expired")
    if agent and claims.get("agent") != agent:
        raise TokenError(f"token was issued to {claims.get('agent')}, not {agent}")
    return claims


def bearer(headers) -> str | None:
    h = (headers or {}).get("authorization") or (headers or {}).get("Authorization") or ""
    return h[7:].strip() if h.lower().startswith("bearer ") else None
