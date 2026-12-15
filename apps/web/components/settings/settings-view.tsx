'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  createOrganizationSchema,
  createProjectSchema,
  updateOrganizationSchema,
  updateProjectSchema,
} from '@/lib/schemas';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import type { Environment } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

export function SettingsView() {
  const queryClient = useQueryClient();
  const {
    user,
    activeOrg,
    activeRole,
    activeProject,
    selectOrg,
    selectProject,
    canWrite,
    canAdmin,
  } = useWorkspace();

  // Edit active org (derived per activeOrg.id without effect cascading)
  const [orgDraft, setOrgDraft] = useState<{
    id?: string;
    name?: string;
    slug?: string;
    msg?: string | null;
    err?: string | null;
  }>({});
  const editOrgName =
    orgDraft.id === activeOrg?.id ? (orgDraft.name ?? activeOrg?.name ?? '') : (activeOrg?.name ?? '');
  const editOrgSlug =
    orgDraft.id === activeOrg?.id ? (orgDraft.slug ?? activeOrg?.slug ?? '') : (activeOrg?.slug ?? '');
  const editOrgMsg = orgDraft.id === activeOrg?.id ? (orgDraft.msg ?? null) : null;
  const editOrgErr = orgDraft.id === activeOrg?.id ? (orgDraft.err ?? null) : null;

  const setEditOrgName = (val: string) =>
    setOrgDraft((prev) => ({ ...(prev.id === activeOrg?.id ? prev : {}), id: activeOrg?.id, name: val }));
  const setEditOrgSlug = (val: string) =>
    setOrgDraft((prev) => ({ ...(prev.id === activeOrg?.id ? prev : {}), id: activeOrg?.id, slug: val }));
  const setEditOrgMsg = (val: string | null) =>
    setOrgDraft((prev) => ({ ...(prev.id === activeOrg?.id ? prev : {}), id: activeOrg?.id, msg: val }));
  const setEditOrgErr = (val: string | null) =>
    setOrgDraft((prev) => ({ ...(prev.id === activeOrg?.id ? prev : {}), id: activeOrg?.id, err: val }));

  // Create org
  const [newOrgName, setNewOrgName] = useState('');
  const [newOrgSlug, setNewOrgSlug] = useState('');
  const [newOrgErr, setNewOrgErr] = useState<string | null>(null);

  // Edit active project (derived per activeProject.id without effect cascading)
  const [projDraft, setProjDraft] = useState<{
    id?: string;
    name?: string;
    desc?: string;
    env?: Environment;
    msg?: string | null;
    err?: string | null;
  }>({});
  const editProjName =
    projDraft.id === activeProject?.id
      ? (projDraft.name ?? activeProject?.name ?? '')
      : (activeProject?.name ?? '');
  const editProjDesc =
    projDraft.id === activeProject?.id
      ? (projDraft.desc ?? activeProject?.description ?? '')
      : (activeProject?.description ?? '');
  const editProjEnv: Environment =
    projDraft.id === activeProject?.id
      ? (projDraft.env ?? activeProject?.environment ?? 'development')
      : (activeProject?.environment ?? 'development');
  const editProjMsg = projDraft.id === activeProject?.id ? (projDraft.msg ?? null) : null;
  const editProjErr = projDraft.id === activeProject?.id ? (projDraft.err ?? null) : null;

  const setEditProjName = (val: string) =>
    setProjDraft((prev) => ({ ...(prev.id === activeProject?.id ? prev : {}), id: activeProject?.id, name: val }));
  const setEditProjDesc = (val: string) =>
    setProjDraft((prev) => ({ ...(prev.id === activeProject?.id ? prev : {}), id: activeProject?.id, desc: val }));
  const setEditProjEnv = (val: Environment) =>
    setProjDraft((prev) => ({ ...(prev.id === activeProject?.id ? prev : {}), id: activeProject?.id, env: val }));
  const setEditProjMsg = (val: string | null) =>
    setProjDraft((prev) => ({ ...(prev.id === activeProject?.id ? prev : {}), id: activeProject?.id, msg: val }));
  const setEditProjErr = (val: string | null) =>
    setProjDraft((prev) => ({ ...(prev.id === activeProject?.id ? prev : {}), id: activeProject?.id, err: val }));

  // Create project
  const [newProjName, setNewProjName] = useState('');
  const [newProjDesc, setNewProjDesc] = useState('');
  const [newProjEnv, setNewProjEnv] = useState<Environment>('development');
  const [newProjErr, setNewProjErr] = useState<string | null>(null);

  const membersQuery = useQuery({
    queryKey: ['org-members', activeOrg?.id ?? null],
    enabled: Boolean(activeOrg?.id),
    queryFn: () =>
      apiRequest<{ id: string; user_id: string; email?: string; name?: string; role: string }[]>(
        proxyPath(`organizations/${activeOrg!.id}/members`),
      ).catch(() => []),
  });

  const handleUpdateOrg = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrg) return;
    setEditOrgMsg(null);
    setEditOrgErr(null);
    const parsed = updateOrganizationSchema.safeParse({ name: editOrgName, slug: editOrgSlug });
    if (!parsed.success) {
      setEditOrgErr(parsed.error.issues[0]?.message ?? 'Invalid organization fields');
      return;
    }
    try {
      await apiRequest(proxyPath(`organizations/${activeOrg.id}`), {
        method: 'PATCH',
        body: JSON.stringify(parsed.data),
      });
      await queryClient.invalidateQueries({ queryKey: ['organizations'] });
      setEditOrgMsg('Organization updated.');
    } catch (err) {
      setEditOrgErr(err instanceof ApiError ? err.message : 'Failed to update organization');
    }
  };

  const handleCreateOrg = async (e: React.FormEvent) => {
    e.preventDefault();
    setNewOrgErr(null);
    const parsed = createOrganizationSchema.safeParse({ name: newOrgName, slug: newOrgSlug });
    if (!parsed.success) {
      setNewOrgErr(parsed.error.issues[0]?.message ?? 'Invalid organization fields');
      return;
    }
    try {
      const created = await apiRequest<{ id: string }>(proxyPath('organizations/'), {
        method: 'POST',
        body: JSON.stringify(parsed.data),
      });
      await queryClient.invalidateQueries({ queryKey: ['organizations'] });
      selectOrg(created.id);
      setNewOrgName('');
      setNewOrgSlug('');
    } catch (err) {
      setNewOrgErr(err instanceof ApiError ? err.message : 'Failed to create organization');
    }
  };

  const handleUpdateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeProject) return;
    setEditProjMsg(null);
    setEditProjErr(null);
    const parsed = updateProjectSchema.safeParse({
      name: editProjName,
      description: editProjDesc,
      environment: editProjEnv,
    });
    if (!parsed.success) {
      setEditProjErr(parsed.error.issues[0]?.message ?? 'Invalid project fields');
      return;
    }
    try {
      await apiRequest(proxyPath(`projects/${activeProject.id}`), {
        method: 'PATCH',
        body: JSON.stringify({
          name: parsed.data.name,
          description: parsed.data.description ?? '',
          environment: parsed.data.environment,
        }),
      });
      await queryClient.invalidateQueries({ queryKey: ['projects', activeOrg?.id ?? null] });
      setEditProjMsg('Project updated.');
    } catch (err) {
      setEditProjErr(err instanceof ApiError ? err.message : 'Failed to update project');
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrg) return;
    setNewProjErr(null);
    const parsed = createProjectSchema.safeParse({
      name: newProjName,
      description: newProjDesc,
      environment: newProjEnv,
    });
    if (!parsed.success) {
      setNewProjErr(parsed.error.issues[0]?.message ?? 'Invalid project fields');
      return;
    }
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
      setNewProjName('');
      setNewProjDesc('');
    } catch (err) {
      setNewProjErr(err instanceof ApiError ? err.message : 'Failed to create project');
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        <p className="text-xs text-muted-foreground">
          Manage your account, organizations, projects, and environments.
        </p>
      </div>

      {/* Account Info */}
      <Card>
        <CardHeader>
          <CardTitle>Account</CardTitle>
          <CardDescription>Authenticated user profile</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 text-xs sm:grid-cols-3">
          <div>
            <p className="text-muted-foreground">Name</p>
            <p className="font-medium">{user.name || '—'}</p>
          </div>
          <div>
            <p className="text-muted-foreground">Email</p>
            <p className="font-medium">{user.email}</p>
          </div>
          <div>
            <p className="text-muted-foreground">Active Organization Role</p>
            <Badge variant="secondary" className="mt-0.5 capitalize">
              {activeRole ?? 'none'}
            </Badge>
          </div>
        </CardContent>
      </Card>

      {/* Active Organization */}
      <Card>
        <CardHeader>
          <CardTitle>Organization Settings</CardTitle>
          <CardDescription>
            {activeOrg
              ? `Editing ${activeOrg.name} (${activeOrg.id})`
              : 'No organization selected'}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {activeOrg ? (
            canAdmin ? (
              <form onSubmit={handleUpdateOrg} className="grid gap-3 sm:grid-cols-3">
                <div className="space-y-1">
                  <Label htmlFor="settings-org-name">Name</Label>
                  <Input
                    id="settings-org-name"
                    value={editOrgName}
                    onChange={(e) => setEditOrgName(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="settings-org-slug">Slug</Label>
                  <Input
                    id="settings-org-slug"
                    value={editOrgSlug}
                    onChange={(e) => setEditOrgSlug(e.target.value)}
                  />
                </div>
                <div className="flex items-end">
                  <Button type="submit">Save Organization</Button>
                </div>
              </form>
            ) : (
              <p className="text-xs text-muted-foreground">
                Role <strong>{activeRole}</strong> has read-only access to organization settings.
              </p>
            )
          ) : null}
          {editOrgMsg ? <p className="text-xs text-emerald-600">{editOrgMsg}</p> : null}
          {editOrgErr ? <p className="text-xs text-destructive">{editOrgErr}</p> : null}

          <div className="border-t pt-4">
            <p className="mb-2 text-xs font-medium">Create New Organization</p>
            <form onSubmit={handleCreateOrg} className="grid gap-3 sm:grid-cols-3">
              <Input
                placeholder="New organization name"
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
              />
              <Input
                placeholder="new-org-slug"
                value={newOrgSlug}
                onChange={(e) => setNewOrgSlug(e.target.value)}
              />
              <Button type="submit" variant="outline">
                Create Organization
              </Button>
            </form>
            {newOrgErr ? <p className="mt-2 text-xs text-destructive">{newOrgErr}</p> : null}
          </div>
        </CardContent>
      </Card>

      {/* Active Project & Create Project */}
      <Card>
        <CardHeader>
          <CardTitle>Project Settings</CardTitle>
          <CardDescription>
            {activeProject
              ? `Editing ${activeProject.name} (${activeProject.id})`
              : 'Select or create a project'}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {activeProject ? (
            canWrite ? (
              <form onSubmit={handleUpdateProject} className="grid gap-3 sm:grid-cols-4">
                <div className="space-y-1">
                  <Label htmlFor="settings-proj-name">Project name</Label>
                  <Input
                    id="settings-proj-name"
                    value={editProjName}
                    onChange={(e) => setEditProjName(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="settings-proj-desc">Description</Label>
                  <Input
                    id="settings-proj-desc"
                    value={editProjDesc}
                    onChange={(e) => setEditProjDesc(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="settings-proj-env">Environment</Label>
                  <select
                    id="settings-proj-env"
                    className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-sm"
                    value={editProjEnv}
                    onChange={(e) => setEditProjEnv(e.target.value as Environment)}
                  >
                    <option value="development">development</option>
                    <option value="staging">staging</option>
                    <option value="production">production</option>
                  </select>
                </div>
                <div className="flex items-end">
                  <Button type="submit">Save Project</Button>
                </div>
              </form>
            ) : (
              <p className="text-xs text-muted-foreground">
                Role <strong>{activeRole}</strong> cannot modify project settings.
              </p>
            )
          ) : null}
          {editProjMsg ? <p className="text-xs text-emerald-600">{editProjMsg}</p> : null}
          {editProjErr ? <p className="text-xs text-destructive">{editProjErr}</p> : null}

          {activeOrg && canWrite ? (
            <div className="border-t pt-4">
              <p className="mb-2 text-xs font-medium">Create New Project in {activeOrg.name}</p>
              <form onSubmit={handleCreateProject} className="grid gap-3 sm:grid-cols-4">
                <Input
                  placeholder="Project name"
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                />
                <Input
                  placeholder="Description"
                  value={newProjDesc}
                  onChange={(e) => setNewProjDesc(e.target.value)}
                />
                <select
                  aria-label="New project environment"
                  className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-sm"
                  value={newProjEnv}
                  onChange={(e) => setNewProjEnv(e.target.value as Environment)}
                >
                  <option value="development">development</option>
                  <option value="staging">staging</option>
                  <option value="production">production</option>
                </select>
                <Button type="submit" variant="outline">
                  Create Project
                </Button>
              </form>
              {newProjErr ? <p className="mt-2 text-xs text-destructive">{newProjErr}</p> : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Team Members (#members) */}
      <Card id="members">
        <CardHeader>
          <CardTitle>Team Members &amp; Roles</CardTitle>
          <CardDescription>Role-based access permissions in {activeOrg?.name ?? 'organization'}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-xs">
          {Array.isArray(membersQuery.data) && membersQuery.data.length > 0 ? (
            membersQuery.data.map((m) => (
              <div key={m.id} className="flex items-center justify-between rounded border px-3 py-2">
                <span>{m.name || m.email || m.user_id}</span>
                <Badge variant="secondary" className="capitalize">{m.role}</Badge>
              </div>
            ))
          ) : (
            <p className="text-muted-foreground">
              Current member: {user.name || user.email} (role: {activeRole ?? 'member'}).
            </p>
          )}
        </CardContent>
      </Card>

      {/* Usage & Retention (#usage) */}
      <Card id="usage">
        <CardHeader>
          <CardTitle>Usage &amp; Telemetry Retention</CardTitle>
          <CardDescription>Operational quotas and retention policy configuration</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-muted-foreground">
            Inspect processed traces, backlog counts, rate limiter state, and retention policies per project.
          </span>
          <Button asChild size="sm" variant="outline">
            <Link href="/operations/status">Open Project Status &amp; Retention</Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
