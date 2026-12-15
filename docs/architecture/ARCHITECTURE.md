# Agent Reliability Platform - Architecture

## Product Objectives

The Agent Reliability Platform (ARP) is a developer infrastructure product that enables teams to observe, evaluate, test, secure, and optimize AI agents in production. It provides:

- **Distributed agent tracing**: End-to-end visibility into agent execution flows with nested span hierarchies.
- **LLM observability**: Provider and model metrics, token consumption, and cost tracking.
- **Evidence-grounded evaluation**: Infrastructure for validating AI outputs against observable evidence.
- **Automated regression testing**: Framework for detecting agent behavior drift.
- **Multi-tenant workspaces**: Secure isolation between organizations and projects.

## System Boundaries

```
┌─────────────────────────────────────────────────────────────────────┐
│                        CLIENT APPLICATIONS                          │
│  ┌──────────────┐       ┌──────────────┐       ┌──────────────┐    │
│  │  Python SDK  │       │ Next.js Web  │       │  Custom Apps │    │
│  └──────┬───────┘       └──────┬───────┘       └──────┬───────┘    │
└─────────┼──────────────────────┼──────────────────────┼───────────┘
          │                      │                      │
          │ POST /api/v1/traces  │                      │
          └──────────────────────┼──────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                         FASTAPI BACKEND                            │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │                         ROUTER LAYER                         │  │
│  │  ┌───────────┐  ┌────────────┐  ┌────────────┐  ┌─────────┐ │  │
│  │  │ Auth Routes│  │ Org Routes │  │ Project    │  │ Trace   │ │  │
│  │  │           │  │ Routes     │  │ Routes     │  │ Routes  │ │  │
│  │  └───────────┘  └────────────┘  └────────────┘  └─────────┘ │  │
│  ├───────────────────────────────────────────────────────────────┤  │
│  │                         SERVICE LAYER                          │  │
│  │  ┌───────────┐  ┌────────────┐  ┌────────────┐  ┌─────────┐ │  │
│  │  │ Auth Svc  │  │ Org Svc    │  │ Project    │  │ Trace   │ │  │
│  │  │           │  │            │  │ Svc        │  │ Svc     │ │  │
│  │  └───────────┘  └────────────┘  └────────────┘  └─────────┘ │  │
│  ├───────────────────────────────────────────────────────────────┤  │
│  │                         REPOSITORY LAYER                       │  │
│  │  ┌───────────┐  ┌────────────┐  ┌────────────┐  ┌─────────┐ │  │
│  │  │ User Repo │  │ Org Repo   │  │ Project    │  │ Trace   │ │  │
│  │  │           │  │            │  │ Repo       │  │ Repo    │ │  │
│  │  └───────────┘  └────────────┘  └────────────┘  └─────────┘ │  │
│  ├───────────────────────────────────────────────────────────────┤  │
│  │                      SHARED COMPONENTS                         │
│  │  ┌───────────┐  ┌────────────┐  ┌─────────────────────────┐ │  │
│  │  │ Middleware│  │ Database   │  │ Security/Compliance     │ │  │
│  │  │           │  │            │  │                         │ │  │
│  │  └───────────┘  └────────────┘  └─────────────────────────┘ │  │
│  └───────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                                 │
                                 │ Celery Async Tasks (Redis Broker)
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      BACKGROUND WORKERS                             │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │                    Process Trace Data                       │  │
│  │  ┌───────────┐  ┌────────────┐  ┌─────────────────────────┐ │  │
│  │  │ Redaction │  │ Analytics  │  │ Trace Processor         │ │  │
│  │  │ Worker    │  │ Worker     │  │ Worker                  │ │  │
│  │  └───────────┘  └────────────┘  └─────────────────────────┘ │  │
│  └───────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                                 │
                                 │ PostgreSQL (Durable Persistence)
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                           DATABASE                                   │
│  ┌────────────┐  ┌────────�─────┐  ┌───────────────┐  ┌───────────┐ │
│  │  Users     │  │ Orgs       │  │ Projects      │  │ Traces    │ │
│  │            │  │            │  │               │  │           │ │
│  │ Memberships│  │ API Keys   │  │ Span          │  │ Events    │ │
│  │            │  │            │  │               │  │ Audit     │ │
│  │            │  │            │  │               │  │ Logs      │ │
│  └────────────┘  └────────────┘  └───────────────┘  └───────────┘ │
└─────────────────────────────────────────────────────────────────────┘
```

## Component Responsibilities

### Frontend (Next.js)
- **Purpose**: Developer-facing web application
- **Responsibilities**:
  - Authentication flows (sign up, sign in, sign out)
  - Organization/project management
  - API key generation and management
  - Trace visualization and exploration
  - Dashboard with real-time metrics
  - User profile and settings

### Backend API (FastAPI)
- **Purpose**: RESTful API gateway
- **Responsibilities**:
  - Request validation and authentication
  - Authorization enforcement
  - API versioning (v1)
  - Request/response transformation
  - Error handling and logging
  - Rate limiting

### Core Services
- **AuthService**: Password hashing, JWT token management, session validation
- **OrgService**: Organization CRUD, membership management
- **ProjectService**: Project creation, metadata management
- **TraceService**: Trace ingestion, validation, persistence

### Repositories
- **UserRepository**: User data access with tenant awareness
- **OrgRepository**: Organization and membership persistence
- **ProjectRepository**: Project metadata with org scoping
- **TraceRepository**: Trace/span/event CRUD with pagination
- **AuditRepository**: Security event logging

### Background Workers (Celery)
- **TraceProcessor**: Normalize, validate, compute derived fields
- **RedactionWorker**: Scan for sensitive data patterns
- **AnalyticsWorker**: Compute aggregates for dashboards

## Request Lifecycle

```mermaid
sequenceDiagram
    participant C as Client (SDK/Web)
    participant G as Gateway (FastAPI)
    participant M as Middleware
    participant S as Service
    participant R as Repository
    participant DB as Database
    participant W as Celery Worker

    C->>G: HTTP Request
    G->>M: Auth Middleware
    M->>G: User/API Key Context
    G->>S: Service Method
    S->>R: Repository Query
    R->>DB: Database Operation
    DB-->>R: Result
    R-->>S: Domain Object
    S-->>G: Response Object
    G->>C: HTTP Response
    
    alt Async Processing
        G->>W: Task Queue (Redis)
        W->>DB: Background Processing
    end
```

## Trace Ingestion Lifecycle

```mermaid
flowchart TD
    A[SDK: client.trace()] --> B{Validate}
    B -->|Valid| C[Store Raw]
    B -->|Invalid| D[Reject: 400]
    C --> E[Celery Task]
    E --> F[Process Spans]
    F --> G[Compute Duration]
    F --> H[Redact Sensitive]
    F --> I[Update Trace State]
    G --> J[PostgreSQL]
    H --> J
    I --> J
    J --> K[Analytics Updates]
    K --> L[Dashboard Ready]
```

## Authentication Flow

```mermaid
sequenceDiagram
    participant U as User
    participant W as Web Frontend
    participant A as Auth API
    participant DB as Database
    participant K as Key Utility

    U->>W: GET /auth/register
    W->>A: POST /api/v1/auth/register
    A->>DB: Create User
    DB-->>A: User ID
    A->>K: Hash password
    K-->>A: Hash
    A-->>W: 201 Created
    
    U->>W: Login
    W->>A: POST /api/v1/auth/login
    A->>DB: Find User
    DB-->>A: User + Hash
    A->>K: Verify Password
    K-->>A: Boolean
    A->>A: Generate JWT
    A-->>W: {access_token, token_type}
    
    U->>W: Subsequent Request
    W->>A: GET /api/v1/me<br/>Authorization: Bearer <token>
    A->>A: Verify JWT
    A-->>W: User Profile
```

## Data Model

### Entity Relationships

```mermaid
erDiagram
    USERS {
        uuid id PK
        varchar email
        varchar name
        varchar auth_id
        varchar status
        timestamp created_at
        timestamp updated_at
    }
    
    ORGANIZATIONS {
        uuid id PK
        varchar name
        varchar slug
        timestamp created_at
    }
    
    MEMBERSHIPS {
        uuid user_id PK,FK
        uuid org_id PK,FK
        varchar role
        varchar status
        timestamp created_at
    }
    
    PROJECTS {
        uuid id PK
        uuid org_id FK
        varchar name
        text description
        varchar environment
        timestamp created_at
    }
    
    API_KEYS {
        uuid id PK
        uuid project_id FK
        varchar key_prefix
        varchar key_hash
        varchar name
        timestamp created_at
        timestamp last_used_at
        timestamp expires_at
        timestamp revoked_at
    }
    
    TRACES {
        uuid trace_id PK
        uuid project_id FK
        varchar name
        varchar status
        timestamp start_time
        timestamp end_time
        interval duration
        varchar environment
        jsonb metadata
        timestamp created_at
    }
    
    SPANS {
        uuid span_id PK
        uuid trace_id FK
        uuid parent_span_id FK
        varchar span_name
        varchar span_type
        varchar status
        timestamp start_time
        timestamp end_time
        interval duration
        varchar provider
        varchar model
        int input_tokens
        int output_tokens
        int total_tokens
        decimal estimated_cost
        varchar currency
        varchar error_type
        varchar sanitized_error
        jsonb attributes
    }
    
    EVENTS {
        uuid event_id PK
        uuid span_id FK
        varchar event_type
        timestamp timestamp
        jsonb attributes
    }
    
    AUDIT_LOGS {
        uuid id PK
        uuid org_id FK
        uuid actor_id FK
        varchar action
        varchar resource_type
        uuid resource_id
        timestamp timestamp
        jsonb sanitized_metadata
    }
    
    USERS ||--o{ MEMBERSHIPS : "has"
    ORGANIZATIONS ||--o{ MEMBERSHIPS : "has"
    ORGANIZATIONS ||--o{ PROJECTS : "has"
    PROJECTS ||--o{ API_KEYS : "has"
    PROJECTS ||--o{ TRACES : "has"
    TRACES ||--o{ SPANS : "has"
    SPANS ||--o{ EVENTS : "has"
    USERS ||--o{ AUDIT_LOGS : "creates"
    ORGANIZATIONS ||--o{ AUDIT_LOGS : "contains"
```

### OTLP Compatibility

- **Trace ID**: 16-byte or 32-byte hex string (OTLP compatible)
- **Span ID**: 8-byte hex string
- **Trace flags**: Supports sampled/not sampled

## Tenant Isolation Strategy

1. **Database-level isolation**: All queries include project_id or org_id scope
2. **Row-level security**: Database policies enforce tenant boundaries
3. **API key validation**: Routes verify key belongs to project
4. **User context**: JWT contains org/project claims for service validation
5. **Cross-tenant prevention**: Tests verify isolation

## Background Processing Strategy

- **Task queue**: Redis with Celery
- **Processing model**: Fire-and-forget for ingestion, retry with exponential backoff
- **Task types**:
  - `process_trace`: Normalize and compute derived fields
  - `redact_span`: Scan for sensitive data
  - `update_analytics`: Aggregate metrics
- **Idempotency**: Task deduplication via trace_id + task_type

## Failure Handling

1. **Ingestion failures**: Return 400 with validation errors; partial data preserved
2. **Database failures**: Return 503; retry with circuit breaker
3. **Worker failures**: Retry up to 3 times with exponential backoff
4. **Duplicate submissions**: Use trace_id as natural key; idempotent upserts

## Retry and Idempotency Strategy

- **Client-side**: SDK implements bounded retries with exponential backoff
- **Server-side**: Idempotent endpoints using UUIDv7 trace IDs
- **Celery**: Built-in retry mechanism with max_retries=3
- **Redis**: Duplicate task detection via Redis SET

## Data Privacy Considerations

1. **Default opt-out**: Content capture disabled by default
2. **Sensitive data redaction**:
   - Regex patterns for API keys, passwords
   - Credit card patterns
   - Email patterns (redacted in spans)
3. **PII handling**: User data retained only for authentication
4. **Audit logs**: Stripped of sensitive metadata
5. **Data retention**: Configurable (default 90 days for traces)

## Security Threat Model

| Threat Actor | Attack Vector | Mitigation |
|--------------|---------------|------------|
| External Attacker | SQL Injection | SQLAlchemy ORM, parameterized queries |
| External Attacker | XSS | Input validation, CSP headers |
| External Attacker | CSRF | JWT auth, SameSite cookies |
| External Attacker | API Key Theft | One-time display, bcrypt hash |
| Internal User | Privilege Escalation | Role-based access control |
| Malicious SDK | Over-ingestion | Rate limiting, payload limits |
| Malicious SDK | PII Injection | Content redaction, validation |
| Compromised API Key | Data Exfiltration | Tenant isolation, API key revocation |

## Scaling Limitations

| Component | Current Limit | Scaling Approach |
|-----------|---------------|-----------------|
| Traces | 1M/month | Partitioning by date |
| Spans | 10M/month | Partitioning by trace_id |
| Concurrent Traces | 100 | Horizontal worker scaling |
| API Keys | 1000/project | Index optimization |
| Queries with filters | Complex joins | Materialized views |

## Future Extension Points

1. **OpenTelemetry Ingestion**: OTLP/gRPC exporter
2. **Evaluation Engine**: Judge LLM integration
3. **Alerting System**: Prometheus-style alert rules
4. **Distributed Tracing**: OpenTelemetry collector
5. **Vector Storage**: Optional Pinecone/Weaviate integration
6. **CI/CD Integration**: GitHub Action for agent testing

---

## Phase 1C–5 Reliability, Evaluation & Integration Architecture

Phase 1C through Phase 5 extend the modular monolith with durable asynchronous pipelines, AI quality evaluators, and native framework/OTLP ingestion:

1. **Transactional Outbox & Worker Pipeline**: Trace ingestion commits `Trace`, `Span`, `BackgroundJob`, and `OutboxEvent` records in a single PostgreSQL transaction. `OutboxDispatcher` (`FOR UPDATE SKIP LOCKED`) publishes work to Celery (`Redis` broker), and synchronous SQLAlchemy `JobExecutor` computes summaries, claim-level grounding checks, and experiment runs idempotently. Celery Beat schedules abandoned-lease recovery (`recover_abandoned_jobs`), worker heartbeat updates, and retention maintenance.
2. **OTLP & Distributed Context Merging**: `POST /api/v1/traces/otlp` accepts OTLP/HTTP JSON (`application/json`) and OTLP/HTTP binary protobuf (`application/x-protobuf`) using a stdlib zero-dependency protobuf decoder (`app/services/otlp.py`), deterministically mapping W3C 16-byte trace IDs and 8-byte span IDs across services inside the same tenant project while preventing cross-tenant collisions (`409`).
3. **Evaluation & QA-Aware Grounding**: `app/evaluation/` implements lexical baselines, DeBERTa neural NLI (`MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`), and QA-aware `hybrid_grounding` (`app/evaluation/qa_grounding.py`) separating retrieved-context faithfulness, gold-evidence support, external verification, and unverifiable abstention.
4. **Rotating Session Lifecycle & Security**: Short-lived PyJWT access tokens (`15m`, with `sid` + `jti`) pair with hashed opaque refresh tokens in PostgreSQL `user_sessions`, `FOR UPDATE` rotation guards, reuse family revocation, Redis revocation cache (`arp:revoked_sid:*`), and guardrail enforcement modes (`monitor`/`warn`/`block`/`redact`).
5. **Distributed Rate Limiting & Frontend BFF**: Redis Lua sliding-window limiters enforce per-policy limits across auth, ingestion, reads/mutations, analytics, and replay; Next.js 16 proxies browser actions through CSRF-protected BFF routes across the 5-section WCAG 2.2 AA developer console.

---

## ADR References

- [ADR-001: Modular Monolith Architecture](./adr/ADR-001-modular-monolith.md)
- [ADR-002: PostgreSQL as Primary Database](./adr/ADR-002-postgresql.md)
- [ADR-003: Redis and Celery for Async Processing](./adr/ADR-003-redis-celery.md)
- [ADR-004: Trace and Span Data Modeling](./adr/ADR-004-trace-span-modeling.md)
- [ADR-005: Authentication and Authorization Strategy](./adr/ADR-005-authz.md)
- [ADR-006: Multi-tenant Isolation](./adr/ADR-006-multitenancy.md)
- [ADR-007: SDK Design](./adr/ADR-007-sdk.md)
- [ADR-008: Sensitive Data Collection and Retention](./adr/ADR-008-data-retention.md)
- [ADR-009: Transactional Outbox, Distributed Rate Limiting, and Rotating Session Lifecycle](./adr/ADR-009-transactional-outbox-and-session-lifecycle.md)