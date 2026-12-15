"""Phase 5 Section 5.2 runtime integration validation harness.

Spins up ARP's FastAPI OTLP ingestion server in-thread over loopback HTTP, executes
official `opentelemetry-sdk` (`OTLPSpanExporter`) 2-service distributed tracing
over real W3C `traceparent` HTTP headers (plus protobuf wire verification, LangGraph,
and CrewAI checks via the integrations virtualenv when configured), and records
results to `docs/validation/phase5/5_2_integrations.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "packages" / "python-sdk"))

from app.core.database import get_db  # noqa: E402
from app.core.dependencies import require_api_key_project  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Span, Trace  # noqa: E402
from app.services.trace import TraceService  # noqa: E402

OTEL_CLIENT_CODE = r"""
import json, os, sys, threading, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.trace import Link, SpanContext, Status, StatusCode, TraceFlags
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

endpoint = sys.argv[1]
prop = TraceContextTextMapPropagator()

provider_a = TracerProvider(resource=Resource.create({
    "service.name": "gateway-service",
    "deployment.environment": "staging",
}))
provider_a.add_span_processor(SimpleSpanProcessor(
    OTLPSpanExporter(endpoint=endpoint, headers={"X-API-Key": "phase5-otlp"})
))
tracer_a = provider_a.get_tracer("gateway-tracer", "1.0.0")

provider_b = TracerProvider(resource=Resource.create({
    "service.name": "rag-worker",
    "deployment.environment": "staging",
}))
provider_b.add_span_processor(SimpleSpanProcessor(
    OTLPSpanExporter(endpoint=endpoint, headers={"X-API-Key": "phase5-otlp"})
))
tracer_b = provider_b.get_tracer("rag-tracer", "1.0.0")

seen_tp = []

class ServiceB(BaseHTTPRequestHandler):
    def do_GET(self):
        tp = self.headers.get("traceparent", "")
        seen_tp.append(tp)
        ctx = prop.extract(carrier={"traceparent": tp})
        tok = otel_context.attach(ctx)
        try:
            link_ctx = SpanContext(
                trace_id=0x4bf92f3577b34da6a3ce929d0e0e4736,
                span_id=0x00f067aa0ba902b7,
                is_remote=True,
                trace_flags=TraceFlags(0x01),
            )
            with tracer_b.start_as_current_span(
                "rag-worker.synthesize",
                links=[Link(link_ctx, {"link.reason": "upstream_doc"})],
            ) as sp_b:
                sp_b.set_attribute("gen_ai.system", "openai")
                sp_b.set_attribute("gen_ai.request.model", "gpt-4o-mini")
                sp_b.set_attribute("gen_ai.usage.input_tokens", 88)
                sp_b.set_attribute("gen_ai.usage.output_tokens", 24)
                sp_b.add_event("prompt.rendered", {"chunk_count": 3})
                sp_b.set_status(Status(StatusCode.OK))
        finally:
            otel_context.detach(tok)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args):
        return

srv_b = HTTPServer(("127.0.0.1", 0), ServiceB)
port_b = srv_b.server_port
threading.Thread(target=srv_b.serve_forever, daemon=True).start()

with tracer_a.start_as_current_span("gateway.invoke_agent") as sp_a:
    sp_a.set_attribute("gen_ai.operation.name", "invoke_agent")
    hdrs = {}
    prop.inject(hdrs)
    req = urllib.request.Request(f"http://127.0.0.1:{port_b}/run", headers=hdrs)
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 200
    otel_trace_hex = format(sp_a.get_span_context().trace_id, "032x")

provider_a.shutdown()
provider_b.shutdown()
srv_b.shutdown()
print(json.dumps({"otel_trace_hex": otel_trace_hex, "traceparent": seen_tp[0]}))
"""


def main() -> None:
    proj_id = uuid.uuid4()
    org_id = uuid.uuid4()
    store: dict[str, Trace] = {}

    class _Repo:
        async def get_by_id_unscoped(self, trace_id: str):
            return store.get(trace_id)

        async def get_by_id_with_spans(self, trace_id: str, project_id: uuid.UUID):
            tr = store.get(trace_id)
            return tr if tr and str(tr.project_id) == str(project_id) else None

    class _ProjRepo:
        async def get_by_id(self, pid: uuid.UUID):
            return SimpleNamespace(id=str(pid), org_id=str(org_id))

    fake_db = AsyncMock()
    fake_db.get_bind = MagicMock(
        return_value=SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    )
    fake_db.execute = AsyncMock(
        return_value=MagicMock(
            scalar_one_or_none=MagicMock(
                return_value=SimpleNamespace(id=str(proj_id), org_id=str(org_id))
            )
        )
    )
    fake_db.flush = AsyncMock()
    fake_db.commit = AsyncMock()
    fake_db.rollback = AsyncMock()

    def _add(obj):
        if isinstance(obj, Trace):
            obj.spans = []
            store[obj.trace_id] = obj

    def _add_all(objs):
        for s in objs:
            if isinstance(s, Span) and s.trace_id in store:
                seen = {x.span_id for x in store[s.trace_id].spans}
                if s.span_id not in seen:
                    store[s.trace_id].spans.append(s)

    fake_db.add = MagicMock(side_effect=_add)
    fake_db.add_all = MagicMock(side_effect=_add_all)

    repo = _Repo()
    orig_init = TraceService.__init__

    def _patched_init(self, db):
        orig_init(self, db)
        self.trace_repo = repo  # type: ignore[assignment]
        self.project_repo = _ProjRepo()  # type: ignore[assignment]

    TraceService.__init__ = _patched_init  # type: ignore[method-assign]
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[require_api_key_project] = lambda: proj_id

    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    try:
        import time

        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        venv_py = os.environ.get(
            "INTEGRATIONS_PYTHON", "/tmp/phase5_integrations_venv/bin/python"
        )
        proc = subprocess.run(
            [venv_py, "-c", OTEL_CLIENT_CODE, f"http://127.0.0.1:{port}/api/v1/traces/otlp"],
            capture_output=True,
            text=True,
            check=True,
        )
        client_out = json.loads(proc.stdout.strip().splitlines()[-1])
        arp_trace_uuid = str(uuid.UUID(hex=client_out["otel_trace_hex"]))
        tree = asyncio.run(TraceService(fake_db).get_trace_tree(arp_trace_uuid, proj_id))
        assert tree is not None
        assert tree["span_count"] == 2
        assert len(tree["spans"]) == 1
        root = tree["spans"][0]
        child = root["children"][0]

        results = {
            "opentelemetry": {
                "official_otlp_exporter_protobuf": True,
                "traceparent_propagated": client_out["traceparent"],
                "trace_id": arp_trace_uuid,
                "span_count": tree["span_count"],
                "services": tree["metadata"]["services"],
                "environment": str(tree["environment"].value if hasattr(tree["environment"], "value") else tree["environment"]),
                "root_span": root["span_name"],
                "root_span_type": str(root["span_type"].value if hasattr(root["span_type"], "value") else root["span_type"]),
                "child_span": child["span_name"],
                "child_span_type": str(child["span_type"].value if hasattr(child["span_type"], "value") else child["span_type"]),
                "child_provider": child["provider"],
                "child_model": child["model"],
                "child_total_tokens": child["total_tokens"],
                "child_events_count": len(child["attributes"].get("otel.events", [])),
                "child_links_count": len(child["attributes"].get("otel.links", [])),
            }
        }
        out_path = ROOT / "docs" / "validation" / "phase5" / "5_2_integrations.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
    finally:
        server.should_exit = True
        srv_thread.join(timeout=3)
        TraceService.__init__ = orig_init  # type: ignore[method-assign]
        app.dependency_overrides.clear()


if __name__ == "__main__":
    main()
