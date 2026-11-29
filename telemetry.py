"""OpenTelemetry tracing for ashar-mcp.

Off unless configured, so local runs, CI and the smoke test behave exactly as before.
It turns on when either of these is set:

  OTEL_EXPORTER_OTLP_ENDPOINT   send traces over OTLP/HTTP (e.g. Grafana Cloud's OTLP gateway).
                                The exporter also reads OTEL_EXPORTER_OTLP_HEADERS for the auth header.
  OTEL_TRACES_EXPORTER=console  print spans to stderr instead, to see what a span looks like.

What gets traced, as one trace per HTTP request:

  POST /mcp                      HTTP server span (opentelemetry-instrumentation-asgi)
  └─ tools/call ask_notes        MCP span, created by FastMCP itself (it ships OTel support)
     └─ notes.vector_search      our own span around the Atlas query
        └─ aggregate             MongoDB span (opentelemetry-instrumentation-pymongo)

Spans are batched in memory and flushed at the end of every request. On Vercel the function
can be frozen as soon as the request finishes, and anything still in the batch would be lost.
"""

from __future__ import annotations

import asyncio
import os
import sys

_provider = None  # the SDK TracerProvider, once setup() has run and tracing is on


def enabled() -> bool:
    return bool(
        os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or os.environ.get("OTEL_TRACES_EXPORTER") == "console"
    )


def setup(version: str) -> bool:
    """Install the OpenTelemetry SDK as the global tracer provider. Returns True if tracing is on.

    Has to run before the MongoClient is created, so pymongo's commands get instrumented."""
    global _provider
    if _provider is not None or not enabled():
        return _provider is not None

    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor

    # The resource says *who* sent the spans; Grafana groups traces by service.name.
    resource = Resource.create({
        "service.name": os.environ.get("OTEL_SERVICE_NAME", "ashar-mcp"),
        "service.version": version,
        "deployment.environment.name": os.environ.get("VERCEL_ENV", "local"),
    })
    provider = TracerProvider(resource=resource)

    if os.environ.get("OTEL_TRACES_EXPORTER") == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=sys.stderr)))
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        # Reads OTEL_EXPORTER_OTLP_ENDPOINT (+ /v1/traces) and OTEL_EXPORTER_OTLP_HEADERS itself.
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))

    trace.set_tracer_provider(provider)

    from opentelemetry.instrumentation.pymongo import PymongoInstrumentor

    PymongoInstrumentor().instrument()  # off by default: query contents are not recorded

    _provider = provider
    print(f"telemetry: tracing on as {resource.attributes['service.name']}", file=sys.stderr)
    return True


def wrap(app):
    """Wrap the ASGI app so every HTTP request is a trace, flushed before the request ends."""
    if _provider is None:
        return app

    from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

    # exclude_spans drops the per-message "http receive"/"http send" sub-spans, which are noise here.
    traced = OpenTelemetryMiddleware(app, exclude_spans=["receive", "send"])

    async def traced_app(scope, receive, send):
        try:
            await traced(scope, receive, send)
        finally:
            if scope["type"] == "http":
                # The request span ends when `traced` returns, so flush after it, off the event loop.
                await asyncio.to_thread(_provider.force_flush, 3_000)

    return traced_app
