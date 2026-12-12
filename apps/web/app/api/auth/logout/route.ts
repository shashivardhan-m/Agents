import { NextRequest, NextResponse } from 'next/server';
import {
  REFRESH_COOKIE,
  SESSION_COOKIE,
  clearAuthCookies,
  getBackendBaseUrl,
  isSecureRequest,
  verifyCsrf,
} from '@/lib/bff';

export async function POST(req: NextRequest) {
  if (!verifyCsrf(req)) {
    return NextResponse.json({ detail: 'Invalid CSRF token' }, { status: 403 });
  }

  const accessToken = req.cookies.get(SESSION_COOKIE)?.value;
  const refreshToken = req.cookies.get(REFRESH_COOKIE)?.value;
  const backend = getBackendBaseUrl();

  if (accessToken || refreshToken) {
    try {
      await fetch(`${backend}/api/v1/auth/logout`, {
        method: 'POST',
        headers: {
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
          ...(refreshToken ? { 'Content-Type': 'application/json' } : {}),
        },
        body: refreshToken ? JSON.stringify({ refresh_token: refreshToken }) : undefined,
        cache: 'no-store',
        signal: AbortSignal.timeout(5_000),
      });
    } catch {
      // Clear local cookies even if upstream fails
    }
  }

  const res = NextResponse.json({ message: 'Logged out' }, { status: 200 });
  clearAuthCookies(res, isSecureRequest(req));
  return res;
}
