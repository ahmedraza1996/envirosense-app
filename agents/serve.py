"""Start one service on 127.0.0.1: `python -m app.agents.serve tools|report_drafter|incident_investigator|audit_assistant|risk_identifier|risk_assessor|compliance_analyst`.

scripts/agents.sh starts all seven in the background (each in its own process, so one can be stopped without the others)."""
import importlib
import sys

import uvicorn

from .common import config

AGENTS = {"report_drafter": "app.agents.report_drafter", "incident_investigator": "app.agents.incident_investigator",
          "audit_assistant": "app.agents.audit_assistant", "risk_identifier": "app.agents.risk_identifier", "risk_assessor": "app.agents.risk_assessor",
          "compliance_analyst": "app.agents.compliance_analyst"}


def agent(key: str):
    return importlib.import_module(AGENTS[key]).AGENT


class TemplateHost:
    """One service for every agent made from the template: /a/<key>/... goes to that agent's A2A app, built from the definitions the application
    wrote (runs/app/agent_specs/<key>.json) and rebuilt when they change. An agent that is not a template agent is not found here."""

    def __init__(self):
        self.apps: dict = {}

    def _app(self, key: str):
        import json
        from .common.a2a_base import SPEC_DIR, build_app
        from .template_agent import TemplateAgent
        f = SPEC_DIR / f"{key}.json"
        try:
            stamp = f.stat().st_mtime
            body = json.loads(f.read_text())
        except (OSError, ValueError):
            return None
        spec = body.get("current") or body.get("released")
        if body.get("kind") != "template" or not spec:
            return None
        got = self.apps.get(key)
        if not got or got[0] != stamp:
            got = (stamp, build_app(TemplateAgent(key, spec), service="envirosense-agent-templates"))
            self.apps[key] = got
        return got[1]

    async def __call__(self, scope, receive, send):
        import re
        from starlette.responses import JSONResponse
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        m = re.match(r"^/a/([a-z][a-z_]{2,40})(/.*)?$", scope.get("path", ""))
        app = self._app(m.group(1)) if m else None
        if app is None:
            await JSONResponse({"error": "no such template agent"}, status_code=404)(scope, receive, send)
            return
        sub = dict(scope, root_path=scope.get("root_path", "") + f"/a/{m.group(1)}")
        await app(sub, receive, send)


def main(argv: list) -> None:
    which = argv[1] if len(argv) > 1 else ""
    if which == "templates":
        uvicorn.run(TemplateHost(), host=config.HOST, port=config.TEMPLATE_PORT, log_level="warning")
    elif which == "tools":
        from .tools import server
        uvicorn.run(server.app(), host=config.HOST, port=config.TOOL_PORT, log_level="warning")
    elif which in AGENTS:
        from .common.a2a_base import build_app
        uvicorn.run(build_app(agent(which)), host=config.HOST, port=config.AGENT_PORTS[which], log_level="warning")
    else:
        sys.exit(f"usage: python -m app.agents.serve tools|templates|{'|'.join(AGENTS)}")


if __name__ == "__main__":
    main(sys.argv)
