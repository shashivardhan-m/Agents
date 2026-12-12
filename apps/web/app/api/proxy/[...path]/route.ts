import crypto from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';
import {
  REFRESH_COOKIE,
  SESSION_COOKIE,
  clearAuthCookies,
  getBackendBaseUrl,
  isSecureRequest,
  refreshWithBackend,
  setAuthCookies,
  verifyCsrf,
} from '@/lib/bff';
import {
  MAX_PROXY_BODY_BYTES,
  UPSTREAM_TIMEOUT_MS,
  validateProxyRequest,
} from '@/lib/proxy-policy';

function getOrCreateRequestId(req: NextRequest): string {
  const incoming = req.headers.get('x-request-id');
  if (incoming && /^[A-Za-z0-9._:-]{8,128}$/.test(incoming)) {
    return incoming;
  }
  return crypto.randomUUID();
}

function withSecurityHeaders(res: NextResponse, requestId: string): NextResponse {
  res.headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, private');
  res.headers.set('Pragma', 'no-cache');
  res.headers.set('X-Content-Type-Options', 'nosniff');
  res.headers.set('X-Request-ID', requestId);
  return res;
}

async function readBoundedBody(
  req: NextRequest,
  maxBytes: number,
): Promise<{ body?: Uint8Array; tooLarge: boolean }> {
  const contentLengthHeader = req.headers.get('content-length');
  if (contentLengthHeader) {
    const declared = Number(contentLengthHeader);
    if (Number.isFinite(declared) && declared > maxBytes) {
      return { tooLarge: true };
    }
  }

  if (!req.body) {
    return { tooLarge: false };
  }

  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (!value) continue;
    total += value.byteLength;
    if (total > maxBytes) {
      await reader.cancel().catch(() => {});
      return { tooLarge: true };
    }
    chunks.push(value);
  }

  if (total === 0) {
    return { tooLarge: false };
  }

  const merged = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { body: merged, tooLarge: false };
}

async function forward(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const requestId = getOrCreateRequestId(req);

  if (!verifyCsrf(req)) {
    return withSecurityHeaders(
      NextResponse.json({ detail: 'Invalid CSRF token', request_id: requestId }, { status: 403 }),
      requestId,
    );
  }

  let token: string | null = req.cookies.get(SESSION_COOKIE)?.value ?? null;
  const refreshToken = req.cookies.get(REFRESH_COOKIE)?.value ?? null;
  let refreshedTokens: Awaited<ReturnType<typeof refreshWithBackend>> = null;

  if (!token && refreshToken) {
    refreshedTokens = await refreshWithBackend(refreshToken);
    token = refreshedTokens?.access_token ?? null;
  }

  if (!token) {
    const out = withSecurityHeaders(
      NextResponse.json(
        { detail: 'Authentication required', request_id: requestId },
        { status: 401 },
      ),
      requestId,
    );
    if (refreshToken) {
      clearAuthCookies(out, isSecureRequest(req));
    }
    return out;
  }

  const { path } = await context.params;
  const method = req.method.toUpperCase();
  const decision = validateProxyRequest(path, method, req.nextUrl.pathname);
  if (!decision.allowed) {
    return withSecurityHeaders(
      NextResponse.json(
        { detail: decision.reason, request_id: requestId },
        { status: decision.status },
      ),
      requestId,
    );
  }

  let bodyBytes: Uint8Array | undefined;
  if (method !== 'GET' && method !== 'HEAD' && method !== 'DELETE') {
    const readResult = await readBoundedBody(req, MAX_PROXY_BODY_BYTES);
    if (readResult.tooLarge) {
      return withSecurityHeaders(
        NextResponse.json(
          { detail: 'Request payload exceeds maximum allowed size', request_id: requestId },
          { status: 413 },
        ),
        requestId,
      );
    }
    bodyBytes = readResult.body;
  }

  const backend = getBackendBaseUrl();
  const targetUrl = `${backend}/api/${decision.normalizedPath}${req.nextUrl.search}`;

  const headers = new Headers();
  headers.set('Authorization', `Bearer ${token}`);
  headers.set('X-Request-ID', requestId);
  const contentType = req.headers.get('content-type');
  if (contentType && bodyBytes) {
    headers.set('Content-Type', contentType);
  }

  try {
    let upstream = await fetch(targetUrl, {
      method,
      headers,
      body: bodyBytes ? Buffer.from(bodyBytes) : undefined,
      cache: 'no-store',
      redirect: 'manual',
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });

    if (upstream.status === 401 && refreshToken && !refreshedTokens) {
      refreshedTokens = await refreshWithBackend(refreshToken);
      if (refreshedTokens) {
        headers.set('Authorization', `Bearer ${refreshedTokens.access_token}`);
        upstream = await fetch(targetUrl, {
          method,
          headers,
          body: bodyBytes ? Buffer.from(bodyBytes) : undefined,
          cache: 'no-store',
          redirect: 'manual',
          signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
        });
      }
    }

    if (upstream.status >= 300 && upstream.status < 400) {
      return withSecurityHeaders(
        NextResponse.json(
          { detail: 'Unexpected upstream redirect rejected', request_id: requestId },
          { status: 502 },
        ),
        requestId,
      );
    }

    if (upstream.status === 204) {
      const noContent = withSecurityHeaders(new NextResponse(null, { status: 204 }), requestId);
      if (refreshedTokens) {
        setAuthCookies(
          noContent,
          refreshedTokens.access_token,
          refreshedTokens.expires_in,
          isSecureRequest(req),
          refreshedTokens.refresh_token,
          refreshedTokens.refresh_expires_in,
        );
      }
      return noContent;
    }

    const rawText = await upstream.text();
    const outHeaders = new Headers();
    const upstreamType = upstream.headers.get('content-type') || 'application/json';
    const safeType = upstreamType.includes('application/json')
      ? 'application/json; charset=utf-8'
      : 'text/plain; charset=utf-8';
    outHeaders.set('Content-Type', safeType);

    const upstreamReqId = upstream.headers.get('x-request-id') || requestId;
    const retryAfter = upstream.headers.get('retry-after');
    if (retryAfter) {
      outHeaders.set('Retry-After', retryAfter);
    }

    const res = new NextResponse(rawText, {
      status: upstream.status,
      headers: outHeaders,
    });
    withSecurityHeaders(res, upstreamReqId);

    if (upstream.status === 401) {
      clearAuthCookies(res, isSecureRequest(req));
    } else if (refreshedTokens) {
      setAuthCookies(
        res,
        refreshedTokens.access_token,
        refreshedTokens.expires_in,
        isSecureRequest(req),
        refreshedTokens.refresh_token,
        refreshedTokens.refresh_expires_in,
      );
    }

    return res;
  } catch (err) {
    const isTimeout =
      err instanceof Error && (err.name === 'TimeoutError' || err.name === 'AbortError');
    return withSecurityHeaders(
      NextResponse.json(
        {
          detail: isTimeout ? 'Backend request timed out' : 'Backend API is unreachable',
          request_id: requestId,
        },
        { status: isTimeout ? 504 : 503 },
      ),
      requestId,
    );
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const PUT = forward;
export const DELETE = forward;
