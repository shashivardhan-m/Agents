import crypto from 'node:crypto';
import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';
import { CSRF_COOKIE, REFRESH_COOKIE, SESSION_COOKIE } from './constants';

export { CSRF_COOKIE, REFRESH_COOKIE, SESSION_COOKIE };

export function getBackendBaseUrl(): string {
  return (
    process.env.INTERNAL_API_URL ||
    process.env.NEXT_PUBLIC_API_URL?.replace(/\/api\/v1\/?$/, '') ||
    'http://localhost:8000'
  ).replace(/\/$/, '');
}

export function isSecureRequest(req: NextRequest): boolean {
  if (process.env.COOKIE_SECURE === 'true') return true;
  if (process.env.COOKIE_SECURE === 'false') return false;
  if (process.env.TRUST_PROXY === 'true') {
    const proto = req.headers.get('x-forwarded-proto');
    if (proto) {
      return proto.split(',')[0].trim().toLowerCase() === 'https';
    }
  }
  return req.nextUrl.protocol === 'https:';
}

export function setAuthCookies(
  response: NextResponse,
  token: string,
  expiresInSeconds: number,
  secure: boolean,
  refreshToken?: string | null,
  refreshExpiresInSeconds?: number,
): void {
  const csrfToken = crypto.randomBytes(24).toString('hex');
  const accessAge = expiresInSeconds > 0 ? expiresInSeconds : 900;
  const refreshAge = refreshExpiresInSeconds && refreshExpiresInSeconds > 0 ? refreshExpiresInSeconds : 7 * 86400;

  response.cookies.set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: 'lax',
    secure,
    path: '/',
    maxAge: accessAge,
  });
  if (refreshToken) {
    response.cookies.set(REFRESH_COOKIE, refreshToken, {
      httpOnly: true,
      sameSite: 'lax',
      secure,
      path: '/',
      maxAge: refreshAge,
    });
  }
  response.cookies.set(CSRF_COOKIE, csrfToken, {
    httpOnly: false,
    sameSite: 'lax',
    secure,
    path: '/',
    maxAge: refreshToken ? refreshAge : accessAge,
  });
}

export function clearAuthCookies(response: NextResponse, secure: boolean): void {
  response.cookies.set(SESSION_COOKIE, '', {
    httpOnly: true,
    sameSite: 'lax',
    secure,
    path: '/',
    maxAge: 0,
  });
  response.cookies.set(REFRESH_COOKIE, '', {
    httpOnly: true,
    sameSite: 'lax',
    secure,
    path: '/',
    maxAge: 0,
  });
  response.cookies.set(CSRF_COOKIE, '', {
    httpOnly: false,
    sameSite: 'lax',
    secure,
    path: '/',
    maxAge: 0,
  });
}

export function verifyCsrf(req: NextRequest): boolean {
  const method = req.method.toUpperCase();
  if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') {
    return true;
  }
  const cookieToken = req.cookies.get(CSRF_COOKIE)?.value;
  const headerToken = req.headers.get('x-csrf-token');
  if (!cookieToken || !headerToken) {
    return false;
  }
  const a = Buffer.from(cookieToken, 'utf8');
  const b = Buffer.from(headerToken, 'utf8');
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

export async function getServerSessionToken(): Promise<string | null> {
  const store = await cookies();
  return store.get(SESSION_COOKIE)?.value ?? null;
}

export async function refreshWithBackend(refreshToken: string): Promise<{
  access_token: string;
  refresh_token: string;
  expires_in: number;
  refresh_expires_in: number;
} | null> {
  const backend = getBackendBaseUrl();
  try {
    const res = await fetch(`${backend}/api/v1/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });
    if (!res.ok) {
      return null;
    }
    const data = await res.json().catch(() => null);
    if (!data?.access_token || !data?.refresh_token) {
      return null;
    }
    return data;
  } catch {
    return null;
  }
}

export function safeErrorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (first && typeof first === 'object' && 'msg' in first) {
        return String((first as { msg: unknown }).msg);
      }
    }
  }
  return fallback;
}
