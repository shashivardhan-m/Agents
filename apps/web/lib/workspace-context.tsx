'use client';

import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { apiRequest, proxyPath } from './api-client';
import type { OrganizationSummary, Project, Role, User } from './types';

const ORG_STORAGE_KEY = 'arp_active_org_id';
const PROJECT_STORAGE_KEY = 'arp_active_project_id';

interface WorkspaceContextValue {
  user: User;
  organizations: OrganizationSummary[];
  orgsLoading: boolean;
  orgsError: Error | null;
  refetchOrgs: () => void;
  activeOrg: OrganizationSummary | null;
  activeRole: Role | null;
  projects: Project[];
  projectsLoading: boolean;
  projectsError: Error | null;
  refetchProjects: () => void;
  activeProject: Project | null;
  selectOrg: (orgId: string) => void;
  selectProject: (projectId: string) => void;
  canWrite: boolean;
  canAdmin: boolean;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function WorkspaceProvider({
  initialUser,
  children,
}: {
  initialUser: User;
  children: React.ReactNode;
}) {
  const queryClient = useQueryClient();
  const [selectedOrgId, setSelectedOrgId] = useState<string | null>(() => {
    if (typeof window === 'undefined') return null;
    return window.sessionStorage.getItem(ORG_STORAGE_KEY);
  });
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(() => {
    if (typeof window === 'undefined') return null;
    return window.sessionStorage.getItem(PROJECT_STORAGE_KEY);
  });

  const orgsQuery = useQuery({
    queryKey: ['organizations', initialUser.id],
    queryFn: () =>
      apiRequest<{ organizations: OrganizationSummary[]; total: number }>(
        proxyPath('organizations/'),
      ),
  });

  const organizations = useMemo(
    () => orgsQuery.data?.organizations ?? [],
    [orgsQuery.data],
  );

  const activeOrg = useMemo(() => {
    if (organizations.length === 0) return null;
    return organizations.find((o) => o.id === selectedOrgId) ?? organizations[0];
  }, [organizations, selectedOrgId]);

  useEffect(() => {
    if (activeOrg && typeof window !== 'undefined') {
      window.sessionStorage.setItem(ORG_STORAGE_KEY, activeOrg.id);
    }
  }, [activeOrg]);

  const projectsQuery = useQuery({
    queryKey: ['projects', activeOrg?.id ?? null],
    enabled: Boolean(activeOrg?.id),
    queryFn: () =>
      apiRequest<{ projects: Project[]; total: number }>(
        proxyPath(`organizations/${activeOrg!.id}/projects`),
      ),
  });

  const projects = useMemo(
    () => projectsQuery.data?.projects ?? [],
    [projectsQuery.data],
  );

  const activeProject = useMemo(() => {
    if (projects.length === 0) return null;
    return projects.find((p) => p.id === selectedProjectId) ?? projects[0];
  }, [projects, selectedProjectId]);

  useEffect(() => {
    if (activeProject && typeof window !== 'undefined') {
      window.sessionStorage.setItem(PROJECT_STORAGE_KEY, activeProject.id);
    }
  }, [activeProject]);

  const clearTenantQueries = useCallback(() => {
    queryClient.removeQueries({ queryKey: ['analytics'] });
    queryClient.removeQueries({ queryKey: ['analytics-volume'] });
    queryClient.removeQueries({ queryKey: ['traces'] });
    queryClient.removeQueries({ queryKey: ['trace-detail'] });
    queryClient.removeQueries({ queryKey: ['api-keys'] });
  }, [queryClient]);

  const selectOrg = useCallback(
    (orgId: string) => {
      if (orgId === activeOrg?.id) return;
      clearTenantQueries();
      queryClient.removeQueries({ queryKey: ['projects'] });
      setSelectedOrgId(orgId);
      setSelectedProjectId(null);
      if (typeof window !== 'undefined') {
        window.sessionStorage.setItem(ORG_STORAGE_KEY, orgId);
        window.sessionStorage.removeItem(PROJECT_STORAGE_KEY);
      }
    },
    [activeOrg?.id, clearTenantQueries, queryClient],
  );

  const selectProject = useCallback(
    (projectId: string) => {
      if (projectId === activeProject?.id) return;
      clearTenantQueries();
      setSelectedProjectId(projectId);
      if (typeof window !== 'undefined') {
        window.sessionStorage.setItem(PROJECT_STORAGE_KEY, projectId);
      }
    },
    [activeProject?.id, clearTenantQueries],
  );

  const activeRole = activeOrg?.role ?? null;
  const canWrite =
    activeRole === 'owner' || activeRole === 'admin' || activeRole === 'developer';
  const canAdmin = activeRole === 'owner' || activeRole === 'admin';

  const value = useMemo<WorkspaceContextValue>(
    () => ({
      user: initialUser,
      organizations,
      orgsLoading: orgsQuery.isLoading,
      orgsError: orgsQuery.error as Error | null,
      refetchOrgs: () => void orgsQuery.refetch(),
      activeOrg,
      activeRole,
      projects,
      projectsLoading: projectsQuery.isLoading,
      projectsError: projectsQuery.error as Error | null,
      refetchProjects: () => void projectsQuery.refetch(),
      activeProject,
      selectOrg,
      selectProject,
      canWrite,
      canAdmin,
    }),
    [
      initialUser,
      organizations,
      orgsQuery,
      activeOrg,
      activeRole,
      projects,
      projectsQuery,
      activeProject,
      selectOrg,
      selectProject,
      canWrite,
      canAdmin,
    ],
  );

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace(): WorkspaceContextValue {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error('useWorkspace must be used within WorkspaceProvider');
  }
  return ctx;
}
