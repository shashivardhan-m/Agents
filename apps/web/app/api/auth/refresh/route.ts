import { NextRequest, NextResponse } from 'next/server';
import {
  REFRESH_COOKIE,
  clearAuthCookies,
  isSecureRequest,
  refreshWithBackend,
  setAuthCookies,
  verifyCsrf,
} from '@/lib/bff';

export async function POST(req: NextRequest) {
  if (!verifyCsrf(req)) {
    return NextResponse.json({ detail: 'Invalid CSRF token' }, { status: 403 });
  }

  const refreshToken = req.cookies.get(REFRESH_COOKIE)?.value;
  if (!refreshToken) {
    return NextResponse.json({ detail: 'Refresh session not found' }, { status: 401 });
  }

  const rotated = await refreshWithBackend(refreshToken);
  if (!rotated) {
    const out = NextResponse.json({ detail: 'Session expired or revoked' }, { status: 401 });
    clearAuthCookies(out, isSecureRequest(req));
    return out;
  }

  const out = NextResponse.json({ refreshed: true }, { status: 200 });
  setAuthCookies(
    out,
    rotated.access_token,
    rotated.expires_in,
    isSecureRequest(req),
    rotated.refresh_token,
    rotated.refresh_expires_in,
  );
  return out;
}
