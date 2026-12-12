'use client';

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Plus, ScrollText } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { activatePromptVersion, addPromptVersion, createPrompt, listPrompts, listPromptVersions, renderPromptVersion } from '@/lib/phase2-api';
import { useWorkspace } from '@/lib/workspace-context';

export function PromptsView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, orgsLoading, projectsLoading } = useWorkspace();
  const projectId = activeProject?.id ?? '';

  const [name, setName] = useState('');
  const [templateText, setTemplateText] = useState('You are a helpful assistant. Answer using only the context.\n\nContext: {{context}}\n\nQuestion: {{question}}');
  const [changelog, setChangelog] = useState('');
  const [newTemplate, setNewTemplate] = useState('');
  const [newChangelog, setNewChangelog] = useState('');
  const [activateNew, setActivateNew] = useState(false);
  const [selectedPromptId, setSelectedPromptId] = useState<string | null>(null);
  const [renderVersionId, setRenderVersionId] = useState<string | null>(null);
  const [renderVars, setRenderVars] = useState('{\n  "context": "Paris is the capital of France.",\n  "question": "What is the capital of France?"\n}');
  const [rendered, setRendered] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const promptsQuery = useQuery({ queryKey: ['prompts', projectId], enabled: Boolean(projectId), queryFn: () => listPrompts(projectId) });
  const versionsQuery = useQuery({
    queryKey: ['prompt-versions', projectId, selectedPromptId],
    enabled: Boolean(projectId && selectedPromptId),
    queryFn: () => listPromptVersions(projectId, selectedPromptId!),
  });

  if (orgsLoading || projectsLoading) return <LoadingPanel rows={4} />;
  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return <EmptyStatePanel icon={<ScrollText className="h-8 w-8" />} title="No active project" description="Select or create a project to manage prompt templates." />;
  }

  const prompts = promptsQuery.data ?? [];
  const versions = versionsQuery.data ?? [];

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    try {
      const prompt = await createPrompt(projectId, { name: name.trim(), template_text: templateText, changelog: changelog.trim() || null });
      setName(''); setChangelog(''); setSelectedPromptId(prompt.id);
      setNotice(`Prompt “${prompt.name}” created at version 1 (active).`);
      await queryClient.invalidateQueries({ queryKey: ['prompts', projectId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to create prompt'); }
  };

  const handleAddVersion = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    if (!selectedPromptId) { setError('Select a prompt first'); return; }
    try {
      const ver = await addPromptVersion(projectId, selectedPromptId, { template_text: newTemplate, changelog: newChangelog.trim() || null, activate: activateNew });
      setNewTemplate(''); setNewChangelog(''); setActivateNew(false);
      setNotice(`Version ${ver.version} added${ver.is_active ? ' and activated' : ''}.`);
      await queryClient.invalidateQueries({ queryKey: ['prompt-versions', projectId, selectedPromptId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to add prompt version'); }
  };

  const handleActivate = async (versionId: string) => {
    if (!selectedPromptId) return;
    setError(null); setNotice(null);
    try {
      const ver = await activatePromptVersion(projectId, selectedPromptId, versionId);
      setNotice(`Version ${ver.version} is now active.`);
      await queryClient.invalidateQueries({ queryKey: ['prompt-versions', projectId, selectedPromptId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to activate version'); }
  };

  const handleRender = async () => {
    if (!selectedPromptId || !renderVersionId) { setError('Choose a version to render'); return; }
    setError(null);
    let vars: Record<string, unknown> = {};
    try { vars = JSON.parse(renderVars) as Record<string, unknown>; } catch { setError('Render variables must be a JSON object'); return; }
    try {
      const res = await renderPromptVersion(projectId, selectedPromptId, renderVersionId, vars);
      setRendered(res.rendered);
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Render failed'); setRendered(null); }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Prompt Management</h1>
        <p className="text-sm text-muted-foreground">Versioned prompt templates with {'{{variable}}'} placeholders, activation and safe rendering (missing variables are errors).</p>
      </div>
      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {notice ? <p className="text-xs text-emerald-600 dark:text-emerald-400">{notice}</p> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle className="text-sm">Create prompt (v1 becomes active)</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="space-y-3">
              <div><Label htmlFor="pr-name">Name</Label><Input id="pr-name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="support-agent/system" /></div>
              <div><Label htmlFor="pr-template">Template text</Label><textarea id="pr-template" className="mt-1 w-full rounded-md border bg-background p-2 font-mono text-xs" rows={6} value={templateText} onChange={(e) => setTemplateText(e.target.value)} /></div>
              <div><Label htmlFor="pr-changelog">Changelog (optional)</Label><Input id="pr-changelog" value={changelog} onChange={(e) => setChangelog(e.target.value)} /></div>
              <Button type="submit" size="sm" disabled={!canWrite}><Plus className="mr-1 h-3.5 w-3.5" /> Create prompt</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-sm">Add version to selected prompt</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleAddVersion} className="space-y-3">
              <div><Label htmlFor="pr-new-template">New template text</Label><textarea id="pr-new-template" required className="mt-1 w-full rounded-md border bg-background p-2 font-mono text-xs" rows={6} value={newTemplate} onChange={(e) => setNewTemplate(e.target.value)} placeholder="Use &#123;&#123;context&#125;&#125; and &#123;&#123;question&#125;&#125;…" /></div>
              <div><Label htmlFor="pr-new-changelog">Changelog</Label><Input id="pr-new-changelog" value={newChangelog} onChange={(e) => setNewChangelog(e.target.value)} /></div>
              <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={activateNew} onChange={(e) => setActivateNew(e.target.checked)} /> Activate this version immediately</label>
              <Button type="submit" size="sm" disabled={!canWrite || !selectedPromptId}><Plus className="mr-1 h-3.5 w-3.5" /> Add version</Button>
              {!selectedPromptId ? <span className="ml-2 text-xs text-muted-foreground">Select a prompt below first.</span> : null}
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-sm">Prompts &amp; versions</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {promptsQuery.isLoading ? <LoadingPanel rows={3} /> : null}
          {promptsQuery.isError ? <ErrorStatePanel message={(promptsQuery.error as Error).message} /> : null}
          {!promptsQuery.isLoading && prompts.length === 0 ? <EmptyStatePanel title="No prompts yet" description="Create a prompt template to start versioning." /> : null}
          <div className="space-y-1.5">
            {prompts.map((prompt) => (
              <button key={prompt.id} type="button" onClick={() => { setSelectedPromptId(prompt.id); setRendered(null); }} className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-xs ${selectedPromptId === prompt.id ? 'border-primary bg-accent' : ''}`}>
                <span className="font-medium">{prompt.name}</span>
                <span className="text-muted-foreground">{formatTimestamp(prompt.created_at)}</span>
              </button>
            ))}
          </div>
          {selectedPromptId ? (
            <div className="space-y-3">
              {versionsQuery.isLoading ? <LoadingPanel rows={2} /> : null}
              {versions.map((v) => (
                <div key={v.id} className="rounded-md border px-3 py-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <span className="font-semibold">v{v.version}</span>
                      {v.is_active ? <Badge variant="success"><CheckCircle2 className="mr-1 h-3 w-3" /> active</Badge> : <Badge variant="secondary">inactive</Badge>}
                      <span className="text-muted-foreground">vars: {(v.variables ?? []).join(', ') || '—'} · hash {v.content_hash?.slice(0, 10)}…</span>
                    </span>
                    <span className="flex gap-1.5">
                      {!v.is_active && canWrite ? <Button type="button" size="sm" variant="outline" onClick={() => handleActivate(v.id)}>Activate</Button> : null}
                      <Button type="button" size="sm" variant="outline" onClick={() => setRenderVersionId(v.id)}>Render</Button>
                    </span>
                  </div>
                  <pre className="mt-2 whitespace-pre-wrap rounded bg-muted p-2 font-mono text-[11px]">{v.template_text}</pre>
                  {v.changelog ? <p className="mt-1 text-muted-foreground">{v.changelog}</p> : null}
                </div>
              ))}
              <div className="rounded-md border p-3">
                <p className="text-xs font-semibold">Render a version</p>
                <textarea aria-label="Render variables JSON" className="mt-2 w-full rounded-md border bg-background p-2 font-mono text-xs" rows={4} value={renderVars} onChange={(e) => setRenderVars(e.target.value)} />
                <Button type="button" size="sm" className="mt-2" onClick={handleRender} disabled={!renderVersionId}>Render selected version</Button>
                {rendered != null ? <pre className="mt-2 whitespace-pre-wrap rounded bg-muted p-2 font-mono text-[11px]">{rendered}</pre> : <p className="mt-2 text-[11px] text-muted-foreground">Pick “Render” on a version, then render with JSON variables.</p>}
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
