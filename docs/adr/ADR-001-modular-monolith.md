# ADR-001: Modular Monolith Architecture

## Status

Accepted

## Context

We need to build an AI Agent Reliability Platform that can evolve from Phase 1 to a full-scale production system. The architecture must balance development velocity, operational simplicity, and future scalability.

## Decision

We will implement a modular monolith architecture with:

1. **Single deployable unit**: One FastAPI application + one Next.js frontend
2. **Logical separation**: Clear module boundaries (auth, orgs, projects, traces)
3. **Independent workers**: Celery workers for background processing
4. **Shared database**: PostgreSQL for persistence

## Alternatives Considered

### Microservices Architecture
- **Pros**: Independent scaling, team autonomy
- **Cons**: Network overhead, distributed system complexity, eventual consistency
- **Decision**: Rejected for Phase 1; may reconsider if operational complexity exceeds team capacity

### Serverless Functions
- **Pros**: Automatic scaling, pay-per-use
- **Cons**: Cold starts, vendor lock-in, debugging difficulty
- **Decision**: Rejected; we need predictable latency for trace ingestion

### Event-Driven Architecture
- **Pros**: Loose coupling, extensibility
- **Cons**: Additional message broker, increased code paths
- **Decision**: Partially adopted via Celery/Redis for async processing

## Consequences

### Positive
- Faster development with simpler debugging
- Single deployment artifact
- Shared database transactions
- Lower operational overhead

### Negative
- Horizontal scaling requires process-level replication
- Deployment requires coordinated updates
- Potential for tight coupling between modules

## Implementation

```
apps/api/
├── app/
│   ├── api/           # HTTP route handlers
│   ├── core/          # Application-wide utilities (config, logging)
│   ├── models/        # SQLAlchemy ORM models
│   ├── schemas/       # Pydantic validation schemas
│   ├── repositories/  # Data access layer
│   ├── services/      # Business logic layer
│   └── middleware/    # Request/response middleware
```

Each module follows the same pattern:
1. Schema (request validation)
2. Router (HTTP endpoints)
3. Service (business logic)
4. Repository (data access)
5. Model (ORM)

## References

- "Building Microservices" by Sam Newman
- "Monolith to Microservices" by Fred George