# AWS Infrastructure Architecture (`infrastructure/terraform/`)

**Target Architecture**: Single-region AWS EC2 deployment (`us-east-1` recommended, or `ap-south-1` Mumbai), avoiding unnecessary Kubernetes/EKS, ECS clusters, or managed RDS/ElastiCache overhead for the initial public demonstration & staging phase.
**Provisioning Status**: `VERIFIED_STATIC` (`terraform fmt`, `init -backend=false`, `validate` passed with `0` warnings/errors, and `trivy config` passed with **`0` misconfigurations**). `terraform apply` has **NOT** been executed pending explicit user cost approval.

---

## 1. Resource Topology

Defined in [`infrastructure/terraform/main.tf`](infrastructure/terraform/main.tf), [`variables.tf`](infrastructure/terraform/variables.tf), [`outputs.tf`](infrastructure/terraform/outputs.tf), and [`backend.tf.example`](infrastructure/terraform/backend.tf.example):

1. **Networking & Flow Visibility**:
   - Single VPC (`10.42.0.0/16`) + public subnet (`10.42.1.0/24`) + Internet Gateway + Elastic IPv4 + VPC Flow Logs (`aws_flow_log.vpc` -> `/arp/<env>/vpc-flow-logs`, 7d retention).
   - Strict edge Security Group (`arp-<env>-host-sg`): allows ONLY HTTP (`80`) and HTTPS (`443`) from configurable `allowed_https_cidrs` (`[]` default until explicit operator allowlist or public go-live approval), plus optional `allowed_ssh_cidrs` (`[]` default; SSH disabled in favor of AWS SSM). Egress is restricted to TCP `443`, `80`, and DNS `53` only. PostgreSQL (`5432`), Redis (`6379`), FastAPI (`8000`), Prometheus (`9090`), and Grafana (`3001`) remain private inside Docker `arp_internal`.
2. **Compute & Storage**:
   - Ubuntu 24.04 LTS AMI (`099720109477`), `ebs_optimized = true`, detailed CloudWatch monitoring (`monitoring = true`), IMDSv2 enforced (`http_tokens = "required"`).
   - Encrypted `gp3` root EBS (`80 GB`) + encrypted `gp3` secondary EBS (`50 GB` at `/var/lib/arp-data`).
3. **IAM, OIDC, KMS Backups & Cost Alerts**:
   - EC2 IAM profile with `AmazonSSMManagedInstanceCore` and least-privilege access to `/arp/<env>/*` SSM/Secrets, the backup S3 bucket + customer-managed rotating KMS key (`aws_kms_key.backups`, `AWS-0132` resolved), TLS-only bucket policy denying `aws:SecureTransport=false`, and CloudWatch log streams.
   - Optional scoped GitHub Actions OIDC IAM role (`enable_github_oidc_role`) restricted strictly to `repo:shashivardhan-m/Agents:environment:staging`.
   - AWS CloudWatch `StatusCheckFailed` alarm and optional `aws_budgets_budget.monthly` notification rule (alerts only — does not auto-stop resources).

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
