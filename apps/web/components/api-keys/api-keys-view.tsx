'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound, Plus, Trash2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  CopyButton,
  EmptyStatePanel,
  ErrorStatePanel,
  LoadingPanel,
} from '@/components/common/state-panels';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { createApiKeySchema } from '@/lib/schemas';
import type { ApiKey, ApiKeyCreated } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

export function ApiKeysView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, orgsLoading, projectsLoading } =
    useWorkspace();

  const [keyName, setKeyName] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [revealedSecret, setRevealedSecret] = useState<ApiKeyCreated | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<ApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const keysQuery = useQuery({
    queryKey: ['api-keys', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<{ data: ApiKey[]; total: number }>(
        proxyPath(`projects/${activeProject!.id}/api-keys`),
      ),
  });

  if (orgsLoading || projectsLoading) {
    return <LoadingPanel rows={4} />;
  }

  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        icon={<KeyRound className="h-8 w-8" />}
        title="No active project"
        description="Create an organization and project to manage ingestion API keys."
        action={
          <Button asChild size="sm">
            <Link href="/onboarding">Open Onboarding</Link>
          </Button>
        }
      />
    );
  }

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    const parsed = createApiKeySchema.safeParse({ name: keyName });
    if (!parsed.success) {
      setFormError(parsed.error.issues[0]?.message ?? 'Invalid API key name');
      return;
    }

    setCreating(true);
    try {
      const created = await apiRequest<ApiKeyCreated>(
        proxyPath(`projects/${activeProject.id}/api-keys`),
        {
          method: 'POST',
          body: JSON.stringify(parsed.data),
        },
      );
      setRevealedSecret(created);
      setKeyName('');
      await queryClient.invalidateQueries({ queryKey: ['api-keys', activeProject.id] });
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Failed to create API key');
    } finally {
      setCreating(false);
    }
  };

  const confirmRevoke = async () => {
    if (!revokeTarget) return;
    setActionError(null);
    setRevoking(true);
    try {
      await apiRequest<void>(
        proxyPath(`projects/${activeProject.id}/api-keys/${revokeTarget.id}`),
        { method: 'DELETE' },
      );
      setRevokeTarget(null);
      await queryClient.invalidateQueries({ queryKey: ['api-keys', activeProject.id] });
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : 'Failed to revoke API key');
    } finally {
      setRevoking(false);
    }
  };

  const keys = keysQuery.data?.data ?? [];

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">API Keys</h1>
        <p className="text-xs text-muted-foreground">
          Project-scoped ingestion keys for <strong>{activeProject.name}</strong>. Plaintext
          secrets are displayed only once at creation and cannot be used to read trace data.
        </p>
      </div>

      {canWrite ? (
        <Card>
          <CardHeader>
            <CardTitle>Generate API Key</CardTitle>
            <CardDescription>
              Create a new ingestion key for SDK clients in this project.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="flex flex-col gap-2 sm:flex-row sm:items-end">
              <div className="flex-1 space-y-1">
                <Label htmlFor="new-api-key-name">Key name</Label>
                <Input
                  id="new-api-key-name"
                  placeholder="production-worker-sdk"
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                />
              </div>
              <Button type="submit" disabled={creating}>
                <Plus className="h-3.5 w-3.5" />
                {creating ? 'Generating…' : 'Create API Key'}
              </Button>
            </form>
            {formError ? <p className="mt-2 text-xs text-destructive">{formError}</p> : null}
          </CardContent>
        </Card>
      ) : null}

      {revealedSecret ? (
        <Card className="border-emerald-500/30 bg-emerald-500/10">
          <CardContent className="space-y-2 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs font-semibold text-emerald-700 dark:text-emerald-300">
                API key &ldquo;{revealedSecret.name}&rdquo; created — copy now. It will never be
                shown again.
              </p>
              <div className="flex items-center gap-2">
                <CopyButton value={revealedSecret.full_key} label="Copy secret" />
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setRevealedSecret(null)}
                >
                  Dismiss
                </Button>
              </div>
            </div>
            <code className="block break-all rounded border bg-background/80 p-2.5 font-mono text-xs">
              {revealedSecret.full_key}
            </code>
          </CardContent>
        </Card>
      ) : null}

      {actionError ? <ErrorStatePanel message={actionError} /> : null}

      {keysQuery.error ? (
        <ErrorStatePanel
          message={(keysQuery.error as Error).message}
          onRetry={() => void keysQuery.refetch()}
        />
      ) : keysQuery.isLoading ? (
        <LoadingPanel rows={4} />
      ) : keys.length === 0 ? (
        <EmptyStatePanel
          icon={<KeyRound className="h-7 w-7" />}
          title="No API keys created yet"
          description="Generate a project API key above to authenticate SDK trace submissions."
        />
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Prefix</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Last Used</TableHead>
                  <TableHead>Expires</TableHead>
                  {canWrite ? <TableHead className="text-right">Actions</TableHead> : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.map((k) => {
                  const isRevoked = Boolean(k.revoked_at);
                  const isExpired = Boolean(
                    k.expires_at &&
                      keysQuery.dataUpdatedAt > 0 &&
                      new Date(k.expires_at).getTime() < keysQuery.dataUpdatedAt,
                  );
                  return (
                    <TableRow key={k.id}>
                      <TableCell className="font-medium">{k.name}</TableCell>
                      <TableCell className="font-mono text-muted-foreground">
                        {k.key_prefix}…
                      </TableCell>
                      <TableCell>
                        {isRevoked ? (
                          <Badge variant="destructive">Revoked</Badge>
                        ) : isExpired ? (
                          <Badge variant="warning">Expired</Badge>
                        ) : (
                          <Badge variant="success">Active</Badge>
                        )}
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {formatTimestamp(k.created_at)}
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {k.last_used_at ? formatTimestamp(k.last_used_at) : 'Never'}
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {k.expires_at ? formatTimestamp(k.expires_at) : 'Never'}
                      </TableCell>
                      {canWrite ? (
                        <TableCell className="text-right">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={isRevoked}
                            onClick={() => setRevokeTarget(k)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Revoke
                          </Button>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      {/* Revoke Confirmation Dialog */}
      <Dialog open={Boolean(revokeTarget)} onOpenChange={(open) => !open && setRevokeTarget(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Revoke API Key</DialogTitle>
            <DialogDescription>
              Revoking <strong>{revokeTarget?.name}</strong> ({revokeTarget?.key_prefix}…) will
              immediately reject all SDK ingestion requests using this key. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={() => setRevokeTarget(null)}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={revoking}
              onClick={confirmRevoke}
            >
              {revoking ? 'Revoking…' : 'Confirm Revoke'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
