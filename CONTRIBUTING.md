# Contributing

Thanks for your interest in contributing to the Agent Reliability Platform!

## Getting Started

1. Fork the repository
2. Clone your fork locally
3. Create a feature branch: `git checkout -b feature/my-feature`
4. Make your changes
5. Push to your fork: `git push origin feature/my-feature`
6. Submit a Pull Request

## Development Setup

```bash
# Clone the repository
git clone https://github.com/your-org/agent-reliability-platform.git
cd agent-reliability-platform/agent-reliability-platform

# Copy environment
cp .env.example .env
# Edit .env with your settings

# Start development environment
make start

# Or with Docker Compose
docker compose up --build
```

## Code Style

We use:
- **Python**: Ruff for linting and formatting
- **TypeScript**: ESLint and Prettier
- **SQLAlchemy 2**: ORM style queries

### Python Style

```bash
# Format
ruff format app/

# Lint
ruff check app/

# Type check
mypy app/ --ignore-missing-imports
```

### TypeScript Style

```bash
# Format
npx prettier --write

# Lint
npx eslint .
```

## Testing

### Backend Tests

```bash
# Run all tests
make test

# Run specific test file
pytest tests/unit/test_models.py -v

# Run with coverage
pytest tests/ --cov=app --cov-report=html
```

### SDK Tests

```bash
cd packages/python-sdk
pytest tests/ -v
```

### Frontend Tests

```bash
cd apps/web
npm run test
```

## Writing Tests

### Backend Tests

- Place tests in `tests/unit/` for unit tests
- Place integration tests in `tests/integration/`
- Use fixtures for test data setup
- Always test both success and error cases

Example test:

```python
def test_user_cannot_access_other_org_data(db_session):
    # Setup: Create users, orgs, projects in different tenants
    org_a = create_org("org-a")
    org_b = create_org("org-b")
    project_a = create_project(org_a)
    project_b = create_project(org_b)
    
    user = create_user(orgs=[org_a])
    api_key_b = create_api_key(project_b)
    trace_b = create_trace(project_b)
    
    # Test: User cannot access other org's traces
    with pytest.raises(ForbiddenError):
        trace_service.get_trace(trace_b.id, user, None)
```

### SDK Tests

- Test context managers (sync and async)
- Test nested spans
- Test error recording
- Test network failures
- Test flush behavior

## Pull Request Process

1. Ensure all tests pass
2. Ensure lint checks pass
3. Add/update documentation if needed
4. Get approval from maintainers
5. Squash commits into logical units
6. Merge

## Project Structure

```
agent-reliability-platform/
├── apps/
│   ├── api/           # FastAPI backend
│   └── web/           # Next.js frontend
├── packages/
│   └── python-sdk/    # Python SDK
├── tests/             # Shared tests
└── docs/              # Documentation
```

## Architecture Decisions

See `docs/architecture.md` and the ADRs in `docs/adr/` for architectural context.

## Questions?

Open an issue with the "question" label or check existing discussions.