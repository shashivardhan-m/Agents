# Development Guide

## Quick Start

### Prerequisites

- Docker and Docker Compose
- Python 3.12+
- Node.js 18+
- pnpm (recommended) or npm

### First Time Setup

```bash
# Clone the repository
git clone https://github.com/your-org/agent-reliability-platform.git
cd agent-reliability-platform/agent-reliability-platform

# Copy environment
cp .env.example .env
# Edit .env with your settings

# Start all services
docker compose up --build
```

### Generate Initial Data

```bash
# Wait for services to be ready, then run migrations
docker compose exec api alembic upgrade head

# Create a test user (see scripts below)
```

## Development Commands

### Using Makefile

```bash
make start      # Start all services
make stop       # Stop all services
make migrate    # Run database migrations
make test       # Run backend tests
make lint       # Run linters
make format     # Format code
make clean      # Clean generated files
```

### Using Scripts

```bash
# Start services
./scripts/start.sh

# Stop services
./scripts/stop.sh

# Run migrations
./scripts/migrate.sh

# Run tests
./scripts/test.sh
```

### Docker Compose Commands

```bash
# Start services
docker compose up -d --build

# View logs
docker compose logs -f api

# Run commands in container
docker compose exec api bash

# Stop and remove volumes (fresh start)
docker compose down -v
```

## Backend Development

### Project Structure

```
apps/api/
├── app/
│   ├── api/           # HTTP route handlers
│   ├── core/          # Application-wide utilities (config, logging, database)
│   ├── models/        # SQLAlchemy ORM models
│   ├── schemas/       # Pydantic validation schemas
│   ├── repositories/  # Data access layer
│   ├── services/      # Business logic layer
│   └── middleware/    # Request/response middleware
├── migrations/        # Alembic migrations
├── tests/             # Test files
└── pyproject.toml     # Python dependencies
```

### Database Migrations

```bash
# Create a new migration
alembic revision --autogenerate -m "Add new feature"

# Apply migrations
alembic upgrade head

# Rollback migration
alembic downgrade -1

# Show current version
alembic current
```

### Running Tests

```bash
# Unit tests only
pytest tests/unit/ -v

# All tests
pytest tests/ -v

# With coverage
pytest tests/ --cov=app --cov-report=html
```

## SDK Development

```bash
# Install SDK in development mode
cd packages/python-sdk
pip install -e ".[dev,test]"

# Run SDK tests
pytest tests/ -v

# Build package
python -m build
```

## Frontend Development

```bash
# Install dependencies
cd apps/web
pnpm install

# Start development server
pnpm dev

# Run linter
pnpm lint

# Run type checker
pnpm tsc --noEmit

# Run tests
pnpm test
```

## Working with the Database

### Connect to PostgreSQL

```bash
# Using psql
docker compose exec postgres psql -U arp_user -d arp_db

# Using a GUI tool (TablePlus, pgAdmin, etc.)
# Host: localhost
# Port: 5432
# Database: arp_db
# User: arp_user
# Password: arp_password (from .env)
```

### Common Queries

```sql
-- List all tables
SELECT table_name FROM information_schema.tables WHERE table_schema = 'public';

-- Count traces
SELECT COUNT(*) FROM traces;

-- Get recent traces with project info
SELECT t.trace_id, t.name, p.name as project_name, t.start_time
FROM traces t
JOIN projects p ON t.project_id = p.id
ORDER BY t.start_time DESC
LIMIT 10;
```

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | JWT signing key (min 32 chars) | (auto-generated) |
| `DATABASE_URL` | PostgreSQL connection URL | postgresql://... |
| `REDIS_HOST` | Redis hostname | localhost |
| `GROQ_API_KEY` | API key for demo app | (empty) |
| `RATE_LIMIT_REQUESTS` | Max requests per window | 100 |
| `RATE_LIMIT_WINDOW` | Rate limit window (seconds) | 60 |

## Debugging

### Check service health

```bash
# API health check
curl http://localhost:8000/api/v1/system/health

# Database connection
docker compose exec postgres pg_isready -U arp_user
```

### View logs

```bash
# All services
docker compose logs -f

# Specific service
docker compose logs -f api

# Follow with timestamps
docker compose logs -f --tail=100 api
```

### Common Issues

**Migration conflicts**
```bash
# Check current revision
alembic current

# Reset migrations (only for development)
rm -rf migrations/versions/*
alembic revision --autogenerate -m "Initial migration"
alembic upgrade head
```

**Container won't start**
```bash
# Check for port conflicts
lsof -i :8000

# Rebuild containers
docker compose build --no-cache

# Remove and recreate
docker compose down
docker compose up --build
```

## IDE Setup

### VS Code

Recommended extensions:
- Python (by Microsoft)
- Pylance
- SQLTools
- Docker
- Tailwind CSS IntelliSense

### PyCharm

- Enable SQLAlchemy console
- Configure database driver paths
- Install Python plugin for API documentation

## Code Style

### Python (Ruff)

```bash
# Format
ruff format app/

# Lint
ruff check app/

# Auto-fix
ruff check --fix app/
```

### TypeScript (ESLint/Prettier)

```bash
# Format
npx prettier --write .

# Lint
npx eslint . --fix
```