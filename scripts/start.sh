#!/bin/sh
set -e

echo "Starting Agent Reliability Platform backend services (postgres, redis, api)..."

docker compose up -d postgres redis

echo "Waiting for postgres and redis to become healthy..."
until docker compose exec -T postgres pg_isready -U "${POSTGRES_USER:-arp_user}" -d "${POSTGRES_DB:-arp_db}" >/dev/null 2>&1; do
  sleep 1
done

docker compose up -d --build api

echo "Backend services are starting..."
echo "API: http://localhost:8000"