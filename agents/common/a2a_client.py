"""A2A client: send one task to an EnviroSense agent, after verifying its signed Agent Card, and collect what comes back.

Used by the gateway (application to agent) and by an agent delegating to another (audit assistant to incident investigator). The token in the
Authorization header is the run's own; the W3C trace context travels with it.
"""
import uuid

import httpx2
from a2a import types
from a2a.client import ClientConfig, create_client
from a2a.helpers import proto_helpers as ph

from . import config, telemetry
from .a2a_base import card_verifier


async def ask_agent(agent_key: str, token: str, request: dict) -> dict:
    """Send one task to another EnviroSense agent over A2A (its signed card is verified first) and return its artifact data."""
    hc = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}", **telemetry.inject()}, timeout=600)
    client = await create_client(config.agent_url(agent_key), ClientConfig(streaming=True, httpx_client=hc), signature_verifier=card_verifier())
    msg = ph.new_data_message(request, role=types.Role.ROLE_USER)
    msg.message_id = msg.message_id or uuid.uuid4().hex
    result = {"state": None, "task_id": None, "artifact": None, "markdown": None, "message": None}
    try:
        async for ev in client.send_message(types.SendMessageRequest(message=msg)):
            if ev.HasField("task"):
                result["task_id"] = ev.task.id
                result["state"] = types.TaskState.Name(ev.task.status.state)
            if ev.HasField("status_update"):
                result["task_id"] = ev.status_update.task_id
                result["state"] = types.TaskState.Name(ev.status_update.status.state)
                if ev.status_update.status.HasField("message"):
                    result["message"] = ph.get_message_text(ev.status_update.status.message)
            if ev.HasField("artifact_update"):
                parts = ev.artifact_update.artifact.parts
                d = ph.get_data_parts(parts)
                t = ph.get_text_parts(parts)
                result["artifact"] = d[0] if d else None
                result["markdown"] = t[0] if t else None
    finally:
        await client.close()
        await hc.aclose()
    return result
