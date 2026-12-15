# Cloud Cost Estimate — `us-east-1` vs `ap-south-1` (Mumbai)

**Basis**: Current published AWS On-Demand Linux rates (`730 hours = 30 days / 1 month`). **AWS Free Tier is NOT assumed.**
**Actual Spend Incurred So Far**: **`$0.00`** (awaiting explicit approval before `terraform apply`).

> [!IMPORTANT]
> **AWS Budget Alerts Do Not Cap Spending**: Terraform provisions `aws_budgets_budget` (80% actual & 100% forecasted email notifications when `budget_alert_email` is set). **AWS Budgets ONLY send alerts — they do NOT automatically stop EC2 instances, block API requests, or halt charges.** You must run `terraform destroy` or stop EC2 explicitly to stop compute charges.

---

## 1. Region & Smaller-Instance Comparison (`30-Day Monthly Rate`)

| Resource / Item | Northern Virginia (`us-east-1`) — **Recommended** | Mumbai (`ap-south-1`) | Notes |
|---|---|---|---|
| **Recommended: `t3.xlarge`** (`4 vCPU / 16 GiB RAM`) | `$0.1664/hr` (`$121.47/mo`) | `~$0.169/hr` (`~$123.37/mo`, range `$0.166–0.172/hr`) | **Recommended for staging + 30-min load + DeBERTa neural NLI**: `16 GiB` avoids OOM and CPU credit risk is lower than 2-vCPU tiers. |
| **Smaller Option: `t3.large`** (`2 vCPU / 8 GiB RAM`) | `~$0.0832/hr` (`~$60.74/mo`) | `~$0.085/hr` (`~$62.05/mo`, range `$0.083–0.086/hr`) | **Borderline for neural worker**: Base stack (`~2.0–2.4 GiB`) + DeBERTa peak (`~1.5–2.2 GiB`) + Postgres/cache working set approaches `6–8 GiB`; requires `--concurrency=1`, tightened `mem_limit`, swap file, and throttles under 2-vCPU sustained load. |
| **Compute-Optimized: `c6i.xlarge`** (`4 vCPU / 8 GiB RAM`) | `$0.1700/hr` (`$124.10/mo`) | `~$0.175/hr` (`~$127.75/mo`) | Costs **more** than `t3.xlarge` while having half the RAM (`8 GiB` vs `16 GiB`). |
| **Sustained NLI: `c6i.2xlarge`** (`8 vCPU / 16 GiB RAM`) | `$0.3400/hr` (`$248.20/mo`) | `~$0.350/hr` (`~$255.50/mo`) | Dedicated non-burstable 8 vCPUs for heavy CPU NLI load. |
| **Encrypted EBS `gp3` (`130 GB`: 80 GB root + 50 GB data)** | `$0.08/GB-mo` (`$10.40/mo`) | `~$0.0912/GB-mo` (`~$11.86/mo`) | Baseline `3,000 IOPS` & `125 MB/s` included. |
| **Public IPv4 / Elastic IP** | `$0.005/hr` (`$3.65/mo`) | `$0.005/hr` (`$3.65/mo`) | AWS charges all public IPv4 addresses uniformly. |
| **KMS Key (`backups`) + S3 (`25 GB`)** | `$1.00/mo` KMS + `$0.58/mo` S3 = `$1.58/mo` | `$1.00/mo` KMS + `$0.63/mo` S3 = `$1.63/mo` | Customer-managed KMS key required to clear Trivy `AWS-0132`. |
| **CloudWatch Logs + VPC Flow Logs + Alarm** | `~$3.25/mo` (~5 GB logs + flow logs + 1 alarm) | `~$3.50/mo` | Includes `/arp/<env>/docker` (`30d`) & `/arp/<env>/vpc-flow-logs` (`7d`). |
| **Data Transfer Out (Internet)** | `$0.00` (first `100 GB/mo` free, then `$0.09/GB`) | `$0.00` (first `100 GB/mo` free, then `~$0.109/GB`) | Light staging/demo (`<50 GB/mo`) fits inside free outbound allowance. |
| **External LLM API Usage** | `$0.00` unless approved (or user-capped `<$2`) | `$0.00` unless approved | Demo workspaces actively block paid external providers. |

---

## 2. Duration Breakdown — Recommended `t3.xlarge` (`4 vCPU / 16 GiB`, `us-east-1`)

*(Pro-rated compute + IPv4 hourly billing (`$0.1714/hr` combined) plus fixed/pro-rated EBS `gp3` (`$0.0142/hr`), KMS/S3 (`$0.0022/hr`), and CloudWatch (`$0.0045/hr`) = `~$0.1923/hr` total ~`~$4.61/day` running continuously.)*

| Window | Hours | `us-east-1` Recommended (`t3.xlarge`) | `ap-south-1` Mumbai (`t3.xlarge`) | Smaller `us-east-1` (`t3.large`, tight 8 GiB) |
|---|---:|---:|---:|---:|
| **24 Hours** (1 day staging sprint) | `24 h` | **`~$4.62`** | `~$4.70` | `~$2.62` |
| **72 Hours** (3-day test + soak + teardown) | `72 h` | **`~$13.85`** | `~$14.10` | `~$7.86` |
| **7 Days** (1-week developer evaluation) | `168 h` | **`~$32.31`** | `~$32.90` | `~$18.33` |
| **30 Days** (full 730-hr month) | `730 h` | **`~$140.35`** (`~$141` w/ Route 53) | `~$144.01` | `~$79.62` |

**Recommendation**: Use **`us-east-1`** on **`t3.xlarge` (`4 vCPU / 16 GiB RAM`)** for a temporary **72-hour staging window (`~$13.85`)** or **7-day developer window (`~$32.31`)**, plus an optional `<= $2.00` capped external LLM smoke test, then run `terraform destroy` cleanly to terminate all charges. Use `ap-south-1` (`~$14.10` / 72h) only if lower browser latency from India outweighs the ~2.5% regional cost premium.
