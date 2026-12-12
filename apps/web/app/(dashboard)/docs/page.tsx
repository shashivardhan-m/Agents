import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';

export default function DocsPage() {
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Documentation & Roadmap</h1>
        <p className="text-xs text-muted-foreground">
          SDK usage, delivery guarantees, and upcoming Phase 1C / Phase 2 platform capabilities.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Python SDK Delivery Guarantees</CardTitle>
          <CardDescription>Best-effort at-least-once telemetry transport</CardDescription>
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
            Ingestion keys are write-only for trace submission and cannot read traces, spans,
            analytics, or administrative endpoints.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Platform Roadmap</CardTitle>
          <CardDescription>Planned milestones beyond Phase 1B</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2.5 text-xs">
          <div className="flex items-center justify-between border-b pb-2">
            <span>Phase 1C — Background workers, rate limiting, audit log enforcement, failure recovery</span>
            <Badge variant="secondary">Planned</Badge>
          </div>
          <div className="flex items-center justify-between">
            <span>Phase 2 — Automated AI evaluation, prompt experiments, and security scoring</span>
            <Badge variant="secondary">Planned</Badge>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
