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


def main(argv: list) -> None:
    which = argv[1] if len(argv) > 1 else ""
    if which == "tools":
        from .tools import server
        uvicorn.run(server.app(), host=config.HOST, port=config.TOOL_PORT, log_level="warning")
    elif which in AGENTS:
        from .common.a2a_base import build_app
        uvicorn.run(build_app(agent(which)), host=config.HOST, port=config.AGENT_PORTS[which], log_level="warning")
    else:
        sys.exit(f"usage: python -m app.agents.serve tools|{'|'.join(AGENTS)}")


if __name__ == "__main__":
    main(sys.argv)
