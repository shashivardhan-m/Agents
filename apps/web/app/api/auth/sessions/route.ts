import { NextRequest, NextResponse } from 'next/server';
import {
  SESSION_COOKIE,
  clearAuthCookies,
  getBackendBaseUrl,
  isSecureRequest,
  verifyCsrf,
} from '@/lib/bff';

export async function GET(req: NextRequest) {
  const token = req.cookies.get(SESSION_COOKIE)?.value;
  if (!token) {
    return NextResponse.json({ detail: 'Authentication required' }, { status: 401 });
  }
  try {
    const upstream = await fetch(`${getBackendBaseUrl()}/api/v1/auth/sessions`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });
    const text = await upstream.text();
    const res = new NextResponse(text, {
      status: upstream.status,
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
    });
    if (upstream.status === 401) {
      clearAuthCookies(res, isSecureRequest(req));
    }
    return res;
  } catch {
    return NextResponse.json({ detail: 'Session service unavailable' }, { status: 503 });
  }
}

export async function DELETE(req: NextRequest) {
  if (!verifyCsrf(req)) {
    return NextResponse.json({ detail: 'Invalid CSRF token' }, { status: 403 });
  }
  const token = req.cookies.get(SESSION_COOKIE)?.value;
  if (!token) {
    return NextResponse.json({ detail: 'Authentication required' }, { status: 401 });
  }
  const sessionId = req.nextUrl.searchParams.get('session_id');
  const backend = getBackendBaseUrl();
  try {
    if (sessionId) {
      if (!/^[0-9a-f-]{36}$/i.test(sessionId)) {
        return NextResponse.json({ detail: 'Invalid session ID' }, { status: 400 });
      }
      const upstream = await fetch(`${backend}/api/v1/auth/sessions/${sessionId}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store',
        signal: AbortSignal.timeout(10_000),
      });
      if (upstream.status === 204) {
        return new NextResponse(null, { status: 204 });
      }
      const text = await upstream.text();
      return new NextResponse(text, {
        status: upstream.status,
        headers: { 'Content-Type': 'application/json; charset=utf-8' },
      });
    }

    const upstream = await fetch(`${backend}/api/v1/auth/logout-all`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });
    const text = await upstream.text();
    const res = new NextResponse(text, {
      status: upstream.status,
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
    });
    clearAuthCookies(res, isSecureRequest(req));
    return res;
  } catch {
    return NextResponse.json({ detail: 'Session service unavailable' }, { status: 503 });
  }
}
