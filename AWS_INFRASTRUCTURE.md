# AWS Infrastructure Architecture (`infrastructure/terraform/`)

**Target Architecture**: Single-region AWS EC2 deployment (`us-east-1`), avoiding unnecessary Kubernetes/EKS, ECS clusters, or managed RDS/ElastiCache overhead for the initial public demonstration & staging phase.
**Provisioning Status**: `VERIFIED_STATIC` (`terraform fmt`, `init -backend=false`, `validate` passed with `0` warnings/errors). `terraform apply` has **NOT** been executed pending explicit user cost approval.

---

## 1. Resource Topology

Defined in [`infrastructure/terraform/main.tf`](infrastructure/terraform/main.tf) and [`infrastructure/terraform/variables.tf`](infrastructure/terraform/variables.tf):

1. **Networking**:
   - Single VPC (`10.42.0.0/16`) + public subnet (`10.42.1.0/24`) + Internet Gateway + Elastic IPv4.
   - Strict edge Security Group (`arp-<env>-host-sg`): allows ONLY HTTP (`80` for ACME/HTTPS redirect) and HTTPS (`443`) from configurable `allowed_https_cidrs` (`[]` default until explicit operator allowlist or public go-live approval), plus optional `allowed_ssh_cidrs` (`[]` default; SSH disabled in favor of AWS Systems Manager). PostgreSQL (`5432`), Redis (`6379`), FastAPI (`8000`), Prometheus (`9090`), and Grafana (`3001`) remain completely blocked from public ingress.
2. **Compute & Storage**:
   - Ubuntu 24.04 LTS AMI (`ami` resolved dynamically from Canonical `099720109477`), IMDSv2 enforced (`http_tokens = "required"`).
   - Encrypted `gp3` root EBS (`80 GB`: OS, Docker images, HuggingFace model cache).
   - Encrypted `gp3` secondary EBS volume (`50 GB` mounted at `/var/lib/arp-data` for PostgreSQL, Redis AOF, Prometheus TSDB, Grafana, and staging backup staging dir).
3. **IAM, Secrets & Backups**:
   - Instance profile with `AmazonSSMManagedInstanceCore` (zero static SSH keys needed) and least-privilege inline policy scoped strictly to `/arp/<env>/*` SSM parameters, `arp/<env>/*` Secrets Manager entries, the encrypted S3 backup bucket (`AES256`, versioning enabled, public access blocked, `35d` lifecycle expiration), and `/arp/<env>/docker` CloudWatch Log Group (`30d` retention).
   - CloudWatch alarm (`arp-<env>-status-check-failed`) triggers after 2 failed 1-minute EC2 status checks.
   - Optional Route 53 A record (`enable_route53_dns = false` by default).

---

## 2. Instance Sizing Evaluation

Based on observed container memory consumption from Phase 5 (`5_14_load_and_otlp_pg.json`) and Phase 6 production Compose resource caps:
- PostgreSQL (`up to 2 GB`, `shared_buffers=512MB`) + Redis (`up to 768 MB`, `--maxmemory 512mb`) + FastAPI `uvicorn` (`2 workers`, `1 GB`) + `worker-ops` (`1 GB`) + `worker-neural` (`PyTorch + DeBERTa`, `up to 4 GB` RSS peak under batched inference) + `dispatcher` (`512 MB`) + `beat` (`256 MB`) + `web` (`768 MB`) + `caddy` (`256 MB`) + `prometheus` (`512 MB`) + `grafana` (`512 MB`).
- Steady-state memory sits around `4.5–6.0 GiB`, spiking toward `~8–9 GiB` during concurrent neural NLI batch evaluation + dashboard load + PostgreSQL checkpoints.

| Instance Type | Spec | On-Demand Rate (`us-east-1`) | Fit Assessment |
|---|---|---:|---|
| `c6i.xlarge` | 4 vCPU / 8 GiB RAM | `$0.1700/hr` (`~$124.10/mo`) | **Risk of OOM under neural NLI concurrency** unless swap or lower DB/worker caps are used; acceptable only for lightweight non-neural API demos. |
| **`t3.xlarge` (Recommended)** | **4 vCPU / 16 GiB RAM** | **`$0.1664/hr` (`~$121.47/mo`)** | **Optimal staging/demo value**: cheaper than `c6i.xlarge` while providing `16 GiB` RAM for DeBERTa neural worker + PostgreSQL + full monitoring stack without OOM pressure. |
| `c6i.2xlarge` | 8 vCPU / 16 GiB RAM | `$0.3400/hr` (`~$248.20/mo`) | **Sustained high-load / CPU NLI target**: dedicated sustained compute (`c6i`, zero CPU credit burst exhaustion) with 8 vCPUs for higher concurrent ingestion and batched DeBERTa throughput. |
