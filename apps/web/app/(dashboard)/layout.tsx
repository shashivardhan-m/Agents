import { redirect } from 'next/navigation';
import { DashboardShell } from '@/components/layout/dashboard-shell';
import { getBackendBaseUrl, getServerSessionToken } from '@/lib/bff';
import type { User } from '@/lib/types';
import { WorkspaceProvider } from '@/lib/workspace-context';

export const dynamic = 'force-dynamic';

async function fetchCurrentUser(): Promise<User | null> {
  const token = await getServerSessionToken();
  if (!token) return null;

  try {
    const res = await fetch(`${getBackendBaseUrl()}/api/v1/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
    });
    if (!res.ok) return null;
    return (await res.json()) as User;
  } catch {
    return null;
  }
}

export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const user = await fetchCurrentUser();
  if (!user) {
    redirect('/login');
  }

  return (
    <WorkspaceProvider initialUser={user}>
      <DashboardShell>{children}</DashboardShell>
    </WorkspaceProvider>
  );
}
