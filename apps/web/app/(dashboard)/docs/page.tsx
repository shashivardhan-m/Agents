import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';

export default function DocsPage() {
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Documentation &amp; Integrations</h1>
        <p className="text-xs text-muted-foreground">
          Verified SDKs, OpenTelemetry OTLP ingestion, AI quality evaluators, runtime guardrails, and operational runbooks.
        </p>
      </div>

      <Card id="sdk-tracing">
        <CardHeader>
          <CardTitle>Python SDK Delivery &amp; Distributed Context</CardTitle>
          <CardDescription>Best-effort at-least-once telemetry transport with W3C traceparent</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-muted-foreground">
          <p>
            Both <code className="font-mono text-foreground">Client</code> and{' '}
            <code className="font-mono text-foreground">AsyncClient</code> isolate concurrent
            executions using <code className="font-mono text-foreground">ContextVar</code> span
            stacks and submit traces in batches to{' '}
            <code className="font-mono text-foreground">POST /api/v1/traces/batch</code> using
            project-scoped <code className="font-mono text-foreground">X-API-Key</code>{' '}
            authentication.
          </p>
          <p>
            Use <code className="font-mono text-foreground">inject_trace_headers()</code> and{' '}
            <code className="font-mono text-foreground">extract_trace_context()</code> for distributed
            W3C <code className="font-mono text-foreground">traceparent</code> propagation across HTTP services.
          </p>
        </CardContent>
      </Card>

      <Card id="integrations">
        <CardHeader>
          <CardTitle>Supported Framework &amp; Protocol Integrations</CardTitle>
          <CardDescription>Runtime-verified agent frameworks and OpenTelemetry ingestion</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2.5 text-xs">
          <div className="flex items-center justify-between border-b pb-2">
            <span>Plain Python (`Client`, `AsyncClient`, `@trace` / context managers)</span>
            <Badge variant="success">Verified</Badge>
          </div>
          <div className="flex items-center justify-between border-b pb-2">
            <span>LangChain (`agent_reliability.langchain_integration.LangChainTracingHandler`)</span>
            <Badge variant="success">Verified</Badge>
          </div>
          <div className="flex items-center justify-between border-b pb-2">
            <span>LangGraph (`agent_reliability.langgraph_integration.LangGraphTracingHandler`: nodes, conditional routing, subgraphs, async, streaming)</span>
            <Badge variant="success">Verified</Badge>
          </div>
          <div className="flex items-center justify-between border-b pb-2">
            <span>CrewAI (`agent_reliability.crewai_integration.CrewAITracingListener`: sequential &amp; hierarchical delegation)</span>
            <Badge variant="success">Verified</Badge>
          </div>
          <div className="flex items-center justify-between">
            <span>OpenTelemetry OTLP/HTTP (`POST /api/v1/traces/otlp` JSON &amp; binary protobuf with GenAI attributes)</span>
            <Badge variant="success">Verified</Badge>
          </div>
        </CardContent>
      </Card>

      <Card id="evaluation">
        <CardHeader>
          <CardTitle>AI Quality Evaluators &amp; Grounding</CardTitle>
          <CardDescription>Lexical NLI, pinned DeBERTa-v3 NLI, and hybrid QA claim grounding</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-muted-foreground">
          <p>
            Explicitly choose <code className="font-mono text-foreground">lexical</code> or{' '}
            <code className="font-mono text-foreground">neural</code> NLI backends. Neural evaluation never silently degrades to lexical when model loading fails.
          </p>
        </CardContent>
      </Card>

      <Card id="guardrails">
        <CardHeader>
          <CardTitle>Security Guardrails &amp; Enforcement Policies</CardTitle>
          <CardDescription>Distinction between monitoring, warning, redaction, and blocking</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-muted-foreground">
          <p>
            Only rules configured with <code className="font-mono text-foreground">block</code> or{' '}
            <code className="font-mono text-foreground">redact</code> enforce runtime stops/masking;{' '}
            <code className="font-mono text-foreground">warn</code> and <code className="font-mono text-foreground">allow</code> are monitor/advisory policies.
          </p>
        </CardContent>
      </Card>

      <Card id="alerts">
        <CardHeader>
          <CardTitle>Alerts &amp; Worker Schedules</CardTitle>
          <CardDescription>Cooldown-deduped quality and error alerting</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-muted-foreground">
          <p>
            Alerts evaluate continuously on Celery beat and on demand from the Alerts dashboard, recording delivery status and cooldown state per rule.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
