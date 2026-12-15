# Staging & Production-Compose Validation Report (Phase 6 — Section 6.11)

**Local Production Stack Status (`docker-compose.production.yml`)**: `VERIFIED_RUNTIME` ([`docs/validation/phase6/6_x_local_prod_validation.json`](docs/validation/phase6/6_x_local_prod_validation.json))
**AWS Cloud Staging Status (`terraform apply`)**: `BLOCKED` (Provisioning awaits explicit user cost & architecture approval; **`$0.00` spent**)

---

## 1. Runtime Verification Completed on Local Production Stack (`arp_p6_prod`)

Executed via [`scripts/phase6_local_prod_verify.py`](scripts/phase6_local_prod_verify.py) against the built production containers:
- **Fail-Fast Secret Enforcement**: Confirmed `docker compose -f docker-compose.production.yml config --quiet` fails when required env variables are missing (`missing_compose_secrets_rejected: true`), and `arp-api:prod-local` fails startup cleanly when `STRICT_PRODUCTION_SECRETS=true` lacks `REDIS_PASSWORD`/`METRICS_TOKEN` (`missing_api_strict_secrets_rejected: true`).
- **Non-Root Container Execution**: `arp-api` (`1000`), `arp-worker-ops` (`1000`), `arp-worker-neural` (`1000`), `arp-web` (`1001`).
- **Caddy HTTPS Edge & Security Headers**: `/ready` served HTTP `200` over TLS with `postgres=up`, `redis=up`, `migrations=head`, `worker=up`, `dispatcher=up`; headers verified (`Strict-Transport-Security`, `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy`, hidden `Server`). External `/api/v1/system/metrics` returned `403`.
- **Private Data Network**: `postgres`, `redis`, and `prometheus` published zero host ports (`private_db_redis_verified: true`).
- **Registration Gate & Demo Safeguard**: Uninvited `POST /api/v1/auth/register` blocked (`403`); valid `X-Invite-Code` registered (`201`). Paid external provider experiment on `"Demo Sandbox Project"` blocked (`403`).
- **Split Neural Worker Pool**: Trace ingested over HTTPS (`ce5ec4c6-7833-4b10-bde7-bf2987d6d227`) and evaluated asynchronously by `worker-neural` (`-Q neural`) using pinned `cross-encoder/nli-deberta-v3-small@fa2804872c3b4bd748f38c0185cc85775361e735` (`split_worker_queued_eval_status: "succeeded"`).
- **Prometheus + Grafana + Encrypted Backup/Restore**: Prometheus scraped API cleanly with Bearer `METRICS_TOKEN` (`prometheus_target_up: true`, `8` alert rules loaded); Grafana `11.5.2` reported `database=ok` on `127.0.0.1:43001`; AES-256-CBC PBKDF2 encrypted dump (`94,960` bytes) restored into disposable DB (`0` row mismatch across 19 tables in `4.59 s`).

---

## 2. Pending AWS Cloud Staging Steps (Post-Approval)

Once approved by the user:
1. Run `terraform init && terraform plan && terraform apply` in [`infrastructure/terraform/`](infrastructure/terraform/).
2. Configure `/opt/arp/.env.production` via AWS SSM Parameter Store & DNS A record.
3. Run `.github/workflows/deploy-staging.yml` with GitHub `staging` Environment approval.
4. Execute Stage 6.11 external SDK-over-HTTPS smoke test, 6.12 30-minute sustained cloud load benchmark, and 6.13 EC2 reboot/service failure injection.
