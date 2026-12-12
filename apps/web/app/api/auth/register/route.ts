import { NextRequest, NextResponse } from 'next/server';
import { getBackendBaseUrl, safeErrorMessage } from '@/lib/bff';

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const backend = getBackendBaseUrl();
    const upstream = await fetch(`${backend}/api/v1/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: body?.email,
        password: body?.password,
        name: body?.name || undefined,
      }),
      cache: 'no-store',
    });

    const data = await upstream.json().catch(() => null);
    if (!upstream.ok) {
      return NextResponse.json(
        { detail: safeErrorMessage(data, 'Registration failed') },
        { status: upstream.status },
      );
    }
    return NextResponse.json(data, { status: 201 });
  } catch {
    return NextResponse.json(
      { detail: 'Authentication service unavailable' },
      { status: 503 },
    );
  }
}
