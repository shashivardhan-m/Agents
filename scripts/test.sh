#!/bin/sh
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "Running API unit tests..."
cd "$REPO_ROOT/apps/api"
pytest tests/ -v --tb=short

echo "Running SDK tests..."
cd "$REPO_ROOT/packages/python-sdk"
pytest tests/ -v --tb=short

echo "Tests complete."