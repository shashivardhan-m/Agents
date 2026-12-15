# Cloud Cost Estimate (`us-east-1` On-Demand Baseline)

**Basis**: Current published AWS `us-east-1` On-Demand pricing (730 hours/month standard calculation). **AWS Free Tier is NOT assumed** (and does not cover `xlarge` EC2 instances or continuous 130 GB EBS volumes).
**Actual Spend Incurred So Far**: **`$0.00`** (no AWS resources provisioned; waiting on user approval).

---

## 1. Monthly Itemized Estimate (`t3.xlarge` Recommended Staging/Demo Profile)

| Cost Component | Specification | Unit Pricing (`us-east-1`) | Estimated Monthly Cost (USD) |
|---|---|---|---:|
| **EC2 Compute (`t3.xlarge`)** | 4 vCPU, 16 GiB RAM, Linux On-Demand, 730 hrs | `$0.1664 / hr` | `$121.47` |
| **Encrypted EBS Storage (`gp3`)** | 80 GB root + 50 GB data = 130 GB (`3,000 IOPS / 125 MB/s` baseline included) | `$0.08 / GB-mo` | `$10.40` |
| **Public IPv4 / Elastic IP** | 1 attached IPv4 address on EC2 instance (730 hrs) | `$0.005 / hr` | `$3.65` |
| **Off-Instance S3 Backups** | ~25 GB encrypted PostgreSQL daily dumps + versions (`AES256`) | `$0.023 / GB-mo` | `~$0.58` |
| **Outbound Data Transfer** | ~50 GB/mo UI/API egress (first 100 GB/mo outbound EC2 -> internet free in AWS; `$0.09/GB` thereafter) | `$0.00` (<100 GB/mo) – `$0.09/GB` | `$0.00` – `$4.50` |
| **CloudWatch Logs & Alarm** | ~5 GB/mo ingested logs (`$0.50/GB`), 30d storage (`$0.03/GB`), 1 standard alarm (`$0.10/mo`) | Published CloudWatch rates | `~$2.75` |
| **Route 53 DNS (Optional)** | 1 hosted zone + standard queries (`enable_route53_dns=true` only) | `$0.50 / zone-mo` + queries | `$0.00` (disabled) / `~$0.90` |
| **External LLM API Usage** | Only if authorized external provider keys are added (`DEMO_RESTRICTED_MODE` blocks paid keys on demos) | Provider-dependent | `$0.00` (deferred) |
| **Estimated Baseline Total** | Always-on 24/7 staging (`t3.xlarge`) | — | **`~$138.85 / month`** (`~$144` with DNS/egress buffer) |

---

## 2. Three-Tier Sizing Cost Comparison (Compute + 130 GB EBS + IPv4 + Backups/Logs)

| Profile | Spec | EC2 Monthly (`730h`) | Fixed Infra Total (EC2 + EBS + IPv4 + Backups/Logs) | Recommended Usage |
|---|---|---:|---:|---|
| **`c6i.xlarge`** | 4 vCPU / 8 GiB RAM | `$124.10` | `~$141.48 / mo` | Not recommended for neural workers due to 8 GiB RAM ceiling |
| **`t3.xlarge` (Default)** | **4 vCPU / 16 GiB RAM** | **`$121.47`** | **`~$138.85 / mo`** | **Staging, interactive demos, Phase 6 cloud verification** |
| **`c6i.2xlarge`** | 8 vCPU / 16 GiB RAM | `$248.20` | `~$265.58 / mo` | Sustained load testing (`6.12`) & higher concurrent NLI evaluations |

> **Cost-Control Option**: Stopping the EC2 instance overnight/between demos reduces monthly EC2 compute spend proportionally (e.g., 8 hrs/day = `~$40/mo` EC2 compute), leaving only `$14.05/mo` for EBS/IPv4/S3/logs, or running `terraform destroy` eliminates ongoing infrastructure costs completely.
