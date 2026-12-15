'use client';

import { useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Database, Download, Plus, Trash2, Upload } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { createDataset, createDatasetVersion, deleteDataset, getDatasetVersion, listDatasets, listDatasetVersions } from '@/lib/phase2-api';
import type { TraceListResponse } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

const SAMPLE_ITEMS = JSON.stringify([
  {
    external_id: 'q1',
    input_text: 'What is the capital of France?',
    expected_output: 'The capital of France is Paris.',
    actual_output: 'The capital of France is Paris.',
    context_text: 'Paris is the capital of France.',
  },
  {
    external_id: 'q2',
    input_text: 'What is the population of France?',
    expected_output: 'The population of France is about 68 million.',
    actual_output: 'The population of France is 500 million.',
    context_text: 'The population of France is about 68 million.',
  },
], null, 2);

function parseCsvLine(line: string): string[] {
  const out: string[] = [];
  let cur = '';
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === ',' && !inQuotes) {
      out.push(cur.trim());
      cur = '';
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

function parseDatasetText(raw: string, filename: string): Record<string, unknown>[] {
  const trimmed = raw.trim();
  if (!trimmed) throw new Error('Uploaded file is empty');
  const lower = filename.toLowerCase();
  if (lower.endsWith('.jsonl') || lower.endsWith('.ndjson')) {
    return trimmed
      .split(/\r?\n/)
      .filter((l) => l.trim().length > 0)
      .map((l) => JSON.parse(l) as Record<string, unknown>);
  }
  if (lower.endsWith('.csv')) {
    const lines = trimmed.split(/\r?\n/).filter((l) => l.trim().length > 0);
    if (lines.length < 2) throw new Error('CSV must include header row and at least one item row');
    const headers = parseCsvLine(lines[0]);
    return lines.slice(1).map((line) => {
      const cells = parseCsvLine(line);
      const row: Record<string, unknown> = {};
      headers.forEach((h, idx) => {
        if (h) row[h] = cells[idx] ?? '';
      });
      return row;
    });
  }
  const parsed = JSON.parse(trimmed);
  if (!Array.isArray(parsed)) throw new Error('JSON file must contain an array of dataset items');
  return parsed as Record<string, unknown>[];
}

export function DatasetsView() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, canAdmin, orgsLoading, projectsLoading } = useWorkspace();
  const projectId = activeProject?.id ?? '';

  const [name, setName] = useState('');
  const [kind, setKind] = useState('evaluation');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selectedDatasetId, setSelectedDatasetId] = useState<string | null>(null);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
  const [itemsJson, setItemsJson] = useState(SAMPLE_ITEMS);
  const [captureTraceId, setCaptureTraceId] = useState(() => searchParams.get('from_trace') ?? '');

  const datasetsQuery = useQuery({
    queryKey: ['datasets', projectId],
    enabled: Boolean(projectId),
    queryFn: () => listDatasets(projectId),
  });
  const recentTracesQuery = useQuery({
    queryKey: ['dataset-trace-candidates', projectId],
    enabled: Boolean(projectId),
    queryFn: () =>
      apiRequest<TraceListResponse>(proxyPath(`projects/${projectId}/traces?limit=20&offset=0`)).catch(() => ({
        data: [],
        meta: { total: 0, page: 1, page_size: 20, has_next: false, has_prev: false },
      })),
  });
  const versionsQuery = useQuery({
    queryKey: ['dataset-versions', projectId, selectedDatasetId],
    enabled: Boolean(projectId && selectedDatasetId),
    queryFn: () => listDatasetVersions(projectId, selectedDatasetId!),
  });
  const versionDetailQuery = useQuery({
    queryKey: ['dataset-version-detail', projectId, selectedDatasetId, selectedVersionId],
    enabled: Boolean(projectId && selectedDatasetId && selectedVersionId),
    queryFn: () => getDatasetVersion(projectId, selectedDatasetId!, selectedVersionId!),
  });

  if (orgsLoading || projectsLoading) return <LoadingPanel rows={4} />;
  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return <EmptyStatePanel icon={<Database className="h-8 w-8" />} title="No active project" description="Select or create a project to manage evaluation datasets." />;
  }

  const datasets = datasetsQuery.data?.data ?? [];
  const versions = versionsQuery.data ?? [];
  const detail = versionDetailQuery.data;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null); setNotice(null);
    try {
      const ds = await createDataset(projectId, { name: name.trim(), kind });
      setName('');
      setSelectedDatasetId(ds.id);
      setNotice(`Dataset “${ds.name}” created. Add a version below.`);
      await queryClient.invalidateQueries({ queryKey: ['datasets', projectId] });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create dataset');
    }
  };

  const handleCreateVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null); setNotice(null);
    if (!selectedDatasetId) { setError('Select a dataset first'); return; }
    let items: unknown;
    try { items = JSON.parse(itemsJson); } catch { setError('Items JSON is invalid'); return; }
    if (!Array.isArray(items) || items.length === 0) { setError('Items must be a non-empty JSON array'); return; }
    try {
      const ver = await createDatasetVersion(projectId, selectedDatasetId, { items: items as Record<string, unknown>[] });
      setSelectedVersionId(ver.id);
      setNotice(`Version ${ver.version} created with ${ver.item_count} items (hash ${ver.content_hash?.slice(0, 12)}…).`);
      await queryClient.invalidateQueries({ queryKey: ['dataset-versions', projectId, selectedDatasetId] });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create dataset version');
    }
  };

  const handleDelete = async (datasetId: string) => {
    try {
      await deleteDataset(projectId, datasetId);
      if (selectedDatasetId === datasetId) { setSelectedDatasetId(null); setSelectedVersionId(null); }
      await queryClient.invalidateQueries({ queryKey: ['datasets', projectId] });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to delete dataset');
    }
  };

  const recentTraces = recentTracesQuery.data?.data ?? [];

  const handleFileImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    setError(null);
    setNotice(null);
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = parseDatasetText(text, file.name);
      if (parsed.length === 0) throw new Error('No dataset items found in file');
      setItemsJson(JSON.stringify(parsed, null, 2));
      setNotice(`Imported and validated ${parsed.length} item(s) from ${file.name}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to parse uploaded dataset file');
    } finally {
      e.target.value = '';
    }
  };

  const handleCaptureTrace = () => {
    setError(null);
    const targetId = captureTraceId.trim();
    if (!targetId) return;
    const match = recentTraces.find((t) => t.trace_id === targetId);
    let current: Record<string, unknown>[] = [];
    try {
      const parsed = JSON.parse(itemsJson);
      if (Array.isArray(parsed)) current = parsed as Record<string, unknown>[];
    } catch {
      current = [];
    }
    const nextItem: Record<string, unknown> = {
      external_id: `trace-${targetId.slice(0, 8)}`,
      trace_id: targetId,
      input_text: match?.name ? `Captured execution: ${match.name}` : `Captured trace ${targetId}`,
      expected_output: '',
      context_text: '',
      metadata: { source_trace_id: targetId, provenance: match?.provenance ?? 'user_submitted' },
    };
    setItemsJson(JSON.stringify([...current, nextItem], null, 2));
    setNotice(`Appended trace ${targetId.slice(0, 8)}… draft item to JSON editor.`);
  };

  const handleExportJsonl = () => {
    if (!detail) return;
    const jsonl = detail.items.map((item) => JSON.stringify(item)).join('\n');
    const blob = new Blob([jsonl], { type: 'application/x-ndjson' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `dataset-v${detail.version}-${detail.id.slice(0, 8)}.jsonl`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Datasets</h1>
        <p className="text-sm text-muted-foreground">Versioned evaluation datasets with content hashing. A version used by a run never changes.</p>
      </div>
      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {notice ? <p className="text-xs text-emerald-600 dark:text-emerald-400">{notice}</p> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle className="text-sm">Create dataset</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="space-y-3">
              <div><Label htmlFor="ds-name">Name</Label><Input id="ds-name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="golden-rag-set" /></div>
              <div>
                <Label htmlFor="ds-kind">Kind</Label>
                <select id="ds-kind" className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={kind} onChange={(e) => setKind(e.target.value)}>
                  <option value="evaluation">evaluation</option>
                  <option value="regression">regression</option>
                  <option value="golden">golden</option>
                  <option value="custom">custom</option>
                </select>
              </div>
              <Button type="submit" size="sm" disabled={!canWrite}><Plus className="mr-1 h-3.5 w-3.5" /> Create dataset</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-sm">Add immutable version (JSON / JSONL / CSV)</CardTitle><CardDescription>Upload CSV/JSON/JSONL, capture from a trace, or edit JSON items directly (`input_text`, `expected_output`, `actual_output`, `context_text`, `expected_tool_calls`).</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/20 p-2 text-xs">
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border bg-background px-2.5 py-1 hover:bg-accent">
                <Upload className="h-3.5 w-3.5" />
                <span>Import CSV/JSON/JSONL</span>
                <input
                  type="file"
                  accept=".json,.jsonl,.ndjson,.csv"
                  aria-label="Upload dataset file"
                  className="sr-only"
                  onChange={(e) => void handleFileImport(e)}
                />
              </label>
              <select
                aria-label="Capture trace to dataset"
                value={captureTraceId}
                onChange={(e) => setCaptureTraceId(e.target.value)}
                className="h-7 max-w-[200px] rounded border bg-background px-2 text-xs"
              >
                <option value="">Select recent trace…</option>
                {recentTraces.map((t) => (
                  <option key={t.trace_id} value={t.trace_id}>
                    {(t.name || t.trace_id).slice(0, 28)} ({t.status})
                  </option>
                ))}
              </select>
              <Button type="button" size="sm" variant="outline" onClick={handleCaptureTrace} disabled={!captureTraceId.trim()}>
                Capture trace
              </Button>
            </div>
            <form onSubmit={handleCreateVersion} className="space-y-3">
              <textarea aria-label="Dataset items JSON" className="w-full rounded-md border bg-background p-2 font-mono text-xs" rows={10} value={itemsJson} onChange={(e) => setItemsJson(e.target.value)} />
              <Button type="submit" size="sm" disabled={!canWrite || !selectedDatasetId}><Plus className="mr-1 h-3.5 w-3.5" /> Create version</Button>
              {!selectedDatasetId ? <span className="ml-2 text-xs text-muted-foreground">Select a dataset first.</span> : null}
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-sm">Datasets in this project</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {datasetsQuery.isLoading ? <LoadingPanel rows={3} /> : null}
          {datasetsQuery.isError ? <ErrorStatePanel message={(datasetsQuery.error as Error).message} /> : null}
          {!datasetsQuery.isLoading && datasets.length === 0 ? <EmptyStatePanel title="No datasets yet" description="Create a dataset, then add its first immutable version." /> : null}
          <div className="space-y-1.5">
            {datasets.map((ds) => (
              <div key={ds.id} className={`flex items-center justify-between rounded-md border px-3 py-2 text-xs ${selectedDatasetId === ds.id ? 'border-primary bg-accent' : ''}`}>
                <button type="button" className="text-left" onClick={() => { setSelectedDatasetId(ds.id); setSelectedVersionId(null); }}>
                  <span className="font-medium">{ds.name}</span> <Badge variant="secondary">{ds.kind}</Badge>{' '}
                  <span className="font-mono text-muted-foreground">{ds.id}</span>
                </button>
                {canAdmin ? (
                  <Button type="button" variant="ghost" size="sm" onClick={() => handleDelete(ds.id)} aria-label={`Delete ${ds.name}`}><Trash2 className="h-3.5 w-3.5" /></Button>
                ) : null}
              </div>
            ))}
          </div>

          {selectedDatasetId ? (
            <div className="space-y-3">
              <p className="text-xs font-semibold">Versions</p>
              {versionsQuery.isLoading ? <LoadingPanel rows={2} /> : versions.length === 0 ? <p className="text-xs text-muted-foreground">No versions yet for this dataset.</p> : null}
              {versions.map((v) => (
                <button key={v.id} type="button" onClick={() => setSelectedVersionId(v.id)} className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-xs ${selectedVersionId === v.id ? 'border-primary bg-accent' : ''}`}>
                  <span>v{v.version} · {v.item_count} items · <span className="font-mono">{v.content_hash?.slice(0, 12)}…</span></span>
                  <span className="flex items-center gap-2"><span className="text-muted-foreground">{formatTimestamp(v.created_at)}</span><Badge variant="secondary">{v.status}</Badge></span>
                </button>
              ))}
              {detail ? (
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-semibold">Items in v{detail.version} <span className="font-normal text-muted-foreground">(use this version ID {detail.id} in Evaluations / Experiments)</span></p>
                    <Button type="button" size="sm" variant="outline" onClick={handleExportJsonl}>
                      <Download className="mr-1 h-3.5 w-3.5" /> Export JSONL
                    </Button>
                  </div>
                  {detail.items.map((item) => (
                    <div key={item.id} className="rounded-md border px-3 py-2 text-xs">
                      <p><span className="font-medium">Input:</span> {item.input_text ?? '—'}</p>
                      <p><span className="font-medium">Expected:</span> {item.expected_output ?? '—'}</p>
                      <p><span className="font-medium">Actual:</span> {item.actual_output ?? '—'}</p>
                      <p className="text-muted-foreground">Context: {item.context_text ?? '—'}</p>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
