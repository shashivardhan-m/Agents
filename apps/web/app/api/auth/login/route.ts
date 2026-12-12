import { NextRequest, NextResponse } from 'next/server';
import {
  getBackendBaseUrl,
  isSecureRequest,
  safeErrorMessage,
  setAuthCookies,
} from '@/lib/bff';

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const email = typeof body?.email === 'string' ? body.email.trim() : '';
    const password = typeof body?.password === 'string' ? body.password : '';

    if (!email || !password) {
      return NextResponse.json(
        { detail: 'Email and password are required' },
        { status: 400 },
      );
    }

    const backend = getBackendBaseUrl();
    const form = new URLSearchParams();
    form.set('username', email);
    form.set('password', password);

    const loginRes = await fetch(`${backend}/api/v1/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: form.toString(),
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });

    const loginData = await loginRes.json().catch(() => null);
    if (!loginRes.ok || !loginData?.access_token) {
      return NextResponse.json(
        { detail: safeErrorMessage(loginData, 'Incorrect email or password') },
        { status: loginRes.status >= 400 ? loginRes.status : 401 },
      );
    }

    const meRes = await fetch(`${backend}/api/v1/auth/me`, {
      headers: { Authorization: `Bearer ${loginData.access_token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });
    const user = await meRes.json().catch(() => null);
    if (!meRes.ok || !user) {
      return NextResponse.json(
        { detail: 'Failed to retrieve authenticated user profile' },
        { status: 502 },
      );
    }

    const res = NextResponse.json({ user }, { status: 200 });
    setAuthCookies(
      res,
      loginData.access_token,
      Number(loginData.expires_in ?? 900),
      isSecureRequest(req),
      loginData.refresh_token ?? null,
      Number(loginData.refresh_expires_in ?? 7 * 86400),
    );
    return res;
  } catch {
    return NextResponse.json(
      { detail: 'Authentication service unavailable' },
      { status: 503 },
    );
  }
}
