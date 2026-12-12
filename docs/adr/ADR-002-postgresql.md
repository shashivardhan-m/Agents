# ADR-002: PostgreSQL as Primary Database

## Status

Accepted

## Context

We need a durable, reliable data store for user data, trace data, and analytics. The database must support:
- Complex queries for trace analysis
- JSONB for semi-structured metadata
- Strong consistency for multi-tenant isolation
- ACID transactions for API key creation/revocation

## Decision

We will use PostgreSQL as our primary database with SQLAlchemy 2 ORM.

## Alternatives Considered

### MySQL
- **Pros**: Mature, widely known
- **Cons**: Less advanced CTE support, fewer JSON features
- **Decision**: PostgreSQL has superior JSONB support and better SQL standards compliance

### SQLite
- **Pros**: Zero setup, single file
- **Cons**: No concurrent writes, no network access, limited scalability
- **Decision**: Rejected; we need production-grade durability

### MongoDB
- **Pros**: Document model, horizontal scaling
- **Cons**: No ACID transactions across documents, less suitable for analytical queries
- **Decision**: Rejected; we need relational integrity for tenant isolation

### CockroachDB
- **Pros**: Horizontal scaling, strong consistency
- **Cons**: Additional operational complexity, different query semantics
- **Decision**: Rejected; start with PostgreSQL and consider migration later

## Consequences

### Positive
- JSONB columns for flexible metadata storage
- Window functions for analytics queries
- Row-level security policies (future)
- Mature ecosystem and tooling
- ACID transactions for data integrity

### Negative
- Vertical scaling focus (vs. NoSQL horizontal scaling)
- More complex schema migrations
- Larger memory footprint

## Schema Design

Key considerations:
- UUID primary keys for security and merge replication
- Composite indexes for common query patterns
- JSONB for trace metadata (flexible schema)
- Foreign key constraints for referential integrity
- Timestamp columns in UTC

## Data Retention

- Traces: Configurable (default 90 days)
- Spans: Follow trace retention
- Audit logs: 1 year minimum for compliance
- API keys: Retained after revocation for audit