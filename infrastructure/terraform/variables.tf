variable "aws_region" {
  type        = string
  description = "Primary single-region AWS deployment target."
  default     = "us-east-1"
}

variable "environment" {
  type        = string
  description = "Deployment environment label (staging or production)."
  default     = "staging"

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be either staging or production."
  }
}

variable "name_prefix" {
  type        = string
  description = "Resource name prefix."
  default     = "arp"
}

variable "vpc_cidr" {
  type        = string
  description = "CIDR block for the single-region VPC."
  default     = "10.42.0.0/16"
}

variable "public_subnet_cidr" {
  type        = string
  description = "CIDR block for the public ingress subnet hosting the EC2 instance."
  default     = "10.42.1.0/24"
}

variable "instance_type" {
  type        = string
  description = "EC2 instance type. Default t3.xlarge (4 vCPU / 16 GiB RAM) balances neural NLI RAM and cost."
  default     = "t3.xlarge"
}

variable "root_volume_gb" {
  type        = number
  description = "Encrypted gp3 root volume size (OS, Docker engine, image layers, HuggingFace cache)."
  default     = 80
}

variable "data_volume_gb" {
  type        = number
  description = "Encrypted gp3 secondary EBS volume mounted at /var/lib/arp-data (PostgreSQL + Redis + Prometheus/Grafana)."
  default     = 50
}

variable "allowed_https_cidrs" {
  type        = list(string)
  description = "CIDR blocks allowed to reach HTTP (80 for ACME/redirect) and HTTPS (443). Restrict staging to operator CIDR before public release."
  default     = []
}

variable "allowed_ssh_cidrs" {
  type        = list(string)
  description = "Optional strictly scoped admin SSH CIDR blocks. Empty list disables port 22 completely (AWS SSM Session Manager recommended)."
  default     = []
}

variable "ssh_key_name" {
  type        = string
  description = "Optional EC2 key pair name (null when using AWS SSM Session Manager only)."
  default     = null
}

variable "backup_retention_days" {
  type        = number
  description = "Lifecycle expiration days for encrypted PostgreSQL dumps in S3."
  default     = 35
}

variable "log_retention_days" {
  type        = number
  description = "CloudWatch log group retention days."
  default     = 30
}

variable "enable_route53_dns" {
  type        = bool
  description = "Whether to manage an A record in an existing Route 53 hosted zone."
  default     = false
}

variable "route53_zone_id" {
  type        = string
  description = "Existing Route 53 hosted zone ID when enable_route53_dns is true."
  default     = ""
}

variable "domain_name" {
  type        = string
  description = "Fully-qualified domain name for Caddy automatic HTTPS and Route 53 record."
  default     = ""
}

variable "budget_alert_email" {
  type        = string
  description = "Email address for AWS Budgets cost threshold notifications. NOTE: AWS Budgets notify only and do NOT automatically stop resources."
  default     = ""
}

variable "monthly_budget_usd" {
  type        = string
  description = "Monthly AWS Budget alert limit in USD."
  default     = "160"
}

variable "enable_github_oidc_role" {
  type        = bool
  description = "Create a tightly scoped GitHub Actions OIDC IAM deploy role bound to github_repo + github_environment."
  default     = false
}

variable "existing_github_oidc_provider_arn" {
  type        = string
  description = "Existing GitHub OIDC IAM provider ARN if already registered in the AWS account; leave blank to create one when enable_github_oidc_role is true."
  default     = ""
}

variable "github_repo" {
  type        = string
  description = "GitHub owner/repository permitted to assume the OIDC deploy role."
  default     = "shashivardhan-m/Agents"
}

variable "github_environment" {
  type        = string
  description = "GitHub Deployment Environment name permitted to assume the OIDC deploy role."
  default     = "staging"
}
