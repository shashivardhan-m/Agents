# Security Policy

## Reporting a Vulnerability

We take the security of the Agent Reliability Platform seriously. If you discover a security vulnerability, please report it responsibly.

**Please do NOT report security vulnerabilities through GitHub issues.**

### How to Report

Email: security@agent-reliability.dev

Or use GitHub's private vulnerability reporting feature:
1. Go to the repository's Security tab
2. Click "Report a vulnerability"
3. Fill out the form

### What to Include

- Description of the vulnerability
- Steps to reproduce
- Potential impact
- Any proof of concept exploit
- Affected versions

### Response Timeline

- Initial response: Within 48 hours
- Assessment: Within 7 days
- Patch release: As soon as possible, typically within 30 days

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.2.x | ✅ |
| 0.1.x | Maintenance only |

## Implemented Security Controls

### Authentication & Session Lifecycle
- Passwords hashed with Argon2id
- Short-lived PyJWT access tokens (`15` minutes, signed HS256, carrying `sid` + `jti`) paired with opaque rotating refresh tokens (`7` days) stored solely as SHA-256 hashes in PostgreSQL `user_sessions`
- Refresh token rotation with `SELECT ... FOR UPDATE` race protection and replay family revocation
- Distributed revocation cache (`arp:revoked_sid:<sid>` in Redis) backed by authoritative PostgreSQL session records
- Account deactivation immediately revokes all active user sessions
- API key authentication (`arp_...`) uses public 8-character prefix lookup + constant-time SHA-256 hash verification (`hashlib.sha256` + `secrets.compare_digest`); raw plaintext secrets are revealed once on creation/rotation only

### Browser BFF & Proxy Security
- `HttpOnly`, `SameSite=Lax` cookies (`arp_session`, `arp_refresh`, `arp_csrf`) hold all session credentials server-side (`localStorage` is never used for tokens)
- Double-submit CSRF enforcement (`X-CSRF-Token`) on state-changing BFF requests
- Explicit method + regex route allowlist in Next.js `/api/proxy/[...path]`: blocks path traversal (`..`, encoded slashes/dots), blocks `/v1/auth/*`, `/v1/traces*`, and `/v1/system/metrics`, and enforces `1 MiB` request body size limit (`413`) and upstream timeouts (`504`)

### Tenant Isolation, Rate Limiting & Resource Protection
- Multi-tenant organization and project RBAC enforced server-side with explicit project scoping and OWNER privilege-escalation protection on membership endpoints
- Redis Lua sliding-window distributed rate limiting across 10 route policies using non-secret derived subjects; fail-closed on auth/admin mutations when Redis is unreachable, fail-open on ingestion while reporting degraded readiness
- Configurable ingestion limits (`2 MiB` body cap, `100` traces/batch, `500` spans/trace, `256` span depth, attribute count/byte caps, metadata nesting depth, string length, and concurrency semaphore)
- Non-trusting `--no-proxy-headers` default unless explicit `TRUSTED_PROXY_IPS` CIDRs match in production behind TLS termination
- Append-only security & administrative `audit_logs` with recursive credential/secret redaction and tenant-scoped read access (`OWNER`/`ADMIN`)

### Production Startup Validation & Infrastructure
- `APP_ENV=production` refuses startup if `SECRET_KEY` is weak/default, `DEBUG=true`, `COOKIE_SECURE=false`, `ALLOWED_ORIGINS` allows wildcards or plaintext `http://`, or default PostgreSQL passwords remain in use
- PostgreSQL and Redis bind to `127.0.0.1` only in local development and stay internal-only on private Docker networks in `docker-compose.prod.yml`
- Non-root containers (`USER arp` in API/worker/dispatcher/beat/migrate, non-root `nextjs` in web)
- Optional `METRICS_TOKEN` protection on `/api/v1/system/metrics`
- Security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store`)

## Security Scans & Known Limitations

- **Dependency, Container & Secret Scans (Verified Locally 2026-12-14)**:
  - `npm audit --audit-level=high` on `apps/web` (`next@16.5.1`, `zod@4.6.7`): `0` vulnerabilities reported (`exit 0`).
  - `pip-audit --local` in Python 3.13 (`PyJWT 2.15.1` replacing `python-jose`/`ecdsa`): `0` known PyPI vulnerabilities reported (`agent-reliability-platform-api 0.1.0` and `agent-reliability-sdk 0.1.0` local packages skipped as unpublished).
  - `aquasec/trivy:latest image --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1`:
    - `agent-reliability-web:latest` (`alpine 3.23.4`): `0` OS/Node HIGH or CRITICAL vulnerabilities (`exit 0`).
    - `agent-reliability-api:latest` (`debian 13.8`): `0` OS/Python HIGH or CRITICAL vulnerabilities (`exit 0`). Multi-stage runtime build excludes `[dev,test]` packages and removes `pip`/`setuptools`/`ensurepip` (eliminating `pip/_vendor/bom.cdx.json`'s `setuptools@70.3.0` SBOM entry for `CVE-2025-47273`).
    - `agent-reliability-worker:latest` (`debian 13.8`): `0` OS/Python HIGH or CRITICAL vulnerabilities (`exit 0`).
  - `aquasec/trivy:latest fs --severity CRITICAL,HIGH .`: `0` HIGH or CRITICAL vulnerabilities (`exit 0`).
  - `zricethezav/gitleaks:latest detect --no-git` on the extracted 272-file clean source archive: `30` non-secret fixture/CI/doc `generic-api-key` matches across test/doc files, `0` real credentials.
- **Scanner & Scope Limitations**:
  - Password reset / email verification flows and TLS termination certificates are not included in-app (deploy behind HTTPS reverse proxy in production; see [docs/operations/session-security.md](docs/operations/session-security.md)).

## Contact

For security concerns, contact: security@agent-reliability.dev
