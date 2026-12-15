'use client';

import React, { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  Activity,
  BarChart3,
  BellRing,
  BookOpen,
  ChevronRight,
  ClipboardCheck,
  Cpu,
  Database,
  FileWarning,
  FlaskConical,
  Gauge,
  GitBranch,
  KeyRound,
  LayoutDashboard,
  Lock,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PlugZap,
  Rocket,
  Scale,
  ScrollText,
  Search,
  Settings,
  Shield,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Users,
  X,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EnvironmentBadge } from '@/components/common/state-panels';
import { useTheme } from '@/components/layout/theme-provider';
import { SESSION_EXPIRED_EVENT, apiRequest } from '@/lib/api-client';
import { cn } from '@/lib/utils';
import { useWorkspace } from '@/lib/workspace-context';

interface NavItem {
  href: string;
  matchPrefix?: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

interface NavGroup {
  section: string;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    section: 'OBSERVABILITY',
    items: [
      { href: '/', label: 'Overview', icon: LayoutDashboard },
      { href: '/traces', label: 'Traces', icon: Activity },
      { href: '/traces?view=graph', matchPrefix: '/traces', label: 'Execution Graphs', icon: GitBranch },
      { href: '/#analytics', matchPrefix: '/', label: 'Analytics', icon: BarChart3 },
    ],
  },
  {
    section: 'EVALUATION',
    items: [
      { href: '/evaluations', label: 'Evaluations', icon: ClipboardCheck },
      { href: '/evaluations#evaluators', matchPrefix: '/evaluations', label: 'Evaluators', icon: SlidersHorizontal },
      { href: '/datasets', label: 'Datasets', icon: Database },
      { href: '/experiments', label: 'Experiments', icon: FlaskConical },
      { href: '/experiments#regressions', matchPrefix: '/experiments', label: 'Regression Testing', icon: Scale },
      { href: '/prompts', label: 'Prompts', icon: ScrollText },
    ],
  },
  {
    section: 'SECURITY',
    items: [
      { href: '/guardrails', label: 'Guardrails', icon: ShieldAlert },
      { href: '/guardrails#incidents', matchPrefix: '/guardrails', label: 'Security Incidents', icon: FileWarning },
      { href: '/guardrails#tool-permissions', matchPrefix: '/guardrails', label: 'Tool Permissions', icon: Lock },
      { href: '/guardrails#policies', matchPrefix: '/guardrails', label: 'Policies', icon: Shield },
    ],
  },
  {
    section: 'OPERATIONS',
    items: [
      { href: '/alerts', label: 'Alerts', icon: BellRing },
      { href: '/operations/jobs', label: 'Background Jobs', icon: Cpu },
      { href: '/operations/status', label: 'Project Status', icon: Gauge },
      { href: '/operations/audit-logs', label: 'Audit Logs', icon: ShieldCheck },
    ],
  },
  {
    section: 'SETTINGS',
    items: [
      { href: '/onboarding', label: 'Onboarding Guide', icon: Rocket },
      { href: '/api-keys', label: 'API Keys', icon: KeyRound },
      { href: '/settings#members', matchPrefix: '/settings', label: 'Team Members', icon: Users },
      { href: '/docs#integrations', matchPrefix: '/docs', label: 'Integrations', icon: PlugZap },
      { href: '/settings#usage', matchPrefix: '/settings', label: 'Usage', icon: Gauge },
      { href: '/settings', label: 'Settings', icon: Settings },
      { href: '/docs', label: 'Documentation', icon: BookOpen },
    ],
  },
];

function buildBreadcrumbs(pathname: string): { label: string; href?: string }[] {
  if (pathname === '/') return [{ label: 'Observability' }, { label: 'Overview' }];
  if (pathname === '/onboarding') return [{ label: 'Settings' }, { label: 'Onboarding' }];
  if (pathname === '/traces') return [{ label: 'Observability' }, { label: 'Traces' }];
  if (pathname.startsWith('/traces/')) {
    const id = pathname.slice('/traces/'.length);
    return [
      { label: 'Observability' },
      { label: 'Traces', href: '/traces' },
      { label: id.slice(0, 12) + '…' },
    ];
  }
  if (pathname === '/operations/status') return [{ label: 'Operations' }, { label: 'Project Status' }];
  if (pathname === '/operations/jobs') return [{ label: 'Operations' }, { label: 'Background Jobs' }];
  if (pathname === '/operations/audit-logs') return [{ label: 'Operations' }, { label: 'Audit Logs' }];
  if (pathname === '/evaluations') return [{ label: 'Evaluation' }, { label: 'Evaluations' }];
  if (pathname === '/datasets') return [{ label: 'Evaluation' }, { label: 'Datasets' }];
  if (pathname === '/experiments') return [{ label: 'Evaluation' }, { label: 'Experiments' }];
  if (pathname === '/prompts') return [{ label: 'Evaluation' }, { label: 'Prompts' }];
  if (pathname === '/guardrails') return [{ label: 'Security' }, { label: 'Guardrails' }];
  if (pathname === '/alerts') return [{ label: 'Operations' }, { label: 'Alerts' }];
  if (pathname === '/api-keys') return [{ label: 'Settings' }, { label: 'API Keys' }];
  if (pathname === '/settings') return [{ label: 'Settings' }, { label: 'Project Settings' }];
  if (pathname === '/docs') return [{ label: 'Settings' }, { label: 'Documentation' }];
  return [{ label: 'Workspace' }];
}

function contextualDocHref(pathname: string): string {
  if (pathname.startsWith('/traces')) return '/docs#sdk-tracing';
  if (pathname.startsWith('/evaluations') || pathname.startsWith('/datasets') || pathname.startsWith('/experiments')) {
    return '/docs#evaluation';
  }
  if (pathname.startsWith('/guardrails')) return '/docs#guardrails';
  if (pathname.startsWith('/alerts')) return '/docs#alerts';
  return '/docs#integrations';
}

export function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const {
    user,
    organizations,
    activeOrg,
    activeRole,
    projects,
    activeProject,
    selectOrg,
    selectProject,
  } = useWorkspace();

  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [globalSearch, setGlobalSearch] = useState('');
  const [signingOut, setSigningOut] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onExpired = () => {
      setSessionExpired(true);
      router.replace('/login?expired=1');
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, [router]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await apiRequest('/api/auth/logout', { method: 'POST', skipSessionRedirect: true });
    } finally {
      window.sessionStorage.removeItem('arp_active_org_id');
      window.sessionStorage.removeItem('arp_active_project_id');
      router.replace('/login');
      router.refresh();
    }
  };

  const handleGlobalSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = globalSearch.trim();
    if (!q) {
      router.push('/traces');
      return;
    }
    router.push(`/traces?search=${encodeURIComponent(q)}`);
  };

  const breadcrumbs = buildBreadcrumbs(pathname);
  const isDemoProject = Boolean(activeProject?.name?.toLowerCase().includes('demo'));

  const renderSidebarContent = (collapsed: boolean) => (
    <div className="flex h-full flex-col justify-between">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="flex h-14 items-center justify-between border-b px-3">
          <Link
            href="/"
            className="flex items-center gap-2 font-semibold tracking-tight"
            title="Agent Reliability Platform"
          >
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-primary text-xs font-bold text-primary-foreground">
              AR
            </span>
            {!collapsed ? <span className="truncate text-sm">Agent Reliability</span> : null}
          </Link>
          <button
            type="button"
            className="hidden rounded-md p-1 text-muted-foreground hover:bg-accent lg:inline-flex"
            onClick={() => setSidebarCollapsed((c) => !c)}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
          </button>
          <button
            type="button"
            className="rounded-md p-1 text-muted-foreground hover:bg-accent lg:hidden"
            onClick={() => setMobileNavOpen(false)}
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {!collapsed ? (
          <div className="space-y-2.5 border-b p-3">
            <div>
              <label htmlFor="org-switcher" className="mb-1 block text-[11px] font-medium text-muted-foreground">
                Organization
              </label>
              <select
                id="org-switcher"
                aria-label="Organization switcher"
                className="h-8 w-full rounded-md border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring"
                value={activeOrg?.id ?? ''}
                onChange={(e) => selectOrg(e.target.value)}
                disabled={organizations.length === 0}
              >
                {organizations.length === 0 ? (
                  <option value="">No organizations</option>
                ) : (
                  organizations.map((org) => (
                    <option key={org.id} value={org.id}>
                      {org.name}
                    </option>
                  ))
                )}
              </select>
            </div>

            <div>
              <label htmlFor="project-switcher" className="mb-1 block text-[11px] font-medium text-muted-foreground">
                Project
              </label>
              <select
                id="project-switcher"
                aria-label="Project switcher"
                className="h-8 w-full rounded-md border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring"
                value={activeProject?.id ?? ''}
                onChange={(e) => selectProject(e.target.value)}
                disabled={projects.length === 0}
              >
                {projects.length === 0 ? (
                  <option value="">No projects</option>
                ) : (
                  projects.map((proj) => (
                    <option key={proj.id} value={proj.id}>
                      {proj.name}
                    </option>
                  ))
                )}
              </select>
            </div>

            {activeProject ? (
              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>Environment</span>
                <div className="flex items-center gap-1">
                  {isDemoProject ? <Badge variant="warning">DEMO</Badge> : null}
                  <EnvironmentBadge environment={activeProject.environment} />
                </div>
              </div>
            ) : null}
          </div>
        ) : null}

        <nav className="space-y-3 p-2.5" aria-label="Main navigation">
          {NAV_GROUPS.map((group) => (
            <div key={group.section}>
              {!collapsed ? (
                <p className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {group.section}
                </p>
              ) : null}
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const basePath = item.href.split(/[?#]/)[0];
                  const isAnchoredOrParam = item.href.includes('#') || item.href.includes('?');
                  const active =
                    !isAnchoredOrParam &&
                    (basePath === '/'
                      ? pathname === '/'
                      : pathname === basePath || pathname.startsWith(`${basePath}/`));
                  const Icon = item.icon;
                  return (
                    <Link
                      key={`${group.section}-${item.label}`}
                      href={item.href}
                      title={collapsed ? item.label : undefined}
                      onClick={() => setMobileNavOpen(false)}
                      className={cn(
                        'flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors',
                        collapsed ? 'justify-center px-1.5' : '',
                        active
                          ? 'bg-accent text-foreground'
                          : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                      )}
                    >
                      <Icon className="h-3.5 w-3.5 shrink-0" />
                      {!collapsed ? <span className="truncate">{item.label}</span> : null}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      <div className="border-t p-2.5 space-y-2">
        {!collapsed ? (
          <div className="flex items-center justify-between">
            <div className="min-w-0">
              <p className="truncate text-xs font-medium">{user.name || user.email}</p>
              <p className="truncate text-[11px] text-muted-foreground">{user.email}</p>
            </div>
            {activeRole ? (
              <Badge variant="secondary" className="ml-2 shrink-0 capitalize">
                {activeRole}
              </Badge>
            ) : null}
          </div>
        ) : null}
        <div className={cn('flex items-center gap-1.5', collapsed ? 'flex-col' : '')}>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className={collapsed ? 'w-full px-1.5' : 'flex-1 justify-start'}
            onClick={toggleTheme}
            aria-label="Toggle color theme"
            title={theme === 'dark' ? 'Switch to Light theme' : 'Switch to Dark theme'}
          >
            {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {!collapsed ? (theme === 'dark' ? 'Light' : 'Dark') : null}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className={collapsed ? 'w-full px-1.5' : undefined}
            onClick={handleSignOut}
            disabled={signingOut}
            aria-label="Sign out"
            title="Sign out"
          >
            <LogOut className="h-3.5 w-3.5" />
            {!collapsed ? 'Sign out' : null}
          </Button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-primary-foreground"
      >
        Skip to main content
      </a>

      {/* Desktop Sidebar */}
      <aside
        className={cn(
          'hidden shrink-0 border-r bg-card transition-[width] duration-150 lg:block',
          sidebarCollapsed ? 'w-14' : 'w-60',
        )}
      >
        {renderSidebarContent(sidebarCollapsed)}
      </aside>

      {/* Mobile Drawer */}
      {mobileNavOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside className="relative z-50 w-64 bg-card shadow-xl">
            {renderSidebarContent(false)}
          </aside>
        </div>
      ) : null}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-3 border-b bg-card px-4">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-accent lg:hidden"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation"
            >
              <Menu className="h-4 w-4" />
            </button>
            <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-xs">
              {activeOrg ? (
                <>
                  <span className="hidden truncate text-muted-foreground xl:inline">
                    {activeOrg.name}
                  </span>
                  <ChevronRight className="hidden h-3.5 w-3.5 text-muted-foreground xl:inline" />
                </>
              ) : null}
              {activeProject ? (
                <>
                  <span className="hidden truncate text-muted-foreground md:inline">
                    {activeProject.name}
                  </span>
                  <ChevronRight className="hidden h-3.5 w-3.5 text-muted-foreground md:inline" />
                </>
              ) : null}
              {breadcrumbs.map((crumb, idx) => (
                <React.Fragment key={crumb.label}>
                  {idx > 0 ? <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" /> : null}
                  {crumb.href ? (
                    <Link href={crumb.href} className="text-muted-foreground hover:text-foreground">
                      {crumb.label}
                    </Link>
                  ) : (
                    <span className="truncate font-medium text-foreground">{crumb.label}</span>
                  )}
                </React.Fragment>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-2">
            <form onSubmit={handleGlobalSearchSubmit} className="hidden sm:block">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-muted-foreground" />
                <input
                  ref={searchInputRef}
                  type="search"
                  aria-label="Global search"
                  placeholder="Search traces… (⌘K)"
                  value={globalSearch}
                  onChange={(e) => setGlobalSearch(e.target.value)}
                  className="h-7 w-44 rounded-md border border-input bg-background pl-7 pr-2 text-xs placeholder:text-muted-foreground focus:w-60 focus:outline-none focus:ring-2 focus:ring-ring transition-[width]"
                />
              </div>
            </form>
            <Button asChild size="sm" variant="outline" className="hidden md:inline-flex">
              <Link href={contextualDocHref(pathname)}>
                <BookOpen className="h-3.5 w-3.5" />
                Guide
              </Link>
            </Button>
            {activeProject ? <EnvironmentBadge environment={activeProject.environment} /> : null}
          </div>
        </header>

        {isDemoProject ? (
          <div className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-xs text-amber-800 dark:text-amber-300">
            <strong>Isolated Demonstration Project:</strong> You are viewing an isolated demo workspace. Metrics never mix with production projects.
          </div>
        ) : null}

        {sessionExpired ? (
          <div className="border-b bg-destructive/10 px-4 py-2 text-xs text-destructive">
            Your session expired. Redirecting to sign in…
          </div>
        ) : null}

        <main id="main-content" className="mx-auto w-full max-w-7xl flex-1 p-4 md:p-6">
          {children}
        </main>
      </div>
    </div>
  );
}
