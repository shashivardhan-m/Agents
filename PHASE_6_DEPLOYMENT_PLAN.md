# Phase 6 Deployment Plan & Acceptance Gates

**Baseline Commit**: `882e371ff6470cd10869a7c924c831c83df3ed3c` (CI run `49480746396`: 7/7 passed)
**Deployment Scope**: Single-region AWS EC2 (`us-east-1`) + Caddy HTTPS reverse proxy + Production Docker Compose (`docker-compose.production.yml`) + OIDC Staging Workflow + AES-256 Encrypted PostgreSQL Backups

---

## 1. Environment Separation & Audit Summary (Section 6.1)

| Control Area | Development (`docker-compose.yml`) | Production (`docker-compose.production.yml`) |
|---|---|---|
| TLS / Edge Proxy | Direct HTTP `:3000` / `:8000` | Caddy `2.9.1-alpine` on `80/443`, HSTS, CSP, `X-Frame-Options: DENY`, `max_size 5MB`, `-Server`, streaming `flush_interval -1` |
| Secrets | `.env.example` local convenience values | Mandatory env assertions (`:?`) + `STRICT_PRODUCTION_SECRETS=true` (enforces `SECRET_KEY`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD >= 12 chars`, `METRICS_TOKEN >= 16 chars`, HTTPS non-localhost `ALLOWED_ORIGINS`) |
| DB & Redis Ports | Bound to `127.0.0.1:5432` / `6379` | Zero published host ports (`arp_internal` private bridge network only) |
| Worker Pools | Single combined Celery worker | Split `worker-ops` (minimal image, `-Q ops,celery`) and `worker-neural` (PyTorch/DeBERTa, `-Q neural`, writable `hf_cache`, `ALLOW_LEXICAL_FALLBACK_ON_NEURAL=false`) |
| Monitoring Access | Prometheus `9090` / Grafana `3000` local | Caddy blocks `/metrics` & `/api/v1/system/metrics` externally (`403`); Prometheus scrapes via Bearer `METRICS_TOKEN`; Grafana binds `127.0.0.1:3001` only for SSM port-forwarding |
| Public Registration / Demo | Open local registration | Configurable `ALLOW_PUBLIC_REGISTRATION=false` + `X-Invite-Code` header gate; `DEMO_RESTRICTED_MODE=true` caps demo eval/budget and blocks external paid LLM providers |
| Logging | Console renderer | Structured `JSONRenderer` (`JSON_LOGS=true`), `json-file` log rotation (`10m` x 5 files), sanitized redaction |

---

## 2. Phase 6 Defect Register (`ARP-P6-*`)

| ID | Severity | Component | Problem & Root Cause | Fix & Regression Coverage | Status |
|---|---|---|---|---|---|
| `ARP-P6-001` | `P1` | `apps/api/app/services/evaluation.py` (`input_from_trace` / `payload` / `dataset_item`) | Passing list-valued `"context": [...]` in trace attributes stored a `list` inside `EvalInput.context_text`, raising `AttributeError: 'list' object has no attribute 'strip'` during worker evaluation | Added `_normalize_context_fields()` to coerce list-valued `context` attributes cleanly into `contexts`; verified in `test_input_from_trace_coerces_list_context_safely` and live `worker-neural` run | **RESOLVED** |
| `ARP-P6-002` | `P1` | `infrastructure/docker/worker/Dockerfile` (`hf_cache` volume) | Named Docker volume `/app/.cache/huggingface` defaulted to `root:root` ownership, causing `PermissionError` for non-root `arp` (`uid 1000`) when downloading DeBERTa on first run | Pre-created `/app/.cache/huggingface` owned by `arp:arp` in `worker/Dockerfile`; verified clean non-root DeBERTa execution in `6_x_local_prod_validation.json` | **RESOLVED** |
| `ARP-P6-003` | `P2` | `docker-compose.production.yml` (`grafana` networking) | `grafana` attached solely to `internal: true` network prevented host `127.0.0.1:3001` port binding for SSM tunnels (`Connection refused`) | Attached `grafana` to `arp_edge` while keeping host bind strictly `127.0.0.1:${GRAFANA_PORT:-3001}:3000`; verified `/api/health` on loopback | **RESOLVED** |
| `ARP-P6-004` | `P1` | `.env.production.example`, `.gitleaksignore` (CI Run `49524488856`) | Gitleaks `generic-api-key` failed CI security job on high-entropy uppercase template placeholder string in commit `769c53b` (`.env.production.example` line 15; verified non-credential dummy template) | Replaced uppercase placeholders with documented low-entropy `changeme-*` values, added single-fingerprint exception in `.gitleaksignore` for historical commit `769c53b` line 15 only, verified `0` leaks over both `882e371..HEAD` and `9f49455..HEAD` | **RESOLVED** |

---

## 3. Approval Boundaries & Current Blockers Before Live Cloud Launch

No paid AWS infrastructure, domains, or external LLM charges have been incurred. Explicit user approval is required before:
1. Running `terraform apply` in [infrastructure/terraform/](infrastructure/terraform/) (estimated ~$136–$166/month on `t3.xlarge`, see [CLOUD_COST_ESTIMATE.md](CLOUD_COST_ESTIMATE.md)).
2. Assigning a domain / Route 53 DNS zone for public Let's Encrypt HTTPS certificates.
3. Supplying live paid LLM provider credentials for [LIVE_PROVIDER_VALIDATION_REPORT.md](LIVE_PROVIDER_VALIDATION_REPORT.md).
4. Opening unrestricted public registration (`ALLOW_PUBLIC_REGISTRATION=true`) after cloud security/load validation.

---

## 4. Phase 6 Acceptance Gates (Section 6.17)

| # | Gate | Status | Evidence & Notes |
|---:|---|---|---|
| 1 | Production configuration audited | `VERIFIED_RUNTIME` | `STRICT_PRODUCTION_SECRETS=true`, missing compose/API secrets rejected (`6_x_local_prod_validation.json`) |
| 2 | Infrastructure definitions validated | `VERIFIED_STATIC` | `terraform fmt -check`, `init -backend=false`, `validate` clean (`infrastructure/terraform/`) |
| 3 | Cloud costs reviewed and approved | `BLOCKED` | Cost analysis documented in [CLOUD_COST_ESTIMATE.md](CLOUD_COST_ESTIMATE.md); awaiting user approval before `terraform apply` |
| 4 | Production Docker images verified | `VERIFIED_RUNTIME` | `arp-api`, `arp-worker-ops`, `arp-worker-neural`, `arp-web` built, run non-root (`1000`/`1001`), verified live |
| 5 | Secure secret management verified | `VERIFIED_RUNTIME` | AWS SSM/Secrets Manager workflow documented; startup failure verified when mandatory prod secrets absent |
| 6 | HTTPS verified | `VERIFIED_RUNTIME` | Local Caddy `2.9.1` TLS verified on `:40443` with HSTS/CSP/headers; public ACME Let's Encrypt pending domain + cloud deploy (`PARTIAL` for public DNS cert) |
| 7 | Private database and Redis networking verified | `VERIFIED_RUNTIME` | Zero published host ports (`PublishedPort=0`), `arp_internal` isolation verified in `docker compose ps` |
| 8 | Authentication and tenant isolation verified | `VERIFIED_RUNTIME` | `403` registration invite gate, API key auth over HTTPS, demo restrictions, plus Phase 5 `20/20` integration/security tests |
| 9 | Security findings reviewed and mitigated | `VERIFIED_RUNTIME` | `0` fixed HIGH/CRITICAL Trivy CVEs; all 47 upstream Debian 13 CVEs audited (`trivy_cve_audit.json`), `0` pip/npm vulns, `0` Gitleaks hits on Phase 6 changes |
| 10 | Deployment workflow verified | `VERIFIED_STATIC` | `.github/workflows/deploy-staging.yml` YAML-validated (manual approval `environment: staging`, OIDC, immutable `sha-` tags); awaiting cloud target to execute remotely |
| 11 | Rollback verified | `VERIFIED_STATIC` | Rollback workflow path (`action=rollback`, `target_tag`) & migration safety procedure documented; live EC2 rollback awaits staging |
| 12 | Monitoring operational | `VERIFIED_RUNTIME` | Prometheus `v3.2.1` authenticated target `health=up`, 8 alert rules loaded, Grafana `11.5.2` `database=ok` on `127.0.0.1` |
| 13 | Operational alerts verified | `VERIFIED_RUNTIME` | 8 Prometheus operational alert rules loaded and evaluated locally; S3 backup webhook hook scripted (`backup_encrypted_postgres.sh`) |
| 14 | Automated backups verified | `VERIFIED_RUNTIME` | `scripts/backup_encrypted_postgres.sh` generated verified AES-256-CBC PBKDF2 `.dump.enc` (`94,960` bytes, `0.301s`, `.sha256` checksum); S3 upload ready when `BACKUP_S3_BUCKET` set |
| 15 | Backup restoration verified | `VERIFIED_RUNTIME` | `scripts/restore_encrypted_postgres.sh` restored all 19 core tables into disposable DB (`0` row mismatch, `4.59s` measured RTO) |
| 16 | Genuine external LLM execution verified or deferred | `BLOCKED_DEFERRED` | Zero external API keys supplied; demo workspaces actively block paid external providers (`403`) |
| 17 | Complete staging user journey verified | `BLOCKED` | Local production Compose journey `VERIFIED_RUNTIME`; AWS cloud staging deployment awaiting `terraform apply` approval |
| 18 | External SDK connectivity verified | `BLOCKED` | Local HTTPS SDK/trace ingestion verified against Caddy TLS; external-to-AWS connectivity awaits staging deployment |
| 19 | Thirty-minute sustained load test completed | `NOT_STARTED` | Deferred to authorized cloud staging environment (`6.12`) after provisioning |
| 20 | Cloud failure recovery verified | `NOT_STARTED` | Deferred to authorized cloud staging environment (`6.13`) after provisioning |
| 21 | Demo environment isolated | `VERIFIED_RUNTIME` | `DEMO_RESTRICTED_MODE=true` blocks external paid providers (`403`) and caps budgets/items on demo workspaces |
| 22 | Abuse and spending controls verified | `VERIFIED_RUNTIME` | Registration invite gate (`403`), Redis rate limiters, Caddy `5MB` body limit, and demo budget caps verified live |
| 23 | Independent developer feedback obtained or pending | `NOT_STARTED` | Structured usability guide published in [DEVELOPER_ONBOARDING_REPORT.md](DEVELOPER_ONBOARDING_REPORT.md); uninvolved developer session pending |
| 24 | Documentation reproducible | `VERIFIED_STATIC` | All 14 Phase 6 documents added/updated cleanly with portable relative links (`0` `file:///` links) |
| 25 | All seven remote CI jobs pass | `NOT_STARTED` | Awaiting commit, push approval, and remote CI confirmation on final Phase 6 commit |
| 26 | No unresolved P0/P1 release blockers | `VERIFIED_RUNTIME` | `ARP-P6-001` & `ARP-P6-002` resolved with regression tests; zero unresolved P0/P1 code defects |
| 27 | Public deployment readiness assessed | `PARTIAL` | Locally hardened and verified; blocked on explicit cloud provisioning approval, domain/TLS, cloud soak/failure tests, and external human onboarding |
