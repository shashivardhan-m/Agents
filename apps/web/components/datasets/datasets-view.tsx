'use client';

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Database, Plus, Trash2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { createDataset, createDatasetVersion, deleteDataset, getDatasetVersion, listDatasets, listDatasetVersions } from '@/lib/phase2-api';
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

export function DatasetsView() {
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

  const datasetsQuery = useQuery({
    queryKey: ['datasets', projectId],
    enabled: Boolean(projectId),
    queryFn: () => listDatasets(projectId),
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
          <CardHeader><CardTitle className="text-sm">Add immutable version (JSON items)</CardTitle><CardDescription>Each item: input_text, expected_output, actual_output, context_text/contexts, tags, metadata.</CardDescription></CardHeader>
          <CardContent>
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
                  <p className="text-xs font-semibold">Items in v{detail.version} <span className="font-normal text-muted-foreground">(use this version ID {detail.id} in Evaluations / Experiments)</span></p>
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
