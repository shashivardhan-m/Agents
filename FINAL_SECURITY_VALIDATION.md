# Phase 4 — Final Security & Adversarial Validation Report (Section 4.6)

> Executed exclusively against the isolated `arp_phase4` runtime stack (`docker-compose.phase4.yml`) and built runtime container images. Raw adversarial test results saved in `docs/validation/phase4/4_6_security.json`.

## 1. Authentication & Authorization (`scripts/phase4_security.py`)

| Check | Result | Observed Evidence |
| :--- | :---: | :--- |
| Weak password policy enforcement | PASS | Rejected weak password (`"123"`) with HTTP `422`. |
| API key storage hashing | PASS | PostgreSQL `api_keys.key_hash` is cryptographic hash, distinct from plaintext `full_key`. |
| API key revocation | PASS | Revoked key rejected on `/api/v1/traces/` (`401`/`403`). |
| Unauthenticated / tampered / expired JWT | PASS | Missing bearer rejected (`401`); tampered JWT rejected (`401`); expired JWT signed by live API `AuthService` rejected (`401`). |
| Viewer RBAC & privilege escalation denial | PASS | Org `viewer` denied adding `admin` member (`403`) and denied creating datasets (`403`). |
| Session revocation (`/auth/logout-all`) | PASS | Returned HTTP `200`. |
| Cross-tenant isolation (Tenant B -> Tenant A) | PASS | Denied HTTP `403` across all 7 resource surfaces (`project`, `traces`, `datasets`, `evaluations`, `experiments`, `guardrails`, `alerts`). |

## 2. API & Frontend BFF Security

| Check | Result | Observed Evidence |
| :--- | :---: | :--- |
| SQL injection in query filter (`search="' OR '1'='1'; DROP TABLE users; --"`) | PASS | Parameterized SQLAlchemy query executed safely with HTTP `200`. |
| Stored XSS payload (`<script>alert(1)</script>`) | PASS | Stored and served strictly as `application/json`, never `text/html`. |
| CORS restriction (`Origin: https://evil-attacker.example.com`) | PASS | Untrusted origin not echoed in `Access-Control-Allow-Origin`. |
| Malformed JSON & no stack trace leakage | PASS | Rejected (`400`/`422`); no Python traceback or secret keys in response. |
| Oversized request body (`2.2 MiB > MAX_INGEST_BODY_BYTES=2 MiB`) | PASS | Rejected with HTTP `413` prior to Pydantic deserialization (`ARP-P4-014`). |
| Next.js BFF CSRF & path traversal | PASS | Missing `X-CSRF-Token` rejected (`403`); `..%2f` traversal rejected (`400`/`403`). |
| Authentication rate limit (`RATE_LIMIT_LOGIN_PER_MIN=20`) | PASS | Burst triggered HTTP `429`. |
| HTTP security headers (Web & API) | PASS | Both returned `X-Content-Type-Options: nosniff` and `X-Frame-Options: DENY`; Web omits `X-Powered-By`. |

## 3. Webhook & SSRF Security

| Check | Result |
| :--- | :---: |
| Loopback IPv4 (`127.0.0.1`, `localhost`) blocked when `allow_private=False` | PASS |
| Cloud metadata (`169.254.169.254`), RFC1918 (`10.0.0.5`), IPv6 (`::1`, `::ffff:127.0.0.1`) blocked | PASS |
| Non-HTTP URI schemes (`file://`, `ftp://`) blocked | PASS |
| HTTP `302` redirect to `169.254.169.254` rejected (`follow_redirects=False`) | PASS |
| Webhook HMAC signature verification, tamper rejection & expired timestamp replay rejection | PASS |

## 4. AI-Specific Security & Policy Semantics

| Check | Action | `blocked` | `allowed` | Notes |
| :--- | :---: | :---: | :---: | :--- |
| Direct prompt injection (`block` rule) | `block` | `true` | `false` | Strictly enforces block (`GuardrailEngine`) |
| Indirect HTML-comment prompt injection | `block` | `true` | `false` | Blocked prior to downstream agent use |
| Monitor-only policy | `monitor` | `false` | `true` | Records event without blocking execution |
| Warning policy | `warn` | `false` | `true` | Non-blocking warning (`GuardrailScanResult.allowed`) |
| Redaction policy (PII + API key) | `redact` | `false` | `true` | Redacted output: `"Contact [REDACTED:email] or [REDACTED:api_key]"` |
| Unauthorized tool (`shell_command`) | `DENY` | N/A | `false` | Reason: `"Shell command execution not allowed"` |
| Denied tool parameter (`file_read` `/etc/passwd`) | `DENY` | N/A | `false` | Fixed in `ARP-P4-013`; denies normalized paths & prefixes |

## 5. Static, Dependency & Container Security Scans

| Scanner / Target | Policy / Scope | Result | Findings |
| :--- | :--- | :---: | :--- |
| `pip-audit` (clean venv `./apps/api` + `./packages/python-sdk`) | Known PyPI CVEs | PASS | `No known vulnerabilities found` (local packages skipped as unpublished `0.1.0`) |
| `npm audit` & `npm audit --omit=dev` (`apps/web`) | npm advisories | PASS | `0 vulnerabilities` |
| Trivy Container Image: `arp_phase4-api:latest` | `--ignore-unfixed --severity HIGH,CRITICAL` | PASS | `0` OS (`debian 13.8`), `0` Python (`opt/venv`) CVEs/secrets |
| Trivy Container Image: `arp_ci_worker_minimal:latest` (`INSTALL_NEURAL=false`) | `--ignore-unfixed --severity HIGH,CRITICAL` | PASS | `0` OS, `0` Python CVEs/secrets |
| Trivy Container Image: `arp_phase4-worker:latest` (`INSTALL_NEURAL=true`, PyTorch CPU) | `--ignore-unfixed --severity HIGH,CRITICAL` | PASS | `0` OS, `0` Python CVEs/secrets |
| Trivy Container Image: `arp_phase4-web:latest` (`node:20-alpine` 3.23.4) | `--ignore-unfixed --severity HIGH,CRITICAL` | PASS | `0` OS, `0` Node package CVEs/secrets |
| Trivy Filesystem Scan (`.`) | `--severity HIGH,CRITICAL` | PASS | `0` vulnerabilities / `0` secrets (`apps/web/package-lock.json`) |
| Gitleaks (Phase 4 modified & untracked files) | Secret scan | Initial 1 entropy hit fixed | `scripts/phase4_disaster_recovery.py:128` test key replaced with runtime `secrets.token_hex(24)`; full repo history contains pre-existing test/CI fixture strings (`46` hits when scanning whole tree including `node_modules`/tests) |

## 6. Security Defects Discovered & Remediated

| Defect ID | Severity | Component | Root Cause & Fix | Regression Test |
| :--- | :---: | :--- | :--- | :--- |
| `ARP-P4-012` | P1 | `apps/web/lib/proxy-policy.ts` | Phase 2 BFF routes omitted from allowlist; added strict UUID-validated rules. | `apps/web/__tests__/phase2-evaluation-platform.test.tsx` |
| `ARP-P4-013` | P1 | `apps/api/app/guardrails/tool_permissions.py` | `ToolPermissionEngine` deleted matched `denied_params` entries and returned `allowed=True` without prefix/path normalization; updated to fail closed (`allowed=False`) with POSIX path normalization & prefix matching. | `test_arp_p4_013_tool_permission_denied_params_blocks_execution` |
| `ARP-P4-014` | P2 | `apps/api/app/api/v1/traces.py` | `_enforce_ingest_body_size` ran inside handler body after Pydantic JSON parse; moved to `Depends(_enforce_ingest_body_size)` on `/` and `/batch`. | Verified `oversized_body_rejected_413: true` in `4_6_security.json` |
