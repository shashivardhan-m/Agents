# Phase 6 Release & Cloud Deployment Readiness Checklist

- [x] **6.1** Production configuration audited & strict secret checks (`STRICT_PRODUCTION_SECRETS`, `REDIS_PASSWORD`, `METRICS_TOKEN`, non-localhost HTTPS `ALLOWED_ORIGINS`) enforced
- [x] **6.2** AWS single-region Terraform VPC/EC2/EBS/IAM/SSM/S3/CloudWatch/Route53 definitions validated statically (`terraform validate` clean)
- [~] **6.3–6.5** `docker-compose.production.yml`, Caddy HTTPS proxy (`HSTS`, `CSP`, `X-Frame-Options`, `max_size 5MB`, `/metrics` 403 block), private DB/Redis, split `worker-ops`/`worker-neural`, and AES-256 encrypted backups verified **locally**; AWS live cloud provisioning awaits user cost approval
- [x] **6.6** All 47 unfixed Debian 13 OS CVEs audited per-CVE + `python:3.13-slim-bookworm` evaluated (`21 fixed / 36 unfiltered` vs `0 fixed` on Trixie); `pip-audit` (`0`), `npm audit` (`0`), Trivy fixed (`0`), Gitleaks on Phase 6 diff (`0`)
- [x] **6.7** `.github/workflows/deploy-staging.yml` added with OIDC AWS auth, Trivy gate, immutable `sha-*` tags, manual `staging` Environment approval, and rollback path (7 existing CI jobs preserved)
- [x] **6.8–6.9** Authenticated Prometheus + 8 platform alert rules, Grafana Phase 6 dashboard, and AES-256 encrypted backup + 19-table disposable restore (`4.59s` measured RTO, `0` data loss) verified live
- [~] **6.10** External live LLM provider validation (`BLOCKED_DEFERRED`: no paid API keys configured; demo paid provider calls blocked with `403`)
- [ ] **6.11–6.13** Live AWS EC2 staging deploy (`terraform apply`), 30-minute cloud sustained load, & cloud failure injection (**STOPPED AT APPROVAL BOUNDARY**)
- [x] **6.14** `ALLOW_PUBLIC_REGISTRATION=false` invite gate & `DEMO_RESTRICTED_MODE=true` paid-provider/budget limits verified live
- [~] **6.15** Independent external developer usability testing guide written (`PENDING` uninvolved human feedback)
- [x] **6.16–6.17** All 14 Phase 6 documents written with portable relative links (`0` `file:///` links) and 27 acceptance gates tracked
- [ ] **6.18** Commit changes, obtain approval before pushing / before any `terraform apply` or paid resource creation, verify 7/7 remote CI jobs
