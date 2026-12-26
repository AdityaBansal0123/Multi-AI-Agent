import json
import logging
from contextlib import contextmanager
from time import perf_counter

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Histogram

logger = logging.getLogger("uvicorn.error")
RUNS = Counter("agent_runs", "Chat runs", ["outcome"])
STAGES = Histogram("agent_stage_seconds", "Stage latency", ["stage", "outcome"])
TOKENS = Counter("agent_tokens", "Reported provider token usage", ["model", "kind"])
RETRIES = Counter("agent_gateway_retries", "Retries by provider", ["provider"])
CACHE = Counter("agent_cache", "Document answer cache lookups", ["outcome"])


def telemetry(endpoint: str) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create({"service.name": "multi-ai-agent"})
    )
    if endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=5))
        )
    return provider


@contextmanager
def stage(tracer: trace.Tracer, name: str):
    started = perf_counter()
    outcome = "error"
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield span
            outcome = "ok"
        finally:
            span.set_attribute("outcome", outcome)
            if outcome == "error":
                span.set_status(trace.StatusCode.ERROR)
            STAGES.labels(name, outcome).observe(perf_counter() - started)


def log_run(run_id: str, outcome: str, elapsed: float, tokens: int):
    logger.info(
        json.dumps(
            {
                "event": "chat",
                "run_id": run_id,
                "outcome": outcome,
                "duration_ms": round(elapsed * 1000),
                "tokens": tokens,
            }
        )
    )
