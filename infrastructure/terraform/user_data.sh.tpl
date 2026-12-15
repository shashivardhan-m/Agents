#!/usr/bin/env bash
set -euo pipefail

# Bootstrap Ubuntu 24.04 host with Docker Engine, Compose plugin, AWS CLI v2, and encrypted /var/lib/arp-data volume.
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  ca-certificates curl gnupg lsb-release jq unzip amazon-ssm-agent

# Format and mount dedicated EBS data volume if unformatted (/dev/nvme1n1 or /dev/xvdf)
DATA_DEV=""
for dev in /dev/nvme1n1 /dev/xvdf /dev/sdf; do
  if [ -b "$dev" ]; then
    DATA_DEV="$dev"
    break
  fi
done

if [ -n "$DATA_DEV" ]; then
  if ! blkid "$DATA_DEV" >/dev/null 2>&1; then
    mkfs.ext4 -L arp_data "$DATA_DEV"
  fi
  mkdir -p /var/lib/arp-data
  if ! grep -q "/var/lib/arp-data" /etc/fstab; then
    echo "LABEL=arp_data /var/lib/arp-data ext4 defaults,nofail 0 2" >> /etc/fstab
  fi
  mount -a
  mkdir -p /var/lib/arp-data/postgres /var/lib/arp-data/redis /var/lib/arp-data/hf_cache \
           /var/lib/arp-data/prometheus /var/lib/arp-data/grafana /var/lib/arp-data/caddy \
           /var/lib/arp-data/backups
fi

# Install Docker Engine + Compose v2
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker amazon-ssm-agent

mkdir -p /opt/arp
cat > /opt/arp/aws_env.meta <<EOF
ENVIRONMENT=${environment}
AWS_REGION=${aws_region}
BACKUP_S3_BUCKET=${backup_bucket}
CLOUDWATCH_LOG_GROUP=${log_group}
EOF
chmod 0640 /opt/arp/aws_env.meta
