# ADR Index

This document provides an index of all Architecture Decision Records for the Agent Reliability Platform.

## Index

| ADR | Title | Status | Date |
|-----|-------|--------|------|
| [ADR-001](ADR-001-modular-monolith.md) | Modular Monolith Architecture | Accepted | 2024-01-01 |
| [ADR-002](ADR-002-postgresql.md) | PostgreSQL as Primary Database | Accepted | 2024-01-01 |
| [ADR-003](ADR-003-redis-celery.md) | Redis and Celery for Async Processing | Accepted | 2024-01-01 |
| [ADR-004](ADR-004-trace-span-modeling.md) | Trace and Span Data Modeling | Accepted | 2024-01-01 |
| [ADR-005](ADR-005-authz.md) | Authentication and Authorization Strategy | Accepted | 2024-01-01 |
| [ADR-006](ADR-006-multitenancy.md) | Multi-tenant Isolation | Accepted | 2024-01-01 |
| [ADR-007](ADR-007-sdk.md) | SDK Design | Accepted | 2024-01-01 |
| [ADR-008](ADR-008-data-retention.md) | Sensitive Data Collection and Retention | Accepted | 2024-01-01 |
| [ADR-009](ADR-009-transactional-outbox-and-session-lifecycle.md) | Transactional Outbox, Distributed Rate Limiting, and Rotating Session Lifecycle | Accepted | 2026-12-09 |

## How to Read These ADRs

Each ADR follows this format:

1. **Status**: Current decision state (Proposed, Accepted, Superseded, Deprecated)
2. **Context**: The problem we needed to solve
3. **Decision**: What we decided and why
4. **Alternatives Considered**: Other options evaluated
5. **Consequences**: Positive and negative impacts
6. **References**: Links to relevant documentation

## Related Documents

- [ARCHITECTURE.md](../ARCHITECTURE.md) - Full system architecture
- [../REPO_STRUCTURE.md](../REPO_STRUCTURE.md) - Repository organization