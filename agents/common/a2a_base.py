"""What every EnviroSense agent shares: its A2A 1.0 server, its signed Agent Card, the token check and the tool loop.

An agent subclasses `Agent` and gives its prompt, its output schema, how a request becomes the first message, and how its structured output becomes
markdown. The loop:
  1. lists the tools on the tool server (MCP) that this agent may use,
  2. lets the model call them (each call goes to the tool server with the run's token and comes back with a step id),
  3. stops at the agent's limits (tool calls, seconds),
  4. asks the model for the final answer as JSON in the agent's schema (strict), citing the step id and field path of every number,
  5. returns the output, the markdown rendered from it by code (so rendering adds no facts), and a report of every model call for the ledger.
"""
import asyncio
import json
import os
import time
from pathlib import Path

from a2a.helpers import proto_helpers as ph
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import DefaultServerCallContextBuilder, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a import types
from a2a.utils import signing
from a2a.utils.constants import PROTOCOL_VERSION_CURRENT, TransportProtocol
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from mcp import Client as MCPClient
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from . import config, llm, telemetry, tokens

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
CARD_KID = "envirosense-agents-ed25519"


class ScopeError(ValueError):
    """The request is outside what this agent does: the task is rejected, not failed."""


class Agent:
    key = ""
    label = ""
    description = ""
    version = "1.0"
    skills: list = []
    tools: list = []
    max_tool_calls = 15
    max_seconds = 120
    max_tokens_final = 9000
    reasoning_effort = "low"

    @property
    def model(self) -> str:
        return config.main_model()

    def system_prompt(self) -> str:
        return getattr(self, "_spec_prompt", None) or (PROMPTS / f"{self.key}.md").read_text()

    def with_spec(self, spec: dict | None) -> "Agent":
        """This agent under an approved definition (agt.agent_specs): its name, description, prompt, tools and limits. A task carries the
        definition of the version the gateway runs; the published Agent Card shows the released one."""
        if not spec:
            return self
        import copy
        a = copy.copy(self)
        a.label, a.description = spec["label"], spec["description"]
        a.tools = list(spec["tools"])
        lim = spec.get("limits") or {}
        a.max_tool_calls = int(lim.get("max_tool_calls", self.max_tool_calls))
        a.max_seconds = int(lim.get("max_seconds", self.max_seconds))
        a._spec_prompt = spec["prompt"]
        a.spec_rev = spec.get("rev")
        return a

    def output_schema(self) -> dict:
        raise NotImplementedError

    def first_message(self, request: dict) -> str:
        raise NotImplementedError

    def render(self, output: dict, request: dict) -> str:
        raise NotImplementedError

    def local_tools(self, request: dict) -> dict:
        """Extra tools that run inside the agent (for example an A2A delegation): {name: (openai tool spec, async fn(args) -> dict)}."""
        return {}

    async def after_answer(self, output: dict, request: dict, local: dict, report: list) -> None:
        """Deterministic steps after the model's final answer (for example a delegation the run must always make). Default: none."""
        return None

    def limits(self) -> dict:
        return {"max_tool_calls": self.max_tool_calls, "max_seconds": self.max_seconds, "max_tokens_final": self.max_tokens_final,
                "reasoning_effort": self.reasoning_effort}

    def card(self) -> types.AgentCard:
        c = types.AgentCard(
            name=self.label, description=self.description, version=self.version,
            supported_interfaces=[types.AgentInterface(url=config.agent_url(self.key) + "/", protocol_binding=TransportProtocol.JSONRPC.value,
                                                       protocol_version=PROTOCOL_VERSION_CURRENT)],
            provider=types.AgentProvider(organization="EnviroSense", url="https://github.com/ahmedraza1996/envirosense-app"),
            capabilities=types.AgentCapabilities(streaming=True, push_notifications=False),
            default_input_modes=["application/json"], default_output_modes=["application/json", "text/markdown"],
            skills=[types.AgentSkill(**s) for s in self.skills],
            security_schemes={"envirosense_token": types.SecurityScheme(http_auth_security_scheme=types.HTTPAuthSecurityScheme(
                scheme="bearer", bearer_format="EnviroSense agent token (Ed25519)", description="Issued per run by the EnviroSense agent gateway"))},
            security_requirements=[types.SecurityRequirement(schemes={"envirosense_token": types.StringList(list=[])})],
        )
        return c


def sign_card(card: types.AgentCard) -> types.AgentCard:
    signer = signing.create_agent_card_signer(config.signing_key(), {"kid": CARD_KID, "alg": "EdDSA", "jku": None, "typ": "JOSE"})
    return signer(card)


def card_verifier():
    return signing.create_signature_verifier(lambda kid, jku: config.verify_key(), ["EdDSA"])


def card_sha256(card: types.AgentCard) -> str:
    """Hash of the card without its signatures: what the registry records for a version."""
    c = types.AgentCard()
    c.CopyFrom(card)
    del c.signatures[:]
    return llm.sha256(json.loads(signing._canonicalize_agent_card(c)))


def tool_spec_sha256(agent: Agent, mcp_tools: list) -> str:
    return llm.sha256(sorted(({"name": t["function"]["name"], "description": t["function"]["description"], "parameters": t["function"]["parameters"]}
                              for t in mcp_tools), key=lambda x: x["name"]))


def version_fingerprint(agent: Agent, mcp_tools: list) -> dict:
    """What identifies a version: model, prompt, tools, output schema, card and limits. Any change is a new version (agt.agent_versions)."""
    return {"model": agent.model, "prompt_sha256": llm.sha256(agent.system_prompt()), "tools_sha256": tool_spec_sha256(agent, mcp_tools),
            "schema_sha256": llm.sha256(agent.output_schema()), "card_sha256": card_sha256(agent.card()), "limits": agent.limits()}


# ---- MCP ----------------------------------------------------------------------------------------------------------

def _mcp(token: str) -> MCPClient:
    hc = create_mcp_http_client(headers={"Authorization": f"Bearer {token}", **telemetry.inject()})
    return MCPClient(streamable_http_client(config.tool_url(), http_client=hc))


def _as_openai(t) -> dict:
    return {"type": "function", "function": {"name": t.name, "description": t.description or "", "parameters": t.input_schema or {"type": "object"}}}


async def list_tools(agent: Agent, token: str) -> list:
    async with _mcp(token) as c:
        res = await c.list_tools()
    return [_as_openai(t) for t in res.tools if t.name in agent.tools]


def _result(res) -> dict:
    sc = getattr(res, "structured_content", None)
    if isinstance(sc, dict):
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    for part in res.content or []:
        txt = getattr(part, "text", None)
        if txt:
            try:
                return json.loads(txt)
            except ValueError:
                return {"text": txt}
    return {"error": "empty tool result"}


# ---- the loop -----------------------------------------------------------------------------------------------------

CONTEXT = int(os.environ.get("AGENT_CONTEXT_TOKENS", "16384"))      # the GPU server's context window for the agent model
TOOL_RESULT_CHARS = 12000                                           # longer tool results are shortened for the model (the ledger keeps them whole)
LOOP_OUTPUT = 4000                                                  # room for reasoning and a tool call in each turn of the loop


def _tokens(messages: list) -> int:
    """A cautious estimate (about 3.2 characters per token for JSON-heavy text)."""
    return int(sum(len(json.dumps(m, ensure_ascii=False)) for m in messages) / 3.2) + 50


def _compact(messages: list, budget: int) -> int:
    """Replace the oldest tool results by a stub that keeps the step id, until the conversation fits the budget. Returns how many were compacted."""
    n = 0
    for m in messages:
        if _tokens(messages) <= budget:
            break
        if m.get("role") == "tool" and not m.get("_compacted"):
            try:
                sid = json.loads(m["content"]).get("step_id")
            except (ValueError, AttributeError):
                sid = None
            m["content"] = json.dumps({"step_id": sid, "note": "result recorded but removed from this conversation to save room; call the tool again "
                                                               "if you need its values"})
            m["_compacted"] = True
            n += 1
    return n


def _clean(messages: list) -> list:
    return [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages]

FINAL = ("Now give your final answer as JSON in the required schema. Use only facts from the tool results above. For every number in a sentence, add a "
         "claim to that sentence with the step_id of the tool result it comes from and the field path inside that result (for example "
         "result.structures.destroyed or result.alerts[2].severe_roof_m2). Write each number as it is in the result (a share may be a percentage). "
         "The text is for a person: never write step ids, field paths, sources, the word claim or any JSON inside it; they go only in the claims "
         "array. Keep each sentence short. "
         "If the tool results do not support an answer, say so with insufficient_evidence.")


async def run(agent: Agent, request: dict, token: str) -> dict:
    t0 = time.monotonic()
    report: list = []
    tools = await list_tools(agent, token)
    local = agent.local_tools(request)
    all_tools = tools + [spec for spec, _ in local.values()]
    messages = [{"role": "system", "content": agent.system_prompt()}, {"role": "user", "content": agent.first_message(request)}]
    lim = request.get("limits") or {}                      # the registry configuration may only lower the released version's limits
    max_calls = min(agent.max_tool_calls, int(lim.get("max_tool_calls") or agent.max_tool_calls))
    max_seconds = min(agent.max_seconds, int(lim.get("max_seconds") or agent.max_seconds))
    calls = 0
    stop_reason = "finished"
    async with _mcp(token) as mcp:
        while True:
            if time.monotonic() - t0 > max_seconds:
                stop_reason = "time limit"
                break
            _compact(messages, CONTEXT - LOOP_OUTPUT - 600)
            room = CONTEXT - _tokens(messages) - 400
            if room < 1500:
                stop_reason = "context full"
                break
            r = await asyncio.to_thread(llm.chat, _clean(messages), agent.model, all_tools, None, min(LOOP_OUTPUT, room), "chat", agent.reasoning_effort)
            report.append({"name": "tool loop", "model": r["model"], "input": {"messages": len(messages)},
                           "output": {"content": r["content"][:4000], "tool_calls": r["tool_calls"]}, "ms": r["ms"],
                           "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]})
            if not r["tool_calls"]:
                break
            messages.append({"role": "assistant", "content": r["content"] or "",
                             "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                                            for c in r["tool_calls"]]})
            for c in r["tool_calls"]:
                calls += 1
                if calls > max_calls:
                    out = {"error": f"tool-call limit of {max_calls} reached; give your final answer"}
                else:
                    try:
                        args = json.loads(c["arguments"] or "{}")
                        if not isinstance(args, dict):
                            raise ValueError("arguments must be an object")
                    except ValueError as e:
                        out = {"error": f"invalid arguments: {e}"}
                    else:
                        if c["name"] in local:
                            out = await local[c["name"]][1](args)
                        elif c["name"] in agent.tools:
                            out = _result(await mcp.call_tool(c["name"], args))
                        else:
                            out = {"error": f"no tool {c['name']}"}
                text = json.dumps(out, ensure_ascii=False, default=str)
                if len(text) > TOOL_RESULT_CHARS:
                    text = text[:TOOL_RESULT_CHARS] + ' … [shortened for the model; the full result is in the ledger under this step_id]'
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
            if calls > max_calls:
                stop_reason = "tool-call limit"
                break
    messages.append({"role": "user", "content": FINAL})
    fmt = llm.json_schema(agent.key, agent.output_schema())
    _compact(messages, CONTEXT - min(agent.max_tokens_final, 5000) - 400)
    final_room = max(1500, min(agent.max_tokens_final, CONTEXT - _tokens(messages) - 300))
    messages = _clean(messages)
    r = await asyncio.to_thread(llm.chat, messages, agent.model, None, fmt, final_room, "chat", agent.reasoning_effort)
    report.append({"name": "final answer", "model": r["model"], "input": {"messages": len(messages), "reasoning": agent.reasoning_effort},
                   "output": {"content": r["content"][:12000], "finish_reason": r["finish_reason"]}, "ms": r["ms"],
                   "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]})
    if r["finish_reason"] == "length" or not r["content"].strip():          # reasoning used the budget: answer once more without it
        r = await asyncio.to_thread(llm.chat, messages, agent.model, None, fmt, final_room, "chat", None, False)
        report.append({"name": "final answer (reasoning off, after running out of tokens)", "model": r["model"],
                       "input": {"messages": len(messages), "reasoning": "off"}, "output": {"content": r["content"][:12000], "finish_reason": r["finish_reason"]},
                       "ms": r["ms"], "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]})
    try:
        output = json.loads(r["content"])
    except ValueError as e:
        raise llm.ModelError(f"final answer is not valid JSON ({e}); finish_reason {r['finish_reason']}, {r['completion_tokens']} tokens, "
                             f"reasoning {r.get('reasoning_chars')} chars, content starts {r.get('raw_content_head', '')[:200]!r}") from e
    await agent.after_answer(output, request, local, report)
    return {"output": output, "markdown": agent.render(output, request), "report": report, "stop_reason": stop_reason,
            "seconds": round(time.monotonic() - t0, 1), "model": r["model"]}


# ---- A2A server ---------------------------------------------------------------------------------------------------

class TokenContextBuilder(DefaultServerCallContextBuilder):
    def __init__(self, agent_key: str):
        self.agent_key = agent_key

    def build(self, request):
        ctx = super().build(request)
        try:
            ctx.state["agent_claims"] = tokens.verify(tokens.bearer(ctx.state.get("headers")), self.agent_key)
            ctx.state["agent_token"] = tokens.bearer(ctx.state.get("headers"))
        except tokens.TokenError as e:
            ctx.state["auth_error"] = str(e)
        return ctx


class RequireToken(BaseHTTPMiddleware):
    """Every A2A call needs a valid token for this agent; only the Agent Card is public."""

    def __init__(self, app, agent_key: str):
        super().__init__(app)
        self.agent_key = agent_key

    async def dispatch(self, request, call_next):
        from starlette._utils import get_route_path              # under the template service the path starts with /a/<key>
        if request.method == "GET" and get_route_path(request.scope).startswith("/.well-known/"):
            return await call_next(request)
        try:
            tokens.verify(tokens.bearer(request.headers), self.agent_key)
        except tokens.TokenError as e:
            return JSONResponse({"error": f"unauthorised: {e}"}, status_code=401)
        return await call_next(request)


class Executor(AgentExecutor):
    def __init__(self, agent: Agent):
        self.agent = agent

    async def execute(self, context: RequestContext, event_queue) -> None:
        if not context.current_task:
            await event_queue.enqueue_event(ph.new_task_from_user_message(context.message))
        up = TaskUpdater(event_queue, context.task_id, context.context_id)
        state = context.call_context.state
        headers = state.get("headers") or {}
        with telemetry.extracted(headers), telemetry.tracer("envirosense.agents").start_as_current_span(f"invoke_agent {self.agent.key}") as span:
            span.set_attribute("gen_ai.operation.name", "invoke_agent")
            span.set_attribute("gen_ai.agent.name", self.agent.key)
            span.set_attribute("gen_ai.agent.version", self.agent.version)
            if "agent_claims" not in state:
                await up.reject(up.new_agent_message([ph.new_text_part(f"unauthorised: {state.get('auth_error', 'no token')}")]))
                return
            data = [d for d in ph.get_data_parts(context.message.parts) if isinstance(d, dict)]
            request = data[0] if data else {}
            agent = self.agent.with_spec(request.get("spec")) if request.get("spec") else published(self.agent)   # the definition of the version run
            span.set_attribute("envirosense.spec_rev", str(getattr(agent, "spec_rev", "") or ""))
            await up.start_work(up.new_agent_message([ph.new_text_part(f"{agent.label} is working")]))
            try:
                res = await run(agent, request, state["agent_token"])
            except ScopeError as e:
                await up.reject(up.new_agent_message([ph.new_text_part(str(e))]))
                return
            except Exception as e:  # noqa: BLE001  the task fails with the reason; the gateway records it
                span.record_exception(e)
                root = e
                while isinstance(root, BaseExceptionGroup) and root.exceptions:   # the MCP client wraps errors in task-group exception groups
                    root = root.exceptions[0]
                import logging
                import traceback
                logging.getLogger("envirosense.agents").error("run failed: %s", "".join(traceback.format_exception(e))[-4000:])
                await up.failed(up.new_agent_message([ph.new_text_part(f"{type(root).__name__}: {str(root)[:400]}")]))
                return
            await up.add_artifact([ph.new_data_part({"output": res["output"], "report": res["report"], "stop_reason": res["stop_reason"],
                                                     "seconds": res["seconds"], "model": res["model"], "agent_version": agent.version,
                                                     "delegations": request.get("_delegation_results", [])},
                                                    "application/json"),
                                   ph.new_text_part(res["markdown"], "text/markdown")], name="draft")
            await up.complete()

    async def cancel(self, context: RequestContext, event_queue) -> None:
        up = TaskUpdater(event_queue, context.task_id, context.context_id)
        await up.cancel()


SPEC_DIR = Path(__file__).resolve().parents[3] / "runs" / "app" / "agent_specs"


def spec_file(key: str) -> dict:
    """The definitions the application wrote for this agent: {"released": ..., "current": ...} (api/agent_specs.py)."""
    try:
        return json.loads((SPEC_DIR / f"{key}.json").read_text())
    except (OSError, ValueError):
        return {}


def published(agent: Agent) -> Agent:
    """The agent as its card shows it: under its released definition, else its newest one, else the code's."""
    f = spec_file(agent.key)
    return agent.with_spec(f.get("released") or f.get("current"))


def build_app(agent: Agent, service: str | None = None) -> Starlette:
    telemetry.setup(service or f"envirosense-agent-{agent.key}")
    card = sign_card(published(agent).card())

    async def current_card(_card):                   # a newly released definition shows without restarting the service
        return sign_card(published(agent).card())

    handler = DefaultRequestHandler(agent_executor=Executor(agent), task_store=InMemoryTaskStore(), agent_card=card)
    routes = create_agent_card_routes(card, card_modifier=current_card) + create_jsonrpc_routes(handler, "/", context_builder=TokenContextBuilder(agent.key))
    app = Starlette(routes=routes)
    app.add_middleware(RequireToken, agent_key=agent.key)
    return app
