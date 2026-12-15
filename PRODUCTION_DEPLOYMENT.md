# Production Deployment Runbook

**Compose Topology**: [`docker-compose.production.yml`](docker-compose.production.yml)
**Environment Template**: [`.env.production.example`](.env.production.example)
**Reverse Proxy**: [`infrastructure/caddy/Caddyfile`](infrastructure/caddy/Caddyfile)

---

## 1. Prerequisites

1. Provisioned single-region EC2 instance from [`infrastructure/terraform/`](infrastructure/terraform/) (minimum recommended: `t3.xlarge`, 4 vCPU / 16 GiB RAM, 80 GB encrypted root EBS + 50 GB encrypted `/var/lib/arp-data` volume).
2. AWS Systems Manager (SSM) Session Manager access (preferred) or scoped admin SSH.
3. Domain DNS A record pointing to the Elastic IP (`ARP_SITE_ADDRESS=https://your-domain.example.com`), allowing Caddy automatic ACME TLS issuance.

---

## 2. Pull Secrets & Prepare Environment File

Never commit `.env.production` or write secrets into Terraform outputs or git. Populate `/opt/arp/.env.production` from AWS Secrets Manager / SSM Parameter Store on the host (`chmod 0600`):

```bash
cp .env.production.example /opt/arp/.env.production
chmod 0600 /opt/arp/.env.production
# Inject secrets from AWS SSM Parameter Store (example):
aws ssm get-parameters-by-path \
  --path "/arp/staging/" \
  --with-decryption \
  --query "Parameters[*].[Name,Value]" --output text \
  | awk -F'\t' '{sub(".*/", "", $1); print $1"="$2}' >> /opt/arp/.env.production
```

Verify Compose rejects missing required keys and validates cleanly when populated:

```bash
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production config --quiet
```

---

## 3. Build / Pull, Migrate & Start Services

Note: `apps/web/Dockerfile` bakes `PUBLIC_API_URL` (`NEXT_PUBLIC_API_URL`) at build time; always pass `https://<your-domain>/api/v1` (never `localhost`).

```bash
# Build production images (or pull pre-scanned immutable sha-* tags via deploy-staging.yml)
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production build

# Start PostgreSQL & Redis and execute advisory-locked Alembic migrations
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production run --rm migrate

# Boot API, outbox dispatcher, split worker pools, Beat scheduler, Web, Caddy, Prometheus & Grafana
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production up -d --remove-orphans
```

### Pre-Warm Persistent HuggingFace Model Cache

`worker-neural` mounts persistent volume `hf_cache` at `/app/.cache/huggingface` (owned by non-root `uid 1000`). Pre-warm `cross-encoder/nli-deberta-v3-small@fa2804872c3b4bd748f38c0185cc85775361e735` right after initial deployment so Celery neural evaluation jobs never exceed the `240s` soft task limit waiting on cold hub downloads:

```bash
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production exec worker-neural \
  python -c "from app.evaluation.neural_nli import get_neural_nli_engine; get_neural_nli_engine()._ensure_loaded(); print('DeBERTa cache ready')"
```

---

## 4. Verification Checks After Deployment

```bash
# 1. Verify HTTPS readiness through Caddy
curl -fsS "https://${DOMAIN}/ready"

# 2. Verify external access to metrics is blocked (expects 403)
curl -s -o /dev/null -w "%{http_code}\n" "https://${DOMAIN}/api/v1/system/metrics"

# 3. Verify PostgreSQL and Redis publish zero host ports
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production ps

# 4. Access Grafana privately via AWS SSM port forwarding (never open port 3001 publicly)
aws ssm start-session --target "<INSTANCE_ID>" \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["3001"],"localPortNumber":["13001"]}'
```

---

## 5. Rollback & Teardown Procedures

### Application Rollback (Immutable Tags)

Trigger `.github/workflows/deploy-staging.yml` with `action=rollback` and `target_tag=sha-<previous_sha>` (requires `staging` Environment approval). See [DISASTER_RECOVERY_RUNBOOK.md](DISASTER_RECOVERY_RUNBOOK.md) before any schema change rollback.

### Full AWS & Stack Teardown (Stop All Charges)

```bash
# On host: stop containers (add -v ONLY if permanently deleting stateful volumes)
docker compose -f docker-compose.production.yml --env-file /opt/arp/.env.production down

# From workstation with AWS credentials (only if destroying cloud resources):
cd infrastructure/terraform
terraform destroy
```
