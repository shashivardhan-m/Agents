#!/bin/sh
set -e

echo "Stopping Agent Reliability Platform..."

docker compose down -v

echo "Platform stopped and volumes cleared."

echo "To rebuild from scratch:"
echo "  docker compose up --build"