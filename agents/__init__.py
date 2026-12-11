"""EnviroSense agents: situation-report drafter, incident investigator and audit assistant.

Each agent is an A2A 1.0 server on 127.0.0.1 (agents/serve.py). Agents reach EnviroSense data only through the MCP tool server (agents/tools/server.py),
which checks every call against the agent's allow-list and the requesting person's units and records it in the run ledger (schema agt). The models run on
the project's own GPUStack server (OpenAI-compatible). The application's agent gateway (api/agent_gateway.py) starts runs, checks every claim against the
recorded tool outputs and keeps every output a draft until a person decides. Design and governance: docs/agentic_ai_plan.md.
"""
