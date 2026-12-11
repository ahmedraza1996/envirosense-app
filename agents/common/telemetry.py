"""OpenTelemetry for the gateway, the agents and the tool server.

One trace runs from the person's request through the gateway, the A2A call, the agent's model and tool calls to the tool server. The W3C `traceparent`
header carries it across processes (injected and extracted here, because the A2A and MCP clients use httpx2, which no instrumentation library sees).
Model calls are spans with the OpenTelemetry GenAI attributes (`gen_ai.*`), metadata only: prompts and answers stay in the run ledger in our database,
not in the trace store. Spans are exported over OTLP/HTTP to the local Jaeger when OTEL_EXPORTER_OTLP_ENDPOINT is set.
"""
import contextlib

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

_setup_done = False


def setup(service: str) -> None:
    global _setup_done
    if _setup_done:
        return
    provider = TracerProvider(resource=Resource.create({"service.name": service, "service.namespace": "envirosense"}))
    endpoint = config.otlp_endpoint()
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
    trace.set_tracer_provider(provider)
    _setup_done = True


def tracer(name: str = "envirosense.agents"):
    return trace.get_tracer(name)


def inject() -> dict:
    """Headers carrying the current trace to the next process."""
    carrier: dict = {}
    propagate.inject(carrier)
    return carrier


@contextlib.contextmanager
def extracted(headers):
    """Continue the trace that came in with these request headers."""
    ctx = propagate.extract({k.lower(): v for k, v in (headers or {}).items()})
    token = otel_context.attach(ctx)
    try:
        yield
    finally:
        otel_context.detach(token)


def trace_id() -> str | None:
    sc = trace.get_current_span().get_span_context()
    return format(sc.trace_id, "032x") if sc and sc.is_valid else None
