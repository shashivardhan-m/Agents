export class ApiError extends Error {
  status: number;
  requestId?: string;

  constructor(message: string, status: number, requestId?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.requestId = requestId;
  }
}

export const SESSION_EXPIRED_EVENT = 'arp:session-expired';

function getCookieValue(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const prefix = `${name}=`;
  const parts = document.cookie.split(';');
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  let detail = `Request failed (${res.status})`;
  let requestId: string | undefined;
  try {
    const data = await res.json();
    if (data && typeof data === 'object') {
      if (typeof data.request_id === 'string') {
        requestId = data.request_id;
      }
      if (typeof data.detail === 'string' && data.detail.trim()) {
        detail = data.detail;
      } else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        detail = String(data.detail[0].msg);
      }
    }
  } catch {
    // Non-JSON error body
  }
  return new ApiError(detail, res.status, requestId);
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit & { skipSessionRedirect?: boolean } = {},
): Promise<T> {
  const { skipSessionRedirect, headers, ...rest } = options;
  const method = (rest.method ?? 'GET').toUpperCase();

  const mergedHeaders = new Headers(headers);
  if (!mergedHeaders.has('Content-Type') && rest.body && typeof rest.body === 'string') {
    mergedHeaders.set('Content-Type', 'application/json');
  }

  if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
    const csrf = getCookieValue('arp_csrf');
    if (csrf) {
      mergedHeaders.set('X-CSRF-Token', csrf);
    }
  }

  let res: Response;
  try {
    res = await fetch(path, {
      credentials: 'same-origin',
      headers: mergedHeaders,
      ...rest,
    });
  } catch {
    throw new ApiError('Network error while contacting server. Please retry.', 0);
  }

  if (res.status === 401 && !skipSessionRedirect && typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(SESSION_EXPIRED_EVENT));
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  if (!text) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}

export function proxyPath(v1Path: string): string {
  const normalized = v1Path.startsWith('/') ? v1Path.slice(1) : v1Path;
  return `/api/proxy/v1/${normalized}`;
}
