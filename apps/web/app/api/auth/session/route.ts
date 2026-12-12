import { NextRequest, NextResponse } from 'next/server';
import {
  REFRESH_COOKIE,
  SESSION_COOKIE,
  clearAuthCookies,
  getBackendBaseUrl,
  isSecureRequest,
  refreshWithBackend,
  setAuthCookies,
} from '@/lib/bff';

export async function GET(req: NextRequest) {
  let token = req.cookies.get(SESSION_COOKIE)?.value ?? null;
  const refreshToken = req.cookies.get(REFRESH_COOKIE)?.value ?? null;
  let refreshedTokens: Awaited<ReturnType<typeof refreshWithBackend>> = null;
  const backend = getBackendBaseUrl();

  if (!token && refreshToken) {
    refreshedTokens = await refreshWithBackend(refreshToken);
    token = refreshedTokens?.access_token ?? null;
  }

  if (!token) {
    const out = NextResponse.json({ detail: 'Not authenticated' }, { status: 401 });
    if (refreshToken) {
      clearAuthCookies(out, isSecureRequest(req));
    }
    return out;
  }

  try {
    let res = await fetch(`${backend}/api/v1/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });

    if (res.status === 401 && refreshToken && !refreshedTokens) {
      refreshedTokens = await refreshWithBackend(refreshToken);
      if (refreshedTokens) {
        res = await fetch(`${backend}/api/v1/auth/me`, {
          headers: { Authorization: `Bearer ${refreshedTokens.access_token}` },
          cache: 'no-store',
          signal: AbortSignal.timeout(10_000),
        });
      }
    }

    if (!res.ok) {
      const out = NextResponse.json({ detail: 'Session expired' }, { status: 401 });
      clearAuthCookies(out, isSecureRequest(req));
      return out;
    }

    const user = await res.json();
    const out = NextResponse.json({ user }, { status: 200 });
    if (refreshedTokens) {
      setAuthCookies(
        out,
        refreshedTokens.access_token,
        refreshedTokens.expires_in,
        isSecureRequest(req),
        refreshedTokens.refresh_token,
        refreshedTokens.refresh_expires_in,
      );
    }
    return out;
  } catch {
    return NextResponse.json(
      { detail: 'Authentication service unavailable' },
      { status: 503 },
    );
  }
}
