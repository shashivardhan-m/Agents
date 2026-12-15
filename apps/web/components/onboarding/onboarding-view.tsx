'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Circle, ExternalLink, KeyRound, RefreshCw, Terminal } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { CopyButton } from '@/components/common/state-panels';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import { createApiKeySchema, createOrganizationSchema, createProjectSchema } from '@/lib/schemas';
import type { ApiKey, ApiKeyCreated, Environment, TraceListResponse } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

export function OnboardingView() {
  const queryClient = useQueryClient();
  const {
    user,
    organizations,
    activeOrg,
    projects,
    activeProject,
    selectOrg,
    selectProject,
    canWrite,
  } = useWorkspace();

  const [orgName, setOrgName] = useState('');
  const [orgSlug, setOrgSlug] = useState('');
  const [orgError, setOrgError] = useState<string | null>(null);
  const [creatingOrg, setCreatingOrg] = useState(false);

  const [projName, setProjName] = useState('');
  const [projDesc, setProjDesc] = useState('');
  const [projEnv, setProjEnv] = useState<Environment>('development');
  const [projError, setProjError] = useState<string | null>(null);
  const [creatingProj, setCreatingProj] = useState(false);

  const [keyName, setKeyName] = useState('onboarding-sdk-key');
  const [keyError, setKeyError] = useState<string | null>(null);
  const [creatingKey, setCreatingKey] = useState(false);
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const [integrationTab, setIntegrationTab] = useState<'python' | 'langchain' | 'langgraph' | 'crewai' | 'otlp'>('python');
  const [creatingDemo, setCreatingDemo] = useState(false);

  const keysQuery = useQuery({
    queryKey: ['api-keys', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<{ data: ApiKey[]; total: number }>(
        proxyPath(`projects/${activeProject!.id}/api-keys`),
      ),
  });

  const tracesQuery = useQuery({
    queryKey: ['traces', activeProject?.id ?? null, 'onboarding-check'],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<TraceListResponse>(
        proxyPath(`projects/${activeProject!.id}/traces?limit=1&offset=0`),
      ),
  });

  const activeKeys = (keysQuery.data?.data ?? []).filter((k) => !k.revoked_at);
  const hasOrg = organizations.length > 0 && Boolean(activeOrg);
  const hasProject = projects.length > 0 && Boolean(activeProject);
  const hasApiKey = activeKeys.length > 0 || Boolean(revealedKey);
  const firstTrace = tracesQuery.data?.data?.[0] ?? null;
  const hasFirstTrace = Boolean(firstTrace);

  const publicApiBase = (
    process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api/v1'
  ).replace(/\/api\/v1\/?$/, '');

  const sdkInstallCmd =
    integrationTab === 'otlp'
      ? 'pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http'
      : integrationTab === 'langgraph'
        ? 'pip install -e "./packages/python-sdk[langgraph]"'
        : integrationTab === 'crewai'
          ? 'pip install -e "./packages/python-sdk[crewai]"'
          : integrationTab === 'langchain'
            ? 'pip install -e "./packages/python-sdk[langchain]"'
            : 'pip install -e ./packages/python-sdk';

  const sdkKeyPlaceholder = revealedKey ?? '<YOUR_PROJECT_API_KEY>';
  const snippets: Record<typeof integrationTab, string> = {
    python: `from agent_reliability import Client

with Client(api_key="${sdkKeyPlaceholder}", base_url="${publicApiBase}") as client:
    with client.trace("onboarding-agent", environment="${activeProject?.environment ?? 'development'}") as trace:
        with client.span("plan-step", span_type="agent"):
            with client.span("deterministic-llm", span_type="llm") as llm:
                llm.set_provider("deterministic-fixture", "mock-gpt-4o")
                llm.set_cost(input_tokens=120, output_tokens=60, cost=0.0018)
    print("Submitted trace:", trace.trace_id)`,
    langchain: `from agent_reliability import Client
from agent_reliability.langchain_integration import LangChainTracingHandler

client = Client(api_key="${sdkKeyPlaceholder}", base_url="${publicApiBase}", capture_content=True)
handler = LangChainTracingHandler(client=client, name="langchain-agent")
# Pass config={"callbacks": [handler]} to chain.invoke(...)`,
    langgraph: `from agent_reliability import Client
from agent_reliability.langgraph_integration import LangGraphTracingHandler

client = Client(api_key="${sdkKeyPlaceholder}", base_url="${publicApiBase}", capture_content=True)
tracer = LangGraphTracingHandler(client, name="langgraph-workflow", auto_flush=True)
# result = compiled_graph.invoke({"input": "..."}, config={"callbacks": [tracer]})`,
    crewai: `import os
from agent_reliability import Client
from agent_reliability.crewai_integration import CrewAITracingListener

os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
client = Client(api_key="${sdkKeyPlaceholder}", base_url="${publicApiBase}", capture_content=True)
listener = CrewAITracingListener(client, name="crewai-run", auto_flush=True)
# crew.kickoff() automatically emits crew/task/agent/tool/delegation spans`,
    otlp: `from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "my-agent-service"}))
provider.add_span_processor(SimpleSpanProcessor(
    OTLPSpanExporter(
        endpoint="${publicApiBase}/api/v1/traces/otlp",
        headers={"X-API-Key": "${sdkKeyPlaceholder}"},
    )
))`,
  };
  const deterministicExample = snippets[integrationTab];

  const handleProvisionDemo = async () => {
    if (!activeOrg) return;
    setCreatingDemo(true);
    setProjError(null);
    try {
      const created = await apiRequest<{ id: string }>(
        proxyPath(`organizations/${activeOrg.id}/projects`),
        {
          method: 'POST',
          body: JSON.stringify({
            name: 'Demo Sandbox Project',
            description: 'Isolated demonstration workspace separated from production metrics.',
            environment: 'development',
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ['projects', activeOrg.id] });
      selectProject(created.id);
    } catch (err) {
      setProjError(err instanceof ApiError ? err.message : 'Failed to create demo project');
    } finally {
      setCreatingDemo(false);
    }
  };

  const handleCreateOrg = async (e: React.FormEvent) => {
    e.preventDefault();
    setOrgError(null);
    const parsed = createOrganizationSchema.safeParse({ name: orgName, slug: orgSlug });
    if (!parsed.success) {
      setOrgError(parsed.error.issues[0]?.message ?? 'Invalid organization details');
      return;
    }
    setCreatingOrg(true);
    try {
      const created = await apiRequest<{ id: string }>(proxyPath('organizations/'), {
        method: 'POST',
        body: JSON.stringify(parsed.data),
      });
      await queryClient.invalidateQueries({ queryKey: ['organizations'] });
      selectOrg(created.id);
      setOrgName('');
      setOrgSlug('');
    } catch (err) {
      setOrgError(err instanceof ApiError ? err.message : 'Failed to create organization');
    } finally {
      setCreatingOrg(false);
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrg) return;
    setProjError(null);
    const parsed = createProjectSchema.safeParse({
      name: projName,
      description: projDesc,
      environment: projEnv,
    });
    if (!parsed.success) {
      setProjError(parsed.error.issues[0]?.message ?? 'Invalid project details');
      return;
    }
    setCreatingProj(true);
    try {
      const created = await apiRequest<{ id: string }>(
        proxyPath(`organizations/${activeOrg.id}/projects`),
        {
          method: 'POST',
          body: JSON.stringify({
            name: parsed.data.name,
            description: parsed.data.description || undefined,
            environment: parsed.data.environment,
          }),
        },
      );
      await queryClient.invalidateQueries({ queryKey: ['projects', activeOrg.id] });
      selectProject(created.id);
      setProjName('');
      setProjDesc('');
    } catch (err) {
      setProjError(err instanceof ApiError ? err.message : 'Failed to create project');
    } finally {
      setCreatingProj(false);
    }
  };

  const handleGenerateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeProject) return;
    setKeyError(null);
    const parsed = createApiKeySchema.safeParse({ name: keyName });
    if (!parsed.success) {
      setKeyError(parsed.error.issues[0]?.message ?? 'Invalid key name');
      return;
    }
    setCreatingKey(true);
    try {
      const created = await apiRequest<ApiKeyCreated>(
        proxyPath(`projects/${activeProject.id}/api-keys`),
        {
          method: 'POST',
          body: JSON.stringify(parsed.data),
        },
      );
      setRevealedKey(created.full_key);
      await queryClient.invalidateQueries({ queryKey: ['api-keys', activeProject.id] });
    } catch (err) {
      setKeyError(err instanceof ApiError ? err.message : 'Failed to generate API key');
    } finally {
      setCreatingKey(false);
    }
  };

  const steps = [
    { label: 'Register & authenticate', done: true },
    { label: 'Create organization', done: hasOrg },
    { label: 'Create project', done: hasProject },
    { label: 'Generate project API key', done: hasApiKey },
    { label: 'Select integration & install SDK', done: hasApiKey },
    { label: 'Submit & detect first trace', done: hasFirstTrace },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Developer Onboarding</h1>
          <p className="text-xs text-muted-foreground">
            Set up your organization, project, API key, and submit your first deterministic trace.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="secondary">
            {steps.filter((s) => s.done).length} / {steps.length} complete
          </Badge>
          {hasFirstTrace ? (
            <Button asChild size="sm">
              <Link href="/traces">Open Trace Explorer</Link>
            </Button>
          ) : null}
        </div>
      </div>

      {/* Checklist summary */}
      <Card>
        <CardContent className="grid gap-2 p-4 sm:grid-cols-2 lg:grid-cols-3">
          {steps.map((step, i) => (
            <div key={step.label} className="flex items-center gap-2 text-xs">
              {step.done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
              ) : (
                <Circle className="h-4 w-4 shrink-0 text-muted-foreground" />
              )}
              <span className={step.done ? 'font-medium text-foreground' : 'text-muted-foreground'}>
                {i + 1}. {step.label}
              </span>
            </div>
          ))}
        </CardContent>
      </Card>

      {/* Step 1: Account */}
      <Card>
        <CardHeader>
          <CardTitle>1. Authenticated Account</CardTitle>
          <CardDescription>Signed in as {user.email}</CardDescription>
        </CardHeader>
      </Card>

      {/* Step 2: Organization */}
      <Card>
        <CardHeader>
          <CardTitle>2. Organization</CardTitle>
          <CardDescription>
            {activeOrg
              ? `Active organization: ${activeOrg.name} (${activeOrg.slug})`
              : 'Create your tenant organization to isolate projects and telemetry.'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleCreateOrg} className="grid gap-3 sm:grid-cols-3">
            <div className="space-y-1">
              <Label htmlFor="onboard-org-name">Organization name</Label>
              <Input
                id="onboard-org-name"
                placeholder="Acme AI"
                value={orgName}
                onChange={(e) => {
                  const val = e.target.value;
                  setOrgName(val);
                  if (!orgSlug) {
                    setOrgSlug(
                      val
                        .toLowerCase()
                        .replace(/[^a-z0-9]+/g, '-')
                        .replace(/^-|-$/g, ''),
                    );
                  }
                }}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="onboard-org-slug">Slug</Label>
              <Input
                id="onboard-org-slug"
                placeholder="acme-ai"
                value={orgSlug}
                onChange={(e) => setOrgSlug(e.target.value)}
              />
            </div>
            <div className="flex items-end">
              <Button type="submit" disabled={creatingOrg} className="w-full sm:w-auto">
                {creatingOrg ? 'Creating…' : hasOrg ? 'Create Another Org' : 'Create Organization'}
              </Button>
            </div>
          </form>
          {orgError ? <p className="mt-2 text-xs text-destructive">{orgError}</p> : null}
        </CardContent>
      </Card>

      {/* Step 3: Project */}
      <Card>
        <CardHeader>
          <CardTitle>3. Project</CardTitle>
          <CardDescription>
            {activeProject
              ? `Active project: ${activeProject.name} (${activeProject.environment})`
              : 'Create a project inside your active organization.'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {!hasOrg ? (
            <p className="text-xs text-muted-foreground">Create an organization first.</p>
          ) : !canWrite ? (
            <p className="text-xs text-muted-foreground">
              Your current role ({activeOrg?.role}) is read-only and cannot create projects.
            </p>
          ) : (
            <form onSubmit={handleCreateProject} className="grid gap-3 sm:grid-cols-4">
              <div className="space-y-1">
                <Label htmlFor="onboard-proj-name">Project name</Label>
                <Input
                  id="onboard-proj-name"
                  placeholder="Support Agent"
                  value={projName}
                  onChange={(e) => setProjName(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="onboard-proj-desc">Description</Label>
                <Input
                  id="onboard-proj-desc"
                  placeholder="Optional description"
                  value={projDesc}
                  onChange={(e) => setProjDesc(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="onboard-proj-env">Environment</Label>
                <select
                  id="onboard-proj-env"
                  className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-sm"
                  value={projEnv}
                  onChange={(e) => setProjEnv(e.target.value as Environment)}
                >
                  <option value="development">development</option>
                  <option value="staging">staging</option>
                  <option value="production">production</option>
                </select>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <Button type="submit" disabled={creatingProj} className="w-full sm:w-auto">
                  {creatingProj ? 'Creating…' : hasProject ? 'Create Another Project' : 'Create Project'}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  disabled={creatingDemo || creatingProj}
                  onClick={() => void handleProvisionDemo()}
                >
                  {creatingDemo ? 'Provisioning…' : 'Create Demo Sandbox'}
                </Button>
              </div>
            </form>
          )}
          {projError ? <p className="mt-2 text-xs text-destructive">{projError}</p> : null}
        </CardContent>
      </Card>

      {/* Step 4: Project API Key */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <KeyRound className="h-4 w-4" />
            4. Generate Project API Key
          </CardTitle>
          <CardDescription>
            Ingestion keys are write-only for telemetry and shown in plaintext only once at creation.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {!hasProject ? (
            <p className="text-xs text-muted-foreground">Select or create a project first.</p>
          ) : (
            <>
              {canWrite ? (
                <form onSubmit={handleGenerateKey} className="flex flex-col gap-2 sm:flex-row sm:items-end">
                  <div className="flex-1 space-y-1">
                    <Label htmlFor="onboard-key-name">API key label</Label>
                    <Input
                      id="onboard-key-name"
                      value={keyName}
                      onChange={(e) => setKeyName(e.target.value)}
                    />
                  </div>
                  <Button type="submit" disabled={creatingKey}>
                    {creatingKey ? 'Generating…' : 'Generate API Key'}
                  </Button>
                </form>
              ) : null}

              {keyError ? <p className="text-xs text-destructive">{keyError}</p> : null}

              {revealedKey ? (
                <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
                      One-time API Key Reveal — copy now. Plaintext is never stored or retrievable again.
                    </p>
                    <CopyButton value={revealedKey} label="Copy key" />
                  </div>
                  <code className="mt-2 block break-all rounded bg-background/80 p-2 font-mono text-xs">
                    {revealedKey}
                  </code>
                </div>
              ) : activeKeys.length > 0 ? (
                <p className="text-xs text-muted-foreground">
                  Active key prefix(es):{' '}
                  {activeKeys.map((k) => `${k.name} (${k.key_prefix}…)`).join(', ')}. Generate a new key
                  above if you need a fresh plaintext secret.
                </p>
              ) : null}
            </>
          )}
        </CardContent>
      </Card>

      {/* Steps 5-8: SDK Installation, Deterministic Trace, Detection */}
      <Card className="min-w-0">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Terminal className="h-4 w-4 shrink-0" />
            5–7. Install SDK &amp; Submit Deterministic Integration Trace
          </CardTitle>
          <CardDescription>
            Deterministic integration fixture (no live LLM provider key required).
          </CardDescription>
        </CardHeader>
        <CardContent className="min-w-0 space-y-4">
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="SDK Integration selector">
            {(
              [
                { id: 'python', label: 'Plain Python' },
                { id: 'langchain', label: 'LangChain' },
                { id: 'langgraph', label: 'LangGraph' },
                { id: 'crewai', label: 'CrewAI' },
                { id: 'otlp', label: 'OpenTelemetry (OTLP)' },
              ] as const
            ).map((tab) => (
              <Button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={integrationTab === tab.id}
                size="sm"
                variant={integrationTab === tab.id ? 'default' : 'outline'}
                onClick={() => setIntegrationTab(tab.id)}
              >
                {tab.label}
              </Button>
            ))}
          </div>
          <div className="min-w-0">
            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium">Install SDK / Dependencies</span>
              <CopyButton value={sdkInstallCmd} label="Copy install" />
            </div>
            <pre className="w-full max-w-full overflow-x-auto rounded-md border bg-muted/50 p-3 font-mono text-xs">
              {sdkInstallCmd}
            </pre>
          </div>

          <div className="min-w-0">
            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium">Configure SDK &amp; Send First Trace</span>
                <Badge variant="secondary">Deterministic Integration Example</Badge>
              </div>
              <CopyButton value={deterministicExample} label="Copy snippet" />
            </div>
            <pre className="w-full max-w-full overflow-x-auto rounded-md border bg-muted/50 p-3 font-mono text-xs leading-relaxed">
              {deterministicExample}
            </pre>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border bg-muted/30 p-3">
            <div className="text-xs">
              {hasFirstTrace ? (
                <span className="font-medium text-emerald-700 dark:text-emerald-400">
                  First persisted trace detected: {firstTrace?.name || firstTrace?.trace_id}
                </span>
              ) : (
                <span className="text-muted-foreground">
                  Waiting for first persisted trace in project{' '}
                  <strong>{activeProject?.name ?? '—'}</strong>.
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void tracesQuery.refetch()}
                disabled={!activeProject || tracesQuery.isFetching}
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${tracesQuery.isFetching ? 'animate-spin' : ''}`}
                />
                Check for Trace
              </Button>
              {firstTrace ? (
                <Button asChild size="sm">
                  <Link href={`/traces/${firstTrace.trace_id}`}>
                    Inspect Trace <ExternalLink className="h-3.5 w-3.5" />
                  </Link>
                </Button>
              ) : null}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs">
            <span className="text-muted-foreground">
              Next steps after detecting your first trace:
            </span>
            <div className="flex flex-wrap gap-2">
              <Button asChild size="sm" variant="outline">
                <Link href="/evaluations">Run First Evaluation</Link>
              </Button>
              <Button asChild size="sm" variant="outline">
                <Link href="/alerts">Configure Alert Rule</Link>
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
