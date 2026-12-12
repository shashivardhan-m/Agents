'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  Activity,
  BellRing,
  BookOpen,
  ChevronRight,
  ClipboardCheck,
  Cpu,
  Database,
  FlaskConical,
  Gauge,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Rocket,
  ScrollText,
  Settings,
  ShieldCheck,
  ShieldAlert,
  Sun,
  X,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EnvironmentBadge } from '@/components/common/state-panels';
import { useTheme } from '@/components/layout/theme-provider';
import { SESSION_EXPIRED_EVENT, apiRequest } from '@/lib/api-client';
import { cn } from '@/lib/utils';
import { useWorkspace } from '@/lib/workspace-context';

const NAV_ITEMS = [
  { href: '/', label: 'Overview', icon: LayoutDashboard },
  { href: '/traces', label: 'Traces', icon: Activity },
  { href: '/api-keys', label: 'API Keys', icon: KeyRound },
  { href: '/settings', label: 'Settings', icon: Settings },
  { href: '/docs', label: 'Documentation', icon: BookOpen },
];

const OPS_ITEMS = [
  { href: '/operations/status', label: 'Project Status', icon: Gauge },
  { href: '/operations/jobs', label: 'Background Jobs', icon: Cpu },
  { href: '/operations/audit-logs', label: 'Audit Logs', icon: ShieldCheck },
];

const QUALITY_ITEMS = [
  { href: '/evaluations', label: 'Evaluations', icon: ClipboardCheck },
  { href: '/datasets', label: 'Datasets', icon: Database },
  { href: '/experiments', label: 'Experiments', icon: FlaskConical },
  { href: '/prompts', label: 'Prompts', icon: ScrollText },
];

const SAFETY_ITEMS = [
  { href: '/guardrails', label: 'Guardrails', icon: ShieldAlert },
  { href: '/alerts', label: 'Alerts', icon: BellRing },
];

function buildBreadcrumbs(pathname: string): { label: string; href?: string }[] {
  if (pathname === '/') return [{ label: 'Overview' }];
  if (pathname === '/onboarding') return [{ label: 'Onboarding' }];
  if (pathname === '/traces') return [{ label: 'Traces' }];
  if (pathname.startsWith('/traces/')) {
    const id = pathname.slice('/traces/'.length);
    return [{ label: 'Traces', href: '/traces' }, { label: id.slice(0, 12) + '…' }];
  }
  if (pathname === '/operations/status') return [{ label: 'Operations' }, { label: 'Project Status' }];
  if (pathname === '/operations/jobs') return [{ label: 'Operations' }, { label: 'Background Jobs' }];
  if (pathname === '/operations/audit-logs') return [{ label: 'Operations' }, { label: 'Audit Logs' }];
  if (pathname === '/evaluations') return [{ label: 'Quality' }, { label: 'Evaluations' }];
  if (pathname === '/datasets') return [{ label: 'Quality' }, { label: 'Datasets' }];
  if (pathname === '/experiments') return [{ label: 'Quality' }, { label: 'Experiments' }];
  if (pathname === '/prompts') return [{ label: 'Quality' }, { label: 'Prompts' }];
  if (pathname === '/guardrails') return [{ label: 'Safety' }, { label: 'Guardrails' }];
  if (pathname === '/alerts') return [{ label: 'Safety' }, { label: 'Alerts' }];
  if (pathname === '/api-keys') return [{ label: 'API Keys' }];
  if (pathname === '/settings') return [{ label: 'Settings' }];
  if (pathname === '/docs') return [{ label: 'Documentation' }];
  return [{ label: 'Workspace' }];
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
  const [signingOut, setSigningOut] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);

  useEffect(() => {
    const onExpired = () => {
      setSessionExpired(true);
      router.replace('/login?expired=1');
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, [router]);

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

  const breadcrumbs = buildBreadcrumbs(pathname);

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between">
      <div>
        <div className="flex h-14 items-center justify-between border-b px-4">
          <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-primary text-xs font-bold text-primary-foreground">
              AR
            </span>
            <span className="text-sm">Agent Reliability</span>
          </Link>
          <button
            type="button"
            className="rounded-md p-1 text-muted-foreground hover:bg-accent lg:hidden"
            onClick={() => setMobileNavOpen(false)}
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 border-b p-3">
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
              <EnvironmentBadge environment={activeProject.environment} />
            </div>
          ) : null}
        </div>

        <nav className="space-y-1 p-3" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => {
            const active =
              item.href === '/'
                ? pathname === '/'
                : pathname === item.href || pathname.startsWith(`${item.href}/`);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileNavOpen(false)}
                className={cn(
                  'flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors',
                  active
                    ? 'bg-accent text-foreground'
                    : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                )}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {item.label}
              </Link>
            );
          })}
          <Link
            href="/onboarding"
            onClick={() => setMobileNavOpen(false)}
            className={cn(
              'mt-2 flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors',
              pathname === '/onboarding'
                ? 'bg-accent text-foreground'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
            )}
          >
            <Rocket className="h-4 w-4 shrink-0" />
            Onboarding Guide
          </Link>

          <div className="pt-3">
            <p className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              Operations
            </p>
            {OPS_ITEMS.map((item) => {
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setMobileNavOpen(false)}
                  className={cn(
                    'flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors',
                    active
                      ? 'bg-accent text-foreground'
                      : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {item.label}
                </Link>
              );
            })}
          </div>

          {[
            { label: 'Quality', items: QUALITY_ITEMS },
            { label: 'Safety', items: SAFETY_ITEMS },
          ].map((section) => (
            <div key={section.label} className="pt-3">
              <p className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {section.label}
              </p>
              {section.items.map((item) => {
                const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setMobileNavOpen(false)}
                    className={cn(
                      'flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors',
                      active
                        ? 'bg-accent text-foreground'
                        : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                    )}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    {item.label}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
      </div>

      <div className="border-t p-3 space-y-2.5">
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
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="flex-1 justify-start"
            onClick={toggleTheme}
            aria-label="Toggle color theme"
          >
            {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {theme === 'dark' ? 'Light' : 'Dark'}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleSignOut}
            disabled={signingOut}
            aria-label="Sign out"
          >
            <LogOut className="h-3.5 w-3.5" />
            Sign out
          </Button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside className="hidden w-60 shrink-0 border-r bg-card lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileNavOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside className="relative z-50 w-64 bg-card shadow-xl">{sidebarContent}</aside>
        </div>
      ) : null}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between border-b bg-card px-4">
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
                  <span className="hidden truncate text-muted-foreground sm:inline">
                    {activeOrg.name}
                  </span>
                  <ChevronRight className="hidden h-3.5 w-3.5 text-muted-foreground sm:inline" />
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
            {activeProject ? <EnvironmentBadge environment={activeProject.environment} /> : null}
          </div>
        </header>

        {sessionExpired ? (
          <div className="border-b bg-destructive/10 px-4 py-2 text-xs text-destructive">
            Your session expired. Redirecting to sign in…
          </div>
        ) : null}

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 md:p-6">{children}</main>
      </div>
    </div>
  );
}
