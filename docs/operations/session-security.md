# Session Security & BFF Architecture

## Design & Trade-Offs

ARP combines **short-lived signed JWT access tokens** (`15 minutes`, `jti`, `sid`, `type="access"`) with **server-managed opaque rotating refresh tokens** persisted in `user_sessions` (SHA-256 hashed via `hash_refresh_token` — plaintext refresh tokens are never stored).

- **Why hybrid JWT + `user_sessions`**: Avoids storing full session payloads in client JS, keeps stateless fast signature checks, enables immediate revocation via `user_sessions.revoked_at` + Redis `arp:revoked_sid:<sid>` cache, and preserves clean multi-worker concurrency via PostgreSQL `SELECT ... FOR UPDATE`.
- **Trade-off**: Access token verification checks Redis revocation cache (`revoked_sid:<sid>`) and `user_sessions` in PostgreSQL to ensure revoked/deactivated sessions fail immediately rather than waiting 15 minutes for JWT expiry.

## Lifecycle & Protections

1. **Refresh Rotation & Reuse Detection**: Each `POST /api/v1/auth/refresh` locks the row (`FOR UPDATE`), verifies the active hash, rotates `refresh_token_hash` -> `previous_refresh_token_hash`, and mints fresh tokens. Presenting a previously rotated refresh token triggers `session.reuse_detected` audit logging and revokes the entire `token_family_id`.
2. **Account Deactivation & Logout**: `POST /api/v1/auth/logout`, `logout-all`, `DELETE /auth/sessions/{id}`, and `deactivate` set `revoked_at`, propagate `arp:revoked_sid:<sid>` to Redis, and invalidate subsequent API access immediately.
3. **Browser BFF (`apps/web`)**:
   - Stores `arp_session` (access JWT) and `arp_refresh` (opaque refresh token) strictly in `HttpOnly`, `SameSite=Lax` cookies (`Secure=true` in production).
   - Enforces double-submit CSRF (`arp_csrf` cookie matched timing-safely against `X-CSRF-Token`).
   - Transparently refreshes expired access tokens once inside `/api/auth/session` and `/api/proxy/[...path]`.
   - Enforces explicit method + UUID route allowlist (`apps/web/lib/proxy-policy.ts`), 1 MiB body limit, 15s upstream timeout, and manual redirect rejection.
4. **TLS Termination Requirement**: Production deployments MUST terminate HTTPS at a trusted reverse proxy listed in `TRUSTED_PROXY_IPS` with `COOKIE_SECURE=true` and `TRUST_PROXY=true`.
