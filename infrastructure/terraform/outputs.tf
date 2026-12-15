output "instance_id" {
  description = "EC2 instance ID (target for AWS SSM Session Manager & deployment)."
  value       = aws_instance.app.id
}

output "public_ip" {
  description = "Elastic IPv4 address attached to the Caddy ingress host."
  value       = aws_eip.app.public_ip
}

output "backup_bucket_name" {
  description = "Encrypted S3 bucket for off-instance PostgreSQL backups."
  value       = aws_s3_bucket.backups.id
}

output "cloudwatch_log_group" {
  description = "CloudWatch Logs group configured for host container log forwarding."
  value       = aws_cloudwatch_log_group.app.name
}

output "ec2_iam_role_arn" {
  description = "Least-privilege IAM role ARN attached to the host instance profile."
  value       = aws_iam_role.ec2_host.arn
}

output "github_deploy_role_arn" {
  description = "Scoped GitHub Actions OIDC IAM role ARN (when enable_github_oidc_role is true)."
  value       = length(aws_iam_role.github_deploy) > 0 ? aws_iam_role.github_deploy[0].arn : null
}
